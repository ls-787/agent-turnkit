import json
import random
import subprocess
import sys
import unittest
from pathlib import Path

from prefixmeter import Cache, parse, sweep, trace

HERE = Path(__file__).parent


def req(ids, t=0, scope="x", block=1):
    return parse({"timestamp": t, "scope": scope, "tokens": ids}, block)


class Caching(unittest.TestCase):
    def test_partial_and_scope(self):
        c = Cache(10)
        a = req([1, 2, 3], block=2)
        self.assertEqual(c.observe(a)["tail"], 1)
        self.assertEqual(c.observe(a)["reused"], 2)
        self.assertEqual(c.observe(req([1, 2, 3], block=2, scope="y"))["reused"], 0)

    def test_prefix_bound(self):
        c = Cache(8)
        c.observe(req([1, 2, 3]))
        self.assertEqual(c.observe(req([4, 2, 3]))["reused"], 0)
        self.assertEqual(c.observe(req([1, 2, 4]))["reused"], 2)

    def test_stranded(self):
        c = Cache(2, policy="forward")
        c.observe(req([1, 2, 3]))
        x = c.observe(req([1, 2, 3]))
        self.assertEqual((x["reused"], x["stranded"], x["evicted"]), (0, 2, 1))

    def test_short_prefix_preferred(self):
        c = Cache(2, policy="prefix")
        c.observe(req([1, 2, 3]))
        x = c.observe(req([1, 2, 3]))
        self.assertEqual((x["reused"], x["stranded"], x["evicted"]), (2, 0, 1))

    def test_leave_one(self):
        c = Cache(4, leave_one=True)
        c.observe(req([1, 2, 3, 4], block=2))
        self.assertEqual(c.observe(req([1, 2, 3, 4], block=2))["reused"], 2)
        self.assertEqual(c.observe(req([1, 2, 3, 4, 5], block=2))["reused"], 4)
        self.assertEqual(c.observe(req([], block=2))["tail"], 0)

    def test_ttl_exact_and_refresh(self):
        c = Cache(2, ttl_ms=4)
        c.observe(req([1, 2]))
        self.assertEqual(c.observe(req([1], 3))["reused"], 1)
        r = c.observe(req([1, 2], 4))
        self.assertEqual((r["reused"], r["expired"]), (1, 1))
        self.assertEqual(c.observe(req([1, 2], 8))["expired"], 2)
        self.assertRaises(ValueError, c.observe, req([2], 7))

    def test_zero_capacity_and_time(self):
        c = Cache(0)
        c.observe(req([1]))
        self.assertEqual(c.observe(req([1]))["evicted"], 1)
        c = Cache(10, ttl_ms=0)
        c.observe(req([1]))
        self.assertEqual(c.observe(req([1]))["expired"], 1)

    def test_missing_parent_ambiguity(self):
        bad = [
            json.dumps(dict(hash_ids=[a, 1], input_length=4, timestamp=0)) for a in [2, 3]
        ]
        self.assertRaises(ValueError, list, trace(bad, 2))

    def test_remapped_blocks(self):
        r = parse(dict(hash_ids=["A", "B", "C"], input_length=5, timestamp=3), 2)
        self.assertEqual(len(r.keys), 2)
        c = Cache(2)
        c.observe(r)
        self.assertEqual(c.observe(r)["reused"], 4)

    def test_invalid_rows(self):
        for data in [
            dict(tokens=[True]),
            dict(tokens=[-1]),
            dict(tokens=[2**32]),
            dict(tokens=[], hash_ids=[]),
            dict(hash_ids=None),
            dict(hash_ids=["x"], input_length=4),
            dict(tokens=[], input_length=3),
            dict(scope="", tokens=[1]),
            dict(hash_ids=[[]], input_length=1),
        ]:
            self.assertRaises(ValueError, parse, dict(timestamp=0, **data), 2)
        self.assertRaises(ValueError, Cache, -1)
        self.assertRaises(ValueError, Cache, 1, policy="other")
        self.assertRaises(ValueError, sweep, [], [1])
        self.assertRaises(ValueError, sweep, [req([])], [])

    def test_monotonic(self):
        bad = [json.dumps(dict(tokens=[], timestamp=t)) for t in [1, 0]]
        self.assertRaises(ValueError, list, trace(bad))
        c = Cache(4)
        c.observe(req([1]))
        self.assertRaises(ValueError, c.observe, req([2], block=3))

    def test_example(self):
        rows = trace((HERE / "example.jsonl").read_text().splitlines(), 2)
        r = sweep(rows, [2, 2], target=0.2)
        self.assertEqual(r["minimum_tested_capacity"], {"forward": None, "prefix": 2})
        self.assertEqual(r["scenarios"][1]["tokens"]["reused"], 8)

    def test_seeded_tuple_lru(self):
        rng = random.Random(384)
        for capacity in range(1, 9):
            for policy in ("prefix", "forward"):
                c = Cache(capacity, policy=policy)
                reference = []
                for t in range(100):
                    sequence = tuple(rng.randrange(3) for _ in range(rng.randrange(10)))
                    prefixes = [sequence[: i + 1] for i in range(len(sequence))]
                    reuse = 0
                    for key in prefixes:
                        if key not in reference:
                            break
                        reuse += 1
                    out = c.observe(req(list(sequence), t))
                    self.assertEqual(out["reused"], reuse)
                    self.assertEqual(
                        out["stranded"], sum(k in reference for k in prefixes) - reuse
                    )
                    for k in prefixes[::-1] if policy == "prefix" else prefixes:
                        if k in reference:
                            reference.remove(k)
                        reference.append(k)
                        reference = reference[-capacity:]
                totals = c.summary()
                self.assertEqual(sum(totals["tokens"].values()), totals["input_tokens"])

    def test_cli_timeline(self):
        args = [
            sys.executable,
            str(HERE / "prefixmeter.py"),
            str(HERE / "example.jsonl"),
            "--capacity",
            "2",
            "--block",
            "2",
            "--timeline",
        ]
        self.assertEqual(subprocess.run(args, capture_output=True, timeout=5).returncode, 2)
        out = subprocess.check_output(args + ["--policy", "forward"], timeout=5)
        self.assertEqual(len(out.splitlines()), 4)
        self.assertNotIn(b"hash_ids", out)
