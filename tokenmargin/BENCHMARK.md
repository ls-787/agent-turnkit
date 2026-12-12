# A reserve is a trade-off, not a better tokenizer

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
python benchmark.py /tmp/tokenmargin-sample.jsonl --verify
```

1. Estimate each record with LangChain Core 1.9.4, passing both messages and tool definitions. Its model-oriented heuristic was not designed to reproduce raw JSON framing.
2. Count a compact UTF-8 object with keys `messages` and `tools` in that order using [tiktoken](https://github.com/openai/tiktoken) 0.14.0, `encode_ordinary`. This controlled proxy charges for JSON keys, braces and escaped strings.
3. Assign records to calibration when the first SHA-256 byte of the zero-based decimal row number is below 160. This yields 1,526 calibration and 799 test records. The route is determined by whether the input history already contains parallel tool calls.
4. Use a fixed 95% target and relative residuals. The 15% baseline is illustrative. The pooled control uses the exact same rank rule as the two-route policy.

These rows can share templates and are a fixed slice of one dataset. The results are descriptive, with no claim of independent trials, hosted billing accuracy or future service-level compliance.

## 中文摘要

固定比例和校准方法在同一批留出样本上比较。分组后平均少浪费了约 8 个 token，但多出现两次低估。此处测量的是指定 JSON 编码的 token 长度。上线前应使用自己的请求日志重新校准，避免误把离线结果当作供应商计费规则。
