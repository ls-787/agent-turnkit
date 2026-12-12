"""Measure local solver cost on the same fixtures as benchmark.py after installing its pins."""

import json
import platform
import statistics
from collections import defaultdict
from time import perf_counter_ns

from benchmark import fixture
from contextloom import Problem


def run():
    timings = defaultdict(list)
    gaps = defaultdict(list)
    undecided = defaultdict(int)
    for seed in range(200):
        data = fixture(seed)
        size = len(data["items"])
        p = Problem(data)
        limited = p.solve(nodes=10)
        if limited.value is None:
            if limited.status != "infeasible":
                undecided[size] += 1
        else:
            gaps[size].append(limited.upper_bound - limited.value)
        trials = []
        for _ in range(7):
            start = perf_counter_ns()
            Problem(data).solve()
            trials.append((perf_counter_ns() - start) / 1000)
        timings[size].append(statistics.median(trials))
    return {
        size: dict(
            median_microseconds=round(statistics.median(vals), 1),
            cases=len(vals),
            no_incumbent_or_proof=undecided[size],
            incumbents=len(gaps[size]),
            max_gap=max(gaps[size], default=None),
        )
        for size, vals in timings.items()
    }


if __name__ == "__main__":
    print(platform.system(), platform.machine(), platform.python_version())
    print(json.dumps(run(), indent=2))
