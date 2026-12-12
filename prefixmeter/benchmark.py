"""Differential replay against the native libCacheSim LRU on Mooncake FAST'25 agent traffic."""

import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

from libcachesim import LRU, Request

from prefixmeter import Cache, trace

HASH = "48a2db1a13d3bc05e6330140c64f604ba366df20d3c9e128b5c35a01c1fa5f71"


def compare(rows, capacity, policy):
    native = LRU(cache_size=capacity, hashpower=16)
    replay = Cache(capacity, policy=policy)
    differs = 0
    for row, req in zip(rows, trace(rows, 512), strict=True):
        record = json.loads(row)
        ids = record["hash_ids"][: record["input_length"] // 512]
        values = [Request(obj_id=k + 1, obj_size=1) for k in ids]
        # Probe residency without updating native LRU. Count only contiguous prefix hits.
        ready = [native.find(item, False) is not None for item in values]
        prefix = ready.index(False) if False in ready else len(ready)
        observed = replay.observe(req)
        differs += int(
            (observed["reused"], observed["stranded"])
            != (prefix * 512, (sum(ready) - prefix) * 512)
        )
        for item in reversed(values) if policy == "prefix" else values:
            native.get(item)
    return dict(disagreements=differs, **replay.summary())


def run(path):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != HASH:
        raise ValueError("trace checksum mismatch")
    rows = raw.splitlines()
    scenarios = [
        compare(rows, n, p) for n in (128, 1024, 8192) for p in ("forward", "prefix")
    ]
    return {
        "libcachesim": version("libcachesim"),
        "trace_sha256": HASH,
        "scenarios": scenarios,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file")
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    report = run(a.file)
    print(json.dumps(report, indent=2, sort_keys=True))
    if a.verify and report != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("benchmark results changed")
