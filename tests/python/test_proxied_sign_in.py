"""A browser half that ended without a result is a failed run, not a crash, and an older result does not stand in for it."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _entry in (ROOT / "tests" / "integration", ROOT / "tools"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))
from proxied_sign_in import SmokeFailure, proxy_writes, read_results  # noqa: E402 - imported after the sys.path setup above

RESULTS = [{"name": "a scenario", "passed": False, "detail": "refused"}]


class ReadResultsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "result.json"

    def read(self, status):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            return read_results(self.path, status), said.getvalue()

    def test_a_written_result_is_read_whether_the_scenarios_passed_or_not(self):
        self.path.write_text(json.dumps(RESULTS), encoding="utf-8")
        for status in (0, 1):
            with self.subTest(status):
                self.assertEqual((RESULTS, ""), self.read(status))

    def test_no_result_is_named_as_a_failure(self):
        # Node ends with status 1 on an error of its own, the same status as a failed scenario.
        for status in (0, 1, 13):
            with self.subTest(status):
                results, said = self.read(status)
                self.assertEqual([], results)
                self.assertEqual(f"FAIL: the browser half ended with status {status} and left no result.\n", said)

    def test_a_result_beside_another_status_is_not_read(self):
        self.path.write_text(json.dumps(RESULTS), encoding="utf-8")
        results, said = self.read(134)
        self.assertEqual([], results)
        self.assertIn("status 134", said)

    def test_a_non_object_result_entry_is_named_as_a_failure(self):
        self.path.write_text(json.dumps(["not-an-object"]), encoding="utf-8")
        results, said = self.read(0)
        self.assertEqual([], results)
        self.assertEqual("FAIL: the browser half wrote a malformed result.\n", said)


class ProxyWritesTests(unittest.TestCase):
    def test_keeps_only_plugin_writes_and_formats_lines(self):
        seen = [
            {"method": "GET", "path": "/JellySin/Lastfm/Me/Favourites", "status": 200},
            {"method": "POST", "path": "/Users/AuthenticateByName", "status": 200},
            {"method": "PUT", "path": "/JellySin/Lastfm/Me/Favourites", "status": 204},
        ]
        writes, lines = proxy_writes(seen)
        self.assertEqual([seen[2]], writes)
        self.assertEqual(["through the proxy: PUT /JellySin/Lastfm/Me/Favourites -> 204"], lines)

    def test_refuses_a_non_object_proxy_entry(self):
        with self.assertRaisesRegex(SmokeFailure, "Recorded proxy request entry must be a JSON object"):
            proxy_writes(["not-an-object"])


if __name__ == "__main__":
    unittest.main()
