# Prefixmeter

Replay prefix caches on token or Mooncake traces and explain why resident suffix blocks sometimes save no prefill.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python prefixmeter.py example.jsonl --block 2 --capacity 2 --target 0.2
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "scenarios.0.policy": "forward",
  "scenarios.0.tokens.reused": 0,
  "scenarios.0.tokens.stranded": 4,
  "scenarios.1.tokens.reused": 8
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=prefixmeter'
prefixmeter --demo
```

The sample starts with two identical eight-token requests. Only two two-token blocks fit between arrivals. Forward insertion keeps the suffix, leaving zero reusable tokens on the repeat. Prefix priority keeps the first four tokens. [See the full Mooncake replay](BENCHMARK.md) for the magnitude on real agent traffic.

```sh
python prefixmeter.py example.jsonl --block 2 --capacity 2 --policy forward --timeline
python prefixmeter.py example.jsonl --block 2 --capacity 1 2 4 --ttl-ms 4 --target 0.25
```

The first two requests contain the same four blocks, with room for only two.

```text
Block                  [11 12] [21 22] [31 32] [41 42]
Forward at next read    absent  absent  present present
Usable prefix           0       0       0       0
Prefix-first retention  present present absent  absent
Usable prefix           2       2       0       0
```

Both policies have four resident tokens before the second request. Only a contiguous prefix can be used. These simulated token counts are separate from wall-clock prefill performance.

## Two trace formats

Use one JSON object per request, ordered by nondecreasing integer `timestamp` in milliseconds. Within a file, stick to a single representation. Requests at the same timestamp execute in file order.

```json
{"timestamp":100,"scope":"model-a:tenant-2","tokens":[11,12,55,60]}
```

Raw IDs are unsigned 32-bit integers. Each full block gets a SHA-256 identity over its parent digest and big-endian token IDs. Keep incompatible models, adapters and tenants in distinct scopes. Scopes share capacity but cannot share entries.

```json
{"timestamp":100,"scope":"model-a","input_length":5,"hash_ids":[12,19,40]}
```

For remapped inputs each ID must already denote a **prefix**, including its ancestors. The example assumes `--block 2` and ignores the final partial block. Parent disagreement raises an error. Use `--block 512` for the Mooncake trace. The original block size cannot be inferred or changed from hashes alone.

## Inside a harness

```python
from pathlib import Path
from prefixmeter import sweep, trace

with Path("example.jsonl").open() as fp:
    result = sweep(trace(fp, block=2), [2, 4], target=0.2)
assert result["minimum_tested_capacity"]["prefix"] == 2
```

Use `Cache.observe(parse(row, block))` for online accounting of trusted, ordered rows. Use `trace` to check the entire parent mapping. Only aggregate statistics and offsets appear in reports. No prompt text is needed.

## Accounting

Every token belongs to exactly one category. `reused` counts the uninterrupted resident prefix. Later resident blocks are `stranded`. Missing blocks are `cold`, `evicted` or `expired` according to the most recent removal. `tail` contains the incomplete final block and any full block withheld by `--leave-one` for final logits. All full input blocks are admitted after probing.

`forward` touches blocks from left to right. `prefix` touches them from right to left. Both use a shared least-recently-used capacity counted in blocks. An idle entry expires when its age reaches `--ttl-ms`. This clock is request time, with immediate release. The smallest tested capacity satisfying a target is reported without extrapolation.

Memory scales with distinct keys because the simulator retains eviction causes and validates parent links. Each scenario has independent recency state. An invalid trace exits 2. In timeline mode, preceding valid rows may have already reached stdout. This model measures prompt reuse potential only.

## Background and tests

A reusable block depends on the preceding token sequence. This simulator tracks why an input token was recomputed under two alternative recency policies. [Read the source context](https://github.com/vllm-project/vllm/blob/main/docs/design/prefix_caching.md).

```sh
python -m unittest -v test_prefixmeter.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
