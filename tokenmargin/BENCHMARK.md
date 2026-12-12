# How often does the reserve cover actual reported usage?

## Time and session holdout from provider logs

Use the first published week of the [FreeInference Agentic Trace by harvardMadsys](https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace/tree/f65ece8f88f53e3d4e86766b565b8bc3f79344b1/release/2026-05-17_2026-05-23/processed), distributed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The benchmark reads counts and metadata only and publishes derived aggregates. The inputs are the dataset's recorded sum of system, user, assistant, tool and tool-definition estimates. The comparison target is the provider-reported prompt total. No provider identity is inferred from an anonymized label.

Use 00:00 UTC on May 21 as cutoff. Fit on requests started and finished before the cutoff. Test on **new sessions** starting on or after the cutoff. From 10,738 requests, 6,100 calibrate the estimator, 1,996 are excluded by the time and session rules and 2,642 enter the holdout. With routes keyed by provider and model, **946** holdout requests have no usable interval. Defer these to a trusted counter or conservative fallback. The following table compares the same 1,696 remaining rows.

| Method | Coverage | Mean positive excess | Worst shortfall |
| --- | ---: | ---: | ---: |
| Recorded role sum | 57.19% | 4,137.676 | 7,230 |
| Fixed +15% | 100.00% | 15,947.542 | 0 |
| Route calibration at a 95% target | 94.22% | 7,208.722 | 555 |

The calibration **missed its target**. Route B/glm-5.1 had 93.41% coverage on 1,487 requests. The two other scored routes covered all 209 of their requests. The fixed margin retained more safety in this sample, costing about 8,739 more excess tokens per scored request. Use it over the calibrated rule here if a miss is costly and the extra budget is available. Neither method guarantees a bound on a later trace. Model labels do not establish a stable template. The benchmark checks that an explicitly changed revision is refused, but cannot detect an unannounced template change.

## Controlled JSON serialization experiment

This replay asks how much room to leave around a cheap input estimate. The target is **exactly the o200k_base length of a specified compact JSON object**, not the token count of a hosted provider. In a deployed harness replace this target with observations from the same estimator, template and endpoint.

## Held-out observations

| Method | Covered out of 799 | Mean excess tokens | Largest shortfall |
| --- | ---: | ---: | ---: |
| [LangChain approximate counter](https://reference.langchain.com/python/langchain-core/messages/utils/count_tokens_approximately) | 13.02% | 3.196 | 141 |
| Same count plus 15%, rounded up | 41.55% | 11.889 | 79 |
| One common calibrated factor | 95.74% | 71.960 | 27 |
| Two predeclared routes | 95.49% | 63.837 | 27 |

Coverage is the share of upper bounds at least as large as the measured count. Mean excess averages `max(upper - actual, 0)` over *all* held-out rows. Splitting by parallel calls saved 8.123 excess tokens per row compared with the pooled correction on this sample, with two more misses. There is no benefit to calibrating if you can run the exact target counter before every request.

The parallel route covered 98.08% of 104 rows. The other route covered 95.11% of 695 rows. On that second route **313 overlapping windows** of length 50 fell below 95%. Marginal performance does not imply reliable coverage at every time point. [Inspect exact figures](results.json).

## How to reproduce

Use Python 3.13. The [stindardlogic tool-calling-english-100k corpus](https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k) is listed as Apache-2.0. The experiment uses a fixed prefix with SHA-256 verification and omits the last partial record. The first tokenizer initialization may download its vocabulary.

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
curl -fsSL --range 0-4194303 \
  https://huggingface.co/datasets/stindardlogic/tool-calling-english-100k/resolve/8f0d887922fff1bd491b5d09fed67eb9c2039f35/tool-calling-english-100k.jsonl \
  -o /tmp/tokenmargin-sample.jsonl
curl -fsSL 'https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace/resolve/f65ece8f88f53e3d4e86766b565b8bc3f79344b1/release/2026-05-17_2026-05-23/processed/requests.parquet' -o /tmp/tokenmargin-week.parquet
python benchmark.py /tmp/tokenmargin-sample.jsonl /tmp/tokenmargin-week.parquet --verify
```

1. Estimate each record with LangChain Core 1.9.4, passing both messages and tool definitions. Its model-oriented heuristic was not designed to reproduce raw JSON framing.
2. Count a compact UTF-8 object with keys `messages` and `tools` in that order using [tiktoken](https://github.com/openai/tiktoken) 0.14.0, `encode_ordinary`. This controlled proxy charges for JSON keys, braces and escaped strings.
3. Assign records to calibration when the first SHA-256 byte of the zero-based decimal row number is below 160. This yields 1,526 calibration and 799 test records. The route is determined by whether the input history already contains parallel tool calls.
4. Use a fixed 95% target and relative residuals. The 15% baseline is illustrative. The pooled control uses the exact same rank rule as the two-route policy.

These rows can share templates and are a fixed slice of one dataset. The results are descriptive, with no claim of independent trials, hosted billing accuracy or future service-level compliance.

## 中文摘要

固定比例和校准方法在同一批留出样本上比较。分组后平均少浪费了约 8 个 token，但多出现两次低估。此处测量的是指定 JSON 编码的 token 长度。上线前应使用自己的请求日志重新校准，避免误把离线结果当作供应商计费规则。

另用 FreeInference 的真实供应商用量按时间与会话分割。2,642 条新会话请求中有 946 条没有可用校准区间。其余请求校准覆盖率为 94.22%，低于设定的 95%。固定增加 15% 在本样本中覆盖更多，但也预留了更多空间。
