# Turnbraid

Recover recorded tool results, then fit a complete conversation into a budget with a replayable cut receipt.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python turnbraid.py example.json --check
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "prefix": 1,
  "turn_starts": [
    1,
    3
  ],
  "faults": []
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=turnbraid'
turnbraid --demo
```

The supplied chat has two weather calls. Wind returns first, then rain. The check prints `{"prefix": 1, "turn_starts": [1, 3], "faults": []}`. The interrupted version lost the rain reply.

```sh
# Stops with exit 1 and names pending ID "a".
python turnbraid.py example-interrupted.json --check

# Patch the gap from recorded evidence. No tool runs during recovery.
python turnbraid.py example-interrupted.json --scope demo --journal example-journal.json > repaired.json

# Save a cut, then reproduce and check it against the same source.
python turnbraid.py repaired.json --last 1 --max-bytes 512 --receipt cut.json > request.json
python turnbraid.py repaired.json --replay cut.json > repeated.json
cmp request.json repeated.json
```

## Where it fits

```text
tool executor ── record(scope, call, result) ──► trusted journal
                                                     │
export ─► inspect ─► missing only ─► recover ◄────────┘
             │                         │
             └──────── valid ◄─────────┘
                         │
               plan(window, pins) ──► messages + cut receipt
```

[Reproduce the LangChain and LangGraph comparison](BENCHMARK.md). Both trimmers matched the longest valid suffix for all 2,813 feasible message budgets in a 2,325-record sample. Turnbraid adds a check **before** trimming and can restore a missing reply when a trusted completion log exists.

## Integration

```python
import json
from pathlib import Path
from turnbraid import inspect, plan, record, recover, replay

history = json.loads(Path("example.json").read_text())
scope = "conversation-18/branch-4"
entry = record(scope, history[4]["tool_calls"][0], history[6])
# Persist the entry at tool completion, independently of the chat checkpoint.
interrupted = history[:-1]
assert inspect(interrupted).faults[0].ids == ("a",)
repaired = recover(interrupted, [entry], scope=scope)
cut = plan(repaired, last=1, max_messages=5)
assert cut.indices == [0, 3, 4, 5, 6]
assert replay(repaired, cut.receipt) == cut.messages
```

For native LangChain messages, the adapter retains object identity, including metadata outside the wire format. Pass your model counter instead of `len` for token units.

```python
from langchain_core.messages import convert_to_messages
from turnbraid import langchain_window

native = convert_to_messages(history)
selected = langchain_window(native, max_tokens=5, token_counter=len)
assert selected[-1] is native[-1]
```

| Input | Calls and results | Particular constraint |
| --- | --- | --- |
| `--dialect chat` | `assistant.tool_calls[].id` and `tool.tool_call_id` | Consecutive results may arrive in any order |
| `--dialect messages` | [Client tool blocks](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls) | All results lead the next user message. Later text stays in the same turn |
| `--dialect responses` | [Function items](https://developers.openai.com/api/docs/guides/function-calling/) linked by `call_id` | Reasoning items stay with their turn. Non-function built-ins are outside scope |

## Budget and failure contract

- Input is a JSON array, or `-` for stdin. A turn starts at a plain user message or an initial assistant prefill. Leading chat and Responses instructions are pinned. Supply Claude system instructions separately.
- Preserve an older turn with `--pin 1` using an exact zero-based start index from `--check`. Pins are additional to `--last N`. The newest turn is always required. The planner keeps the longest fitting contiguous tail in addition to fixed turns.
- `--max-bytes` measures compact UTF-8 JSON without a trailing newline. `plan(counter=fn, max_units=n)` requires a deterministic, nondecreasing integer cost when older turns are added. Budget tool definitions and provider framing separately. Precomputation is linear in the input, followed by logarithmically many full counter calls.
- Exit 0 means success. Exit 1 reports structural findings. Exit 2 indicates invalid input, uncertain recovery, stale replay, an existing receipt path or an impossible budget. Faults at end of input use the array length. An unresolved exchange anywhere blocks trimming.
- The execution journal records exact results, which can contain private data. Store it with the same controls as the source conversation. Keys bind the ordered call JSON, dialect and run scope. Use a unique scope per branch. Checksums detect accidental changes. They do not authenticate the writer.
- Default recovery fills gaps and validates structural pairing. It leaves the contents of existing replies untouched. To verify those against trusted records as well, set `require_match=True` or pass `--require-match`. The optional check compares the entire result object or result block, including metadata. JSON object key order is ignored for reply comparison, array and scalar representations still matter. Call lookup and journal checksums preserve key order.
- Recovery accepts only missing results. Conflicting records, ambiguous IDs or missing evidence stop the whole operation. For Claude, recovered blocks precede accompanying user text. Multiple missing siblings follow call order. Existing messages are reused. Copy them before later mutation.
- A cut receipt holds hashes, counts and turn positions. Keep the source separately. Replaying requires identical compact JSON, including property order. Replay after recovery uses the repaired source. The receipt is a consistency check, never a backup.

The parser validates client tool geometry. Provider-specific schemas, server tools, live streams and legacy function messages require separate validation.

## Compare every reply before continuing

```python
from turnbraid import reconcile
from copy import deepcopy

both = [entry, record(scope, history[4]["tool_calls"][1], history[5])]
safe = recover(interrupted, both, scope=scope, require_match=True)
assert safe == history
changed = deepcopy(interrupted)
changed[5]["content"] = "storm"
report = reconcile(changed, both, scope=scope)
assert [x["state"] for x in report] == ["restorable", "conflict"]
```

| State | Reply in export | Trusted record | Action |
| --- | --- | --- | --- |
| match | yes | identical | Retain |
| restorable | no | valid | Restore from the journal |
| conflict | yes | differs | Stop and investigate |
| unrecorded | yes | absent | Obtain independent evidence |
| missing | no | absent | Stop before retrying |

Run `python turnbraid.py example-interrupted.json --scope demo --journal example-journal.json --require-match --check` to see an intentional stop. The sample journal only covers the absent reply. This preflight reports each call ID and state, omits reply payloads and exits 1 for a blocked plan. Without `--check` the same blocked recovery exits 2 without emitting a new history. Supply [the complete synthetic journal](example-complete.json) to try the successful path. Replaying a recorded result has no power to confirm whether an external effect occurred.

## Background and tests

A parallel tool can finish before a sibling interrupts the run. This project addresses the point where recorded results re-enter model context. [Read the source context](https://github.com/openai/openai-agents-python/issues/5327).

```sh
python -m unittest -v test_turnbraid.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
