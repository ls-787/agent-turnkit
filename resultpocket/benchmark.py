"""Compare exact UTF-8 persistence and budget compliance with Deep Agents' local offload."""

import argparse
import json
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from deepagents.backends import FilesystemBackend
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain_core.messages import ToolMessage

from resultpocket import Pocket, wire


def corpus():
    for rows in (90, 250, 600, 1100):
        yield (
            "line-oriented",
            "".join(
                f"task {i:05d}: " + ("finished" if i % 9 else "retry") + "\n"
                for i in range(rows)
            ),
        )
        yield (
            "single-line",
            json.dumps([{"id": i, "detail": "x" * 47} for i in range(rows)]),
        )
        yield ("mixed-unicode", ("〰️天気 🌏\t" + '"retry"' + "\\ok\n") * rows)
        yield ("escape-heavy", ('\t\n\r"\\\b\f' * 3 + "z") * rows)


def run():
    budget = 1024
    metrics = {}
    with TemporaryDirectory() as tmp, Pocket(":memory:") as local:
        backend = FilesystemBackend(root_dir=tmp, virtual_mode=True)
        middleware = FilesystemMiddleware(
            backend=backend, tool_token_limit_before_evict=250
        )
        for i, (group, text) in enumerate(corpus()):
            data = text.encode()
            stats = metrics.setdefault(
                group,
                dict(
                    calls=0,
                    source_bytes=0,
                    reference_exact=0,
                    reference_within_budget=0,
                    pocket_exact=0,
                    pocket_within_budget=0,
                    pages=0,
                    max_page_bytes=0,
                ),
            )
            for run_id in (0, 1):
                name = f"job-{i}-{run_id}"
                stats["source_bytes"] += len(data)
                stats["calls"] += 1
                preview, evicted = middleware._process_large_message(
                    ToolMessage(content=text, tool_call_id=name), backend
                )
                if not evicted:
                    raise RuntimeError("fixture too small for this threshold")
                raw = Path(tmp, "large_tool_results", name).read_bytes()
                stats["reference_exact"] += int(raw == data)
                stats["reference_within_budget"] += int(
                    len(wire(preview.content)) <= budget
                )
                fitted = local.fit_message(
                    "all", ToolMessage(content=text, tool_call_id=name), budget=budget
                )
                recovered = []
                token = None
                while True:
                    page = (
                        json.loads(fitted.content)
                        if token is None
                        else local.page(
                            "all", name, cursor=token, budget=budget, quoted=True
                        )
                    )
                    length = len(wire(wire(page).decode()))
                    if token is None:
                        stats["pocket_within_budget"] += int(length <= budget)
                    if length > budget or not page["text"]:
                        raise RuntimeError("budget or progress violation")
                    stats["max_page_bytes"] = max(stats["max_page_bytes"], length)
                    stats["pages"] += 1
                    recovered.append(page["text"])
                    token = page["next"]
                    if token is None:
                        break
                stats["pocket_exact"] += int("".join(recovered) == text)
        reference_bytes = sum(
            p.stat().st_size for p in Path(tmp, "large_tool_results").iterdir()
        )
        return {
            "versions": {p: version(p) for p in ("deepagents", "langchain-core")},
            "budget": budget,
            "cases": metrics,
            "pocket": local.stats("all"),
            "reference_payload_bytes": reference_bytes,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    results = run()
    print(json.dumps(results, indent=2, sort_keys=True))
    if args.verify and results != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("results changed")
