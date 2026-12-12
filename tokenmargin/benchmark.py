"""Replay a fixed corpus against a pinned LangChain estimator and tiktoken target."""

import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import tiktoken
from langchain_core.messages.utils import count_tokens_approximately

from tokenmargin import audit, describe, fit

SHA256 = "5db9f90f8c5d1a8595b52f43a435c7d7a7a3cd0f5f5643e60faca3d839b91883"
REV = "o200k-compact-v1"


def run(file):
    raw = Path(file).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("sample digest mismatch")
    enc = tiktoken.get_encoding("o200k_base")
    train = []
    test = []
    for n, line in enumerate(raw.split(b"\n")[:-1]):
        entry = json.loads(line)
        messages, tools = entry["messages"], entry["tools"]
        payload = json.dumps(
            dict(messages=messages, tools=tools), separators=(",", ":"), ensure_ascii=False
        )
        actual = len(enc.encode_ordinary(payload))
        estimated = count_tokens_approximately(messages, tools=tools)
        route = (
            "parallel"
            if any(len(m.get("tool_calls") or []) > 1 for m in messages)
            else "other"
        )
        # Fixed, deterministic split assigned before looking at residuals.
        pool = train if hashlib.sha256(str(n).encode()).digest()[0] < 160 else test
        pool.append(dict(id=str(n), route=route, estimate=estimated, actual=actual))
    cal = fit(train, revision=REV, target="0.95")
    pooled = fit([{**r, "route": "all"} for r in train], revision=REV, target="0.95")
    report = audit(cal, test, revision=REV)
    for route, metrics in report["routes"].items():
        group = [r for r in test if r["route"] == route]
        metrics["fixed_15_percent"] = describe(
            [((115 * r["estimate"] + 99) // 100, r["actual"]) for r in group]
        )
        metrics["calibration_count"] = cal.bands[route].n
    stats = {}
    for label in ["raw", "fixed_15", "pooled", "calibrated"]:
        values = []
        for r in test:
            e = r["estimate"]
            u = {
                "raw": e,
                "fixed_15": (115 * e + 99) // 100,
                "pooled": pooled.upper("all", e, revision=REV),
                "calibrated": cal.upper(r["route"], e, revision=REV),
            }[label]
            if u is None:
                raise RuntimeError("sparse reference branch")
            values.append((u, r["actual"]))
        stats[label] = describe(values)
    return {
        "versions": {p: version(p) for p in ("langchain-core", "tiktoken")},
        "by_route": report,
        "all": stats,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sample")
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    out = run(args.sample)
    print(json.dumps(out, indent=2, sort_keys=True))
    if args.verify and out != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("Unexpected metrics or package version")
