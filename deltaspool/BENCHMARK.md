# Should the executor accept this captured stream?

A completion object can be useful for debugging even if the transport ended early. An executor needs a separate decision about whether a recording contains a complete, unambiguous set of calls. This comparison measures those two behaviors in the same run.

## Reference and workload

The control is the [OpenAI Python streaming helper](https://github.com/openai/openai-python/blob/main/src/openai/lib/streaming/chat/_completions.py) in `openai 3.68.0`. It runs through `client.chat.completions.stream(...).get_final_completion()` on an in-memory `httpx2 2.18.1` transport. No strict tool schemas are supplied. Deltaspool receives the same body in seeded chunks of 1–73 bytes. SDK reads use its normal in-memory transport buffering. This experiment compares outputs and diagnostics, never throughput.

The source is a pinned prefix of the [stindardlogic tool-calling-english-100k dataset](https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k), Apache-2.0. From 2,325 newline-terminated records, keep the first parallel exchange in each qualifying record. The resulting 290 sets of tool names, IDs and arguments are public examples. Their **wire framing is generated**, with headers followed by interleaved argument halves. Only structured counters are redistributed.

## Observations

| Input (290 captures each) | SDK helper | Deltaspool |
| --- | --- | --- |
| Complete | 290 exact calls and terminal reasons | 290 exact calls and terminal reasons |
| End before finish and sentinel | 290 snapshots returned, none with a terminal reason | 290 rejected |
| Finish present, sentinel absent | 290 exact terminal snapshots | 290 rejected by strict capture policy |
| Reassign slot zero to another ID | 290 snapshots returned | 290 diagnosed as reassignment |
| Append an invalid argument character | 290 snapshots returned | 290 rejected with the correct originating event range |

A snapshot is not tool execution. Returning one does not make the SDK incorrect. A provider can intentionally omit a sentinel, in which case the SDK can be the better fit. Deltaspool's extra mechanism is a map from decoded argument character intervals to the exact captured event bytes. It lets a developer locate the affected data without printing a private prompt in a diagnostic. [Machine-readable counts](results.json).

## Repeat on Python 3.13

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
curl -fsSL --range 0-4194303 \
  https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k/resolve/8f0d887922fff1bd491b5d09fed67eb9c2039f35/tool-calling-english-100k.jsonl \
  -o /tmp/deltaspool-sample.jsonl
python benchmark.py /tmp/deltaspool-sample.jsonl --verify
```

The script verifies the sample digest before decoding. Unit tests also split the supplied example at every byte boundary and test every premature prefix. Fragmentation and fault frequencies here are artificial. There is no live request, network latency measurement, or inference-quality evaluation. The SDK remains the general client for HTTP, typed schemas, async calls, authentication, retries and other endpoints.

## 中文摘要

基准使用公开样本里的并行调用参数构造流式响应。两边在完整输入上结果一致。Deltaspool 额外检查结束标记与参数完整性，还能将参数错误定位到原始事件所在的字节范围。若上游协议允许省略结束标记，严格验收会拒绝这类输入。
