# When a sibling result goes missing

Should a harness trim first, or verify the exchange before cutting? A cut can hide evidence that a tool completed. This experiment separates valid trimming from intentionally damaged inputs. It checks dialogue structure, without calling a model.

## Decision

| Scenario | Reference behavior | Turnbraid behavior | Choice |
| --- | --- | --- | --- |
| Fit a valid recent suffix while keeping the leading system message | LangChain returned the longest fitting whole-turn suffix in 2,813/2,813 feasible cases | 2,813/2,813. The adapter preserved all selected object identities | Use the existing trimmer if suffix selection is your only requirement |
| Latest complete turn cannot fit | LangChain returned no human message in 7,838/7,838 cases | Explicit budget failure in 7,838/7,838 | Use an explicit failure for retry routing |
| Check unmodified records | LangGraph accepted 2,325/2,325 | Accepted 2,325/2,325 | Both cover this sample |
| Missing sibling with an independent completion journal | LangGraph flags the missing ID, recovery is outside this validator | Recovered the exact original sequence in 290/290 cases, refused 290/290 wrong scopes | Use recovery when the execution log is authoritative |

The baseline is the published [LangChain trim API](https://reference.langchain.com/python/langchain-core/messages/utils/trim_messages) with its documented human-start and system-retention options, plus the specific [LangGraph prebuilt validation helper](https://github.com/langchain-ai/langgraph/blob/main/libs/prebuilt/langgraph/prebuilt/chat_agent_executor.py). The helper is a private implementation detail used only by this pinned experiment. It checks for the presence of answers. It has a narrower contract than a protocol-order validator. These results say nothing about every other check in either framework or about downstream provider acceptance.

## Stress the pairing boundary

From each of 290 records containing parallel tools, take the last result in the first parallel exchange and make **one** change. The four derived sets share source records. The counts below are rejections, not incidence estimates.

| Injected change | LangGraph helper | Turnbraid |
| --- | ---: | ---: |
| Drop the result | 290/290 | 290/290 |
| Insert an exact duplicate next to it | 0/290 | 290/290 |
| Add an unrelated result while preserving all originals | 0/290 | 290/290 |
| Move the result past the final assistant message | 0/290 | 290/290 |

Only the missing-result case can be repaired automatically. The experiment stores the known result before deletion. It tests whether a harness can reattach captured bytes to the correct call. It does not recreate a result that was never recorded. [See the full counts](results.json).

## Reproduce on Python 3.13

The [tool-calling-english-100k dataset](https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k) is attributed to stindardlogic and listed under Apache-2.0. The sample is the newline-terminated records in the first 4 MiB of revision `8f0d887922fff1bd491b5d09fed67eb9c2039f35`. The final partial line is discarded. The script checks SHA-256 before parsing. No dataset text is bundled with this project.

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
curl -fsSL --range 0-4194303 \
  https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k/resolve/8f0d887922fff1bd491b5d09fed67eb9c2039f35/tool-calling-english-100k.jsonl \
  -o /tmp/turnbraid-sample.jsonl
python benchmark.py /tmp/turnbraid-sample.jsonl --verify
```

Runtime references are `langchain-core 1.9.4`, `langgraph 1.3.3`, `langgraph-prebuilt 1.1.3`. For each unmodified transcript, the benchmark tries every integer message budget from 1 through the full length. An independent enumeration checks each possible human-start suffix preceded by the original system message. The benchmark uses a message counter for both tools to avoid conflating tokenizer differences with window selection. Every feasible plan is also replayed against its source.

## Long histories with multiple missing replies

Run a separate **synthetic** matrix for each of Chat, Messages and Responses. Each history contains 96 turns with three client tool calls per turn. Keep just one of three replies on every turn. A complete journal and `require_match=True` restore 192 replies in each history and verify the surviving 96. The benchmark compares the whole recovered history with its expected protocol-specific order, then repeats with a conflicting reply, a surviving reply lacking a receipt and a missing reply lacking a receipt. All three cases stop for each dialect. These are offline protocol fixtures, separate from the 290 public-sample mutations. The public sample does not establish a production recovery rate.

## What remains unmeasured

This fixed prefix sample has only 122 multi-turn histories. It does not represent production frequency, long-horizon reasoning or all provider formats. The Claude and Responses adapters have synthetic fixtures only. Exact token accounting depends on the supplied counter. The LangChain trimmer also handles partial text, first-message strategies and a broader set of message classes. Turnbraid intentionally rejects partial exchanges. There is no claim of speed, task success or general superiority over the frameworks.

## 中文摘要

在同一批公开对话上，两个裁剪器都通过了全部可行预算测试。Turnbraid 额外检查工具结果是否重复、孤立或越过后续消息。恢复需要调用完成时记录的真实结果，无法凭空找回丢失的输出。上面的故障均为基于原始样本的人工变体，不能用于推断线上故障率。
