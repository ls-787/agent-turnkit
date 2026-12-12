"""Select complete evidence bundles under a hard budget with checkable optimality bounds."""

from __future__ import annotations

import argparse
import heapq
import json
import sys
from dataclasses import asdict, dataclass
from fractions import Fraction
from itertools import count
from pathlib import Path
from typing import Any, Iterable, Optional

Record = dict[str, Any]


def _num(n: Any, *, positive: bool = False) -> int:
    if type(n) is not int or n < int(positive):
        raise ValueError("expected a nonnegative integer, with positive item costs")
    return n


def _names(data: Any) -> list[str]:
    if not isinstance(data, list) or not all(
        isinstance(x, str) and x.strip() for x in data
    ):
        raise ValueError("expected a list of nonempty names")
    if len(set(data)) != len(data):
        raise ValueError("duplicate name")
    return data


def _bits(mask: int) -> Iterable[int]:
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


@dataclass
class Solution:
    status: str
    selected: list[str]
    cost: Optional[int]
    value: Optional[int]
    upper_bound: Optional[int]
    nodes: int
    reason: Optional[str] = None


class Problem:
    """Precompute transitive requirements and symmetric conflicts as integer bitsets."""

    def __init__(self, data: Record):
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError("expected an object with items")
        if set(data) - {"items", "budget", "required", "cover"}:
            raise ValueError("unknown problem property")
        self.budget = _num(data.get("budget"))
        self.items = data["items"]
        if len(self.items) > 256:
            raise ValueError("shortlist at most 256 evidence items")
        if any(
            not isinstance(x, dict)
            or set(x) - {"id", "tokens", "value", "requires", "excludes", "tags", "text"}
            for x in self.items
        ):
            raise ValueError("invalid item or unsupported property")
        self.ids = _names([x.get("id") for x in self.items])
        self.n = len(self.ids)
        self.at = {name: i for i, name in enumerate(self.ids)}
        self.cost = [_num(x.get("tokens"), positive=True) for x in self.items]
        self.value = [_num(x.get("value")) for x in self.items]
        self.all = (1 << self.n) - 1
        self.order = sorted(
            range(self.n),
            key=lambda i: (
                -Fraction(self.value[i], self.cost[i]),
                self.cost[i],
                self.ids[i],
            ),
        )
        self.required = self._mask(_names(data.get("required", [])))
        self.closure = [
            (1 << i) | self._mask(_names(x.get("requires", [])))
            for i, x in enumerate(self.items)
        ]
        self.conflict = [0] * self.n
        tags = [set(_names(x.get("tags", []))) for x in self.items]
        self.groups = {
            tag: sum(1 << i for i in range(self.n) if tag in tags[i])
            for tag in _names(data.get("cover", []))
        }
        for i, item in enumerate(self.items):
            for j in _bits(self._mask(_names(item.get("excludes", [])))):
                self.conflict[i] |= 1 << j
                self.conflict[j] |= 1 << i
        # Cycles form inseparable bundles. Propagate closures without recursion.
        for k in range(self.n):
            for i in range(self.n):
                if self.closure[i] & (1 << k):
                    self.closure[i] |= self.closure[k]
        self.parents = [
            sum(1 << j for j in range(self.n) if self.closure[j] & (1 << i))
            for i in range(self.n)
        ]
        self.block = [self._union(self.conflict, c) for c in self.closure]
        self.invalid = sum(
            1 << i
            for i in range(self.n)
            if self.closure[i] & self.block[i]
            or self._sum(self.cost, self.closure[i]) > self.budget
        )

    def _mask(self, ids: Iterable[str]) -> int:
        mask = 0
        for name in ids:
            if not isinstance(name, str) or name not in self.at:
                raise ValueError(f"unknown evidence item {name!r}")
            mask |= 1 << self.at[name]
        return mask

    @staticmethod
    def _union(values: list[int], mask: int) -> int:
        out = 0
        for i in _bits(mask):
            out |= values[i]
        return out

    @staticmethod
    def _sum(values: list[int], mask: int) -> int:
        return sum(values[i] for i in _bits(mask))

    def _ids(self, mask: int) -> list[str]:
        return [self.ids[i] for i in _bits(mask)]

    def validate(self, ids: list[str]) -> Record:
        """Independently check a proposed selection and return its actual cost and value."""
        selected = self._mask(_names(ids))
        missing = self._union(self.closure, selected | self.required) & ~selected
        clashes = self._union(self.conflict, selected) & selected
        gaps = [tag for tag, mask in self.groups.items() if not selected & mask]
        total = self._sum(self.cost, selected)
        return {
            "valid": not (missing or clashes or gaps or total > self.budget),
            "cost": total,
            "value": self._sum(self.value, selected),
            "missing": self._ids(missing),
            "conflicting": self._ids(clashes),
            "uncovered": gaps,
            "excess": max(0, total - self.budget),
        }

    def _upper(self, free: int, left: int, value: int) -> int:
        """Fractional knapsack relaxation drops dependencies, conflicts and coverage."""
        for i in self.order:
            if not free & (1 << i):
                continue
            if self.cost[i] > left:
                return value + left * self.value[i] // self.cost[i]
            left -= self.cost[i]
            value += self.value[i]
        return value

    def solve(self, *, force: Iterable[str] = (), nodes: int = 100000) -> Solution:
        """Best-first branch and bound. Return an incumbent and bound on exhaustion."""
        _num(nodes, positive=True)
        included = self._union(self.closure, self.required | self._mask(force))
        excluded = self._union(self.conflict, included) | self.invalid
        total = self._sum(self.cost, included)
        if total > self.budget:
            return Solution(
                "infeasible",
                [],
                None,
                None,
                None,
                0,
                f"required closure costs {total} > {self.budget}",
            )
        if excluded & included:
            return Solution(
                "infeasible",
                [],
                None,
                None,
                None,
                0,
                "required closure contains a conflict",
            )
        best = -1
        best_cost = 0
        chosen = 0
        sequence = count()
        frontier: list[tuple[int, int, int, int, int, int, int]] = []

        def offer(yes: int, no: int, cost: int, value: int) -> None:
            nonlocal best, best_cost, chosen
            no = self._union(self.parents, no)
            if yes & no or cost > self.budget:
                return
            free = self.all & ~(yes | no)
            gaps = [mask for mask in self.groups.values() if not yes & mask]
            if any(not mask & free for mask in gaps):
                return
            if not gaps and value > best:
                best, best_cost, chosen = value, cost, yes
            bound = self._upper(free, self.budget - cost, value)
            if not free or bound <= best:
                return
            # Branch on scarce coverage before lower-priority optional snippets.
            candidates = free
            if gaps:
                candidates = min(
                    (group & free for group in gaps), key=lambda g: bin(g).count("1")
                )
            pivot = next(i for i in self.order if (1 << i) & candidates)
            heapq.heappush(frontier, (-bound, next(sequence), yes, no, cost, value, pivot))

        offer(included, excluded, total, self._sum(self.value, included))
        visited = 0
        while frontier and visited < nodes and -frontier[0][0] > best:
            _, _, yes, no, cost, value, i = heapq.heappop(frontier)
            visited += 1
            extra = self.closure[i] & ~yes
            offer(
                yes | extra,
                no | self.block[i],
                cost + self._sum(self.cost, extra),
                value + self._sum(self.value, extra),
            )
            offer(yes, no | (1 << i), cost, value)
        outstanding = -frontier[0][0] if frontier else -1
        if best < 0:
            if outstanding >= 0:
                return Solution(
                    "unknown",
                    [],
                    None,
                    None,
                    outstanding,
                    visited,
                    "node limit before any feasible solution",
                )
            return Solution(
                "infeasible",
                [],
                None,
                None,
                None,
                visited,
                "coverage cannot be met under cost and conflict constraints",
            )
        return Solution(
            "optimal" if best >= outstanding else "bounded",
            self._ids(chosen),
            best_cost,
            best,
            max(best, outstanding),
            visited,
        )

    def explain(self, item: str, *, nodes: int = 100000) -> Record:
        """Explain exclusion by re-solving with the item mandatory, including its closure."""
        if item not in self.at:
            raise ValueError("unknown item")
        first = self.solve(nodes=nodes)
        forced = self.solve(force=[item], nodes=nodes)
        exact = first.status == forced.status == "optimal"
        loss = None
        if exact and first.value is not None and forced.value is not None:
            loss = first.value - forced.value
        return {
            "item": item,
            "requires_bundle": self._ids(self.closure[self.at[item]]),
            "baseline": asdict(first),
            "forced": asdict(forced),
            "exact_value_loss": loss,
            "displaced": [k for k in first.selected if k not in forced.selected]
            if forced.cost is not None
            else None,
            "introduced": [k for k in forced.selected if k not in first.selected]
            if first.cost is not None and forced.cost is not None
            else None,
        }

    def render(self, solution: Solution, separator: str = "\n\n") -> str:
        check = self.validate(solution.selected)
        if (
            not check["valid"]
            or check["cost"] != solution.cost
            or check["value"] != solution.value
        ):
            raise ValueError("invalid selection")
        texts = []
        for name in solution.selected:
            body = self.items[self.at[name]].get("text")
            if not isinstance(body, str):
                raise ValueError(f"missing text for {name}")
            texts.append(body)
        return separator.join(texts)


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", help="JSON problem file or - for stdin")
    p.add_argument("--nodes", type=int, default=100000)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--explain", metavar="ID")
    mode.add_argument("--check", nargs="*", metavar="ID", help="check a candidate set")
    mode.add_argument(
        "--render", action="store_true", help="render text only for a certified optimum"
    )
    a = p.parse_args(argv)
    try:
        problem = Problem(
            json.loads(
                sys.stdin.read()
                if a.file == "-"
                else Path(a.file).read_text(encoding="utf8")
            )
        )
        if a.check is not None:
            check = problem.validate(a.check)
            print(json.dumps(check))
            return int(not check["valid"])
        if a.explain is not None:
            report = problem.explain(a.explain, nodes=a.nodes)
            print(json.dumps(report, indent=2))
            return (
                0
                if all(
                    report[k]["status"] in ("optimal", "infeasible")
                    for k in ("baseline", "forced")
                )
                else 3
            )
        solution = problem.solve(nodes=a.nodes)
        if a.render and solution.status == "optimal":
            print(problem.render(solution))
        else:
            print(
                json.dumps(asdict(solution), indent=2),
                file=sys.stderr if a.render else sys.stdout,
            )
        return {"optimal": 0, "infeasible": 1, "bounded": 3, "unknown": 3}[solution.status]
    except (OSError, ValueError, RecursionError) as e:
        p.error(str(e))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with contextloom --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.json").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-contextloom")
        suffix = "share/ls787/contextloom/example.json"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main([str(samples / "example.json"), "--explain", "legacy"])


if __name__ == "__main__":
    raise SystemExit(_entry())
