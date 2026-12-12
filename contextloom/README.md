# Contextloom

Choose context under token, dependency, conflict and coverage constraints. Explain which evidence a forced inclusion displaces.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python contextloom.py example.json --explain legacy
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "item": "legacy",
  "exact_value_loss": 5,
  "displaced": [
    "schema-v2",
    "log",
    "trace"
  ],
  "introduced": [
    "schema-v1",
    "legacy",
    "note"
  ]
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=contextloom'
contextloom --demo
```

You have room for 182 tokens. A current log needs the current schema. A historical note requires an incompatible older schema. Ranked in isolation, the historical note looks appealing. Together, the log, current schema, trace and required instructions are worth **32** at a cost of **181**. Forcing the historical note into the bundle lowers the best score to **27**.

```sh
python contextloom.py example.json
python contextloom.py example.json --check policy schema-v2 log trace
python contextloom.py example.json --render
```

[Compare the selections with OR-Tools and a dependency-aware greedy policy](BENCHMARK.md).

## Feed it retrieved evidence

```python
import json
from pathlib import Path
from contextloom import Problem

p = Problem(json.loads(Path("example.json").read_text()))
selection = p.solve(nodes=5000)
if selection.status == "optimal":
    assert p.validate(selection.selected)["valid"]
    prompt_section = p.render(selection)
assert p.explain("legacy")["exact_value_loss"] == 5
```

Pass a JSON object with `budget`, `items`, optional `required` IDs and optional `cover` tag names. Each item has a unique string `id`, positive integer `tokens`, nonnegative integer `value`, optional lists `requires`, `excludes`, `tags` and optional `text`. Precompute costs including separators. Recount the assembled prompt with the target tokenizer if cross-boundary merges or wrappers matter.

The objective is the sum of selected values. A shared dependency costs once. Cycles are selected together. One directed exclusion forbids the pair in either order. Each requested tag requires at least one selected item. Rendering retains the original document order. Use the input order to position instructions and definitions.

## Bound the search

The solver closes transitive dependencies with bitsets, prioritizes scarce coverage and orders the frontier by a fractional knapsack relaxation. Dropping conflicts and requirements in the relaxation makes its value an upper bound. Integer scores let the solver round that bound down. Equal-value ties keep the first deterministic incumbent. There is no secondary cost minimization.

| Status | What is safe to conclude |
| --- | --- |
| `optimal` | No feasible selection has a higher score |
| `bounded` | A feasible selection exists. Its possible improvement is at most `upper_bound - value` |
| `unknown` | The node limit arrived before a feasible set was found |
| `infeasible` | No set fits all declared conditions |

`--nodes` defaults to 100,000. Input is limited to a 256-item shortlist. This is a node count, not a wall-clock or memory limit. Start small with dense graphs. `--explain ID` performs two searches with separate limits. Exact loss is reported only when both are optimal.

Exit 0 indicates a certified result or completed explanation. Exit 1 indicates infeasibility or an invalid proposed set. Exit 2 is malformed input. Exit 3 is search exhaustion. `--render` emits prompt text only for a certified optimum.

## Background and tests

Prompt packing normally starts with a size budget. Contextloom handles the earlier decision of which whole evidence bundles to keep when particular sources depend on each other. [Read the source context](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/indices/prompt_helper.py).

```sh
python -m unittest -v test_contextloom.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
