"""Compare fit and tool-pairing on a pinned public sample. No API calls or tool execution."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from langchain_core.messages import convert_to_messages, trim_messages
from langgraph.prebuilt.chat_agent_executor import _validate_chat_history

from turnbraid import inspect, langchain_window, plan, record, recover, replay

URL = "https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k/resolve/8f0d887922fff1bd491b5d09fed67eb9c2039f35/tool-calling-english-100k.jsonl"
SHA256 = "5db9f90f8c5d1a8595b52f43a435c7d7a7a3cd0f5f5643e60faca3d839b91883"


def sample(path):
    blob = Path(path).read_bytes()
    if hashlib.sha256(blob).hexdigest() != SHA256:
        raise ValueError("incorrect input digest, see BENCHMARK.md for the byte range")
    return [json.loads(row)["messages"] for row in blob.split(b"\n")[:-1]]


def graph_rejects(messages):
    try:
        _validate_chat_history(convert_to_messages(messages))
    except ValueError:
        return True
    return False


def fit(row, stats):
    """Independent exhaustive oracle, with a system prefix and a suffix starting at human."""
    original = convert_to_messages(row)
    first = int(row[0]["role"] == "system")
    boundaries = [i for i, m in enumerate(row) if m["role"] == "user"]
    for limit in range(1, len(row) + 1):
        expected = next(
            (
                original[:first] + original[i:]
                for i in boundaries
                if len(row) - i + first <= limit
            ),
            None,
        )
        lc = trim_messages(
            original,
            strategy="last",
            token_counter=len,
            max_tokens=limit,
            start_on="human",
            include_system=True,
            allow_partial=False,
        )
        try:
            tb = langchain_window(original, max_tokens=limit, token_counter=len)
        except ValueError:
            tb = None
        if expected is None:
            stats["infeasible"] += 1
            stats["lc_no_human"] += int(not any(x.type == "human" for x in lc))
            stats["tb_explicit_refusal"] += int(tb is None)
        else:
            stats["feasible"] += 1
            stats["lc_optimal"] += int(expected == lc)
            stats["tb_optimal"] += int(expected == tb)
            cut = plan(row, max_messages=limit)
            stats["receipt_roundtrip"] += int(cut.messages == replay(row, cut.receipt))
            if tb is not None:
                stats["original_objects"] += int(
                    [id(m) for m in expected] == [id(m) for m in tb]
                )


def mutations(row, scope, stats):
    # Each variant differs in exactly one way from the original. All cases
    # contain two or three tools in the same assistant response.
    i = next(i for i, m in enumerate(row) if len(m.get("tool_calls") or []) > 1)
    calls = row[i]["tool_calls"]
    pos = i + len(calls)
    reply = row[pos]
    call = next(c for c in calls if c["id"] == reply["tool_call_id"])
    missing = row[:pos] + row[pos + 1 :]
    duplicate = row[:pos] + [reply] + row[pos:]
    orphan = row[:pos] + [{**reply, "tool_call_id": "foreign-id"}] + row[pos:]
    late = missing + [reply]
    for case, items in [
        ("missing", missing),
        ("duplicate", duplicate),
        ("orphan", orphan),
        ("late", late),
    ]:
        stats[case + "_samples"] += 1
        stats[case + "_tb_rejected"] += int(bool(inspect(items).faults))
        stats[case + "_graph_rejected"] += int(graph_rejects(items))
    ledger = [record(scope, call, reply)]
    stats["recovered_exactly"] += int(recover(missing, ledger, scope=scope) == row)
    try:
        recover(missing, ledger, scope=scope + "-another-run")
    except ValueError:
        stats["wrong_scope_refused"] += 1


def run(rows):
    stats = Counter()
    for n, row in enumerate(rows):
        stats["records"] += 1
        stats["tb_valid"] += int(not inspect(row).faults)
        stats["graph_valid"] += int(not graph_rejects(row))
        stats["multiturn"] += int(sum(m["role"] == "user" for m in row) > 1)
        fit(row, stats)
        if any(len(m.get("tool_calls") or []) > 1 for m in row):
            stats["parallel"] += 1
            mutations(row, str(n), stats)
    return dict(sorted(stats.items()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sample")
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    stats = run(sample(args.sample))
    data = {
        "versions": {
            pkg: version(pkg)
            for pkg in ("langgraph-prebuilt", "langchain-core", "langgraph")
        },
        "metrics": stats,
    }
    print(json.dumps(data, sort_keys=True, indent=2))
    if args.verify and data != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        print("replay differs from published counts or versions", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
