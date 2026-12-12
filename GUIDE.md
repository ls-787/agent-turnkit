# Three ways to debug a long conversation

The input you already have determines where to start. The individual tools do not import each other. [walkthrough.py](walkthrough.py) shows one optional composition with synthetic data and no model calls.

## 1 · A tool response disappeared

```text
HTTP body       application log        completion journal      model input
    │                 │                       │                    │
    ▼                 ▼                       ▼                    ▼
Deltaspool ──► Turnbraid.inspect ──► Turnbraid.recover ──► Turnbraid.plan
                                              ▲
                                  Resultpocket.page
```

- Start with [Deltaspool](deltaspool/) when a capture contains malformed arguments. An event number plus byte range narrows the search without copying the full argument string into a ticket.
- If the call is valid, check whether the executor durably recorded its outcome. [Resultpocket](resultpocket/) lets you keep the large body out of the conversation. Persist that binding before the chat checkpoint.
- [Turnbraid](turnbraid/) checks ID pairing and protocol order across the complete history. The walkthrough **also** supplies `require_match=True` to compare the surviving result object with its trusted entry before recovering the other one. Without this option a changed but well-paired sibling remains untouched. The log must come from a separate, trusted run-specific source. Retrying an uncertain tool can repeat an external effect.

### Try the three stops

Run `python walkthrough.py --json` to inspect IDs and preflight outcomes without embedding the stored tool payload in the report. The main example reconstructs two calls from a captured synthetic SSE body. It never executes them. The forecast response is deliberately removed from the conversation while a short price response remains.

| Evidence | What happens |
| --- | --- |
| Both receipts available and price agrees | Reattach the forecast preview and trim the repaired turn |
| Forecast result missing in the history and journal | Stop with `missing` and reconcile against the external service |
| Price result present only in the history | Stop with `unrecorded` and find an independent receipt |
| Recorded price differs from the history | Stop with `conflict` and investigate before continuing |

In a real integration, create each journal entry with `record(scope, original_call, exact_reply, dialect=...)` at tool completion. Persist the result and journal before writing the conversation checkpoint. Scope must identify the run and branch. Match the original call object exactly. Reconstructing a journal from the same history you want to check provides no independent evidence. Use `recover(..., require_match=True)` before calling `plan`. [Complete adapter example](turnbraid/#compare-every-reply-before-continuing).

**工具返回不完整。** 先区分传输中断、执行结果未落盘、恢复历史时丢失三种情况。前两种情况不能靠填写一个虚构的成功结果修复。日志可能含有敏感信息，排查时优先使用只含位置的诊断。

## 2 · The answer lost an important constraint

When a task depends on an earlier decision, check the task ledger before evaluating the model. [Threadcarry](threadcarry/) gives a proposed repair if a compressed list is incomplete. If a newer revision is present, inspect the authoritative state first.

Use [Contextloom](contextloom/) for selecting entire evidence bundles. Assign costs with your own tokenizer, including separators. [Tokenmargin](tokenmargin/) helps if the live count is an estimate. Reserve room for the response and tool definitions. Recount the final serialized request. A byte budget and a token budget are different units.

**约束在压缩后丢失。** 先核对待办状态与依赖，避免沿用过期的完成结论。再确定必须进入上下文的证据，明确哪些资料彼此互斥。模型输入余量要用当前模板和实际用量重新校准。

## 3 · A later branch tells a different story

[Turnfork](turnfork/) shows the recorded shared ancestor and field changes, even if final projections converge. [Edittrail](edittrail/) follows explicit compaction links to recover file-operation receipts. [Citationweave](citationweave/) checks whether old line ranges still identify the same text. Each addresses a different question. A matching endpoint cannot establish identical file effects. An unchanged quote cannot establish who wrote it.

When performance rather than correctness changes, [Prefixmeter](prefixmeter/) can explain how much of a request was contiguous reusable context under a particular retention model. Its results cannot substitute for a serving-engine benchmark.

**分支和证据不一致。** 先确认分叉位置，再核查实际文件操作记录和引用片段。工具确认、推导出的文件内容、当前快照是三种不同的证据。只有明确的记录才能支持相应结论。

## What to keep

| Artifact | Why keep it | What to protect |
| --- | --- | --- |
| Raw SSE body | Investigate transport damage | Arguments and model text |
| Result store and execution journal | Recover acknowledged calls | Full tool output, scope and call IDs |
| Task events and checkpoint exports | Reconstruct a branch | Task descriptions, identifiers, predictable digests |
| Calibration and cache traces | Audit context decisions | Usage patterns and linkable IDs |
| Code anchors | Recheck references | File names and guessable short text fingerprints |

The supplied examples are synthetic. Benchmarks that use public traces or a public source repository fetch them separately. Each benchmark page states its assumptions and reference version. Run the default test suites offline with `python verify.py`.
