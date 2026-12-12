"""Compare context selection to a separate OR-Tools CP-SAT formulation and a greedy baseline."""

import argparse
import json
import random
from importlib.metadata import version
from pathlib import Path

from ortools.sat.python import cp_model

from contextloom import Problem


def reference(data):
    model = cp_model.CpModel()
    variables = {r["id"]: model.new_bool_var(r["id"]) for r in data["items"]}
    for k in data["required"]:
        model.add(variables[k] == 1)
    for r in data["items"]:
        take = variables[r["id"]]
        for k in r["requires"]:
            model.add_implication(take, variables[k])
        for k in r["excludes"]:
            model.add(take + variables[k] <= 1)
    for tag in data["cover"]:
        model.add(sum(variables[r["id"]] for r in data["items"] if tag in r["tags"]) >= 1)
    model.add(
        sum(r["tokens"] * variables[r["id"]] for r in data["items"]) <= data["budget"]
    )
    model.maximize(sum(r["value"] * variables[r["id"]] for r in data["items"]))
    backend = cp_model.CpSolver()
    backend.parameters.num_workers = 1
    status = backend.solve(model)
    if status == cp_model.INFEASIBLE:
        return None
    if status != cp_model.OPTIMAL:
        raise RuntimeError("unexpected incomplete oracle")
    return int(backend.objective_value)


def greedy(data):
    """Take useful bundles by marginal density, prioritizing unsatisfied coverage."""
    items = {r["id"]: r for r in data["items"]}
    selected = set(data["required"])

    def closure(start):
        s = set(start)
        while True:
            expanded = s.union(*(items[k]["requires"] for k in s))
            if s == expanded:
                return s
            s = expanded

    def valid(s):
        return sum(items[k]["tokens"] for k in s) <= data["budget"] and all(
            not s.intersection(items[k]["excludes"]) for k in s
        )

    selected = closure(selected)
    if not valid(selected):
        return None
    while True:
        need = set(data["cover"]) - set().union(*(items[k]["tags"] for k in selected))
        options = []
        for k in sorted(items.keys() - selected):
            new = closure([k]) - selected
            if not valid(selected | new):
                continue
            benefit = sum(items[x]["value"] for x in new)
            cost = sum(items[x]["tokens"] for x in new)
            hits = len(need.intersection(set().union(*(items[x]["tags"] for x in new))))
            options.append((hits, benefit / cost, k, new))
        if not options:
            return None if need else sum(items[x]["value"] for x in selected)
        selected.update(max(options)[3])


def fixture(seed):
    rng = random.Random(seed)
    n = (10, 16, 22, 28)[seed % 4]
    items = []
    for i in range(n):
        earlier = [str(x) for x in range(i)]
        requires = rng.sample(earlier, 1) if i and rng.random() < 0.27 else []
        excludes = [x for x in earlier if rng.random() < 0.045 and x not in requires]
        tags = [x for x in ("quote", "task", "source") if rng.random() < 0.18]
        items.append(
            dict(
                id=str(i),
                tokens=rng.randint(8, 85),
                value=rng.randint(0, 50),
                requires=requires,
                excludes=excludes,
                tags=tags,
            )
        )
    return dict(
        items=items, budget=16 * n, required=["0"], cover=["quote", "task", "source"]
    )


def run():
    stats = dict(
        total=0,
        matching_optimum=0,
        matching_infeasibility=0,
        greedy_missed_feasible=0,
        greedy_strictly_lower=0,
        same_value_as_greedy=0,
        certified_at_10_nodes=0,
        bound_violations=0,
        max_expansions=0,
    )
    for seed in range(200):
        case = fixture(seed)
        p = Problem(case)
        full = p.solve()
        limited = p.solve(nodes=10)
        truth = reference(case)
        density = greedy(case)
        stats["total"] += 1
        stats["max_expansions"] = max(stats["max_expansions"], full.nodes)
        stats["certified_at_10_nodes"] += int(limited.status in ("infeasible", "optimal"))
        if truth is None:
            if full.status != "infeasible":
                raise RuntimeError(f"missed infeasibility {seed}")
            stats["matching_infeasibility"] += 1
            continue
        if (
            full.status != "optimal"
            or full.value != truth
            or not p.validate(full.selected)["valid"]
        ):
            raise RuntimeError(f"disagreement on seed {seed}")
        if (
            limited.upper_bound is None
            or truth > limited.upper_bound
            or (limited.value is not None and limited.value > truth)
        ):
            stats["bound_violations"] += 1
        stats["matching_optimum"] += 1
        if density is None:
            stats["greedy_missed_feasible"] += 1
        elif density < truth:
            stats["greedy_strictly_lower"] += 1
        elif density == truth:
            stats["same_value_as_greedy"] += 1
        else:
            raise RuntimeError("invalid greedy result")
    return dict(ortools=version("ortools"), metrics=stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    data = run()
    print(json.dumps(data, indent=2, sort_keys=True))
    if args.verify and data != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("unexpected results or version")
