# Model-visible context versus file history

The Claude Agent SDK reconstructs the conversation a model should see after compaction. That is useful for resume. A reviewer asking which earlier writes were acknowledged needs a different path through the same transcript.

## Experiment

[benchmark.py](benchmark.py) builds 100 deterministic sessions inside a temporary `CLAUDE_CONFIG_DIR`. Each has four successful writes, four successful edits and four failed write attempts across four paths. Every file starts from a complete write. Exactly one supplied snapshot hash per session diverges from the replayed result. The script calls the official [Python SDK](https://github.com/anthropics/claude-agent-sdk-python) `get_session_messages` locally, then counts visible non-error result blocks. All generated results are file operations.

| Compaction boundaries | Sessions | Ground-truth acknowledgments | Visible via SDK | Located by Edittrail |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 25 | 200 | 200 | 200 |
| 1 | 25 | 200 | 150 | 200 |
| 2 | 25 | 200 | 100 | 200 |
| 3 | 25 | 200 | 50 | 200 |

The SDK intentionally uses the current conversation chain. It skips the historical links to avoid reinserting superseded content. Edittrail follows those links *for the audit only*. The file replay identified all 100 changed paths, matched the remaining 300 snapshots and separated the 400 failed calls. [Inspect the recorded counts](results.json).

## Reproduce offline after installing the reference

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
python benchmark.py --verify
```

Tested with Python 3.13 and claude-agent-sdk 0.2.193. No client connection, model invocation or user's home transcript is required. These fixtures vary the number of historical segments and the changed file. They do not model the distribution of real user sessions.

## Boundaries of the comparison

Choose the SDK for supported conversation loading, parallel tool recovery, session discovery and pagination. Choose Edittrail when you have a JSONL export and want file-level evidence for one explicitly linked path. It stays conservative with missing ancestors and parallel siblings, so it can undercount operations. It does not follow disconnected branches, reconstruct deleted segments or prove who last changed a file. The regression suite separately exercises missing parents, repeated UUIDs, simultaneous writes and ambiguous patches.

## 中文摘要

SDK 的目标是恢复压缩后模型可见的消息。Edittrail 的目标是追溯指定分支上被压缩掉的修改证据。基准在临时目录中构造了 100 份日志。文件内容不一致只能说明快照与回放结果不同，无法确定修改者身份。
