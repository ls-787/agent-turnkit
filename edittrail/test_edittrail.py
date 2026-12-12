import hashlib
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from edittrail import jsonl, trace

HERE = Path(__file__).parent
ROWS = list(jsonl((HERE / "example.jsonl").read_text().splitlines()))
FILES = json.loads((HERE / "example-hashes.json").read_text())


def report(rows=None, **kw):
    return trace(ROWS if rows is None else rows, root="/demo", **kw)


class Trail(unittest.TestCase):
    def test_example(self):
        result = report(hashes=FILES)
        self.assertEqual(result["compactions"], 1)
        self.assertEqual(result["counts"], {"acknowledged": 4, "failed": 1})
        self.assertEqual([f["snapshot"] for f in result["files"]], ["matches", "differs"])
        self.assertEqual(
            [op["compactions_since"] for op in result["operations"]], [1, 1, 1, 0, 0]
        )

    def test_replay_no_content_leaks(self):
        receipt = json.dumps(report())
        self.assertNotIn("draft", receipt)
        self.assertNotIn('ignored"', receipt)
        self.assertNotIn("/demo/", receipt)
        self.assertNotIn("operation failed", receipt)

    def test_missing_base(self):
        rows = deepcopy(ROWS[:5])
        rows[2]["message"]["content"][0]["is_error"] = True
        summary = report(rows)["files"][0]
        self.assertEqual(summary["basis"], "missing_base")
        self.assertIsNone(summary["expected_sha256"])

    def test_partial_chain(self):
        out = report(ROWS[1:])
        self.assertEqual(out["warnings"], ["missing_parent"])
        self.assertRaises(ValueError, report, ROWS[1:], strict=True)

    def test_unlinked_compaction(self):
        rows = deepcopy(ROWS)
        del rows[7]["logicalParentUuid"]
        out = report(rows)
        self.assertIn("unlinked_compaction", out["warnings"])
        self.assertEqual(out["ignored_entries"], 7)

    def test_wrong_leaf_cycle_and_conflict(self):
        self.assertRaises(ValueError, report, leaf="bad")
        row = dict(ROWS[-1], parentUuid=ROWS[-1]["uuid"])
        self.assertRaises(ValueError, report, ROWS[:-1] + [row])
        self.assertRaises(ValueError, report, ROWS + [row])
        self.assertEqual(report(ROWS + [ROWS[-1]]), report())

    def test_other_session(self):
        self.assertRaises(ValueError, report, [dict(ROWS[0], sessionId="other")] + ROWS[1:])

    def test_selected_branch(self):
        terminal = ROWS[2]["uuid"]
        result = report(leaf=terminal)
        self.assertEqual(result["counts"], {"acknowledged": 1})
        self.assertEqual(result["ignored_entries"], 10)
        side = dict(ROWS[1], uuid="side", isSidechain=True)
        self.assertEqual(report(ROWS + [side])["leaf"], ROWS[-1]["uuid"])

    def test_unknown_result(self):
        rows = deepcopy(ROWS[:3])
        del rows[2]["message"]["content"][0]["is_error"]
        self.assertIn("unconfirmed", report(rows)["counts"])
        self.assertIn("pending", report(rows[:2])["counts"])
        self.assertEqual(report(rows)["files"][0]["snapshot"], "unknown")

    def test_duplicate_result(self):
        rows = deepcopy(ROWS[:3])
        rows[2]["message"]["content"] *= 2
        self.assertIn("ambiguous", report(rows)["counts"])
        self.assertIsNone(report(rows)["files"][0]["expected_sha256"])

    def test_parallel_same_path(self):
        rows = deepcopy(ROWS[:3])
        call = rows[1]["message"]["content"][0]
        result = rows[2]["message"]["content"][0]
        rows[1]["message"]["content"].append(dict(call, id="z"))
        rows[2]["message"]["content"].append(dict(result, tool_use_id="z"))
        self.assertEqual(report(rows)["files"][0]["basis"], "overlap")

    def test_ambiguous_patch_and_limit(self):
        rows = deepcopy(ROWS[:5])
        rows[1]["message"]["content"][0]["input"]["content"] = "draftdraft"
        self.assertEqual(report(rows)["files"][0]["basis"], "ambiguous_patch")
        row = rows[3]["message"]["content"][0]["input"]
        row["replace_all"] = True
        self.assertEqual(
            report(rows)["files"][0]["expected_sha256"],
            hashlib.sha256(b"finalfinal").hexdigest(),
        )
        with patch("edittrail.MAX_CHARS", 10):
            row["new_string"] = "large replacement"
            self.assertEqual(report(rows)["files"][0]["basis"], "replay_limit")

    def test_multiedit(self):
        rows = deepcopy(ROWS[:5])
        call = rows[3]["message"]["content"][0]
        call["name"] = "MultiEdit"
        call["input"]["edits"] = [
            dict(old_string="draft", new_string="pass"),
            dict(old_string="pass", new_string="final"),
        ]
        self.assertEqual(report(rows)["files"][0]["expected_sha256"], FILES["note-0.txt"])

    def test_external_path_and_orphans(self):
        rows = deepcopy(ROWS[:3])
        rows[1]["message"]["content"][0]["input"]["file_path"] = "../outside"
        rows[2]["message"]["content"][0]["tool_use_id"] = "other"
        result = report(rows)
        self.assertEqual(result["excluded_paths"], 1)
        self.assertEqual(result["unpaired_result_ids"], 1)
        self.assertNotIn("outside", json.dumps(result))

    def test_bad_input(self):
        for bad in ("[", "", "a"):
            self.assertRaises(ValueError, list, jsonl([bad]))
        self.assertRaises(ValueError, trace, ROWS, root="relative")
        self.assertRaises(ValueError, report, hashes={"a": "not a hash"})
        self.assertRaises(ValueError, report, [])
        self.assertRaises(ValueError, report, [{"type": "assistant"}])

    def test_summary_cli(self):
        run = subprocess.run(
            [
                sys.executable,
                str(HERE / "edittrail.py"),
                str(HERE / "example.jsonl"),
                "--root",
                "/demo",
                "--summary",
                "--strict",
                "--hashes",
                str(HERE / "example-hashes.json"),
            ],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(run.returncode, 1)
        self.assertNotIn(b".txt", run.stdout)
        self.assertEqual(json.loads(run.stdout)["snapshots"]["differs"], 1)


class SnapshotPolicy(unittest.TestCase):
    def invoke(self, rows, *args):
        return subprocess.run(
            [sys.executable, str(HERE / "edittrail.py"), "-", "--root", "/demo", *args],
            text=True,
            input="\n".join(map(json.dumps, rows)),
            capture_output=True,
            timeout=10,
        )

    def test_ambiguous_patch_is_not_verified(self):
        rows = deepcopy(ROWS[:5])
        rows[1]["message"]["content"][0]["input"]["content"] = "draft draft"
        outcome = self.invoke(
            rows, "--hashes", str(HERE / "example-hashes.json"), "--strict"
        )
        data = json.loads(outcome.stdout)
        self.assertEqual(data["files"][0]["snapshot"], "unknown")
        self.assertIn("ambiguous_patch", outcome.stdout)
        self.assertEqual(outcome.returncode, 1)
        self.assertEqual(self.invoke(rows).returncode, 0)

    def test_require_all_supplied_and_tracked_files(self):
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "hashes.json"
            args = ["--hashes", str(f), "--require-match", "--summary"]
            f.write_text(json.dumps({"note-0.txt": FILES["note-0.txt"]}))
            self.assertEqual(self.invoke(ROWS[:5], *args).returncode, 0)
            f.write_text(json.dumps({"note-0.txt": "0" * 64}))
            self.assertEqual(self.invoke(ROWS[:5], *args).returncode, 1)
            f.write_text(json.dumps(FILES))
            extra = self.invoke(ROWS[:5], *args)
            self.assertEqual(extra.returncode, 1)
            self.assertEqual(json.loads(extra.stdout)["untracked_hashes"], 1)
            f.write_text("{}")
            self.assertEqual(self.invoke(ROWS[:5], *args).returncode, 1)
            self.assertEqual(self.invoke(ROWS[:5], "--require-match").returncode, 2)
