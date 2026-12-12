import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from tokenmargin import Calibration, audit, describe, fit


def rows(n, route="chat", base=0):
    return [
        {"id": f"{route}-{i + base}", "route": route, "estimate": 100, "actual": 101 + i}
        for i in range(n)
    ]


class CalibrationTests(unittest.TestCase):
    def test_19_is_first_95_band(self):
        self.assertIsNone(fit(rows(18), revision="a").upper("chat", 100, revision="a"))
        self.assertEqual(fit(rows(19), revision="a").upper("chat", 100, revision="a"), 119)

    def test_rational_rounding(self):
        cal = fit(rows(99), revision="a", target="0.90")
        self.assertEqual(cal.bands["chat"].rank, 90)
        self.assertEqual(cal.upper("chat", 11, revision="a"), 21)

    def test_additive(self):
        cal = fit(rows(19), revision="a", method="additive")
        self.assertEqual(cal.upper("chat", 50, revision="a"), 69)

    def test_zero_and_negative_residual(self):
        r = rows(20)
        for x in r:
            x.update(estimate=50, actual=1)
        self.assertEqual(fit(r, revision="a").upper("chat", 10, revision="a"), 10)
        for x in r:
            x.update(estimate=0, actual=4)
        self.assertEqual(fit(r, revision="a").upper("chat", 0, revision="a"), 4)

    def test_disjoint_routes(self):
        cal = fit(rows(2) + rows(19, "tools"), revision="a")
        self.assertIsNone(cal.upper("chat", 100, revision="a"))
        self.assertIsNotNone(cal.upper("tools", 100, revision="a"))
        self.assertIsNone(cal.upper("new", 100, revision="a"))

    def test_invalid_target(self):
        for q in ("1", "0", "0/0", "1/0", "1e-1000000000", "nan", "-0.2", "2/1"):
            self.assertRaises(ValueError, fit, rows(2), revision="a", target=q)

    def test_invalid_rows(self):
        for bad in [
            dict(estimate=-1),
            dict(actual=False),
            dict(route="  "),
            dict(id=""),
            dict(actual=0.5),
            dict(actual=2**60),
            dict(revision="bad"),
        ]:
            self.assertRaises(ValueError, fit, [{**rows(1)[0], **bad}], revision="a")
        self.assertRaises(ValueError, fit, [], revision="a")
        self.assertRaises(ValueError, fit, rows(1) * 2, revision="a")

    def test_random_against_exact_ranks(self):
        rng = random.Random(8)
        for n in range(1, 120):
            r = rows(n)
            for m in r:
                m.update(estimate=rng.randint(1, 1000), actual=rng.randint(1, 1000))
            actual = fit(r, revision="r", target="17/20")
            k = math.ceil(Fraction(17 * (n + 1), 20))
            estimate = 177
            ref = None
            if k <= n:
                ratios = sorted(
                    Fraction(max(x["actual"], x["estimate"]), x["estimate"]) for x in r
                )
                ref = math.ceil(estimate * ratios[k - 1])
            self.assertEqual(actual.upper("chat", estimate, revision="r"), ref)

    def test_serialization(self):
        for n in (2, 20, 150):
            card = fit(rows(n), revision="a")
            self.assertEqual(card, Calibration.load(json.loads(json.dumps(card.as_dict()))))

    def test_bad_cards(self):
        for bad in [dict(n=3), dict(denominator=0), dict(rank=0), dict(numerator=-1)]:
            c = fit(rows(19), revision="r").as_dict()
            c["routes"]["chat"].update(bad)
            self.assertRaises(ValueError, Calibration.load, c)
        self.assertRaises(ValueError, Calibration.load, {})
        c = fit(rows(19), revision="r").as_dict()
        c["ids"] = []
        self.assertRaises(ValueError, Calibration.load, c)

    def test_decisions(self):
        card = fit(rows(19), revision="x")

        def plan(n, route="chat"):
            return card.decide(route, 100, revision="x", context=n, overhead=10, output=40)

        self.assertEqual(plan(169)["action"], "fit")
        self.assertEqual(plan(168)["shortfall"], 1)
        self.assertEqual(plan(168, "other")["action"], "measure")
        self.assertRaises(ValueError, plan, 49)
        self.assertRaises(ValueError, card.upper, "chat", 10, revision="y")

    def test_audit_reuse(self):
        cal = fit(rows(19), revision="x")
        self.assertRaises(ValueError, audit, cal, rows(1), revision="x")
        self.assertRaises(ValueError, audit, cal, rows(2, base=30) * 2, revision="x")
        self.assertRaises(ValueError, audit, cal, [], revision="x")
        self.assertRaises(ValueError, audit, cal, rows(5, base=50), revision="other")

    def test_running_window(self):
        cal = fit(rows(19), revision="x")
        stats = audit(cal, rows(21, base=20) + rows(2, "new"), revision="x", window=10)[
            "routes"
        ]
        self.assertEqual(stats["chat"]["below_target_windows"], 2)
        self.assertEqual(stats["chat"]["first_below_target_end"], 20)
        self.assertEqual(stats["new"]["deferred"], 2)
        self.assertIsNone(stats["new"]["calibrated"]["coverage"])

    def test_metrics(self):
        self.assertEqual(
            describe([(7, 10), (18, 10)]),
            dict(n=2, coverage=0.5, mean_excess=4.0, max_shortfall=3),
        )

    def test_cli(self):
        here = Path(__file__).parent
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "card.json")
            args = [sys.executable, str(here / "tokenmargin.py")]
            fitargs = args + [
                "fit",
                str(here / "example.jsonl"),
                "--revision",
                "demo",
                "--save",
                path,
            ]
            result = subprocess.run(fitargs, check=True, capture_output=True, timeout=8)
            self.assertNotIn("ids", json.loads(result.stdout))
            self.assertEqual(
                subprocess.run(fitargs, capture_output=True, timeout=8).returncode, 2
            )
            out = subprocess.check_output(
                args
                + [
                    "audit",
                    path,
                    str(here / "example-heldout.jsonl"),
                    "--revision",
                    "demo",
                ],
                timeout=8,
            )
            self.assertEqual(json.loads(out)["routes"]["chat"]["total"], 12)
