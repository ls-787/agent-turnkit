import json
import subprocess
import sys
import unittest
from pathlib import Path

from deltaspool import Decoder, InvalidStream, decode

HERE = Path(__file__).parent
GOOD = (HERE / "example.sse").read_bytes()
BAD = (HERE / "example-broken.sse").read_bytes()
DONE = b"data: [DONE]\n\n"


def event(delta, reason=None, index=0, ident="q"):
    return payload(
        {
            "id": ident,
            "choices": [{"index": index, "finish_reason": reason, "delta": delta}],
        }
    )


def payload(obj):
    return b"data: " + json.dumps(obj, ensure_ascii=False).encode() + b"\n\n"


def tool(args="{}", slot=0, ident="x", name="run"):
    return {
        "type": "function",
        "index": slot,
        "id": ident,
        "function": {"arguments": args, "name": name},
    }


def body(calls):
    return event({"tool_calls": calls}, "tool_calls") + DONE


class Framing(unittest.TestCase):
    def test_all_single_splits(self):
        expected = decode([GOOD])
        for i in range(len(GOOD) + 1):
            self.assertEqual(decode([GOOD[:i], GOOD[i:]]), expected)

    def test_newlines(self):
        expected = decode([GOOD])["choices"][0]["message"]
        for eol in (b"\r", b"\r\n", b"\n"):
            raw = b"\xef\xbb\xbf" + GOOD.replace(b"\n", eol)
            self.assertEqual(
                decode([bytes([x]) for x in raw])["choices"][0]["message"], expected
            )

    def test_multiline_and_comment(self):
        raw = (
            b": heartbeat\n\nretry: 2\nid: 0\ndata: {\ndata: "
            + event({"content": "🌊"}, "stop")[7:]
            + DONE
        )
        report = decode([raw])
        self.assertEqual(report["choices"][0]["message"]["content"], "🌊")

    def test_every_premature_cut(self):
        for i in range(len(GOOD)):
            with self.assertRaises(InvalidStream):
                decode([GOOD[:i]])

    def test_parallel_interleaved(self):
        ready = decode([GOOD])["choices"][0]["message"]["tool_calls"]
        self.assertEqual([c["id"] for c in ready], ["x", "y"])
        self.assertEqual(json.loads(ready[0]["function"]["arguments"]), {"city": "東京"})
        self.assertEqual(json.loads(ready[1]["function"]["arguments"]), {"currency": "JPY"})

    def test_multiple_choices(self):
        a = event({"content": "b"}, "stop", 1) + event(
            {"tool_calls": [tool()]}, "tool_calls"
        )
        choices = decode([a + DONE], choices=2)["choices"]
        self.assertEqual(choices[1]["message"]["content"], "b")
        self.assertIn("tool_calls", choices[0]["message"])
        self.assertRaises(InvalidStream, decode, [a + DONE])
        self.assertRaises(InvalidStream, decode, [GOOD], choices=2)

    def test_usage(self):
        raw = (
            GOOD[: -len(DONE)]
            + payload({"choices": [], "usage": {"total_tokens": 13}})
            + DONE
        )
        self.assertEqual(decode([raw])["usage"]["total_tokens"], 13)
        self.assertNotIn("usage", decode([raw], audit=True))

    def test_closed(self):
        decoder = Decoder()
        decoder.feed(GOOD)
        decoder.finish()
        self.assertRaises(RuntimeError, decoder.finish)
        self.assertRaises(RuntimeError, decoder.feed, b"")
        decoder = Decoder()
        self.assertRaises(InvalidStream, decoder.feed, b"data: broken\n\n")
        self.assertRaises(RuntimeError, decoder.feed, GOOD)

    def test_redaction(self):
        result = decode([GOOD], audit=True)
        data = json.dumps(result)
        for word in ("forecast", "JPY", "fixture", "price", "message", "arguments"):
            self.assertNotIn(word, data)
        self.assertEqual(result["bytes"], len(GOOD))

    def test_provenance(self):
        spans = decode([GOOD])["choices"][0]["provenance"]
        for slot in spans:
            parts = []
            for f in slot["fragments"]:
                block = GOOD[f["start"] : f["end"]]
                event_data = json.loads(block[6:])
                call = next(
                    c
                    for c in event_data["choices"][0]["delta"]["tool_calls"]
                    if c["index"] == slot["slot"]
                )
                parts.append(call["function"]["arguments"])
            self.assertIsInstance(json.loads("".join(parts)), dict)


class Reject(unittest.TestCase):
    def fails(self, raw, code, **kw):
        with self.assertRaises(InvalidStream) as cm:
            decode([raw], **kw)
        self.assertEqual(cm.exception.code, code)
        return cm.exception

    def test_bad_keys_and_numbers(self):
        for args in ('{"a":1,"a":2}', '{"a":NaN}', '{"a":-1e1000}', r'{"x":"\ud800"}'):
            self.fails(body([tool(args)]), "ambiguous_argument_json")
        self.fails(b'data: {"id":1,"id":2}\n\n', "invalid_event_json")

    def test_attribution(self):
        err = self.fails(BAD, "invalid_argument_json")
        self.assertEqual(err.details, {"choice": 0, "slot": 1, "char": 18})
        self.assertIn(b"!", BAD[err.span.start : err.span.end])
        self.assertNotIn("JPY", json.dumps(err.report()))

    def test_fault_after_utf8(self):
        err = self.fails(body([tool('{"東京":no}')]), "invalid_argument_json")
        self.assertEqual(err.details["char"], 6)

    def test_limits(self):
        self.assertEqual(decode([GOOD], max_bytes=len(GOOD), max_events=4)["events"], 4)
        self.fails(GOOD, "body_limit", max_bytes=len(GOOD) - 1)
        self.fails(GOOD, "event_limit", max_event=20)
        self.fails(GOOD, "event_count_limit", max_events=3)
        self.fails(GOOD, "bad_slot", max_calls=1)
        self.assertRaises(ValueError, Decoder, choices=True)
        self.assertRaises(ValueError, Decoder, max_calls=0)

    def test_types(self):
        self.fails(body([tool("[]")]), "arguments_not_object")
        self.fails(body([tool(2)]), "argument_not_text")
        self.fails(body([tool(slot=True)]), "bad_slot")
        self.fails(body([tool(slot=1)]), "slot_gap")
        self.fails(body([tool(name=None)]), "missing_identity")
        self.fails(body([tool(), tool(slot=1)]), "duplicate_call_id")
        self.fails(body([tool(), tool(ident="z")]), "slot_reassigned")

    def test_ends(self):
        self.fails(event({}) + DONE, "unfinished_choice")
        self.fails(event({}, "stop"), "missing_done")
        self.fails(event({}, "length") + DONE, "incomplete_finish")
        self.fails(event({}, "tool_calls") + DONE, "finish_mismatch")
        self.fails(GOOD + DONE, "data_after_done")
        self.fails(event({}, "stop") + event({}) + DONE, "delta_after_finish")
        self.fails(event({}) + event({}, "stop", ident="x") + DONE, "mixed_streams")

    def test_error_redaction(self):
        e = self.fails(payload({"error": {"message": "secret"}}), "provider_error")
        self.assertNotIn("secret", str(e) + json.dumps(e.report()))

    def test_cli(self):
        for raw, rc in [(GOOD, 0), (BAD, 1)]:
            p = subprocess.run(
                [sys.executable, str(HERE / "deltaspool.py"), "-", "--audit"],
                input=raw,
                capture_output=True,
                timeout=5,
            )
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertFalse(p.stdout if rc else p.stderr)
            self.assertEqual(json.loads(p.stderr or p.stdout)["ok"], not rc)
