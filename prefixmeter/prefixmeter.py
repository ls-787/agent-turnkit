"""Explain usable prefix hits, stranded suffixes and eviction losses in offline KV traces."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

Record = dict[str, Any]
Key = tuple[str, str]


def _nat(value: Any, field: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


@dataclass(frozen=True)
class Request:
    timestamp: int
    length: int
    keys: tuple[Key, ...]
    block: int


def parse(row: Record, block: int = 512) -> Request:
    """Represent input as parent-bound block IDs. Incomplete trailing blocks are ignored."""
    if not _nat(block, "block") or not isinstance(row, dict):
        raise ValueError("invalid block size or row")
    time = _nat(row.get("timestamp"), "timestamp")
    scope = row.get("scope", "default")
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("scope must be a nonempty string")
    if ("tokens" in row) == ("hash_ids" in row):
        raise ValueError("supply either tokens or hash_ids")
    keys = []
    if "tokens" in row:
        values = row["tokens"]
        if not isinstance(values, list) or not all(
            type(i) is int and 0 <= i < 2**32 for i in values
        ):
            raise ValueError("expected an array of unsigned 32-bit token IDs")
        length = len(values)
        parent = b""
        for i in range(0, length - block + 1, block):
            raw = b"".join(t.to_bytes(4, "big") for t in values[i : i + block])
            parent = hashlib.sha256(parent + raw).digest()
            keys.append((scope, "t" + parent.hex()))
        if "input_length" in row and _nat(row["input_length"], "input_length") != length:
            raise ValueError("token length mismatch")
    else:
        length = _nat(row.get("input_length"), "input_length")
        hashes = row["hash_ids"]
        n = length // block
        if (
            not isinstance(hashes, list)
            or not n <= len(hashes) <= (length + block - 1) // block
        ):
            raise ValueError("hash count does not match block size")
        if not all(
            (isinstance(x, str) and x.strip()) or (type(x) is int and x >= 0)
            for x in hashes
        ):
            raise ValueError("each prefix ID must be an integer or nonempty string")
        keys = [(scope, "h" + json.dumps(x)) for x in hashes[:n]]
    return Request(time, length, tuple(keys), block)


def trace(lines: Iterable[str], block: int = 512) -> Iterator[Request]:
    """Require unique prefixes for remapped IDs. Do not accept repeated raw content hashes."""
    parent_index: dict[Key, Optional[Key]] = {}
    prior = -1
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            req = parse(json.loads(line), block)
            if req.timestamp < prior:
                raise ValueError("timestamps must be nondecreasing")
            prior = req.timestamp
            parent = None
            for k in req.keys:
                if k[1].startswith("h") and parent_index.setdefault(k, parent) != parent:
                    raise ValueError("a remapped ID occurs after two different prefixes")
                parent = k
        except ValueError as exc:
            raise ValueError(f"invalid trace line {n}: {exc}") from exc
        yield req


class Cache:
    """A serial, prompt-only cache. Probe all blocks before updating recency."""

    def __init__(
        self,
        capacity: int,
        *,
        policy: str = "prefix",
        ttl_ms: Optional[int] = None,
        leave_one: bool = False,
    ):
        self.capacity = _nat(capacity, "capacity")
        if policy not in ("forward", "prefix"):
            raise ValueError("choose prefix or forward")
        self.policy = policy
        self.ttl_ms = None if ttl_ms is None else _nat(ttl_ms, "ttl_ms")
        self.leave_one = leave_one
        self.live: OrderedDict[Key, int] = OrderedDict()
        self.last_reason: dict[Key, str] = {}
        self.clock = -1
        self.block: Optional[int] = None
        self.totals: Counter[str] = Counter()

    def observe(self, r: Request) -> Record:
        if self.clock > r.timestamp:
            raise ValueError("decreasing timestamp")
        if self.block is not None and self.block != r.block:
            raise ValueError("block size changed")
        if r.block <= 0 or len(r.keys) != r.length // r.block:
            raise ValueError("invalid block count")
        self.clock = r.timestamp
        self.block = r.block
        while self.ttl_ms is not None and self.live:
            oldest = next(iter(self.live.values()))
            if r.timestamp - oldest < self.ttl_ms:
                break
            old, _ = self.live.popitem(last=False)
            self.last_reason[old] = "expired"
        usable = max(0, (r.length - int(self.leave_one)) // r.block)
        counts = {
            "reused": 0,
            "stranded": 0,
            "cold": 0,
            "evicted": 0,
            "expired": 0,
            "tail": r.length - usable * r.block,
        }
        first_miss = None
        for i, k in enumerate(r.keys):
            if i >= usable:
                break
            if k in self.live:
                kind = "reused" if first_miss is None else "stranded"
            else:
                kind = self.last_reason.get(k, "cold")
                if first_miss is None:
                    first_miss = i
            counts[kind] += r.block
        # At release time, touching later blocks first protects ancestors under pressure.
        order: Iterable[Key] = reversed(r.keys) if self.policy == "prefix" else r.keys
        for k in order:
            self.live[k] = r.timestamp
            self.live.move_to_end(k)
            self.last_reason.pop(k, None)
            if len(self.live) > self.capacity:
                victim, _ = self.live.popitem(last=False)
                self.last_reason[victim] = "evicted"
        self.totals.update(counts)
        self.totals.update(
            requests=1, input_tokens=r.length, hit_requests=int(counts["reused"] > 0)
        )
        return {
            "request": self.totals["requests"],
            "timestamp": r.timestamp,
            "first_missing_block": first_miss,
            "input_tokens": r.length,
            **counts,
        }

    def summary(self) -> Record:
        t = self.totals
        n = t["input_tokens"]
        return {
            "capacity": self.capacity,
            "block": self.block,
            "ttl_ms": self.ttl_ms,
            "policy": self.policy,
            "leave_one": self.leave_one,
            "requests": t["requests"],
            "input_tokens": n,
            "hit_requests": t["hit_requests"],
            "residency_ratio": round((t["reused"] + t["stranded"]) / n, 8) if n else None,
            "reuse_ratio": round(t["reused"] / n, 8) if n else None,
            "prefill_tokens": n - t["reused"],
            "tokens": {
                k: t[k]
                for k in ("reused", "stranded", "cold", "evicted", "expired", "tail")
            },
        }


def sweep(
    requests: Iterable[Request],
    capacities: Iterable[int],
    *,
    policies: Iterable[str] = ("forward", "prefix"),
    ttl_ms: Optional[int] = None,
    leave_one: bool = False,
    target: Optional[float] = None,
) -> Record:
    """Evaluate all scenarios on one pass through the same ordered requests."""
    if target is not None and not 0 <= target <= 1:
        raise ValueError("target must lie in [0,1]")
    sizes = sorted(set(capacities))
    caches = [
        Cache(n, policy=p, ttl_ms=ttl_ms, leave_one=leave_one)
        for p in dict.fromkeys(policies)
        for n in sizes
    ]
    if not caches:
        raise ValueError("add at least one scenario")
    for req in requests:
        for cache in caches:
            cache.observe(req)
    if not caches[0].totals["requests"]:
        raise ValueError("empty trace")
    best: dict[str, Optional[int]] = {}
    if target is not None:
        for cache in caches:
            best.setdefault(cache.policy, None)
            total = cache.totals["input_tokens"]
            if (
                best[cache.policy] is None
                and total
                and cache.totals["reused"] / total >= target
            ):
                best[cache.policy] = cache.capacity
    return {
        "scenarios": [c.summary() for c in caches],
        "target": target,
        "minimum_tested_capacity": best,
    }


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", help="JSONL file or -")
    p.add_argument("--block", type=int, default=512, help="tokens per KV block")
    p.add_argument(
        "--capacity",
        type=int,
        nargs="+",
        required=True,
        help="one or more capacities in blocks",
    )
    p.add_argument("--policy", choices=("prefix", "forward", "both"), default="both")
    p.add_argument(
        "--ttl-ms", type=int, help="expire on idle time >= this many milliseconds"
    )
    p.add_argument(
        "--leave-one",
        action="store_true",
        help="reserve at least one input token for final logits",
    )
    p.add_argument(
        "--target",
        type=float,
        help="find the smallest tested capacity meeting this reuse ratio",
    )
    p.add_argument(
        "--timeline", action="store_true", help="one scenario, one output line per request"
    )
    a = p.parse_args(argv)
    policies = ["forward", "prefix"] if a.policy == "both" else [a.policy]
    if a.timeline and (len(policies) != 1 or len(a.capacity) != 1 or a.target is not None):
        p.error("timeline needs one policy, one capacity and no target")
    try:
        fp = sys.stdin if a.trace == "-" else Path(a.trace).open(encoding="utf8")
        try:
            requests = trace(fp, a.block)
            if a.timeline:
                cache = Cache(
                    a.capacity[0],
                    policy=policies[0],
                    ttl_ms=a.ttl_ms,
                    leave_one=a.leave_one,
                )
                for req in requests:
                    print(json.dumps(cache.observe(req)))
                if not cache.totals["requests"]:
                    raise ValueError("empty trace")
            else:
                print(
                    json.dumps(
                        sweep(
                            requests,
                            a.capacity,
                            policies=policies,
                            ttl_ms=a.ttl_ms,
                            leave_one=a.leave_one,
                            target=a.target,
                        ),
                        indent=2,
                    )
                )
        finally:
            if fp is not sys.stdin:
                fp.close()
        return 0
    except (ValueError, OverflowError, OSError, RecursionError) as e:
        p.error(str(e))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with prefixmeter --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.jsonl").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-prefixmeter")
        suffix = "share/ls787/prefixmeter/example.jsonl"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main(
        [
            str(samples / "example.jsonl"),
            "--block",
            "2",
            "--capacity",
            "2",
            "--target",
            "0.2",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(_entry())
