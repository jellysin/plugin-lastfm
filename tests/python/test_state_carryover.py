"""Unit tests for the state carry-over check."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import traceback
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests" / "integration"))
import state_carryover
from smoke import SmokeFailure
from state_carryover import (
    PLUGIN_DLL,
    HttpsOnlyRedirects,
    build_parser,
    download_release,
    extract_assembly,
)


def make_zip(entries: dict[str, bytes], compression: int = zipfile.ZIP_STORED) -> bytes:
    """An in-memory zip archive holding the given members."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as bundle:
        for name, data in entries.items():
            bundle.writestr(name, data)
    return buffer.getvalue()


class ExtractAssemblyTests(unittest.TestCase):
    def test_valid_assembly_extracted(self):
        """The one plugin assembly of an archive with the right checksum is extracted."""
        content = b"assembly-payload-bytes"
        archive = make_zip({PLUGIN_DLL: content, "LICENSE": b"MIT"})
        expected_sha = hashlib.sha256(archive).hexdigest()
        with tempfile.TemporaryDirectory() as temp_dir:
            dest = Path(temp_dir)
            extracted = extract_assembly(archive, dest, expected_sha256=expected_sha)
            self.assertEqual(extracted, dest / PLUGIN_DLL)
            self.assertEqual(extracted.read_bytes(), content)

    def test_sha_mismatch_refused(self):
        """An archive whose checksum differs is refused."""
        archive = make_zip({PLUGIN_DLL: b"content"})
        with tempfile.TemporaryDirectory() as temp_dir, self.assertRaisesRegex(SmokeFailure, "SHA-256"):
            extract_assembly(archive, Path(temp_dir), expected_sha256="0" * 64)

    def test_missing_member_refused(self):
        """An archive without the plugin assembly is refused."""
        archive = make_zip({"OtherPlugin.dll": b"content"})
        expected_sha = hashlib.sha256(archive).hexdigest()
        with tempfile.TemporaryDirectory() as temp_dir, self.assertRaisesRegex(SmokeFailure, f"no single {PLUGIN_DLL}"):
            extract_assembly(archive, Path(temp_dir), expected_sha256=expected_sha)

    def test_multiple_members_refused(self):
        """An archive with more than one plugin assembly is refused."""
        archive = make_zip({PLUGIN_DLL: b"content1", f"sub/{PLUGIN_DLL}": b"content2"})
        expected_sha = hashlib.sha256(archive).hexdigest()
        with tempfile.TemporaryDirectory() as temp_dir, self.assertRaisesRegex(SmokeFailure, f"no single {PLUGIN_DLL}"):
            extract_assembly(archive, Path(temp_dir), expected_sha256=expected_sha)

    def test_oversize_archive_refused(self):
        """An archive above the size bound is refused."""
        archive = make_zip({PLUGIN_DLL: b"content"})
        expected_sha = hashlib.sha256(archive).hexdigest()
        with tempfile.TemporaryDirectory() as temp_dir, self.assertRaisesRegex(SmokeFailure, "exceeding the bound"):
            extract_assembly(archive, Path(temp_dir), expected_sha256=expected_sha, max_bytes=10)

    def test_oversize_member_refused(self):
        """An assembly above the size bound is refused."""
        content = b"x" * 2000
        archive = make_zip({PLUGIN_DLL: content}, compression=zipfile.ZIP_DEFLATED)
        expected_sha = hashlib.sha256(archive).hexdigest()
        with tempfile.TemporaryDirectory() as temp_dir, self.assertRaisesRegex(SmokeFailure, "exceeds"):
            extract_assembly(archive, Path(temp_dir), expected_sha256=expected_sha, max_bytes=500)


class ArgumentParsingTests(unittest.TestCase):
    def test_plant_drop_keys_accepted(self):
        """The drop-keys plant is a valid choice."""
        parser = build_parser()
        args = parser.parse_args(["--plugin", "plugin.dll", "--plant", "drop-keys"])
        self.assertEqual(args.plant, "drop-keys")

    def test_plant_invalid_choice_refused(self):
        """An unknown plant is refused by the parser."""
        parser = build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["--plugin", "plugin.dll", "--plant", "unknown-plant"])

    def test_previous_release_flag(self):
        """The previous-release flag is parsed."""
        parser = build_parser()
        args = parser.parse_args(["--plugin", "plugin.dll", "--previous-release"])
        self.assertTrue(args.previous_release)

    def test_report_argument(self):
        """The report path is parsed."""
        parser = build_parser()
        args = parser.parse_args(["--plugin", "plugin.dll", "--report", "report.json"])
        self.assertEqual(args.report, Path("report.json"))


class DownloadReleaseTests(unittest.TestCase):
    def test_refuses_non_https_url(self):
        """A release address without HTTPS is refused."""
        with self.assertRaisesRegex(SmokeFailure, "HTTPS"):
            download_release(url="http://insecure.invalid/plugin.zip")

    def test_refuses_redirect_off_https(self):
        """A redirect from HTTPS to any other scheme is refused."""
        handler = HttpsOnlyRedirects()
        request = urllib.request.Request("https://github.com/plugin.zip")
        for target in ("http://objects.invalid/plugin.zip", "file:///etc/passwd", "ftp://objects.invalid/plugin.zip"):
            with self.subTest(target=target), self.assertRaisesRegex(SmokeFailure, "off HTTPS"):
                handler.redirect_request(request, None, 302, "Found", {}, target)

    def test_follows_redirect_to_https(self):
        """A redirect to another HTTPS address is followed."""
        handler = HttpsOnlyRedirects()
        request = urllib.request.Request("https://github.com/plugin.zip")
        followed = handler.redirect_request(request, None, 302, "Found", {}, "https://objects.invalid/plugin.zip")
        self.assertEqual(followed.full_url, "https://objects.invalid/plugin.zip")


class WaitSettledTests(unittest.TestCase):
    RUNNING_SCAN = {"key": "RefreshLibrary", "state": "Running"}
    COMPLETED_SCAN = {
        "key": "RefreshLibrary",
        "state": "Idle",
        "lastexecutionresult": {"endtimeutc": "new", "status": "Completed"},
    }
    AUDIO_PATH = "/Items?recursive=true&includeItemTypes=Audio&limit=50"

    def setUp(self):
        self.started = self.now = 100.0
        self.request_seconds = 1.0
        self.requests = []
        self.scans = iter(())
        self.audio = iter(())
        self.audio_failure = None
        self.admin = mock.Mock(spec=state_carryover.Client)
        self.admin.request.side_effect = self.request
        self.enterContext(mock.patch.object(state_carryover.time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(mock.patch.object(state_carryover.time, "sleep", side_effect=self.advance))

    def advance(self, seconds):
        self.now += seconds

    def request(self, path, method="GET", *, expected=200, timeout=20):
        self.requests.append((path, self.now, timeout))
        self.advance(self.request_seconds)
        if path == "/ScheduledTasks":
            return [next(self.scans, self.RUNNING_SCAN)]
        if (path, method, expected) == ("/Library/Refresh", "POST", 204):
            return None
        if path == self.AUDIO_PATH:
            if self.audio_failure is not None:
                raise self.audio_failure
            return {"items": next(self.audio)}
        self.fail(f"Unexpected request: {method} {path}")

    def assert_timeouts_within_budget(self):
        deadline = self.started + state_carryover.SETTLE_SECONDS
        for path, started, timeout in self.requests:
            with self.subTest(path=path, started=started):
                expected = min(state_carryover.REQUEST_TIMEOUT_SECONDS, deadline - started)
                self.assertGreater(timeout, 0)
                self.assertAlmostEqual(timeout, expected, places=6)

    def test_waits_for_a_completed_scan_and_distinct_titles(self):
        self.scans = iter([self.RUNNING_SCAN, self.RUNNING_SCAN, self.COMPLETED_SCAN, self.COMPLETED_SCAN])
        first = {"name": "First", "artists": ["Artist"]}
        second = {"name": "Second", "artists": ["Artist"]}
        self.audio = iter([[first, first], [first, second]])

        state_carryover.wait_settled(self.admin, tracks=2)

        self.assertEqual([path for path, _, _ in self.requests], [
            "/ScheduledTasks", "/Library/Refresh", "/ScheduledTasks", "/ScheduledTasks",
            self.AUDIO_PATH, "/ScheduledTasks", self.AUDIO_PATH,
        ])

    def test_slow_requests_stop_when_the_scan_budget_expires(self):
        self.request_seconds = 19
        budget = state_carryover.SETTLE_SECONDS

        with self.assertRaisesRegex(SmokeFailure, f"The library did not settle.*within {budget} seconds") as caught:
            state_carryover.wait_settled(self.admin, tracks=2)

        self.assertIsNone(caught.exception.__cause__)
        self.assertNotIn("last request failure", str(caught.exception))
        self.assertGreaterEqual(self.now - self.started, budget)
        self.assertLessEqual(self.now - self.started, budget + 20)
        self.assert_timeouts_within_budget()

    def test_caps_request_timeouts_at_the_remaining_budget(self):
        self.request_seconds = 19
        self.scans = iter([self.RUNNING_SCAN] * 4 + [self.COMPLETED_SCAN])
        self.audio = iter([[{"name": "First", "artists": []}]])

        with self.assertRaisesRegex(SmokeFailure, "The library did not settle"):
            state_carryover.wait_settled(self.admin, tracks=1)

        self.assertEqual(self.requests[-1][0], self.AUDIO_PATH)
        deadline = self.started + state_carryover.SETTLE_SECONDS
        self.assertGreater(deadline - self.requests[0][1], state_carryover.REQUEST_TIMEOUT_SECONDS)
        self.assertLess(deadline - self.requests[-1][1], state_carryover.REQUEST_TIMEOUT_SECONDS)
        self.assert_timeouts_within_budget()

    def test_accepts_tracks_first_observed_after_the_deadline(self):
        self.request_seconds = 19
        self.scans = iter([self.RUNNING_SCAN] * 4 + [self.COMPLETED_SCAN])
        self.audio = iter([[{"name": "First", "artists": ["Artist"]}]])

        state_carryover.wait_settled(self.admin, tracks=1)

        self.assertEqual(self.requests[-1][0], self.AUDIO_PATH)
        self.assertGreater(self.now - self.started, state_carryover.SETTLE_SECONDS)
        self.assert_timeouts_within_budget()

    def test_request_failures_follow_the_settle_deadline(self):
        """Keep a request failure intact before the deadline and chain it afterward."""
        for after_deadline in (False, True):
            for detail in (
                "returned HTTP 503; expected (200,)",
                "failed with ValueError",
                "failed with UnicodeEncodeError",
                "failed with OverflowError",
            ):
                error = SmokeFailure(f"GET /Items {detail}.")
                with self.subTest(detail=detail, after_deadline=after_deadline):
                    self.assert_audio_failure(error, after_deadline=after_deadline, chained=after_deadline)

    def test_settle_reports_redacted_client_failure_after_deadline(self):
        """Let a real request fail at the opener after its settle budget expires."""
        origin = "https://jellyfin.invalid"
        client = state_carryover.Client(origin)

        def fail_request(request, *, timeout):
            """Advance the clock and plant an error containing the request URL."""
            self.advance(state_carryover.SETTLE_SECONDS + 1)
            raise urllib.error.URLError(request.full_url)

        with mock.patch.object(urllib.request, "urlopen", side_effect=fail_request) as opener, \
                self.assertRaises(SmokeFailure) as caught:
            state_carryover.wait_settled(client, tracks=1)

        opener.assert_called_once()
        self.assertGreater(self.now - self.started, state_carryover.SETTLE_SECONDS)
        failure = caught.exception
        cause = failure.__cause__
        self.assertIsInstance(cause, SmokeFailure)
        self.assertEqual(str(cause), "GET /ScheduledTasks failed with URLError.")
        self.assertTrue(str(failure).endswith(f"; last request failure: {cause}"))
        self.assertNotIn(origin, "".join(traceback.format_exception(failure)))

    def test_programming_errors_escape_after_the_deadline(self):
        """Keep errors outside the request boundary visible after settling runs out of time."""
        for error in (KeyError("items"), TypeError("wrong shape"), AttributeError("get"), OSError("outside the client")):
            with self.subTest(error=type(error).__name__):
                self.assert_audio_failure(error, after_deadline=True, chained=False)

    def assert_audio_failure(self, error, *, after_deadline, chained):
        """Raise from the audio request and verify its timing, timeout and observed error."""
        self.now = self.started
        self.requests.clear()
        self.request_seconds = 19 if after_deadline else 1
        running_scans = 4 if after_deadline else 1
        self.scans = iter([self.RUNNING_SCAN] * running_scans + [self.COMPLETED_SCAN])
        self.audio_failure = error

        if chained:
            with self.assertRaisesRegex(SmokeFailure, "The library did not settle") as caught:
                state_carryover.wait_settled(self.admin, tracks=1)
            self.assertIs(caught.exception.__cause__, error)
            self.assertTrue(str(caught.exception).endswith(f"; last request failure: {error}"))
        else:
            with self.assertRaises(type(error)) as caught:
                state_carryover.wait_settled(self.admin, tracks=1)
            self.assertIs(caught.exception, error)
        self.assertEqual(self.requests[-1][0], self.AUDIO_PATH)
        if after_deadline:
            self.assertGreater(self.now - self.started, state_carryover.SETTLE_SECONDS)
        else:
            self.assertLess(self.now - self.started, state_carryover.SETTLE_SECONDS)
        self.assert_timeouts_within_budget()


class ExitStatusTests(unittest.TestCase):
    def test_request_failure_is_written_to_the_report(self):
        """Record an unreadable response and let a request construction error escape."""
        body = None

        def request(*_args, **_kwargs):
            """Issue a request through the planted response."""
            state_carryover.Client("https://jellyfin.invalid").request("/Items", body=body)

        response = mock.MagicMock()
        response.read.side_effect = OverflowError("synthetic chunk failure")
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(state_carryover, "run", side_effect=request), \
                mock.patch.object(urllib.request, "urlopen", return_value=response), \
                contextlib.redirect_stderr(io.StringIO()):
            plugin = Path(directory) / "plugin.dll"
            plugin.write_bytes(b"dll")
            report = Path(directory) / "report.json"
            args = ["--plugin", str(plugin), "--report", str(report)]
            self.assertEqual(state_carryover.main(args), 1)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["failure"], "GET /Items failed with OverflowError.")
            body = object()
            with self.assertRaises(TypeError):
                state_carryover.main(args)

    def test_failure_after_pass_flag_exits_one(self):
        """A failure after a step recorded a pass still exits with status 1."""
        def passes_then_fails(*_args, report, **_kwargs):
            """Records a pass, then fails, as a run that breaks late would."""
            report["passed"] = True
            raise SmokeFailure("Some carry-over resources could not be removed: ['volume'].")

        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(state_carryover, "run", side_effect=passes_then_fails), \
                contextlib.redirect_stderr(io.StringIO()):
            plugin = Path(directory) / "plugin.dll"
            plugin.write_bytes(b"dll")
            self.assertEqual(state_carryover.main(["--plugin", str(plugin)]), 1)

    def test_pass_exits_zero(self):
        """A run that passes exits with status 0."""
        def passes(*_args, report, **_kwargs):
            """Records a pass."""
            report["passed"] = True

        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(state_carryover, "run", side_effect=passes), \
                contextlib.redirect_stdout(io.StringIO()):
            plugin = Path(directory) / "plugin.dll"
            plugin.write_bytes(b"dll")
            self.assertEqual(state_carryover.main(["--plugin", str(plugin)]), 0)


if __name__ == "__main__":
    unittest.main()
