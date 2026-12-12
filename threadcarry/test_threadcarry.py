import json
import subprocess
import sys
import unittest
from pathlib import Path

from threadcarry import Board, replay

HERE = Path(__file__).parent
EVENTS = [json.loads(l) for l in (HERE / "example.jsonl").read_text().splitlines()]
STALE = json.loads((HERE / "example-resume.json").read_text())


class Transitions(unittest.TestCase):
    def test_cascade(self):
        state = replay(EVENTS).snapshot()
        self.assertEqual(state["ready"], ["data"])
        self.assertEqual(state["blocked"], {"run": ["data"], "publish": ["run"]})
        self.assertEqual(state["tasks"]["run"]["revision"], 3)
        self.assertIsNone(state["tasks"]["run"]["evidence"])
        self.assertEqual(state["changes"][-1]["invalidated"], ["run", "publish"])

    def test_event_idempotence(self):
        self.assertEqual(replay(EVENTS).snapshot(), replay(EVENTS * 3).snapshot())
        self.assertRaises(ValueError, replay, EVENTS + [dict(EVENTS[0], text="other")])

    def test_atomic_errors(self):
        board = replay(EVENTS)
        before = board.snapshot()
        for bad in [
            dict(op="complete", id="run", base=3, evidence="ref"),
            dict(op="complete", id="data", base=3),
            dict(op="cancel", id="run", base=1, reason="stale"),
            dict(op="start", id="data", base=2),
            dict(op="start", id="run", base=3),
            dict(op="revise", id="data", base=3, needs=["publish"]),
            dict(op="revise", id="data", base=3, needs=["data"]),
            dict(op="add", id="unknown", base=0, text="y", needs=["missing"]),
            dict(op="add", id="a", base=0, text="y", needs=["data", "data"]),
            dict(op="complete", id="a", base=0, evidence="ok"),
        ]:
            self.assertRaises(ValueError, board.apply, dict(bad, event="retry"))
            self.assertEqual(board.snapshot(), before)

    def test_reopen(self):
        board = replay(EVENTS[:-1])
        board.apply(dict(op="reopen", event="e7", id="data", base=2, reason="rerun"))
        self.assertEqual(board.snapshot()["tasks"]["run"]["status"], "pending")
        self.assertRaises(
            ValueError,
            board.apply,
            dict(op="reopen", event="e8", id="data", base=3, reason="again"),
        )

    def test_diamond_invalidation_once(self):
        b = Board()
        for name, needs in [("x", []), ("a", ["x"]), ("b", ["x"]), ("root", ["a", "b"])]:
            b.apply(
                dict(event="e" + name, id=name, op="add", text=name, needs=needs, base=0)
            )
        b.apply(dict(op="revise", event="edit", id="x", base=1, text="new"))
        self.assertEqual(b.snapshot()["tasks"]["root"]["revision"], 2)

    def test_cancel_does_not_release_child(self):
        b = replay(EVENTS[:3])
        before = b.todos()
        b.apply(dict(event="e4", op="cancel", id="data", base=1, reason="obsolete"))
        self.assertFalse(b.snapshot()["ready"])
        self.assertEqual(len(b.todos()), 2)
        self.assertIn(
            "cancelled_reappeared", {x["code"] for x in b.reconcile(before)["issues"]}
        )
        b.apply(dict(event="e5", op="revise", id="run", needs=[], base=2))
        self.assertEqual(b.snapshot()["ready"], ["run"])

    def test_board_immutable_exports(self):
        b = replay(EVENTS)
        snapshot = b.snapshot()
        snapshot["tasks"]["run"]["needs"].clear()
        self.assertEqual(b.snapshot()["tasks"]["run"]["needs"], ["data"])

    def test_event_schema(self):
        for data in [
            None,
            {},
            dict(EVENTS[0], base=False),
            dict(EVENTS[0], id="]"),
            dict(EVENTS[0], op="run"),
            dict(EVENTS[0], typo=[]),
        ]:
            self.assertRaises(ValueError, replay, [data])

    def test_start_then_complete(self):
        b = replay(EVENTS[:3])
        b.apply(dict(event="s", op="start", id="data", base=1))
        self.assertEqual(b.todos()[0]["status"], "in_progress")
        b.apply(dict(event="c", op="complete", id="data", base=2, evidence="log 6"))
        self.assertEqual(b.snapshot()["ready"], ["run"])


class Handoff(unittest.TestCase):
    def test_reconcile_and_preserve(self):
        board = replay(EVENTS)
        report = board.reconcile(STALE)
        self.assertEqual(report["action"], "repair")
        self.assertIn("unverified_completion", {i["code"] for i in report["issues"]})
        self.assertEqual(report["patch"][0], dict(op="test", path="/todos", value=STALE))
        replacement = report["patch"][1]["value"]
        self.assertEqual(replacement[-1], STALE[-1])
        self.assertEqual(board.reconcile(replacement)["action"], "clean")

    def test_future_snapshot_conflict(self):
        b = replay(EVENTS)
        for bad in ["[tc:future@1] other", "[tc:data@100] fresh", "[tc:data] no version"]:
            r = b.reconcile([dict(content=bad, status="pending")])
            self.assertEqual(r["action"], "review")
            self.assertFalse(r["patch"])

    def test_duplicate(self):
        b = replay(EVENTS)
        report = b.reconcile(b.todos() * 2)
        self.assertEqual(report["action"], "review")

    def test_invalid_observation(self):
        for observed in [None, [{}], [{"content": "a", "status": "done"}]]:
            self.assertRaises(ValueError, Board().reconcile, observed)

    def test_extra_fields_block(self):
        b = replay(EVENTS)
        self.assertEqual(b.reconcile([dict(b.todos()[0], metadata=1)])["action"], "review")
        self.assertEqual(b.reconcile(b.todos()[::-1])["action"], "clean")

    def test_command(self):
        out = subprocess.run(
            [
                sys.executable,
                str(HERE / "threadcarry.py"),
                str(HERE / "example.jsonl"),
                "--check",
                str(HERE / "example-resume.json"),
            ],
            capture_output=True,
            timeout=6,
        )
        self.assertEqual(out.returncode, 1)
        self.assertEqual(json.loads(out.stdout)["action"], "repair")
