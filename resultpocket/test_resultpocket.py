import json
import random
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from resultpocket import BLOCK, Pocket, wire


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enter()

    def enter(self):
        p = Pocket(":memory:")
        self.addCleanup(p.db.close)
        return p

    def test_empty(self):
        self.store.put("a", "b", [])
        self.assertEqual(self.store.page("a", "b")["text"], "")
        self.assertTrue(self.store.verify("a", "b")["verified"])
        self.assertRaises(ValueError, self.store.page, "a", "b", budget=3)

    def test_idempotent(self):
        info = self.store.put("a", "b", [b"foo", b"bar"])
        other = self.store.put("a", "b", [b"foobar"])
        self.assertTrue(info["stored_new_blob"])
        self.assertFalse(other["stored_new_blob"])
        self.assertRaises(ValueError, self.store.put, "a", "b", [b"x"])
        self.assertEqual(self.store.page("a", "b")["text"], "foobar")

    def test_unfinished_utf8(self):
        self.assertRaises(ValueError, self.store.put, "a", "b", [b"\xc3"])
        self.assertRaises(ValueError, self.store.put, "a", "b", [b"123"], max_bytes=2)
        self.assertEqual(self.store.stats("a")["calls"], 0)

    def test_no_partial_publication(self):
        def bad():
            yield b"some output"
            raise OSError("broken pipe")

        self.assertRaises(OSError, self.store.put, "a", "b", bad())
        self.assertEqual(self.store.stats("a")["calls"], 0)

    def test_split_inside_utf8(self):
        raw = ("x" * (BLOCK - 1) + "🌊é你").encode()
        self.store.put("s", "a", [raw[:BLOCK], raw[BLOCK:]])
        self.assertEqual(self.store.page("s", "a", offset=BLOCK - 1)["text"], "🌊é你")
        self.assertRaises(ValueError, self.store.page, "s", "a", offset=BLOCK)
        self.assertEqual(self.store.find("s", "a", "x🌊é"), [BLOCK - 2])

    def test_overlap(self):
        self.store.put("s", "a", [b"aaaaa"])
        self.assertEqual(self.store.find("s", "a", "aa"), [0, 1, 2, 3])
        self.assertEqual(self.store.find("s", "a", "a", start=2, limit=2), [2, 3])
        self.assertRaises(ValueError, self.store.find, "s", "a", "")

    def test_random_unicode_round_trip(self):
        rng = random.Random(41)
        for i in range(40):
            text = "".join(
                rng.choice('é🐢abc\\\n\r\t"你\u0000') for _ in range(rng.randint(100, 2000))
            )
            name = str(i)
            self.store.put("run", name, [text.encode()])
            for quoted in (True, False):
                budget = rng.randint(270, 1200)
                cursor = None
                seen = ""
                while True:
                    page = self.store.page(
                        "run", name, budget=budget, quoted=quoted, cursor=cursor
                    )
                    cost = wire(wire(page).decode()) if quoted else wire(page)
                    self.assertLessEqual(len(cost), budget)
                    self.assertTrue(page["text"])
                    self.assertEqual(page["start"], len(seen.encode()))
                    seen += page["text"]
                    self.assertEqual(page["end"], len(seen.encode()))
                    cursor = page["next"]
                    if cursor is None:
                        break
                self.assertEqual(seen, text)

    def test_final_cursor_disappears(self):
        self.store.put("q", "u", [b"x" * 95])
        full = self.store.page("q", "u")
        size = len(wire(full))
        self.assertEqual(self.store.page("q", "u", budget=size), full)
        self.assertIsNotNone(self.store.page("q", "u", budget=size - 1)["next"])

    def test_namespace(self):
        self.store.put("a", "b", [b"X" * 900])
        self.assertRaises(ValueError, self.store.page, "b", "b")
        self.assertTrue(self.store.put("b", "b", [b"X" * 900])["stored_new_blob"])
        cursor = self.store.page("a", "b", budget=256)["next"]
        self.assertRaises(ValueError, self.store.page, "b", "b", cursor=cursor)
        self.assertRaises(ValueError, self.store.page, "a", "b", cursor="a" + cursor)

    def test_missing_and_corrupt_block(self):
        self.store.put("s", "x", [b"y" * BLOCK + b"z"])
        with self.store.db:
            self.store.db.execute(
                "UPDATE pocket_parts SET body=? WHERE part=1", (b"z".upper(),)
            )
        self.assertEqual(self.store.page("s", "x", budget=300)["start"], 0)
        self.assertRaises(ValueError, self.store.verify, "s", "x")
        with self.store.db:
            self.store.db.execute("DELETE FROM pocket_parts WHERE part=0")
        self.assertRaises(ValueError, self.store.page, "s", "x", budget=300)

    def test_scoped_release(self):
        digest = self.store.put("s", "x", [b"z"])["sha256"]
        self.store.put("s", "y", [b"z"])
        self.assertRaises(ValueError, self.store.release, "s", "x", expected="other")
        self.assertFalse(self.store.release("s", "x", expected=digest))
        self.assertRaises(ValueError, self.store.page, "s", "x")
        self.assertEqual(self.store.page("s", "y")["text"], "z")
        self.assertTrue(self.store.release("s", "y", expected=digest))
        self.assertEqual(
            self.store.db.execute("SELECT count(*) FROM pocket_parts").fetchone()[0], 0
        )

    def test_message(self):
        small = SimpleNamespace(type="tool", content="abc", tool_call_id="t")
        self.assertIs(self.store.fit_message("q", small), small)
        big = SimpleNamespace(type="tool", content=["unsupported"], tool_call_id="v")
        self.assertRaises(ValueError, self.store.fit_message, "q", big)

    def test_parallel_bindings(self):
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "pocket.sqlite")
            with Pocket(db) as s:

                def write(i):
                    with Pocket(db) as worker:
                        return worker.put("q", str(i), [b"k" * 91000])["stored_new_blob"]

                with ThreadPoolExecutor(4) as pool:
                    self.assertEqual(sum(pool.map(write, range(12))), 1)
                self.assertEqual(
                    s.stats("q"), dict(calls=12, unique_results=1, logical_bytes=91000)
                )

    def test_command_pipeline(self):
        cli = str(Path(__file__).with_name("resultpocket.py"))
        with tempfile.TemporaryDirectory() as d:
            base = [sys.executable, cli, "--db", str(Path(d) / "p.sqlite")]

            def call(*args):
                r = subprocess.run(
                    base + list(args),
                    input=b"hello!" * 400,
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
                return json.loads(r.stdout)

            info = call("put", "r", "-")
            self.assertEqual(call("find", "r", "lo", "--limit", "2"), [3, 9])
            page = call("page", "r", "--budget", "300")
            self.assertEqual(
                call("page", "r", "--cursor", page["next"])["start"], page["end"]
            )
            self.assertEqual(call("verify", "r")["sha256"], info["sha256"])
            self.assertTrue(
                call("release", "r", "--expected", info["sha256"])["last_reference"]
            )

    def test_bad_limits_and_input(self):
        self.assertRaises(ValueError, self.store.put, "", "s", [])
        self.assertRaises(TypeError, self.store.put, "s", "c", b"not-chunked")
        self.store.put("s", "x", [b"a"])
        for val in (0, -1, True, 10**9):
            self.assertRaises(ValueError, self.store.page, "s", "x", budget=val)
        self.assertRaises(ValueError, self.store.page, "s", "x", offset=2)


class ExampleSafety(unittest.TestCase):
    def test_docs_use_ephemeral_storage(self):
        text = Path(__file__).with_name("README.md").read_text()
        self.assertNotIn('Pocket("run.sqlite")', text)
        self.assertNotIn("--db run.sqlite", text)
        self.assertIn("TemporaryDirectory", text)
