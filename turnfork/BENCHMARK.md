# Can an offline bundle recover a real checkpoint fork?

The baseline is LangGraph's native parent lookup on an actual in-memory checkpointer. The offline input is a shuffled set of per-field fingerprints. No serialized state values or checkpoint database are available to the offline reader.

## Observed results

| Comparison | Agreement |
| --- | ---: |
| Path to a tip versus walking the live checkpointer | 96/96 |
| Common ancestor versus known update origin | 144/144 |
| Final changed fields versus direct state comparison | 144/144 |
| Equal endings with an intermediate tag change still visible in the edit trail | 24/24 |

The graph is deterministic. These are exact consistency checks on scripted scenarios, without any inferred population accuracy. [Machine-readable results](results.json).

## Repeat

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
python benchmark.py --verify
```

Python 3.13, LangGraph 1.3.3 and langgraph-checkpoint 4.3.2. [The script](benchmark.py) invokes a three-node graph in 24 isolated threads, updates a historical checkpoint three times per thread and completes each extension. That produces 336 checkpoints and four terminal paths per thread. It compares all six tip pairs per thread. The final node intentionally normalizes a field, creating cases that converge.

## Use the right view

The [LangGraph time travel tests](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/tests/test_time_travel.py) exercise the engine that actually forks and resumes execution. Use that engine for running work. Turnfork is for inspecting a portable manifest after a run, especially when raw messages or a live checkpointer cannot be shared. It reveals which top-level keys changed, not the contents or whether the changes were beneficial. The benchmark does not cover arbitrary custom serializers, nested graphs or distributed checkpoint consistency.

## 中文摘要

对照组直接读取 LangGraph 的实时父检查点。离线组只接收打乱顺序后的字段指纹。96 条路径和 144 次分支比较都与实时状态一致。24 对分支最终结果相同，中间修改仍然可见。相同指纹不代表两次运行发生过相同的外部操作。
