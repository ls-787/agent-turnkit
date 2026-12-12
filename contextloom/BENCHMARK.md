# Can the extra constraints actually help?

[OR-Tools CP-SAT](https://github.com/google/or-tools/blob/stable/ortools/sat/docs/boolean_logic.md) is the reference for a binary optimization formulation. A second baseline chooses the best value per added token, taking requirements and exclusions into account and prioritizing missing coverage. This makes the comparison harder than ranking independent snippets.

## Results

| Question | Result on seeded cases |
| --- | ---: |
| Did both solvers agree on the optimal value? | 166/166 feasible |
| Did they agree when no solution existed? | 34/34 infeasible |
| Was the greedy objective strictly lower? | 103/166 feasible |
| Did greedy match the optimum? | 61/166 feasible |
| Did greedy fail to find a feasible set? | 2/166 feasible |
| Was a conclusion certified after at most 10 node expansions? | 65/200 total |
| Did an early bound exclude a known feasible optimum? | 0/166 feasible |

The full search needed up to 112 expansions in this workload. Equal scores can correspond to different valid selections. The comparison checks feasibility and objective, without requiring identical ties. [Output file](results.json).

## Reproduce with Python 3.13

```sh
python -m venv .bench
. .bench/bin/activate
python -m pip install -r requirements-bench.txt
python benchmark.py --verify
```

The generator uses seeds 0–199, sizes 10, 16, 22 and 28, three evidence tags, one fixed item, random prerequisites, sparse conflicts and a budget of 16 times the item count. The CP-SAT model in [benchmark.py](benchmark.py) uses individual Boolean implications, pairwise exclusions and coverage constraints. It does not use Contextloom's dependency closures. A separate unit test enumerates every subset for 240 small graphs including cycles.

## How much can an early stop leave unresolved?

Run `python integration.py` in the same environment to repeat this optional timing study. Each row uses 50 fixtures. Elapsed time is the median across per-instance medians of seven construction and full-solve runs using a local monotonic clock on Darwin arm64, Python 3.13.18. Gaps are from separate ten-node runs, in units of declared utility. Only runs with an incumbent contribute to the maximum gap.

| Candidates | Median full solve, µs | Incumbents at ten nodes | Largest upper bound minus incumbent |
| ---: | ---: | ---: | ---: |
| 10 | 48.6 | 27 | 8 |
| 16 | 97.6 | 42 | 84 |
| 22 | 170.8 | 47 | 198 |
| 28 | 261.9 | 50 | 289 |

All other runs proved infeasible on this workload. Timing varies with system load and is excluded from deterministic verification. A bound gap is a ceiling on possible improvement. It does not measure lost answer quality.

## What this comparison supports

Choose Contextloom for a small, already retrieved candidate set when the harness needs a local explanation for an exclusion, a bounded fallback and no optimization library at runtime. Choose CP-SAT for large instances, richer constraints or general solver tooling. Search time and memory can grow exponentially. The benchmark uses synthetic integer utilities. It measures combinatorial correctness, without testing ranking quality, model answers or end-to-end RAG accuracy.

## 中文摘要

在 200 组固定随机样本中，两个求解器对可行性与最优目标值完全一致。按单位成本贪心选择时有 103 组分值更低，另有两组没找到可行解。提前停止时只给出可证明的范围。目标分数由调用方提供，不能直接推断真实回答质量。
