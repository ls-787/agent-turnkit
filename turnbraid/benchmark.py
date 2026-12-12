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


def recovery_matrix():
    """Long synthetic histories use frequent missing siblings and one damaged survivor."""
    checks = {}
    for dialect in ("chat", "messages", "responses"):
        rows = []
        complete = []
        log = []
        scope = f"{dialect}:case"
        for n in range(96):
            calls = []
            replies = []
            request = dict(role="user", content=f"question {n}")
            rows.append(request)
            complete.append(request)
            for j in range(3):
                key = f"p{n}-{j}"
                text = f"result {n}-{j}"
                if dialect == "messages":
                    call = dict(type="tool_use", name="lookup", id=key, input={"row": j})
                    reply = dict(type="tool_result", tool_use_id=key, content=text)
                elif dialect == "responses":
                    call = dict(
                        type="function_call",
                        name="lookup",
                        call_id=key,
                        arguments=json.dumps({"row": j}),
                    )
                    reply = dict(type="function_call_output", call_id=key, output=text)
                else:
                    call = dict(
                        id=key,
                        type="function",
                        function=dict(name="lookup", arguments=json.dumps({"row": j})),
                    )
                    reply = dict(role="tool", tool_call_id=key, content=text)
                calls.append(call)
                replies.append(reply)
                log.append(record(scope, call, reply, dialect=dialect))
            if dialect == "messages":
                frames = [dict(role="assistant", content=calls)]
                kept = [dict(role="user", content=replies[2:])]
                expected = [dict(role="user", content=replies)]
            else:
                frames = (
                    calls
                    if dialect == "responses"
                    else [dict(role="assistant", tool_calls=calls)]
                )
                kept = replies[2:]
                expected = kept + replies[:2]
            final = dict(role="assistant", content="done")
            rows.extend([*frames, *kept, final])
            complete.extend([*frames, *expected, final])
        kwargs = dict(scope=scope, dialect=dialect, require_match=True)
        actual = recover(rows, log, **kwargs)
        if actual != complete:
            raise RuntimeError("cross-protocol restoration mismatch")
        broken = json.loads(json.dumps(rows))
        if dialect == "messages":
            broken[-2]["content"][0]["content"] = "changed"
        else:
            broken[-2]["output" if dialect == "responses" else "content"] = "changed"
        stopped = []
        for case, history, journal in [
            ("conflict", broken, log),
            ("unrecorded", rows, log[:-1]),
            ("missing", rows, log[1:]),
        ]:
            try:
                recover(history, journal, **kwargs)
            except ValueError as exc:
                if case not in str(exc):
                    raise
                stopped.append(case)
            else:
                raise RuntimeError("unsafe recovery for " + case)
        checks[dialect] = dict(
            calls=len(log), missing_restored=len(log) - 96, turns=96, stopped=stopped
        )
    return checks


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
        "synthetic_long_histories": recovery_matrix(),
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
