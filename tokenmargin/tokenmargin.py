"""Calibrate per-route input-token reserves and audit overflow on disjoint held-out logs."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Optional

Row = dict[str, Any]


def _text(value: Any, key: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected nonempty {key}")
    return value


def _int(value: Any, key: str) -> int:
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise ValueError(f"invalid nonnegative integer {key}")
    return value


def _id(identifier: str) -> str:
    return hashlib.sha256(_text(identifier, "id").encode()).hexdigest()


def _probability(value: Any) -> Fraction:
    if not re.fullmatch(r"(?:[0-9]{1,20}/[0-9]{1,20}|[0-9]?\.[0-9]{1,18})", str(value)):
        raise ValueError("invalid target")
    try:
        q = Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("invalid target") from exc
    if not 0 < q < 1:
        raise ValueError("target must be strictly between zero and one")
    return q


def _score(estimate: int, actual: int, method: str) -> Fraction:
    return Fraction(
        max(0, actual - estimate), max(1, estimate) if method == "relative" else 1
    )


def _row(row: Row) -> tuple[str, str, int, int]:
    if not isinstance(row, dict):
        raise ValueError("expected JSON object")
    return (
        _id(row.get("id", "")),
        _text(row.get("route"), "route"),
        _int(row.get("estimate"), "estimate"),
        _int(row.get("actual"), "actual"),
    )


@dataclass(frozen=True)
class Band:
    n: int
    rank: int
    numerator: Optional[int]
    denominator: Optional[int]

    @property
    def score(self) -> Optional[Fraction]:
        if self.numerator is None or self.denominator is None:
            return None
        return Fraction(self.numerator, self.denominator)


@dataclass(frozen=True)
class Calibration:
    revision: str
    target: str
    method: str
    bands: dict[str, Band]
    training_ids: frozenset[str]

    def as_dict(self) -> Row:
        return {
            "schema": 1,
            "revision": self.revision,
            "target": self.target,
            "method": self.method,
            "routes": {k: asdict(b) for k, b in sorted(self.bands.items())},
            "ids": sorted(self.training_ids),
        }

    @classmethod
    def load(cls, data: Row) -> Calibration:
        """Validate ranks, counts, identity coverage and nonnegative offsets on import."""
        if (
            not isinstance(data, dict)
            or data.get("schema") != 1
            or data.get("method") not in ("relative", "additive")
        ):
            raise ValueError("unsupported calibration")
        target = _probability(data.get("target"))
        ids = data.get("ids")
        if not isinstance(ids, list) or not all(
            isinstance(h, str) and len(h) == 64 and all(c in "0123456789abcdef" for c in h)
            for h in ids
        ):
            raise ValueError("invalid calibration identities")
        routes = data.get("routes")
        if not isinstance(routes, dict) or not routes:
            raise ValueError("empty calibration")
        bands = {}
        for key, row in routes.items():
            _text(key, "route")
            if not isinstance(row, dict):
                raise ValueError("bad route")
            n = _int(row.get("n"), "n")
            rank = _int(row.get("rank"), "rank")
            if n < 1 or rank != math.ceil((n + 1) * target):
                raise ValueError("incorrect rank")
            a, b = row.get("numerator"), row.get("denominator")
            if rank <= n:
                _int(a, "score")
                if _int(b, "denominator") == 0:
                    raise ValueError("zero denominator")
                if data["method"] == "additive" and b != 1:
                    raise ValueError("expected whole offset")
            elif a is not None or b is not None:
                raise ValueError("sparse band must defer")
            bands[key] = Band(n, rank, a, b)
        if len(set(ids)) != len(ids) or sum(b.n for b in bands.values()) != len(ids):
            raise ValueError("calibration identity count mismatch")
        return cls(
            _text(data.get("revision"), "revision"),
            str(target),
            data["method"],
            bands,
            frozenset(ids),
        )

    def upper(self, route: str, estimate: int, *, revision: str) -> Optional[int]:
        if revision != self.revision:
            raise ValueError("revision mismatch. Recalibrate this estimator and template")
        _int(estimate, "estimate")
        band = self.bands.get(_text(route, "route"))
        if band is None or band.score is None:
            return None
        return estimate + math.ceil(
            band.score * (max(1, estimate) if self.method == "relative" else 1)
        )

    def decide(
        self,
        route: str,
        estimate: int,
        *,
        revision: str,
        context: int,
        output: int,
        overhead: int = 0,
    ) -> Row:
        available = (
            _int(context, "context") - _int(output, "output") - _int(overhead, "overhead")
        )
        if available < 0:
            raise ValueError("output and overhead exceed context")
        upper = self.upper(route, estimate, revision=revision)
        if upper is None:
            return {
                "action": "measure",
                "reason": "sparse_route" if route in self.bands else "unknown_route",
                "available": available,
                "upper": None,
            }
        return {
            "action": "fit" if upper <= available else "trim",
            "available": available,
            "upper": upper,
            "reserve": upper - estimate,
            "headroom": available - upper,
            "shortfall": max(0, upper - available),
        }


def fit(
    rows: Iterable[Row], *, revision: str, target: str = "0.95", method: str = "relative"
) -> Calibration:
    """One-sided split conformal order statistics, independently for each fixed route."""
    _text(revision, "revision")
    prob = _probability(target)
    if method not in ("relative", "additive"):
        raise ValueError("unknown method")
    scores: dict[str, list[Fraction]] = {}
    ids = set()
    for row in rows:
        key, route, estimate, actual = _row(row)
        if key in ids:
            raise ValueError("duplicate calibration ID")
        if row.get("revision", revision) != revision:
            raise ValueError("mixed revisions")
        ids.add(key)
        scores.setdefault(route, []).append(_score(estimate, actual, method))
    if not scores:
        raise ValueError("no calibration rows")
    bands = {}
    for route, s in scores.items():
        s.sort()
        rank = math.ceil((len(s) + 1) * prob)
        score = s[rank - 1] if rank <= len(s) else None
        bands[route] = Band(
            len(s),
            rank,
            score.numerator if score is not None else None,
            score.denominator if score is not None else None,
        )
    return Calibration(revision, str(prob), method, bands, frozenset(ids))


def describe(pairs: list[tuple[int, int]]) -> Row:
    """Report one-sided misses separately from unused capacity."""
    if not pairs:
        return {"n": 0, "coverage": None, "mean_excess": None, "max_shortfall": None}
    n = len(pairs)
    return {
        "n": n,
        "coverage": round(sum(limit >= actual for limit, actual in pairs) / n, 6),
        "mean_excess": round(sum(max(0, limit - actual) for limit, actual in pairs) / n, 3),
        "max_shortfall": max(max(0, actual - limit) for limit, actual in pairs),
    }


def audit(cal: Calibration, rows: Iterable[Row], *, revision: str, window: int = 50) -> Row:
    """Compare uncorrected and calibrated estimates on disjoint, time-ordered rows."""
    if not _int(window, "window"):
        raise ValueError("window must be positive")
    if revision != cal.revision:
        raise ValueError("revision mismatch")
    seen = set()
    groups: dict[str, list[tuple[int, int, Optional[int]]]] = {}
    for row in rows:
        key, route, estimate, actual = _row(row)
        if key in cal.training_ids or key in seen:
            raise ValueError("reused audit or calibration ID")
        if row.get("revision", revision) != revision:
            raise ValueError("mixed revisions")
        seen.add(key)
        groups.setdefault(route, []).append(
            (estimate, actual, cal.upper(route, estimate, revision=revision))
        )
    if not groups:
        raise ValueError("no audit rows")
    stats = {}
    for route, items in groups.items():
        predicted = [(u, a) for _, a, u in items if u is not None]
        flags = []
        misses = 0
        for j, (upper, actual) in enumerate(predicted):
            misses += int(upper < actual)
            if j >= window:
                pu, pa = predicted[j - window]
                misses -= int(pu < pa)
            if j + 1 >= window and Fraction(window - misses, window) < Fraction(cal.target):
                flags.append(j + 1)
        stats[route] = {
            "total": len(items),
            "deferred": len(items) - len(predicted),
            "raw": describe([(e, a) for e, a, _ in items]),
            "calibrated": describe(predicted),
            "below_target_windows": len(flags),
            "first_below_target_end": flags[0] if flags else None,
        }
    return {"revision": revision, "target": cal.target, "window": window, "routes": stats}


def _read(path: str) -> Iterable[Row]:
    fp = sys.stdin if path == "-" else Path(path).open(encoding="utf8")
    try:
        for line_no, line in enumerate(fp, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                _row(row)
            except ValueError as exc:
                raise ValueError(f"invalid calibration row {line_no}: {exc}") from exc
            yield row
    finally:
        if fp is not sys.stdin:
            fp.close()


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    for op in ("fit", "audit", "plan"):
        cmd = commands.add_parser(op)
        if op != "fit":
            cmd.add_argument("card")
        if op != "plan":
            cmd.add_argument("log", help="JSONL path or -")
        cmd.add_argument(
            "--revision", required=True, help="estimator, model and template fingerprint"
        )
        if op == "fit":
            cmd.add_argument("--target", default="0.95")
            cmd.add_argument(
                "--method", choices=("relative", "additive"), default="relative"
            )
            cmd.add_argument(
                "--save", help="write a new calibration file without replacing one"
            )
        if op == "plan":
            cmd.add_argument("--route", required=True)
            for key in ("estimate", "context", "output"):
                cmd.add_argument("--" + key, required=True, type=int)
            cmd.add_argument("--overhead", type=int, default=0)
        if op == "audit":
            cmd.add_argument("--window", type=int, default=50)
    a = p.parse_args(argv)
    try:
        if a.command == "fit":
            card = fit(_read(a.log), revision=a.revision, target=a.target, method=a.method)
            result = card.as_dict()
            if a.save:
                with open(a.save, "x", encoding="utf8") as f:
                    print(json.dumps(result, sort_keys=True), file=f)
                result = {k: v for k, v in result.items() if k != "ids"}
        else:
            card = Calibration.load(json.loads(Path(a.card).read_text(encoding="utf8")))
            if a.command == "plan":
                result = card.decide(
                    a.route,
                    a.estimate,
                    revision=a.revision,
                    context=a.context,
                    output=a.output,
                    overhead=a.overhead,
                )
            else:
                result = audit(card, _read(a.log), revision=a.revision, window=a.window)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError, OverflowError) as exc:
        p.error(str(exc))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with tokenmargin --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example-card.json").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-tokenmargin")
        suffix = "share/ls787/tokenmargin/example-card.json"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main(
        [
            "plan",
            str(samples / "example-card.json"),
            "--route",
            "chat",
            "--revision",
            "demo",
            "--estimate",
            "830",
            "--context",
            "1024",
            "--output",
            "128",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(_entry())
