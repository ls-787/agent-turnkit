import json
import random
import subprocess
import sys
import unittest
from itertools import product
from pathlib import Path

from contextloom import Problem

HERE = Path(__file__).parent
SAMPLE = json.loads((HERE / "example.json").read_text())


def doc(name, weight=1, score=1, **kw):
    return dict(id=name, tokens=weight, value=score, **kw)


def solve(items, budget=10, **kw):
    return Problem(dict(items=items, budget=budget, **kw)).solve()


def exhaustive(data):
    # No solver helpers, masks or closures. Check each subset against the raw graph.
    items = data["items"]
    best = None
    for flags in product([False, True], repeat=len(items)):
        chosen = [r for r, f in zip(items, flags) if f]
        ids = {r["id"] for r in chosen}
        if not ids.issuperset(data["required"]):
            continue
        if sum(r["tokens"] for r in chosen) > data["budget"]:
            continue
        if any(set(r["requires"]) - ids or set(r["excludes"]) & ids for r in chosen):
            continue
        if not set(data["cover"]) <= set().union(*(r["tags"] for r in chosen)):
            continue
        total = sum(r["value"] for r in chosen)
        best = total if best is None else max(best, total)
    return best


class Selection(unittest.TestCase):
    def test_counterfactual(self):
        p = Problem(SAMPLE)
        a = p.explain("legacy")
        self.assertEqual(a["exact_value_loss"], 5)
        self.assertEqual(a["displaced"], ["schema-v2", "log", "trace"])
        self.assertEqual(p.solve().cost, 181)
        self.assertIn("null outcome", p.render(p.solve()))

    def test_cycles_are_bundles(self):
        rows = [doc("a", requires=["b"]), doc("b", requires=["a"])]
        self.assertEqual(solve(rows, budget=1).selected, [])
        self.assertEqual(solve(rows, budget=2).selected, ["a", "b"])

    def test_shared_dependency_counted_once(self):
        rows = [
            doc("req", weight=5),
            doc("a", requires=["req"]),
            doc("b", requires=["req"]),
        ]
        result = solve(rows, budget=7)
        self.assertEqual(result.cost, 7)
        self.assertEqual(result.value, 3)

    def test_missing_reference_and_invalid_cost(self):
        for row in [
            doc("a", requires=["b"]),
            doc("a", weight=True),
            doc("a", 0),
            doc("a", score=-1),
            doc("a", typo=[]),
        ]:
            self.assertRaises(ValueError, solve, [row])
        self.assertRaises(ValueError, solve, [doc("a"), doc("a")])
        self.assertRaises(ValueError, solve, [doc("a")], required=["missing"])

    def test_one_direction_exclusion(self):
        rows = [doc("a", excludes=["b"]), doc("b", score=2)]
        self.assertEqual(solve(rows).selected, ["b"])
        self.assertEqual(solve(rows, required=["a", "b"]).status, "infeasible")

    def test_empty(self):
        self.assertEqual(solve([], 0).status, "optimal")
        self.assertEqual(solve([], 0).value, 0)
        self.assertEqual(solve([], 0, cover=["missing"]).status, "infeasible")

    def test_infeasible_closure(self):
        rows = [doc("a", requires=["b"]), doc("b", weight=5)]
        self.assertEqual(solve(rows, budget=4, required=["a"]).status, "infeasible")
        self.assertEqual(solve(rows, budget=5).selected, ["b"])

    def test_zero_gain_cover(self):
        row = doc("a", score=0, tags=["proof"])
        self.assertEqual(solve([row], cover=["proof"]).selected, ["a"])

    def test_unachievable_combination(self):
        rows = [doc("a", tags=["one"], excludes=["b"]), doc("b", tags=["two"])]
        self.assertEqual(solve(rows, cover=["one", "two"]).status, "infeasible")

    def test_check(self):
        p = Problem(SAMPLE)
        gaps = p.validate(["legacy"])
        self.assertFalse(gaps["valid"])
        self.assertEqual(gaps["missing"], ["policy", "schema-v1"])
        self.assertEqual(
            p.validate(["schema-v1", "schema-v2"])["conflicting"],
            ["schema-v1", "schema-v2"],
        )

    def test_no_false_optimum_under_limit(self):
        p = Problem(SAMPLE)
        cut = p.solve(nodes=1)
        self.assertIn(cut.status, ("bounded", "unknown"))
        self.assertGreaterEqual(cut.upper_bound, 32)
        self.assertIsNone(p.explain("legacy", nodes=1)["exact_value_loss"])
        self.assertRaises(ValueError, p.solve, nodes=0)
        self.assertRaises(ValueError, p.explain, "missing")

    def test_render_rechecks(self):
        p = Problem(SAMPLE)
        r = p.solve()
        r.selected.pop()
        self.assertRaises(ValueError, p.render, r)
        q = Problem(dict(items=[doc("a")], budget=1))
        self.assertRaises(ValueError, q.render, q.solve())

    def test_seeded_exhaustive_reference(self):
        rng = random.Random(312)
        for _ in range(240):
            names = list("abcdefg")
            data = dict(
                items=[],
                budget=rng.randrange(1, 24),
                required=rng.sample(names, rng.randrange(3)),
                cover=["a", "b"] if rng.random() < 0.5 else [],
            )
            for name in names:

                def refs(seq, prob, rng=rng):
                    return [x for x in seq if rng.random() < prob]

                data["items"].append(
                    doc(
                        name,
                        rng.randint(1, 6),
                        rng.randint(0, 20),
                        tags=refs("ab", 0.28),
                        excludes=refs(names, 0.06),
                        requires=refs(names, 0.09),
                    )
                )
            expected = exhaustive(data)
            p = Problem(data)
            best = p.solve()
            self.assertEqual(best.value, expected, data)
            if expected is not None:
                self.assertTrue(p.validate(best.selected)["valid"])
                for limit in (1, 4):
                    partial = p.solve(nodes=limit)
                    self.assertGreaterEqual(partial.upper_bound, expected)
                    if partial.value is not None:
                        self.assertLessEqual(partial.value, expected)
                        self.assertTrue(p.validate(partial.selected)["valid"])
            else:
                self.assertEqual(best.status, "infeasible")

    def test_cli(self):
        base = [sys.executable, str(HERE / "contextloom.py"), str(HERE / "example.json")]
        r = subprocess.run(
            base + ["--render", "--nodes", "1"], capture_output=True, timeout=5
        )
        self.assertEqual((r.returncode, r.stdout), (3, b""))
        self.assertEqual(
            subprocess.run(
                base + ["--check", "log"], capture_output=True, timeout=5
            ).returncode,
            1,
        )
        self.assertIn(
            b"null outcome", subprocess.check_output(base + ["--render"], timeout=5)
        )
