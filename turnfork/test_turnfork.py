import json
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from turnfork import History, capture

HERE = Path(__file__).parent
ROWS = [json.loads(l) for l in (HERE / "example.jsonl").read_text().splitlines()]


def fake(i="a", parent=None, values=None, nodes=(), thread="t"):
    def config(k):
        return {"configurable": {"thread_id": thread, "checkpoint_id": k}}

    return SimpleNamespace(
        config=config(i),
        parent_config=config(parent) if parent else None,
        values=values or {},
        next=nodes,
        metadata={},
    )


class Trails(unittest.TestCase):
    def test_summary(self):
        h = History(ROWS)
        self.assertEqual(
            h.summary(),
            {
                "size": 5,
                "roots": ["base"],
                "tips": ["A", "B"],
                "forks": {"base": ["a", "b"]},
                "missing_parents": [],
            },
        )
        self.assertEqual(h.path("A"), ["base", "a", "A"])

    def test_same_end(self):
        result = History(ROWS).compare("A", "B")
        self.assertTrue(result["same_observed_end"])
        self.assertEqual(result["base"], "base")
        self.assertEqual(result["both_touched_same_final"], ["note", "score"])

    def test_ancestor_and_identity(self):
        h = History(ROWS)
        self.assertFalse(h.compare("a", "A")["left"])
        self.assertEqual(h.compare("a", "A")["base"], "a")
        self.assertEqual(h.compare("A", "A")["final_differences"], [])
        self.assertRaises(ValueError, h.path, "no")

    def test_partial(self):
        self.assertRaises(ValueError, History, ROWS[:2])
        h = History(ROWS[:2], allow_partial=True)
        self.assertEqual(h.summary()["missing_parents"], ["a", "b"])
        self.assertRaises(ValueError, h.compare, "A", "B")
        self.assertTrue(h.compare("A", "A")["prefix_incomplete"])

    def test_visited(self):
        self.assertEqual(History(ROWS * 2).summary()["size"], 5)
        self.assertRaises(ValueError, History, ROWS + [dict(ROWS[0], parent=None)])
        self.assertRaises(ValueError, History, ROWS[:-1] + [dict(ROWS[-1], parent="B")])
        self.assertRaises(ValueError, History, [dict(ROWS[-1], parent="base")])

    def test_keyed_projection(self):
        obj = fake(values={"message": "private body"})
        a = capture(obj, key=b"one")
        b = capture(obj, key=b"two")
        self.assertNotEqual(a["keys"], b["keys"])
        self.assertNotIn("private body", json.dumps(a))
        self.assertRaises(ValueError, History, [a, dict(b, id="b")])

    def test_schema(self):
        self.assertRaises(ValueError, History, [])
        self.assertRaises(ValueError, capture, object())
        for patch in (
            dict(keys={"q": "broken"}),
            dict(thread=""),
            dict(next_nodes=1),
            dict(extra=True),
        ):
            self.assertRaises(ValueError, History, [dict(ROWS[0], **patch)])
        for obj in (object(), float("nan"), float("inf"), {"a": {1: "bad"}}):
            self.assertRaises(ValueError, capture, fake(values={"x": obj}))

    def test_projection(self):
        item = fake(values={"object": object(), "ok": True})
        row = capture(item, project=lambda s: {"ok": s["ok"]}, version="test")
        self.assertEqual(list(row["keys"]), ["ok"])

    def test_scope(self):
        self.assertRaises(
            ValueError, History, [capture(fake("a")), capture(fake("b", thread="second"))]
        )
        snap = fake("a", "b")
        snap.parent_config["configurable"]["thread_id"] = "else"
        self.assertRaises(ValueError, capture, snap)

    def test_canonical_order(self):
        a = capture(fake(values={"q": {"a": "x", "b": "y"}}))
        b = capture(fake(values={"q": {"b": "y", "a": "x"}}))
        self.assertEqual(a, b)

    def test_add_remove_and_next(self):
        base = capture(fake("a", values={"a": 1}))
        left = capture(fake("b", "a", {"b": 2}))
        right = capture(fake("c", "a", {"a": 2}, nodes=["loop"]))
        diff = History([left, right, base]).compare("b", "c")
        self.assertEqual(diff["both_touched_different"], ["a"])
        self.assertEqual(diff["left_only_touched"], ["b"])
        self.assertTrue(diff["different_next_nodes"])

    def test_deep_history(self):
        rows = [capture(fake(str(n), str(n - 1) if n else None)) for n in range(2500)]
        self.assertEqual(len(History(reversed(rows)).path("2499")), 2500)

    def test_dot(self):
        h = History([dict(ROWS[-1], id='a"b')])
        self.assertIn(r"a\"b", h.dot())
        self.assertIn("dashed", History(ROWS[:2], allow_partial=True).dot())

    def test_cli(self):
        out = subprocess.check_output(
            [
                sys.executable,
                str(HERE / "turnfork.py"),
                str(HERE / "example.jsonl"),
                "--path",
                "B",
            ],
            timeout=5,
        )
        self.assertEqual(json.loads(out)["path"], ["base", "b", "B"])
