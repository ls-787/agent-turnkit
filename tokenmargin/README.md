# Tokenmargin

Calibrate token reserves per request route and decide when a harness should fit, trim or measure again.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python tokenmargin.py plan example-card.json --route chat --revision demo --estimate 830 --context 1024 --output 128
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "upper": 995,
  "available": 896,
  "action": "trim",
  "shortfall": 99
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=tokenmargin'
tokenmargin --demo
```

The demo has room for 896 input tokens. With an estimate of 830, the calibrated upper bound is 995. The result requests 99 tokens of headroom. Recompute the estimate after changing the prompt. A 99-token difference in the bound does not necessarily mean deleting 99 tokens of source text.

[See the calibration trade-off](BENCHMARK.md) on 799 held-out records, including a pooled control and a fixed percentage baseline.

On a [real time-split trace](BENCHMARK.md#time-and-session-holdout-from-provider-logs), the calibrated margin covered 94.22% of the 1,696 holdout requests with usable intervals. Another 946 requests needed a fallback. A fixed +15% covered all scored requests but reserved more space. Recalibrate when the model, estimator, tool template or provider changes. Keep unmatched routes out of any claimed coverage denominator.

## Calibrate once, audit separately

```sh
python tokenmargin.py fit example.jsonl --revision demo --target 0.95 --save my-card.json
python tokenmargin.py audit my-card.json example-heldout.jsonl --revision demo --window 5
```

Input is one JSON object per request. `id` must be unique across both logs. `route` must be known **before** measuring actual usage. `estimate` and `actual` are nonnegative integer input counts for the same request. Record the same `revision` on each row or supply it for a homogeneous batch. Change it when you change the model, estimator, tool schema or chat template.

```json
{"id":"batch-003","route":"with-search","estimate":910,"actual":1042,"revision":"template-v4"}
```

```python
import json
from pathlib import Path
from tokenmargin import fit

observations = map(json.loads, Path("example.jsonl").read_text().splitlines())
card = fit(observations, revision="demo", target="0.95")
decision = card.decide("chat", 830, revision="demo", context=1024, output=128)
assert decision["shortfall"] == 99
assert card.upper("new-route", 830, revision="demo") is None
```

## Decision contract

| Action | Interpretation |
| --- | --- |
| `fit` | The calibrated input bound plus requested output and fixed overhead fits the context |
| `trim` | Reduce input, then estimate and plan again. `shortfall` is measured against the bound |
| `measure` | Unknown or sparse route. Run a trusted counter or gather more calibration observations |

For each route, compute the positive residual divided by `max(estimate, 1)`. The additive variant uses unscaled residuals. For target `q` and `n` observations select sorted rank `ceil((n+1)q)`, starting at 1. If that rank exceeds `n`, defer. A 95% target therefore needs at least 19 observations per route. Rational arithmetic avoids rank changes from decimal rounding.

This is a one-sided application of [split conformal prediction](https://arxiv.org/abs/2107.07511). The usual marginal coverage argument requires exchangeable calibration and future observations within a predeclared route, with the predictor fixed before calibration. Distribution shifts, selecting only admitted requests, related turns and adaptive route selection can break the interpretation. A rolling-window warning is descriptive. It is not a statistical change-point test.

Calibration takes O(n log n) time and O(n) space. The card contains offsets and hashed record identifiers for checking audit overlap. Hashes of predictable IDs can be guessed. Keep cards local and do not use them as authentication. CLI success always returns JSON with exit 0, including a decision to defer. Exit 2 reports malformed data, a revision mismatch or a file error. `--save` creates a new file exclusively.

## Background and tests

Counting errors can depend on tool representation. This package turns measured errors into revision-bound budgets and makes the cost of a conservative reserve visible. [Read the source context](https://github.com/langchain-ai/langchain/issues/35558).

```sh
python -m unittest -v test_tokenmargin.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
