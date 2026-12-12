"""Exercise the compound example, including fail-closed paths."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from walkthrough import scenario


class JournalWalkthrough(unittest.TestCase):
    def test_only_missing_reply_is_reattached(self):
        result = scenario()
        self.assertEqual(result["recovered"], 1)
        self.assertEqual(result["reconciliation"], [
            {"id": "x", "state": "restorable"},
            {"id": "y", "state": "match"},
        ])
        self.assertEqual(result["window_messages"], 5)
        self.assertLessEqual(result["window_bytes"], 1000)
        self.assertLessEqual(result["preview_content_bytes"], 300)
        self.assertEqual(result["bad_event"], 2)

    def test_preflight_stops(self):
        stops = scenario()["stopped"]
        self.assertEqual(set(stops), {"missing", "unrecorded", "conflict"})
        for case, call in [("missing", "x"), ("unrecorded", "y"), ("conflict", "y")]:
            self.assertIn({"state": case, "id": call}, stops[case])

    def test_cli_omits_raw_payload_and_leaves_no_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(__file__).resolve().with_name("walkthrough.py")
            result = subprocess.check_output(
                [sys.executable, "-B", str(script), "--json"], cwd=tmp, text=True
            )
            self.assertEqual(json.loads(result), scenario())
            self.assertNotIn("125 JPY", result)
            self.assertNotIn("Tokyo", result)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
