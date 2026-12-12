# Resident blocks versus usable prefixes

This experiment replays all 23,608 arrivals in the [Mooncake FAST’25 Tool and Agent trace](https://github.com/kvcache-ai/Mooncake/tree/e6b51fa73d506b91af3c5ee1973975d238deb0b1/FAST25-release). The workload has 202,940,084 input tokens. Its authors remapped prefix IDs and withheld prompt text. The experiment uses their published block size of 512 tokens and omits the last partial block from admission.

## Reproduction results

| Cache capacity in blocks | Forward order, resident tokens | Forward order, usable prefix | Suffix tokens stranded in forward order | Prefix priority, usable prefix |
| ---: | ---: | ---: | ---: | ---: |
| 128 | 32.4613% | 32.3273% | 271,872 | 32.5481% |
| 1,024 | 35.2519% | 35.2519% | 0 | 35.2519% |
| 8,192 | 46.3083% | 46.2599% | 98,304 | 46.3086% |

Each percentage divides by all input tokens, including partial tails. A different release order made no difference at 1,024 blocks. At 128 blocks, 271,872 resident suffix tokens were unusable because a prior block was missing. The simulated cache can be smaller than a prompt because it represents **retention between requests**, separate from active execution memory.

[libCacheSim](https://github.com/1a1a11a/libCacheSim) 0.3.5 provides the independent native LRU control. For every request it probes exact remapped IDs without changing recency, then counts the contiguous resident prefix. It separately updates unit-sized entries in the specified order. There were **zero differences** in usable and stranded token counts across 141,648 request/scenario comparisons. The two implementations share the policy assumptions but have independent state updates and input parsing. [Full results](results.json).

## Run

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
curl -fsSL https://raw.githubusercontent.com/kvcache-ai/Mooncake/e6b51fa73d506b91af3c5ee1973975d238deb0b1/FAST25-release/traces/toolagent_trace.jsonl -o /tmp/agent-trace.jsonl
python benchmark.py /tmp/agent-trace.jsonl --verify
```

The run used Python 3.13. The benchmark verifies the full file SHA-256, uses no TTL and allows all complete input blocks. Credit to the authors of [Mooncake, FAST ’25](https://github.com/kvcache-ai/Mooncake/blob/main/FAST25-release/Mooncake-FAST25.pdf) for the workload. No trace rows are redistributed.

## Limits

The [vLLM prefix-cache design](https://github.com/vllm-project/vllm/blob/main/docs/design/prefix_caching.md) motivates parent-bound hashes and reverse release order. This experiment tests a serial retention model, without running a GPU server or modeling vLLM's scheduler, live reference counts, generated tokens or transfer latency. Use an engine benchmark for throughput claims. Use libCacheSim for a broader set of cache policies. Prefixmeter is useful when an agent harness needs per-request evidence of lost context reuse.

## 中文摘要

在同一条真实匿名轨迹上，分别测试三种容量和两种缓存更新顺序。与独立 LRU 实现逐请求核对，可用前缀与孤立后缀计数全部一致。缓存中存在后续块并不代表整段前缀可复用。该实验不测 GPU 性能。
