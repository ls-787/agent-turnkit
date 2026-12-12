# What survives a todo rewrite?

The [LangChain todo tool](https://github.com/langchain-ai/langchain/blob/master/libs/langchain_v1/langchain/agents/middleware/todo.py) accepts the list a model supplies. A harness with independent completion evidence can check that list before treating it as a new handoff. This comparison uses both layers in the same pipeline.

## Tested outcomes

| Snapshot supplied to the real tool | Cases | Tool output matches input | Reconciliation outcome |
| --- | ---: | ---: | --- |
| Correct current revision | 50 | 50 | 50 clean |
| Last task dropped | 50 | 50 | 50 restored |
| Older revision | 50 | 50 | 50 restored |
| Completion without a ledger event | 50 | 50 | 50 restored |
| All managed tasks removed | 50 | 50 | 50 restored |
| Duplicate identity | 50 | 50 | 50 sent to review |
| Revision ahead of the ledger | 50 | 50 | 50 sent to review |

For each repairable case the script applies the generated [JSON Patch](https://www.rfc-editor.org/rfc/rfc6902) with `jsonpatch`, then sends the repaired list back through the LangChain tool. **200/200** recoveries produced the expected state including the unmanaged note. In a second pass the list changed before patch application. All 200 stale writes were stopped by the test operation. [Raw counts](results.json).

## Run the experiment

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
python benchmark.py --verify
```

Python 3.13, LangChain 1.6.0, LangChain Core 1.9.4 and jsonpatch 1.48. The synthetic chains vary in length from 2 through 51 tasks. The test deliberately perturbs input snapshots, never model behavior. It measures recovery correctness on known transitions, without estimating the frequency of any model mistake.

## Trade-offs

Use the built-in tool for lightweight, freely editable plans. Its ability to replace the entire list is intentional. Add Threadcarry when an external system records authoritative revisions, requires evidence and needs conservative reconciliation across compactions. The ledger must be more reliable than the snapshot it checks. Without that, automated repair can restore an obsolete plan. The benchmark cannot establish that an evidence reference is true.

## 中文摘要

真实的 LangChain 工具按输入保存待办列表。Threadcarry 在这一步之后比对独立事件记录。全部 200 个可恢复案例都保留了原有的非托管备注。新版本或重复标识会进入人工复核，不能自动覆盖。
