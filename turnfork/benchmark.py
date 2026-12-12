"""Build real in-memory LangGraph forks and verify an offline replay against parent lookups."""

import argparse
import json
import random
from collections import Counter
from importlib.metadata import version
from itertools import combinations
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from turnfork import History, capture


class State(TypedDict):
    score: int
    tag: str
    phase: str


def graph():
    g = StateGraph(State)
    g.add_node("load", lambda s: {"score": s["score"] + 1, "phase": "load"})
    g.add_node("run", lambda s: {"score": s["score"] % 3, "phase": "run"})
    g.add_node("finish", lambda s: {"tag": "fixed", "phase": "finish"})
    g.add_edge(START, "load")
    g.add_edge("load", "run")
    g.add_edge("run", "finish")
    g.add_edge("finish", END)
    return g.compile(checkpointer=InMemorySaver())


def cid(s):
    return s.config["configurable"]["checkpoint_id"]


def oracle(app, tip):
    path = []
    current = tip
    while True:
        path.append(cid(current))
        if not current.parent_config:
            break
        current = app.get_state(current.parent_config)
    return path[::-1]


def run():
    app = graph()
    counts = Counter()
    for i in range(24):
        scope = {"configurable": {"thread_id": f"t{i}"}}
        app.invoke({"score": i, "tag": "original", "phase": "in"}, scope)
        snapshots = list(app.get_state_history(scope))
        origin = snapshots[2]
        tips = [snapshots[0]]
        for n in range(3):
            conf = app.update_state(
                origin.config, {"score": i + n + 2, "tag": f"branch{n}"}
            )
            app.invoke(None, conf)
            tips.append(app.get_state(scope))
        rows = [capture(s, key=b"test") for s in app.get_state_history(scope)]
        random.Random(i).shuffle(rows)
        h = History(rows)
        counts["threads"] += 1
        counts["checkpoints"] += len(rows)
        for tip in tips:
            expected = oracle(app, tip)
            counts["paths"] += 1
            counts["matches"] += int(h.path(cid(tip)) == expected)
        for left, right in combinations(tips, 2):
            diff = h.compare(cid(left), cid(right))
            counts["comparisons"] += 1
            counts["correct_bases"] += int(diff["base"] == cid(origin))
            fields = sorted(k for k in left.values if left.values[k] != right.values[k])
            counts["correct_final_keys"] += int(fields == diff["final_differences"])
            counts["same_end"] += int(left.values == right.values)
            counts["same_end_with_intermediate_tag_change"] += int(
                diff["same_observed_end"]
                and any("tag" in step["changed"] for step in diff["right"])
            )
    return {
        "versions": {p: version(p) for p in ("langgraph", "langgraph-checkpoint")},
        "counts": dict(counts),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    out = run()
    print(json.dumps(out, sort_keys=True, indent=2))
    if a.verify and out != json.loads(Path(__file__).with_name("results.json").read_text()):
        raise SystemExit("versions or metrics changed")
