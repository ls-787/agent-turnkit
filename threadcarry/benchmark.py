"""Replay damaged and clean snapshots through the real LangChain todo tool."""

import argparse
import copy
import json
from importlib.metadata import version
from pathlib import Path

import jsonpatch
from langchain.agents.middleware.todo import write_todos

from threadcarry import replay


def through_tool(todos):
    result = write_todos.invoke(
        {"type": "tool_call", "name": "write_todos", "id": "demo", "args": {"todos": todos}}
    )
    return result.update["todos"]


def run():
    cases = {}
    for n in range(2, 52):
        events = [
            {
                "event": str(i),
                "op": "add",
                "base": 0,
                "id": f"t{i}",
                "text": f"Step {i}",
                "needs": [f"t{i - 1}"] if i else [],
            }
            for i in range(n)
        ]
        b = replay(events)
        old = b.todos()
        b.apply({"event": "s", "op": "start", "base": 1, "id": "t0"})
        truth = b.todos()
        fake = copy.deepcopy(truth)
        fake[-1]["status"] = "completed"
        external = [{"content": "Keep local note", "status": "pending"}]
        for case, items in [
            ("clean", truth),
            ("drop", truth[:-1]),
            ("older", old),
            ("unsupported_completion", fake),
            ("wipe", []),
            ("duplicate", truth + truth[-1:]),
            ("future", [dict(truth[0], content="[tc:t0@3] Step 0")] + truth[1:]),
        ]:
            d = cases.setdefault(
                case,
                dict(
                    count=0,
                    native_preserved=0,
                    native_matches_truth=0,
                    clean=0,
                    repair=0,
                    review=0,
                    recovered=0,
                    race_refused=0,
                ),
            )
            d["count"] += 1
            observed = through_tool(items + external)
            d["native_preserved"] += int(observed == items + external)
            d["native_matches_truth"] += int(observed == truth + external)
            report = b.reconcile(observed)
            d[report["action"]] += 1
            if report["action"] == "repair":
                patched = jsonpatch.apply_patch({"todos": observed}, report["patch"])
                d["recovered"] += int(through_tool(patched["todos"]) == truth + external)
                try:
                    jsonpatch.apply_patch({"todos": observed + external}, report["patch"])
                except jsonpatch.JsonPatchTestFailed:
                    d["race_refused"] += 1
    return {
        "cases": cases,
        "versions": {p: version(p) for p in ("langchain", "langchain-core", "jsonpatch")},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    options = parser.parse_args()
    result = run()
    print(json.dumps(result, sort_keys=True, indent=2))
    if options.verify and result != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("version or result changed")
