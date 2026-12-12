# Threadcarry

Check a compacted todo list against a revisioned task ledger and propose a guarded JSON Patch for missing work.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python threadcarry.py example.jsonl --todos
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "0.content": "[tc:data@3] Freeze the deduplicated calibration set",
  "0.status": "pending",
  "1.status": "pending",
  "2.status": "pending"
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=threadcarry'
threadcarry --demo
```

The sample changes a dataset after an evaluation finished. Both the evaluation and the publication task return to pending. Only the dataset task is ready. A stale handoff still claims the run is complete.

```sh
python threadcarry.py example.jsonl
python threadcarry.py example.jsonl --check example-resume.json
```

The second command exits 1 with a proposed patch. The first operation tests the original list. The second replaces only `/todos`. No external state is changed. [See the LangChain comparison](BENCHMARK.md).

| Stage | Data task | Evaluation | Publish | Can apply? |
| --- | --- | --- | --- | --- |
| Authoritative after dataset change | Pending at v3 | Pending at v3 | Pending | Ready to redo data |
| Stale handoff | Completed at v2 | Completed at v2 | Missing | Repair proposed |
| After tested patch | Pending at v3 | Pending at v3 | Restored | Clean if the head still agrees |

A concurrent update breaks the patch's initial test or changes the source head. Stop and recompute against the new state. An unrelated local note stays present throughout.

## Use with a tool or checkpoint

```python
import json
from pathlib import Path
from threadcarry import replay

board = replay(map(json.loads, Path("example.jsonl").read_text().splitlines()))
assert board.snapshot()["ready"] == ["data"]
observed = json.loads(Path("example-resume.json").read_text())
proposal = board.reconcile(observed)
assert proposal["action"] == "repair"
```

With the optional benchmark dependencies installed, apply the proposal to a fresh copy of the current state.

```python
import jsonpatch
from langchain.agents.middleware.todo import write_todos

patched = jsonpatch.apply_patch({"todos": observed}, proposal["patch"])
command = write_todos.invoke(
    {
        "type": "tool_call",
        "name": "write_todos",
        "id": "demo",
        "args": {"todos": patched["todos"]},
    }
)
assert board.reconcile(command.update["todos"])["action"] == "clean"
```

In production, check that the ledger head still matches `proposal["head"]`. Apply the test and replacement atomically in your own state store. The Python example demonstrates a local value transformation only.

## Event format

Every JSONL event has an immutable `event` ID, task `id`, operation `op` and expected revision `base`. Identifiers use letters, digits, underscore or hyphen, up to 64 characters. Replaying the same event twice is harmless. Reusing its identifier for another payload fails.

| Operation | Additional fields | Rule |
| --- | --- | --- |
| `add` | `text`, optional `needs` | Base zero, referenced tasks must already exist |
| `start` | — | All dependencies complete |
| `complete` | `evidence` | Nonempty reference, all dependencies complete |
| `revise` | `text` or `needs` | A real change, no cycles |
| `cancel` | `reason` | Hide from active list, dependents remain blocked |
| `reopen` | `reason` | Previously completed or cancelled task |

Changes to prerequisite definitions, cancellation and reopening invalidate downstream evidence and increment each affected active revision once. The `changes` array records the affected IDs. The append-only event source stays with the caller. Evidence references are opaque strings and must be verified upstream.

## Reconciliation policy

Threadcarry reserves the `[tc:id@revision]` prefix in todo content. It preserves unrelated entries in their original relative order, after managed entries during repair. The managed sequence follows task creation order. Reordering alone is harmless. If a model removes a marker, the unmarked text is treated as independent and may duplicate the restored task. Review the patch before persisting it.

Exit 0 means a successful projection or a clean handoff. Exit 1 proposes a repair. Exit 2 indicates corrupt data or an invalid transition. Exit 3 requests review for duplicate, future, malformed or unknown identities or extra managed fields. An empty patch accompanies review. Keep event logs, snapshots and evidence private.

## Background and tests

A task list can disappear after compaction. Threadcarry makes task state reconstructible from an external ledger and checks what changed during handoff. [Read the source context](https://github.com/anthropics/claude-code/issues/47533).

```sh
python -m unittest -v test_threadcarry.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
