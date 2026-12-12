# What fits in a tool message?

A minified JSON array can occupy one very long line. A line-based preview and an escaped JSON string can have surprisingly different sizes. This test asks two questions. Does the saved result survive exactly? Does the content field fit a hard byte budget in the next request?

## Observed behavior

Both stores preserved **32 of 32** UTF-8 results. The following counts use a 1,024-byte cap on the JSON encoding of the content string, with compact separators and UTF-8. Resultpocket includes its digest, offsets and continuation cursor in that string. The surrounding API message is out of scope.

| Generator | Calls | Deep Agents previews within cap | Resultpocket previews within cap | Resultpocket pages to recover all bytes |
| --- | ---: | ---: | ---: | ---: |
| Ordinary log lines | 8 | 8 | 8 | 114 |
| One-line JSON | 8 | 0 | 8 | 456 |
| Unicode with embedded quotes | 8 | 2 | 8 | 210 |
| Control characters and escapes | 8 | 8 | 8 | 346 |

All 1,126 Resultpocket pages respected the cap. The 16 unique texts are stored twice with different call IDs to model retries. Deep Agents wrote 593,652 payload bytes to the test directory. Resultpocket has 296,826 logical payload bytes in one scope. SQLite pages, indexes and staging are excluded, so **this is not a filesystem size comparison**. The factor of two follows directly from the deliberate repeated workload.

## Reproduction

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
python benchmark.py --verify
```

The [reference middleware](https://github.com/langchain-ai/deepagents/blob/main/libs/deepagents/deepagents/middleware/filesystem.py) is Deep Agents 0.7.49 with LangChain Core 1.9.4 on Python 3.13. The benchmark calls the pinned private offload method with a real local FilesystemBackend in a temporary directory. Its threshold of 250 estimated tokens triggers eviction for every generated input. This threshold does **not** promise an exact JSON byte cap. Both inputs are native ToolMessage objects. [Counts and versions](results.json) are regenerated without an API key.

## Choose by constraint

Use the native middleware for end-to-end agent tool wiring, multimodal blocks, a filesystem view and model-directed navigation. Use Resultpocket for immutable text captures when the host must enforce a transport limit, recover the full output by cursor, and retain one scoped copy across retries. Tiny pages introduce cursor overhead. Data-dependent latency, actual provider tokens and task quality are not measured.

## 中文摘要

对照组的阈值用于决定何时把内容移到文件系统，不能视作精确字节上限。两边都保留了全部原文。这里额外验证了将内容再次序列化为工具消息字符串后，包含游标的每一页都满足预算。重复数据占比由实验设定。
