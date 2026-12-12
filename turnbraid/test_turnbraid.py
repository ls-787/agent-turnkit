import json
import random
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from turnbraid import (
    encode,
    inspect,
    langchain_window,
    plan,
    record,
    recover,
    replay,
    window,
)

M = json.loads(Path(__file__).with_name("example.json").read_text())
A = {
    "role": "assistant",
    "content": [{"type": "tool_use", "id": "a"}, {"type": "tool_use", "id": "b"}],
}
B = {
    "role": "user",
    "content": [
        {"type": "tool_result", "tool_use_id": i, "content": "weather"} for i in "ba"
    ]
    + [{"type": "text", "text": "again"}],
}


class Boundaries(unittest.TestCase):
    def test_parallel(self):
        self.assertEqual(inspect(M).turns, [1, 3])
        self.assertEqual(window(M, last=1), M[:1] + M[3:])
        self.assertEqual(window(M), M)

    def test_missing_and_interruption(self):
        self.assertEqual(inspect(M[:-1]).faults[0].ids, ("a",))
        self.assertEqual(inspect(M[:-1] + [M[1]]).faults[0].code, "interrupted_exchange")
        with self.assertRaises(ValueError):
            window(M[:-1], last=1)

    def test_orphan_reuse_duplicate(self):
        self.assertEqual(inspect(M[-1:]).faults[0].code, "orphan_result")
        self.assertEqual(inspect(M + M[-1:]).faults[0].code, "duplicate_result")
        self.assertEqual(inspect(M + M[4:]).faults[0].code, "reused_id")

    def test_parallel_messages(self):
        self.assertEqual(window([M[1], A, B], dialect="messages", last=1), [M[1], A, B])
        bad = dict(B, content=B["content"][::-1])
        self.assertEqual(inspect([A, bad], "messages").faults[0].code, "misplaced_result")
        self.assertEqual(inspect([A, B]).faults[0].code, "wrong_dialect")

    def test_missing_next_block(self):
        partial = dict(B, content=B["content"][:1])
        self.assertEqual(inspect([A, partial], "messages").faults[0].ids, ("a",))

    def test_bad_id_and_prefix(self):
        self.assertEqual(inspect([M[1], M[0]]).faults[0].code, "misplaced_instruction")
        self.assertEqual(
            inspect([{"role": "tool", "tool_call_id": []}]).faults[0].code, "bad_result_id"
        )
        self.assertEqual(window([]), [])
        self.assertEqual(window(M[:1]), M[:1])
        self.assertRaises(ValueError, window, M[:1], max_bytes=2)

    def test_byte_budget_matches_exhaustive_cut(self):
        rng = random.Random(42)
        messages = M[:1] + [
            dict(M[1], content="天气🌧" * rng.randint(1, 10)) for _ in range(18)
        ]
        choices = [messages[:1] + messages[i:] for i in range(1, len(messages))]
        for budget in range(10, len(encode(messages)) + 1, 11):
            match = next((x for x in choices if len(encode(x)) <= budget), None)
            if match is None:
                self.assertRaises(ValueError, window, messages, max_bytes=budget)
            else:
                self.assertEqual(window(messages, max_bytes=budget), match)

    def test_exact_fit(self):
        tail = window(M, last=1)
        self.assertEqual(window(M, max_bytes=len(encode(tail))), tail)
        self.assertRaises(ValueError, window, M, max_bytes=len(encode(tail)) - 1)


R = [
    {"role": "developer", "content": "constraints"},
    {"role": "user", "content": "today"},
    {"type": "reasoning", "id": "r", "summary": []},
    {
        "type": "function_call",
        "id": "fc_external",
        "call_id": "a",
        "name": "f",
        "arguments": "{}",
    },
    {"type": "function_call", "call_id": "b", "name": "g", "arguments": "{}"},
    {"type": "function_call_output", "call_id": "b", "output": "one"},
    {"type": "function_call_output", "call_id": "a", "output": "two"},
]


class Journals(unittest.TestCase):
    def setUp(self):
        self.row = record("run", M[4]["tool_calls"][0], M[6])

    def test_before_next_assistant(self):
        tail = [{"role": "assistant", "content": "rain"}]
        source = deepcopy(M[:-1] + tail)
        before = deepcopy(source)
        fixed = recover(source, [self.row], scope="run")
        self.assertEqual(source, before)
        self.assertEqual(fixed, M + tail)
        self.assertEqual(recover(fixed, [self.row], scope="run"), fixed)

    def test_multiple_gaps(self):
        second = [
            {"role": "user", "content": "once more"},
            {"role": "assistant", "tool_calls": [{"id": "c"}]},
        ]
        result = {"role": "tool", "tool_call_id": "c", "content": "ok"}
        entry = record("run", second[-1]["tool_calls"][0], result)
        self.assertEqual(
            recover(M[:-1] + second, [entry, self.row], scope="run"), M + second + [result]
        )

    def test_no_possible_recovery(self):
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            recover(M[:-2], [self.row], scope="run")
        self.assertRaises(ValueError, recover, M + [M[-1]], [self.row], scope="run")
        self.assertRaises(ValueError, record, "", {}, M[-1])
        self.assertRaises(ValueError, record, "ok", {"id": "x"}, M[-1])

    def test_no_cross_branch_or_changed_arguments(self):
        self.assertRaises(ValueError, recover, M[:-1], [self.row], scope="other")
        changed = deepcopy(M[:-1])
        changed[4]["tool_calls"][0]["function"]["arguments"] = '{"day":1}'
        self.assertRaises(ValueError, recover, changed, [self.row], scope="run")

    def test_bad_evidence(self):
        corrupt = deepcopy(self.row)
        corrupt["result"]["content"] = "fiction"
        self.assertRaises(ValueError, recover, M[:-1], [corrupt], scope="run")
        other = record("run", M[4]["tool_calls"][0], dict(M[-1], content="dry"))
        self.assertRaises(ValueError, recover, M[:-1], [self.row, other], scope="run")
        self.assertEqual(recover(M[:-1], [self.row] * 2, scope="run"), M)

    def test_responses_reasoning_and_call_id(self):
        self.assertFalse(inspect(R, "responses").faults)
        self.assertEqual(window(R, dialect="responses", last=1), R)
        entry = record("s", R[3], R[-1], dialect="responses")
        self.assertEqual(recover(R[:-1], [entry], scope="s", dialect="responses"), R)
        self.assertRaises(ValueError, window, R, dialect="chat")
        self.assertRaises(
            ValueError, window, R + [{"type": "computer_call"}], dialect="responses"
        )

    def test_partial_messages_block(self):
        partial = dict(B, content=B["content"][1:])
        b = record("s", A["content"][1], B["content"][0], dialect="messages")
        self.assertEqual(recover([A, partial], [b], scope="s", dialect="messages"), [A, B])

    def test_entire_block_and_user_text(self):
        ledger = [
            record("s", c, r, dialect="messages")
            for c, r in zip(A["content"], B["content"][1::-1])
        ]
        out = recover(
            [A, {"role": "user", "content": "more"}], ledger, scope="s", dialect="messages"
        )
        self.assertEqual(len(out), 2)
        self.assertEqual(out[1]["content"][-1], {"type": "text", "text": "more"})
        self.assertFalse(inspect(out, "messages").faults)

    def test_multiple_partial_blocks(self):
        later = deepcopy(A)
        later["content"][0]["id"] = "c"
        later["content"][1]["id"] = "d"
        end = {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "c", "content": "one"}],
        }
        entries = [
            record(
                "s",
                A["content"][1],
                {"type": "tool_result", "tool_use_id": "b", "content": "second"},
                dialect="messages",
            ),
            record(
                "s",
                later["content"][1],
                {"type": "tool_result", "tool_use_id": "d", "content": "fourth"},
                dialect="messages",
            ),
        ]
        out = recover(
            [A, dict(B, content=B["content"][1:]), later, end],
            entries,
            scope="s",
            dialect="messages",
        )
        self.assertFalse(inspect(out, "messages").faults)


class PinsAndReceipts(unittest.TestCase):
    def test_cannot_bypass_fault_with_pin(self):
        self.assertRaises(ValueError, plan, M[:-1] + [M[1]], last=1)
        self.assertRaises(ValueError, plan, M, pin=[2])

    def test_pinned_turn(self):
        history = M + [M[1], M[2]]
        cut = plan(history, pin=[1], max_messages=5)
        self.assertEqual(cut.indices, [0, 1, 2, 7, 8])
        self.assertEqual(cut.receipt["dropped_turns"], [3])
        self.assertEqual(replay(history, cut.receipt), cut.messages)
        self.assertRaises(ValueError, plan, history, pin=[1], max_messages=4)

    def test_replay_drift_in_dropped_text(self):
        receipt = plan(M, last=1).receipt
        changed = deepcopy(M)
        changed[1]["content"] = "bye"
        self.assertRaises(ValueError, replay, changed, receipt)
        self.assertRaises(ValueError, replay, M, dict(receipt, bytes=0))
        self.assertRaises(ValueError, replay, M, {"version": 2})
        self.assertNotIn("Good", json.dumps(receipt))

    def test_sublinear_tokenizer_invocations(self):
        messages = [M[1]] * 4000
        calls = []

        def tokens(input_messages):
            calls.append(len(input_messages))
            return len(input_messages) * 2

        p = plan(messages, max_units=477, counter=tokens)
        self.assertEqual(len(p.messages), 238)
        self.assertLessEqual(len(calls), 14)
        self.assertEqual(replay(messages, p.receipt, counter=tokens), p.messages)

    def test_bad_counter(self):
        self.assertRaises(ValueError, plan, M, counter=lambda x: -2, max_units=10)
        self.assertRaises(ValueError, plan, M, counter=lambda x: 3.4, max_units=10)
        self.assertRaises(ValueError, plan, M, counter=len)
        self.assertRaises(ValueError, plan, M, max_messages=True)
        self.assertRaises(ValueError, plan, M, last=0)

    def test_pinned_random_reference(self):
        rng = random.Random(17)
        for _ in range(350):
            history = [M[0]]
            groups = []
            for _turn in range(rng.randint(1, 12)):
                start = len(history)
                history.extend([M[1]] + [M[2]] * rng.randint(0, 3))
                groups.append(list(range(start, len(history))))
            pinned = {g[0] for g in groups if rng.random() < 0.2}
            cap = rng.randint(0, len(history) + 1)
            candidates = [
                [0] + [i for g in groups if g[0] in pinned or g in groups[-k:] for i in g]
                for k in range(1, len(groups) + 1)
            ]
            ref = max((c for c in candidates if len(c) <= cap), default=None, key=len)
            if ref is None:
                self.assertRaises(ValueError, plan, history, pin=pinned, max_messages=cap)
            else:
                self.assertEqual(plan(history, pin=pinned, max_messages=cap).indices, ref)

    def test_lc_identity(self):
        native = [
            SimpleNamespace(type="human"),
            SimpleNamespace(type="ai", tool_calls=[{"id": "1"}]),
            SimpleNamespace(type="tool", tool_call_id="1"),
        ]
        out = langchain_window(native, max_tokens=3, token_counter=len)
        self.assertIs(out[1], native[1])
        self.assertRaises(
            ValueError, langchain_window, native[:-1], max_tokens=3, token_counter=len
        )
        native[1].invalid_tool_calls = [{}]
        self.assertRaises(
            ValueError, langchain_window, native, max_tokens=3, token_counter=len
        )

    def test_malformed(self):
        for bad in [
            None,
            "string",
            [],
            {},
            {"role": "assistant", "tool_calls": False},
            {"role": "assistant", "tool_calls": [[]]},
            {"role": "tool", "tool_call_id": " "},
            {"role": "user", "function_call": {}},
        ]:
            with self.subTest(bad=bad):
                self.assertTrue(inspect([bad]).faults)
        self.assertRaises(ValueError, inspect, M, "unknown")
        self.assertRaises(ValueError, inspect, {})


class Command(unittest.TestCase):
    def invoke(self, data, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("turnbraid.py")), "-", *args],
            input=data,
            capture_output=True,
            timeout=8,
        )

    def test_cli_replay_and_exclusive_create(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "receipt.json")
            cli = self.invoke(encode(M), "--last", "1", "--receipt", path)
            self.assertEqual(cli.returncode, 0, cli.stderr)
            self.assertEqual(json.loads(cli.stdout), window(M, last=1))
            self.assertEqual(self.invoke(encode(M), "--replay", path).stdout, cli.stdout)
            self.assertEqual(self.invoke(encode(M), "--receipt", path).returncode, 2)

    def test_bad_and_pending(self):
        for data in [b"{}", b"{", b'[{"role":"user","role":"user"}]', b"[NaN]"]:
            r = self.invoke(data)
            self.assertEqual((r.returncode, r.stdout), (2, b""))
        r = self.invoke(encode(M[:-1]))
        self.assertEqual((r.returncode, r.stdout), (1, b""))
        self.assertEqual(json.loads(r.stderr)["faults"][0]["code"], "pending_at_end")


class Reconciliation(unittest.TestCase):
    def setUp(self):
        self.ledger = [
            record("demo", call, result)
            for call, result in zip(M[4]["tool_calls"], [M[6], M[5]])
        ]
        self.interrupted = deepcopy(M[:-1])
        self.interrupted[-1]["content"] = "storm"

    def test_structural_success_is_not_content_verification(self):
        output = recover(self.interrupted, self.ledger, scope="demo")
        self.assertEqual([m["content"] for m in output[-2:]], ["storm", "wet"])
        self.assertFalse(inspect(output).faults)
        with self.assertRaisesRegex(ValueError, "conflict"):
            recover(self.interrupted, self.ledger, scope="demo", require_match=True)
        self.assertEqual(len(self.interrupted), 6)

    def test_missing_record_and_explicit_conflict(self):
        from turnbraid import reconcile

        self.assertEqual(
            reconcile(self.interrupted, self.ledger, scope="demo"),
            [{"id": "a", "state": "restorable"}, {"id": "b", "state": "conflict"}],
        )
        self.assertEqual(
            reconcile(self.interrupted, [], scope="demo"),
            [{"id": "a", "state": "missing"}, {"id": "b", "state": "unrecorded"}],
        )
        self.assertEqual(
            reconcile(M, self.ledger, scope="demo"),
            [{"id": "a", "state": "match"}, {"id": "b", "state": "match"}],
        )
        with self.assertRaisesRegex(ValueError, "unrecorded"):
            recover(M, self.ledger[:1], scope="demo", require_match=True)
        self.assertEqual(
            recover(M[:-1], iter(self.ledger), scope="demo", require_match=True), M
        )

    def test_other_wire_dialects(self):
        from turnbraid import reconcile

        for dialect, call, result in (
            ("messages", A["content"][0], B["content"][1]),
            (
                "responses",
                {"type": "function_call", "call_id": "a", "name": "f", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "a", "output": "x"},
            ),
        ):
            a, b = (
                (dict(A, content=[call]), dict(B, content=[result]))
                if dialect == "messages"
                else (call, result)
            )
            opts = dict(scope="demo", dialect=dialect)
            journal = [record("demo", call, result, dialect=dialect)]
            self.assertEqual(recover([a], journal, require_match=True, **opts), [a, b])
            self.assertEqual(reconcile([a, b], journal, **opts)[0]["state"], "match")
            changed = deepcopy(b)
            if dialect == "messages":
                changed["content"][0]["is_error"] = True
            else:
                changed["output"] = "other"
            with self.assertRaisesRegex(ValueError, "conflict"):
                recover([a, changed], journal, require_match=True, **opts)

    def test_cli_diagnostics(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "journal"
            f.write_text(json.dumps(self.ledger))
            args = [
                sys.executable,
                str(Path(__file__).with_name("turnbraid.py")),
                "-",
                "--scope",
                "demo",
                "--journal",
                str(f),
                "--require-match",
            ]
            p = subprocess.run(
                args + ["--check"], input=encode(self.interrupted), capture_output=True
            )
            self.assertEqual(p.returncode, 1)
            self.assertNotIn(b"storm", p.stdout)
            self.assertEqual(json.loads(p.stdout)["reconciliation"][1]["state"], "conflict")
            p = subprocess.run(args, input=encode(self.interrupted), capture_output=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(p.stdout, b"")
            p = subprocess.run(args, input=encode(M[:-1]), capture_output=True)
            self.assertEqual(p.returncode, 0)
            self.assertEqual(json.loads(p.stdout), M)
