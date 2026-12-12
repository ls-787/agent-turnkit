import json
import random
import subprocess
import sys
import unittest
from pathlib import Path

from citationweave import Index, render

HERE = Path(__file__).parent
OLD = "heading\none\ntwo\nend\n"


def capture(text=OLD, start=2, end=3, **kwargs):
    return Index({"a": text}).anchor("a", start, end, name="src", **kwargs)


class Locations(unittest.TestCase):
    def test_moved_and_renamed(self):
        r = Index({"x/b.md": "new\n" + OLD}).resolve(capture())
        self.assertEqual(r["state"], "relocated")
        self.assertEqual(
            (r["match"]["path"], r["match"]["start"], r["match"]["end"]), ("x/b.md", 3, 4)
        )

    def test_duplicate_source_when_one_copy_was_removed(self):
        old = "first\nword\ntail\nsecond\nword\nother"
        anchor = capture(old, 2, 2)
        self.assertEqual(anchor["copies"], 2)
        self.assertEqual(
            Index({"a": "second\nword\nother"}).resolve(anchor)["state"], "ambiguous"
        )

    def test_context_chooses_copy(self):
        new = "new\none\ntwo\nother\n" + OLD
        out = Index({"a": new}).resolve(capture())
        self.assertEqual(out["basis"], "unique_context")
        self.assertEqual(out["match"]["start"], 6)
        self.assertEqual(
            Index({"a": new}).resolve(capture(), minimum=5)["state"], "ambiguous"
        )

    def test_tie_no_proximity_guess(self):
        idx = Index({"a": OLD * 2})
        self.assertEqual(idx.resolve(capture())["state"], "ambiguous")
        anchor = idx.anchor("a", 6, 7, name="two")
        self.assertEqual(idx.resolve(anchor)["match"]["start"], 6)

    def test_changed_text_and_crlf(self):
        a = capture()
        self.assertEqual(
            Index({"a": OLD.replace("two", "three")}).resolve(a)["state"], "stale"
        )
        self.assertEqual(
            Index({"a": OLD.replace("\n", "\r\n")}).resolve(a)["basis"],
            "unchanged_document",
        )
        self.assertEqual(
            Index({"a": OLD.rstrip()}).resolve(a)["basis"], "unchanged_document"
        )

    def test_overlap(self):
        a = capture("a\na\na", 1, 2, context=0)
        self.assertEqual(a["copies"], 2)
        self.assertEqual(Index({"b": "a\na\na\na"}).resolve(a)["count"], 3)

    def test_unicode_and_blank(self):
        a = capture("临时\n\n🌱", 2, 3)
        self.assertEqual(Index({"a": "x\n\n🌱"}).resolve(a)["state"], "confirmed")
        self.assertNotIn("🌱", str(a))

    def test_ranges(self):
        for start, end in [(0, 1), (1, 1000), (3, 2), (True, 1)]:
            self.assertRaises(ValueError, capture, OLD, start, end)
        for path in ["", "a/../b", "a//b", "/x", "a\\b"]:
            self.assertRaises(ValueError, Index, {path: OLD})

    def test_bad_manifest(self):
        idx = Index({"a": OLD})
        for data in [
            {"schema": 2},
            {"file_hash": "short"},
            {"lines": []},
            {"copies": False},
        ]:
            self.assertRaises(ValueError, idx.resolve, dict(capture(), **data))
        self.assertRaises(ValueError, idx.batch, [capture(), capture()])
        self.assertRaises(ValueError, idx.batch, [])

    def test_random_insertions(self):
        rng = random.Random(49)
        lines = [f"line {i}" for i in range(300)]
        source = Index({"p": "\n".join(lines)})
        for _ in range(100):
            start = rng.randint(1, 295)
            idx = rng.randrange(start)
            a = source.anchor("p", start, start + 5, name="ref")
            target = Index({"p": "\n".join(lines[:idx] + ["other"] + lines[idx:])})
            self.assertEqual(target.resolve(a)["match"]["start"], start + 1)

    def test_render_encoded(self):
        reports = Index({"lib/header #1.py": OLD}).batch([capture()])
        markdown = render("evidence [[cite:src]]", reports, repo="me/code", commit="a" * 40)
        self.assertIn("lib/header%20%231.py#L2-L3", markdown)

    def test_refuse_partial(self):
        reports = Index({"a": OLD}).batch([capture()])
        for text in ["[[cite:src]] [[cite:absent]]", "[[cite:src", "[[cite:]]"]:
            self.assertRaises(
                ValueError, render, text, reports, repo="me/code", commit="a" * 40
            )
        self.assertRaises(
            ValueError, render, "[[cite:src]]", reports, repo="me/code", commit="main"
        )
        self.assertRaises(
            ValueError, render, "[[cite:src]]", reports, repo="me/..", commit="a" * 40
        )

    def test_cli(self):
        cli = [sys.executable, str(HERE / "citationweave.py")]
        anchors = subprocess.check_output(
            cli
            + [
                "capture",
                str(HERE / "example-ranges.json"),
                "--doc",
                "notes.md=" + str(HERE / "example-before.txt"),
            ],
            timeout=5,
        )
        self.assertEqual(
            json.loads(anchors), json.loads((HERE / "example-anchors.json").read_text())
        )
        args = cli + [
            "render",
            str(HERE / "example-anchors.json"),
            "--doc",
            "notes.md=" + str(HERE / "example-after.txt"),
            "--markdown",
            str(HERE / "example-report.md"),
            "--repo",
            "me/code",
            "--commit",
            "a" * 40,
        ]
        self.assertIn(b"#L5-L6", subprocess.check_output(args, timeout=5))
