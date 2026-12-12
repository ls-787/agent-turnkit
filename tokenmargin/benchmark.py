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


def provider_usage(path):
    """Use only request counts and timing from the first public trace week."""
    from datetime import datetime, timezone

    import pyarrow.parquet as pq

    blob = Path(path)
    expected = "6772d28dee9df407dac2064cf5758a481baf1b8576600965a8cbf47266844d90"
    if hashlib.sha256(blob.read_bytes()).hexdigest() != expected:
        raise ValueError("incorrect usage file checksum")
    rows = pq.read_table(
        blob,
        columns=[
            "start_ms",
            "end_ms",
            "session_id",
            "step",
            "role_tokens",
            "prompt_tokens",
            "model",
            "provider",
        ],
    ).to_pylist()
    cutoff = int(datetime(2026, 5, 21, tzinfo=timezone.utc).timestamp() * 1000)
    prior = {x["session_id"] for x in rows if x["start_ms"] < cutoff}
    train = []
    test = []
    excluded = 0
    for i, r in enumerate(sorted(rows, key=lambda x: x["start_ms"])):
        parts = [
            r["role_tokens"][k]
            for k in ["system", "user", "assistant", "tool", "tool_definitions"]
        ]
        if (
            any(type(x) is not int or x < 0 for x in parts)
            or type(r["prompt_tokens"]) is not int
            or r["prompt_tokens"] <= 0
        ):
            excluded += 1
            continue
        target = (
            train
            if r["start_ms"] < cutoff and r["end_ms"] < cutoff
            else test
            if r["session_id"] not in prior and r["start_ms"] >= cutoff
            else None
        )
        if target is not None:
            target.append(
                dict(
                    route=r["provider"] + "/" + r["model"],
                    id=str(i),
                    estimate=sum(parts),
                    actual=r["prompt_tokens"],
                )
            )
    revision = "freeinference-v1"
    cal = fit(train, revision=revision, target="0.95")
    result = audit(cal, test, revision=revision)
    raw = []
    fixed = []
    adjusted = []
    for r in test:
        u = cal.upper(r["route"], r["estimate"], revision=revision)
        if u is not None:
            raw.append((r["estimate"], r["actual"]))
            fixed.append(((115 * r["estimate"] + 99) // 100, r["actual"]))
            adjusted.append((u, r["actual"]))
    try:
        cal.upper(test[0]["route"], test[0]["estimate"], revision="new-tool-template")
    except ValueError as exc:
        if "revision mismatch" not in str(exc):
            raise
    else:
        raise RuntimeError("template drift undetected")
    return dict(
        rows=len(rows),
        excluded_invalid=excluded,
        excluded_time_or_session=len(rows) - excluded - len(train) - len(test),
        calibration=len(train),
        held_out=len(test),
        deferred=len(test) - len(raw),
        raw=describe(raw),
        fixed=describe(fixed),
        calibrated=describe(adjusted),
        routes=result["routes"],
        pyarrow=version("pyarrow"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sample")
    p.add_argument("usage", help="FreeInference requests.parquet for the first week")
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    out = run(args.sample)
    out["provider_usage"] = provider_usage(args.usage)
    print(json.dumps(out, indent=2, sort_keys=True))
    if args.verify and out != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("Unexpected metrics or package version")
