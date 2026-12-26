"""A server run names one pinned image, proves which release answered and removes what it started."""

import argparse
import contextlib
import copy
import http.client
import http.server
import importlib
import io
import json
import re
import runpy
import sys
import tempfile
import threading
import traceback
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import ANY, MagicMock, Mock, patch

from tools import smoke
from tools.smoke import DEFAULT_SERVER, IMAGES, SmokeFailure, add_server_options, chosen_image, remove_container, require_release

DIGEST = "@sha256:" + "a" * 64
UPDATES = json.loads((Path(__file__).resolve().parents[2] / "renovate.json").read_text(encoding="utf-8"))
RELEASE = re.compile(r"(\d+)\.(\d+)")


def held(rules, name):
    """Tell whether exactly one update rule keeps the server of that name at the release it is named after."""
    patterns = [rule.get("allowedVersions", "") for rule in rules if rule.get("matchDepTypes") == [name]]
    if len(patterns) != 1 or len(patterns[0]) < 3 or not patterns[0].startswith("/") or not patterns[0].endswith("/"):
        return False
    allowed = re.compile(patterns[0][1:-1])
    major, minor = (int(part) for part in RELEASE.fullmatch(name).groups())
    others = (f"{major}.{minor + 1}", f"{major}.{minor}0.0", f"{major + 1}.{minor}.0")
    return all(allowed.search(version) for version in (name, name + ".3")) and not any(allowed.search(version) for version in others)


def pin_drift(images, updates):
    """Return every pinned server the update bot does not read or could move off the release it is named after."""
    (manager,) = [entry for entry in updates["customManagers"] if entry["managerFilePatterns"] == ["/^tools/smoke\\.py$/"]]
    read = re.compile(manager["matchStrings"][0].replace("(?<", "(?P<"))
    wrong = []
    for name, image in images.items():
        entry = read.fullmatch(json.dumps(name) + ": " + json.dumps(image))
        if entry is None or entry["depType"] != name:
            wrong.append(f"{name}: not read by the update bot")
        if not RELEASE.fullmatch(name):
            continue
        if smoke.IMAGE_TAG.fullmatch(image).group(1) != name:
            wrong.append(f"{name}: the image names another release")
        if not held(updates["packageRules"], name):
            wrong.append(f"{name}: no single update rule holds it at its release")
    return wrong


def changed(rule=None, manager=None, target="12.4", updates=None):
    """Return the update configuration with the target release rule or the server pattern replaced."""
    base = copy.deepcopy(updates if updates is not None else UPDATES)
    if manager:
        base["customManagers"][1]["matchStrings"] = [base["customManagers"][1]["matchStrings"][0].replace(*manager)]
    if rule is not None:
        base["packageRules"] = [entry for entry in base["packageRules"] if entry.get("matchDepTypes") != [target]] + rule
    return base


def chosen(*arguments):
    parser = argparse.ArgumentParser()
    add_server_options(parser)
    with contextlib.redirect_stderr(io.StringIO()):
        return chosen_image(parser, parser.parse_args(arguments))


def removed(outcomes):
    """Run the removal against planted Docker results; return (removed, attempts, pauses)."""
    planted = iter(outcomes)

    def fake_docker(*arguments, **_):
        if next(planted):
            raise SmokeFailure("Docker rm failed (exit 1).")
        return ""

    with patch.object(smoke, "docker", side_effect=fake_docker) as docker, patch.object(smoke.time, "sleep") as sleep:
        return remove_container("jellysin-smoke-fixture"), docker.call_count, sleep.call_count


class AnswerTests(unittest.TestCase):
    def test_keys_are_lowered_at_every_depth_and_values_kept(self):
        answer = {"Items": [{"Name": "A", "UserData": {"IsFavorite": True}}, ["Nested", {"Key": None}]], "Total": 2}
        self.assertEqual({"items": [{"name": "A", "userdata": {"isfavorite": True}}, ["Nested", {"key": None}]], "total": 2},
                         smoke.lower_keys(answer))
        self.assertEqual("Plain", smoke.lower_keys("Plain"))

    def test_own_entries_are_found_at_any_depth_in_document_order(self):
        answer = {"name": "Last.fm", "options": [{"name": "Other"}, {"name": "JellySin A", "inner": [{"name": "jellysin b"}]}],
                  "after": {"name": "LAST.FM C"}}
        self.assertEqual(["Last.fm", "JellySin A", "jellysin b", "LAST.FM C"], smoke.own_entries(answer))
        self.assertEqual([], smoke.own_entries([{"name": 3}, "jellysin", None]))

    def test_own_entries_stop_at_the_bound(self):
        with patch.object(smoke, "MAX_RESPONSE", 3), self.assertRaises(SmokeFailure):
            smoke.own_entries([[1], [2], [3]])

    def test_a_request_waits_as_long_as_its_caller_asks(self):
        seen = []

        def opened(request, timeout):
            seen.append(timeout)
            raise OSError("planted")

        client = smoke.Client("http://127.0.0.1:9")
        with patch.object(smoke.urllib.request, "urlopen", opened):
            for timeout in ((), (600,)):
                with self.assertRaises(SmokeFailure):
                    client.request("/System/Info", *(("GET", None, 200, None, False) + timeout))
        self.assertEqual([20, 600], seen)

    def test_refuses_a_request_whose_scheme_is_not_http_or_https(self):
        """A request whose server address is not http or https is refused without opening a connection."""
        client = smoke.Client("file:///etc")
        with patch.object(smoke.urllib.request, "urlopen") as mock_urlopen:
            with self.assertRaises(SmokeFailure):
                client.request("/System/Info")
            mock_urlopen.assert_not_called()


class RequestFailureTests(unittest.TestCase):
    ORIGIN = "https://jellyfin.invalid"
    PATH = "/Auth/Keys/synthetic-key?token=synthetic-query"
    AUTHENTICATED_URL = ORIGIN + PATH
    EXPECTED_MESSAGE = "GET /Auth/Keys/[redacted] failed with {}."

    def setUp(self):
        """Use a fake response and require every request to use the patched opener."""
        self.client = smoke.Client(self.ORIGIN, token="synthetic-auth")  # noqa: S106 - synthetic test token
        self.response = MagicMock(status=200, headers={"Content-Type": "application/json"})
        self.response.read.return_value = b'{"Name":"fixture"}'
        self.urlopen = self.enterContext(patch.object(smoke.urllib.request, "urlopen", return_value=self.response))

    def assert_redacted_failure(self, error_type):
        """Verify the failure message and rendered traceback omit the secret-bearing context."""
        try:
            self.client.request(self.PATH)
        except SmokeFailure as failure:
            self.assertEqual(str(failure), self.EXPECTED_MESSAGE.format(error_type.__name__))
            rendered = "".join(traceback.format_exception(failure))
            for secret in (self.ORIGIN, "synthetic-key", "synthetic-query", "synthetic-auth"):
                self.assertNotIn(secret, rendered)
            self.assertIsNone(failure.__cause__)
            self.assertTrue(failure.__suppress_context__)
        else:
            self.fail(f"Expected a redacted {error_type.__name__} failure")

    def test_bad_redirect_url_is_redacted(self):
        """Handle a malformed redirect rejected while urllib opens the request."""
        self.urlopen.side_effect = ValueError(self.AUTHENTICATED_URL)
        self.assert_redacted_failure(ValueError)

    def test_redirect_hostname_idna_error_is_redacted(self):
        """Handle a redirect whose host cannot be IDNA encoded."""
        self.urlopen.side_effect = UnicodeEncodeError("idna", self.AUTHENTICATED_URL, 0, 1, "invalid label")
        self.assert_redacted_failure(UnicodeEncodeError)

    def test_chunk_length_overflow_is_redacted(self):
        """Handle an overflow while reading a chunked response."""
        self.response.read.side_effect = OverflowError(self.AUTHENTICATED_URL)
        self.assert_redacted_failure(OverflowError)

    def test_json_integer_digit_limit_is_redacted(self):
        """Decode an integer outside Python's digit limit and within the response size bound."""
        self.addCleanup(sys.set_int_max_str_digits, sys.get_int_max_str_digits())
        limit = sys.int_info.str_digits_check_threshold
        sys.set_int_max_str_digits(limit)
        self.response.read.return_value = b"1" * (limit + 1)
        self.assertLess(len(self.response.read.return_value), smoke.MAX_RESPONSE)
        self.assert_redacted_failure(ValueError)

    def test_read_and_response_close_failures_are_redacted(self):
        """Cover I/O from the body and from closing the response."""
        self.response.read.side_effect = http.client.IncompleteRead(self.AUTHENTICATED_URL.encode())
        self.assert_redacted_failure(http.client.IncompleteRead)
        self.response.read.side_effect = None
        self.response.__exit__.side_effect = OSError(self.AUTHENTICATED_URL)
        self.assert_redacted_failure(OSError)

    def test_json_and_key_normalization_failures_are_redacted(self):
        """Cover parsing, Unicode decoding and key normalization."""
        for payload, error_type in ((b"{", json.JSONDecodeError), (b'"\xff"', UnicodeDecodeError)):
            with self.subTest(error_type=error_type):
                self.response.read.return_value = payload
                self.assert_redacted_failure(error_type)
        self.response.read.return_value = b"{}"
        with patch.object(smoke, "lower_keys", side_effect=RecursionError(self.AUTHENTICATED_URL)):
            self.assert_redacted_failure(RecursionError)

    def test_body_serialization_error_escapes_before_open(self):
        """Keep a programming error during request construction visible."""
        with self.assertRaises(TypeError):
            self.client.request(self.PATH, method="POST", body=object())
        self.urlopen.assert_not_called()

    def test_process_control_exceptions_escape_unchanged(self):
        """Allow interruption and process exit to propagate even during the send."""
        for error in (KeyboardInterrupt(), SystemExit(2)):
            with self.subTest(error=type(error)), self.assertRaises(type(error)) as caught:
                self.urlopen.side_effect = error
                self.client.request(self.PATH)
            self.assertIs(caught.exception, error)

    def test_successful_response_is_lowercased(self):
        """Successful sends still decode JSON and normalize keys."""
        self.assertEqual(self.client.request(self.PATH), {"name": "fixture"})

    def test_empty_method_decodes_expected_response(self):
        self.assertEqual(self.client.request(self.PATH, method=""), {"name": "fixture"})

    def test_empty_method_reports_unexpected_status(self):
        self.response.status = 503
        with self.assertRaisesRegex(SmokeFailure, r"^ /Auth/Keys/\[redacted\] returned HTTP 503;"):
            self.client.request(self.PATH, method="")

    def test_expected_http_error_is_treated_as_a_response(self):
        """Keep the HTTPError body available for an expected status and redact an unexpected one."""
        for expected in (404, 200):
            self.urlopen.side_effect = smoke.urllib.error.HTTPError(
                self.AUTHENTICATED_URL, 404, self.AUTHENTICATED_URL, {"Content-Type": "text/plain"}, io.BytesIO(b"missing"),
            )
            if expected == 404:
                self.assertEqual(self.client.request(self.PATH, expected=expected, raw=True),
                                 (b"missing", {"content-type": "text/plain"}, 404))
            else:
                with self.assertRaisesRegex(SmokeFailure, r"^GET /Auth/Keys/\[redacted\] returned HTTP 404;"):
                    self.client.request(self.PATH, expected=expected, raw=True)

    def test_response_size_bound_remains_a_smoke_failure(self):
        """Preserve the size diagnostic and accept a body exactly at the bound."""
        self.response.read.return_value = b"{}"
        with patch.object(smoke, "MAX_RESPONSE", 1), self.assertRaisesRegex(SmokeFailure, "response exceeded"):
            self.client.request(self.PATH)
        with patch.object(smoke, "MAX_RESPONSE", 2):
            self.assertEqual(self.client.request(self.PATH), {})


class BestEffortTests(unittest.TestCase):
    def test_broken_stderr_does_not_escape(self):
        """An unwritable diagnostic stream leaves the evidence failure suppressed."""
        step = Mock(side_effect=OSError("synthetic evidence detail"))
        stderr = Mock()
        stderr.write.side_effect = BrokenPipeError
        with contextlib.redirect_stderr(stderr):
            self.assertIsNone(smoke.best_effort(step, "evidence collection"))
        step.assert_called_once_with()
        stderr.write.assert_called_once()

    def test_stderr_receives_only_the_exception_type(self):
        """Write one line and keep the planted secret out of the diagnostic."""
        step = Mock(side_effect=OSError("planted-secret-value"))
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            smoke.best_effort(step, "evidence collection")
        self.assertEqual(stderr.getvalue(), "evidence collection failed: OSError\n")

    def test_keyboard_interrupt_from_evidence_propagates(self):
        """Process-control exceptions from the evidence step still reach the caller."""
        step = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            smoke.best_effort(step, "evidence collection")


class RequestFailureHandlerTests(unittest.TestCase):
    MESSAGE = "GET /System/Info/Public failed with OverflowError."

    def setUp(self):
        """Plant a read failure and isolate CLI paths, host, log and output fixtures."""
        root = Path(__file__).resolve().parents[2]
        self.enterContext(patch.object(sys, "path", [str(root / "tools"), str(root / "tests/integration"), *sys.path]))
        self.client_module = importlib.import_module("smoke")
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plugin = self.directory / "JellySin.Plugin.Lastfm.dll"
        self.plugin.write_bytes(b"fixture")
        self.report = self.directory / "report.json"
        self.host = Mock(origin=RequestFailureTests.ORIGIN, started=True, fixture_directory=self.directory)
        self.host.start.side_effect = self.request
        self.body = None
        self.response = MagicMock(status=200, headers={})
        self.response.read.side_effect = OverflowError("synthetic response failure")
        self.enterContext(patch.object(smoke.urllib.request, "urlopen", return_value=self.response))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def request(self, *_args, **_kwargs):
        """Issue a real smoke request through the fake HTTP response."""
        return self.client_module.Client(self.host.origin).request("/System/Info/Public", body=self.body)

    def assert_programming_error_escapes(self, invoke):
        """Make the request body unserializable and verify the handler leaves that error visible."""
        with patch.object(self, "body", object()), self.assertRaises(TypeError):
            invoke()

    def patch_main(self, name, argv, **replacements):
        """Use the CLI arguments and selected fake collaborators of an imported main."""
        module = importlib.import_module(name)
        self.enterContext(patch.object(sys, "argv", [name, *map(str, argv)]))
        for attribute, replacement in replacements.items():
            self.enterContext(patch.object(module, attribute, replacement))
        return module.main

    def test_catalog_install_main_records_request_failure(self):
        """The catalog install writes its failure report even when the response cannot be read."""
        finish = Mock()
        main = self.patch_main("catalog_install", ("--version", "0.5.0.0", "--report", self.report),
                               DockerHost=Mock(return_value=self.host), run=self.request, finish=finish)
        self.assertEqual(main(), 1)
        self.assertEqual(finish.call_args.args[-1]["failure"], self.MESSAGE)
        self.assert_programming_error_escapes(main)

    def test_catalog_canary_main_records_request_failure(self):
        """The canary install records the redacted failure and runs its finalizer."""
        finish = Mock()
        main = self.patch_main("catalog_over_canary", ("--canary", self.plugin, "--release", self.plugin, "--report", self.report),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(), Repository=Mock(),
                               write_repository=Mock(), server_arguments=Mock(return_value=()),
                               place_canary=Mock(), run=self.request, finish=finish)
        self.assertEqual(main(), 1)
        self.assertEqual(finish.call_args.args[-1]["failure"], self.MESSAGE)
        self.assert_programming_error_escapes(main)

    def test_catalog_restart_retries_read_failure(self):
        """Retry sign-in after a response read failure and propagate a construction failure."""
        catalog = importlib.import_module("catalog_over_canary")
        self.response.read.side_effect = [OverflowError("bad chunk"), b'{"AccessToken":"fixture","User":{}}']
        with patch.object(catalog, "docker"), patch.object(catalog.time, "sleep") as sleep:
            client = catalog.restart(self.host, "fixture-password")
            sleep.assert_called_once_with(1)
            self.assertEqual(client.token, "fixture")
            with patch.object(catalog, "signed_in", self.request):
                self.assert_programming_error_escapes(lambda: catalog.restart(self.host, "fixture-password"))
            sleep.assert_called_once_with(1)

    def test_wait_ready_retries_read_failure(self):
        """Readiness retries a malformed response within its existing timeout."""
        self.response.read.side_effect = [OverflowError("bad chunk"), b"{}", b"{}"]
        client = self.client_module.Client(self.host.origin)
        with patch.object(smoke.time, "sleep") as sleep:
            self.client_module.wait_ready(client)
            sleep.assert_called_once_with(0.5)
            with patch.object(client, "request", self.request):
                self.assert_programming_error_escapes(lambda: self.client_module.wait_ready(client))
            sleep.assert_called_once_with(0.5)

    def test_wait_ready_reports_only_the_safe_detail_of_the_last_failure(self):
        """Report the final failure and keep raw transport details out of the traceback."""
        url = RequestFailureTests.AUTHENTICATED_URL
        cases = (
            (self.client_module.SmokeFailure(self.MESSAGE), self.MESSAGE),
            (urllib.error.URLError(url), "URLError"),
            (TimeoutError(url), "TimeoutError"),
            (ConnectionError(url), "ConnectionError"),
        )
        for last, detail in cases:
            client = Mock()
            client.request.side_effect = [self.client_module.SmokeFailure("First readiness failure."), last]
            with self.subTest(detail=detail):
                with patch.object(smoke.time, "monotonic", side_effect=[0, 0, 1, 180]), \
                        patch.object(smoke.time, "sleep") as sleep, \
                        self.assertRaises(self.client_module.SmokeFailure) as caught:
                    self.client_module.wait_ready(client)

                self.assertEqual(str(caught.exception), f"Jellyfin did not become ready within 180 seconds; last failure: {detail}")
                self.assertIsNone(caught.exception.__cause__)
                self.assertTrue(caught.exception.__suppress_context__)
                self.assertNotIn(url, "".join(traceback.format_exception(caught.exception)))
                self.assertEqual(client.request.call_count, 2)
                self.assertEqual(sleep.call_count, 2)

    def test_page_listener_flows_continue_after_request_failure(self):
        """An unreadable response fails its flow while subsequent flows still execute."""
        page = importlib.import_module("page_check")
        state = {"listener": {"name": "Fixture", "password": "synthetic-password"}}  # noqa: S105 - synthetic fixture
        with patch.object(page.Client, "authenticate"), patch.object(page, "playback_flow", self.request), \
                patch.object(page, "history_flow") as history, patch.object(page, "favourite_flow") as favourite:
            self.assertFalse(page.listener_flows(self.host.origin, Mock(), state))
            self.assertIn(self.MESSAGE, self.output.getvalue())
            self.assert_programming_error_escapes(lambda: page.listener_flows(self.host.origin, Mock(), state))
            history.assert_called_once()
            favourite.assert_called_once()

    def test_page_main_handles_request_failure(self):
        """The page check exits with its redacted failure message."""
        main = self.patch_main("page_check", ("--plugin", self.plugin, "--evidence", self.directory), run=self.request)
        self.assertEqual(main(), 1)
        self.assertIn(f"FAIL: {self.MESSAGE}", self.errors.getvalue())
        self.assert_programming_error_escapes(main)

    def test_removal_main_records_request_failure(self):
        """The removal check writes its failure and cleans up its fake host."""
        self.host.started = False
        main = self.patch_main("removal_leftovers", ("--build", self.plugin, "--report", self.report),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(),
                               server_arguments=Mock(return_value=()), run=self.request)
        self.assertEqual(main(), 1)
        self.assertEqual(json.loads(self.report.read_text(encoding="utf-8"))["failure"], self.MESSAGE)
        self.host.cleanup.assert_called_once()
        self.assert_programming_error_escapes(main)

    def test_settings_main_handles_request_failure(self):
        """The settings check reports a redacted read failure and returns status one."""
        main = self.patch_main("settings_entry", ("--plugin", self.plugin, "--evidence", self.directory), run=self.request)
        self.assertEqual(main(), 1)
        self.assertIn(f"FAIL: {self.MESSAGE}", self.errors.getvalue())
        self.assert_programming_error_escapes(main)

    def test_smoke_main_handles_request_failure(self):
        """The smoke CLI reports an unreadable response and does its normal cleanup."""
        main = self.patch_main("smoke", (), DockerHost=Mock(return_value=self.host),
                               arguments=Mock(return_value=argparse.Namespace(cleanup_state=None, plugin=self.plugin,
                                              image="fixture", published_address="", expect_app_configured=False)))
        self.assertEqual(main(), 1)
        self.assertIn(f"Smoke failed: {self.MESSAGE}", self.output.getvalue())
        self.host.cleanup.assert_called_once()
        self.assert_programming_error_escapes(main)

    def patch_script(self, name, arguments, *, isolated=False):
        """Run the actual script entry point with a fake host and stand-in."""
        module = importlib.import_module(name)
        page = importlib.import_module("page_check")
        source = Path(module.__file__)
        target = source
        if isolated:
            target = self.directory / "tests/integration" / source.name
            target.parent.mkdir(parents=True)
            target.write_bytes(source.read_bytes())
        self.enterContext(patch.object(sys, "argv", [name, *map(str, arguments)]))
        self.enterContext(patch.object(self.client_module, "DockerHost", return_value=self.host))
        stand_in = Mock(directory=self.directory)
        self.enterContext(patch.object(page, "StandInContainer", return_value=stand_in))
        return lambda: runpy.run_path(str(target), run_name="__main__"), stand_in

    def test_proxied_sign_in_cli_handles_request_failure(self):
        """The CLI reports the normalized failure and exits with status one."""
        script, _ = self.patch_script("proxied_sign_in", ("--plugin", self.plugin, "--report", self.directory))
        with self.assertRaises(SystemExit) as caught:
            script()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn(f"FAIL: {self.MESSAGE}", self.errors.getvalue())
        self.assert_programming_error_escapes(script)

    def test_favourites_load_cli_handles_request_failure(self):
        """The favourites load CLI reports the redacted error from the fake host startup."""
        library = importlib.import_module("library_load")
        script, _ = self.patch_script("favourites_load", ("--plugin", self.plugin, "--report", self.report))
        with patch.object(library, "fixtures"), self.assertRaises(SystemExit) as caught:
            script()
        self.assertEqual(caught.exception.code, self.MESSAGE)
        with patch.object(library, "fixtures"):
            self.assert_programming_error_escapes(script)

    def test_library_load_main_keeps_evidence_for_request_failure(self):
        """The inner load handler keeps evidence and then re-raises the normalized failure."""
        keep = Mock()
        main = self.patch_main("library_load", ("--plugin", self.plugin, "--report", self.report),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(), keep=keep, exercise=self.request)
        with self.assertRaisesRegex(self.client_module.SmokeFailure, re.escape(self.MESSAGE)):
            main()
        self.assert_programming_error_escapes(main)
        keep.assert_called_once_with(self.host, ANY, self.report)

    def test_library_load_preserves_request_failure_when_evidence_collection_fails(self):
        """A failure keeping the evidence emits its type and preserves the original error."""
        failure = self.client_module.SmokeFailure(self.MESSAGE)
        keep = Mock(side_effect=OSError("synthetic evidence detail"))
        main = self.patch_main("library_load", ("--plugin", self.plugin, "--report", self.report),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(),
                               keep=keep, exercise=Mock(side_effect=failure))
        with self.assertRaises(self.client_module.SmokeFailure) as caught:
            main()
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.errors.getvalue(), "evidence collection failed: OSError\n")
        keep.assert_called_once_with(self.host, ANY, self.report)
        self.host.cleanup.assert_called_once()

    def test_library_load_cli_handles_request_failure(self):
        """The outer load handler exits with the redacted failure message."""
        script, stand_in = self.patch_script("library_load", ("--plugin", self.plugin, "--report", self.report))
        stand_in.start.side_effect = self.request
        with self.assertRaises(SystemExit) as caught:
            script()
        self.assertEqual(caught.exception.code, self.MESSAGE)
        self.assert_programming_error_escapes(script)

    def test_library_load_preserves_request_failure_when_evidence_and_stderr_fail(self):
        """The caller receives the same smoke failure when collection and reporting fail."""
        failure = self.client_module.SmokeFailure(self.MESSAGE)
        keep = Mock(side_effect=OSError("synthetic evidence detail"))
        main = self.patch_main("library_load", ("--plugin", self.plugin, "--report", self.report),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(),
                               keep=keep, exercise=Mock(side_effect=failure))
        stderr = Mock()
        stderr.write.side_effect = BrokenPipeError
        with contextlib.redirect_stderr(stderr), self.assertRaises(self.client_module.SmokeFailure) as caught:
            main()
        self.assertIs(caught.exception, failure)
        keep.assert_called_once_with(self.host, ANY, self.report)
        stderr.write.assert_called_once()

    def test_native_userdata_captures_host_log_for_request_failure(self):
        """The userdata main saves evidence for a failed startup request and still cleans up."""
        main = self.patch_main("native_userdata", ("--plugin", self.plugin, "--probe", self.plugin),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(), ROOT=self.directory,
                               docker=Mock(return_value="fixture log"), run=self.request)
        log = self.directory / "build/native-probe-host.log"
        with self.assertRaisesRegex(self.client_module.SmokeFailure, re.escape(self.MESSAGE)):
            main()
        self.assertEqual(log.read_text(encoding="utf-8"), "fixture log")
        self.host.cleanup.assert_called_once()
        log.unlink()
        self.assert_programming_error_escapes(main)
        self.assertFalse(log.exists())

    def test_native_userdata_preserves_request_failure_when_evidence_collection_fails(self):
        """A failure writing the host log emits its type and preserves the original error."""
        failure = self.client_module.SmokeFailure(self.MESSAGE)
        main = self.patch_main("native_userdata", ("--plugin", self.plugin, "--probe", self.plugin),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(), ROOT=self.directory,
                               docker=Mock(return_value="fixture log"), run=Mock(side_effect=failure))
        evidence_error = PermissionError("synthetic evidence detail")
        with patch.object(Path, "write_text", side_effect=evidence_error) as write, \
                self.assertRaises(self.client_module.SmokeFailure) as caught:
            main()
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.errors.getvalue(), "evidence collection failed: PermissionError\n")
        write.assert_called_once_with("fixture log", encoding="utf-8")
        self.host.cleanup.assert_called_once()

    def test_native_userdata_cli_handles_request_failure(self):
        """The CLI handles a fake startup failure before any userdata operation begins."""
        native_library = importlib.import_module("native_library")
        script, _ = self.patch_script("native_userdata", ("--plugin", self.plugin, "--probe", self.plugin), isolated=True)
        self.enterContext(patch.object(self.client_module, "fixture_music"))
        self.enterContext(patch.object(native_library, "match_fixtures"))
        self.enterContext(patch.object(self.client_module, "docker", return_value="fixture log"))
        with self.assertRaises(SystemExit) as caught:
            script()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn(f"Native userdata probe failed: {self.MESSAGE}", self.errors.getvalue())
        self.assert_programming_error_escapes(script)

    def test_native_userdata_preserves_request_failure_when_evidence_and_stderr_fail(self):
        """The caller receives the same smoke failure when the log and stderr writes fail."""
        failure = self.client_module.SmokeFailure(self.MESSAGE)
        main = self.patch_main("native_userdata", ("--plugin", self.plugin, "--probe", self.plugin),
                               DockerHost=Mock(return_value=self.host), StandInContainer=Mock(), ROOT=self.directory,
                               docker=Mock(return_value="fixture log"), run=Mock(side_effect=failure))
        stderr = Mock()
        stderr.write.side_effect = BrokenPipeError
        with (
            patch.object(Path, "write_text", side_effect=PermissionError) as write,
            contextlib.redirect_stderr(stderr),
            self.assertRaises(self.client_module.SmokeFailure) as caught,
        ):
            main()
        self.assertIs(caught.exception, failure)
        write.assert_called_once_with("fixture log", encoding="utf-8")
        stderr.write.assert_called_once()


class ServerChoiceTests(unittest.TestCase):
    def test_every_pinned_server_carries_a_release_and_a_digest(self):
        self.assertEqual(["floor", "newest"], sorted(IMAGES))
        for image in IMAGES.values():
            self.assertIsNotNone(smoke.IMAGE_TAG.fullmatch(image), image)

    def test_update_bot_reads_every_pin_and_holds_a_release_named_one(self):
        self.assertEqual([], pin_drift(IMAGES, UPDATES))

    def test_pin_the_update_bot_could_lose_or_move_is_named(self):
        planted = []
        release = "12.5"
        escaped = release.replace(".", r"\.")
        narrow = {"matchDepTypes": [release], "allowedVersions": f"/^{escaped}(?:\\.|$)/"}
        unheld = f"{release}: no single update rule holds it at its release"
        with_release = IMAGES | {release: f"jellyfin/jellyfin:{release}" + DIGEST}
        held_updates = copy.deepcopy(UPDATES)
        held_updates["packageRules"].append(narrow)
        planted.extend([
            (f"{release}: the image names another release", {release: "jellyfin/jellyfin:99.0" + DIGEST}, held_updates),
            (unheld, with_release, UPDATES),
            (unheld, with_release, changed(rule=[narrow, narrow], target=release, updates=held_updates)),
            (unheld, with_release, changed(rule=[narrow | {"allowedVersions": "/^12(?:\\.|$)/"}], target=release, updates=held_updates)),
            (unheld, with_release, changed(rule=[narrow | {"allowedVersions": f"/^{escaped}/"}], target=release, updates=held_updates)),
            (unheld, with_release, changed(rule=[narrow | {"allowedVersions": release}], target=release, updates=held_updates)),
            (f"{release}: not read by the update bot", {release: with_release[release]}, changed(manager=("|[0-9]+\\.[0-9]+", ""), updates=held_updates)),
            ("floor: not read by the update bot", IMAGES, changed(manager=("floor|", ""))),
        ])
        planted.append(("spare: not read by the update bot", {"spare": IMAGES["newest"]}, UPDATES))
        for number, (named, images, updates) in enumerate(planted):
            with self.subTest(number=number, named=named):
                self.assertEqual([named], pin_drift(images, updates))

    def test_named_server_selects_its_pinned_image(self):
        self.assertEqual(IMAGES["floor"], chosen("--server", "floor"))
        self.assertEqual(IMAGES[DEFAULT_SERVER], chosen())
        self.assertEqual("jellyfin/jellyfin:12.4" + DIGEST, chosen("--image", "jellyfin/jellyfin:12.4" + DIGEST))

    def test_refuses_an_unpinned_or_doubly_named_server(self):
        refused = {
            "image without a digest": ["--image", "jellyfin/jellyfin:12.4"],
            "server and image together": ["--server", "floor", "--image", "jellyfin/jellyfin:12.4" + DIGEST],
            "unknown server": ["--server", "latest"],
        }
        for label, arguments in refused.items():
            with self.subTest(label), self.assertRaises(SystemExit) as stopped:
                chosen(*arguments)
            self.assertEqual(2, stopped.exception.code)


class ReleaseTests(unittest.TestCase):
    def test_accepts_the_release_the_tag_names(self):
        for tag, version in (("12.4", "12.4.0"), ("12.4", "12.4.4"), ("12.5.1", "12.5.1"), ("12.5.0", "12.5.3")):
            require_release(f"jellyfin/jellyfin:{tag}{DIGEST}", version)
        require_release("registry.invalid/other:nightly" + DIGEST, "12.9.0")

    def test_refuses_another_release_than_the_tag_names(self):
        for tag, version in (("12.4", "12.5.0"), ("12.5", "12.4.0"), ("12.4", "12.04.0"), ("12.4", ""), ("12.5", "13.5.0")):
            with self.subTest(tag=tag, version=version), self.assertRaisesRegex(SmokeFailure, "not the release its image tag names"):
                require_release(f"jellyfin/jellyfin:{tag}{DIGEST}", version)


class RemovalTests(unittest.TestCase):
    def test_first_removal_needs_no_pause(self):
        self.assertEqual((True, 1, 0), removed([False]))

    def test_refused_removal_is_repeated_after_a_pause(self):
        self.assertEqual((True, 3, 2), removed([True, True, False]))

    def test_removal_that_keeps_failing_is_reported_after_a_bounded_number_of_attempts(self):
        attempts = smoke.REMOVE_ATTEMPTS
        self.assertEqual((False, attempts, attempts - 1), removed([True] * (attempts + 5)))


class ConflictMarkTests(unittest.TestCase):
    MARKED = json.dumps({"type": smoke.NOT_CONNECTED, "title": "Connect Last.fm first.", "status": 409}).encode()
    PLAIN = json.dumps({"type": "https://tools.ietf.org/html/rfc9110#section-15.5.10", "status": 409}).encode()

    def test_accepts_a_marked_view_beside_a_conflict_of_another_kind(self):
        smoke.check_conflict_marks(self.MARKED, self.PLAIN)
        smoke.check_conflict_marks(json.dumps({"Type": smoke.NOT_CONNECTED}).encode(), b"")

    def test_refuses_a_view_without_the_mark(self):
        for label, view in {"another type": self.PLAIN, "no type": b'{"status": 409}', "no answer": b"", "not an object": b"[]",
                            "the mark as title only": json.dumps({"title": smoke.NOT_CONNECTED}).encode()}.items():
            with self.subTest(label), self.assertRaisesRegex(SmokeFailure, "must carry"):
                smoke.check_conflict_marks(view, self.PLAIN)

    def test_refuses_the_mark_on_a_conflict_of_another_kind(self):
        with self.assertRaisesRegex(SmokeFailure, "must not carry"):
            smoke.check_conflict_marks(self.MARKED, self.MARKED)


REFUSED = {"Location": "/jellyfin/web/index.html#/mypreferencesmenu?lastfm=open&connection=failed", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class Quiet(http.server.BaseHTTPRequestHandler):
    """A request handler that suppresses server logging."""

    def log_message(self, _format, *arguments):
        pass


@contextlib.contextmanager
def serving(handler):
    """Serve requests with the handler on a loopback port and yield its origin address."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def returned(status, headers):
    """Run the return-address check against a local server that gives the planted answer; return what it was asked."""
    asked = []

    class Planted(Quiet):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Authorization"), self.headers.get("Cookie")))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

    with serving(Planted) as origin:
        smoke.check_return_address(smoke.Client(origin, "/jellyfin", token="a" * 32))
    return asked


def began(back, cookie, published="", configured=True, asked=None):
    """Run the sign-in check against a local server that names the planted return and cookie; return what it was asked."""
    asked = [] if asked is None else asked

    class Planted(Quiet):
        def answer(self):
            asked.append((self.command, self.path))
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            start = self.command == "POST"
            named = back.replace("{origin}", f"http://127.0.0.1:{self.server.server_address[1]}")
            body = json.dumps({"AuthorizationUrl": "https://www.last.fm/api/auth/?api_key=planted&cb=" + smoke.urllib.parse.quote(named, safe="")}).encode() if start else b""
            self.send_response(200 if start else 204)
            if start:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_PUT = do_DELETE = answer

    with serving(Planted) as origin:
        client = smoke.Client(origin, "/jellyfin", token="a" * 32)
        smoke.check_sign_in_address(client, client, published, configured)
    return asked


def wrote(accepts, published=""):
    """Run the page-origin check against a local server that accepts a write by the planted rule; return what it was asked."""
    asked = []

    class Planted(Quiet):
        def do_PUT(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            own = f"http://127.0.0.1:{self.server.server_address[1]}"
            origin, site = self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site")
            asked.append((self.path, "{own}" if origin == own else origin, site))
            body = b"{}" if accepts(origin, site, own) else b""
            self.send_response(200 if body else 403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with serving(Planted) as origin:
        smoke.check_page_origin(smoke.Client(origin, "/jellyfin", token="a" * 32), published)
    return asked


def own_pages(published):
    """The rule of a server that takes its published address and the address of the request for its own pages."""
    return lambda origin, site, own: site == "same-origin" and origin in (own, published)


class PageOriginTests(unittest.TestCase):
    FAVOURITES = "/jellyfin/JellySin/Lastfm/Me/Favourites"

    def test_asks_from_each_own_address_and_from_three_other_places(self):
        self.assertEqual([(self.FAVOURITES, "{own}", "same-origin"), (self.FAVOURITES, PUBLISHED, "same-origin"),
                          (self.FAVOURITES, "https://foreign.invalid", "same-origin"), (self.FAVOURITES, "http://media.example", "same-origin"),
                          (self.FAVOURITES, PUBLISHED, "cross-site")], wrote(own_pages(PUBLISHED), PUBLISHED))
        asked = wrote(own_pages(None))
        self.assertEqual(["{own}", "https://foreign.invalid", "{own}"], [origin for _, origin, _ in asked if not origin.startswith("https://127.")])
        self.assertRegex(asked[2][1], r"^https://127\.0\.0\.1:\d+$")
        self.assertEqual(4, len(asked))

    def test_refuses_a_server_that_compares_the_scheme_of_the_page_with_the_scheme_it_sees(self):
        with self.assertRaisesRegex(SmokeFailure, "published server address was refused"):
            wrote(own_pages(None), PUBLISHED)

    def test_refuses_a_server_that_turns_its_own_address_away(self):
        with self.assertRaisesRegex(SmokeFailure, "request's own address was refused"):
            wrote(lambda origin, site, own: site == "same-origin" and origin == PUBLISHED, PUBLISHED)

    def test_refuses_a_server_that_accepts_a_page_of_another_server(self):
        with self.assertRaisesRegex(SmokeFailure, "page of another server was accepted"):
            wrote(lambda origin, site, own: site == "same-origin", PUBLISHED)

    def test_refuses_a_server_that_reads_only_the_host_of_the_page(self):
        with self.assertRaisesRegex(SmokeFailure, "under another scheme was accepted"):
            wrote(lambda origin, site, own: site == "same-origin" and origin.split("://")[1] in (own.split("://")[1], "media.example"), PUBLISHED)
        with self.assertRaisesRegex(SmokeFailure, "under another scheme was accepted"):
            wrote(lambda origin, site, own: site == "same-origin" and origin.split("://")[1] == own.split("://")[1])

    def test_refuses_a_server_that_ignores_what_the_browser_says_about_the_sender(self):
        with self.assertRaisesRegex(SmokeFailure, "marks as sent by another site was accepted"):
            wrote(lambda origin, site, own: origin in (own, PUBLISHED), PUBLISHED)


OWN = "{origin}/jellyfin/JellySin/Lastfm/Callback?attempt=" + "0" * 32
PUBLISHED = "https://media.example"
PLAIN_COOKIE = "JellySinLastfmAttempt=planted; path=/jellyfin/JellySin/Lastfm/Callback; httponly; samesite=lax"
SECURE_COOKIE = "__Host-JellySinLastfmAttempt=planted; path=/; secure; httponly; samesite=lax"


class SignInAddressTests(unittest.TestCase):
    def test_accepts_the_request_address_with_a_plain_cookie_when_none_is_published(self):
        self.assertEqual([("POST", "/jellyfin/JellySin/Lastfm/Me/Connection/Begin")], began(OWN, PLAIN_COOKIE))

    def test_accepts_the_published_address_with_a_cookie_for_encrypted_pages_and_leaves_a_configured_application_alone(self):
        self.assertEqual([("POST", "/jellyfin/JellySin/Lastfm/Me/Connection/Begin")],
                         began(PUBLISHED + "/jellyfin/JellySin/Lastfm/Callback?attempt=" + "0" * 32, SECURE_COOKIE, PUBLISHED))

    def test_plants_an_application_for_a_build_without_one_and_removes_it_even_after_a_refusal(self):
        application = "/jellyfin/JellySin/Lastfm/Admin/Application"
        expected = [("PUT", application), ("POST", "/jellyfin/JellySin/Lastfm/Me/Connection/Begin"), ("DELETE", application)]
        self.assertEqual(expected, began("http://media.example/jellyfin/JellySin/Lastfm/Callback?attempt=1", PLAIN_COOKIE, "http://media.example", configured=False))
        asked = []
        with self.assertRaisesRegex(SmokeFailure, "published server address"):
            began("http://other.example/jellyfin/JellySin/Lastfm/Callback?attempt=1", PLAIN_COOKIE, "http://media.example", configured=False, asked=asked)
        self.assertEqual(expected, asked)

    def test_refuses_a_return_under_the_request_address_another_host_a_lost_base_path_or_a_plain_scheme(self):
        for back in ("http://127.0.0.1:8096/jellyfin/JellySin/Lastfm/Callback?attempt=1", "https://attacker.example/jellyfin/JellySin/Lastfm/Callback?attempt=1",
                     "https://media.example/JellySin/Lastfm/Callback?attempt=1", "http://media.example/jellyfin/JellySin/Lastfm/Callback?attempt=1",
                     "https://media.example/jellyfin/JellySin/Lastfm/Callback/more?attempt=1", ""):
            with self.subTest(back=back), self.assertRaisesRegex(SmokeFailure, "published server address"):
                began(back, SECURE_COOKIE, PUBLISHED)

    def test_refuses_a_published_address_named_when_none_is_published(self):
        with self.assertRaisesRegex(SmokeFailure, "request's own address"):
            began(PUBLISHED + "/jellyfin/JellySin/Lastfm/Callback?attempt=1", PLAIN_COOKIE)
        with self.assertRaisesRegex(SmokeFailure, "cookie of the sign-in"):
            began(OWN, SECURE_COOKIE)

    def test_refuses_a_cookie_that_does_not_follow_the_scheme_of_the_return(self):
        back = PUBLISHED + "/jellyfin/JellySin/Lastfm/Callback?attempt=1"
        for cookie in (PLAIN_COOKIE, "__Host-JellySinLastfmAttempt=planted; path=/; httponly", "JellySinLastfmAttempt=planted; path=/; secure; httponly", ""):
            with self.subTest(cookie=cookie), self.assertRaisesRegex(SmokeFailure, "cookie of the sign-in"):
                began(back, cookie, PUBLISHED)
        with self.assertRaisesRegex(SmokeFailure, "cookie of the sign-in"):
            began("http://media.example/jellyfin/JellySin/Lastfm/Callback?attempt=1", SECURE_COOKIE, "http://media.example")

    def test_no_failure_text_names_the_application_key(self):
        try:
            began("https://attacker.example/x", "", PUBLISHED)
        except SmokeFailure as error:
            self.assertNotIn("planted", str(error))
        else:
            self.fail("The planted return was accepted.")


class ReturnAddressTests(unittest.TestCase):
    def test_accepts_a_refusal_that_leads_back_to_the_page_and_asks_without_a_sign_in(self):
        self.assertEqual([("/jellyfin/JellySin/Lastfm/Callback?attempt=" + "0" * 32 + "&token=smoke-return-token", None, None)], returned(302, REFUSED))

    def test_refuses_a_return_address_that_needs_a_sign_in_or_shows_a_page(self):
        for status in (200, 401, 404):
            with self.subTest(status=status), self.assertRaisesRegex(SmokeFailure, "without a Jellyfin sign-in"):
                returned(status, REFUSED)

    def test_refuses_a_token_passed_on_a_lost_base_path_or_a_missing_refusal(self):
        for location in ("/jellyfin/web/index.html#/mypreferencesmenu?lastfm=open&connection=failed&token=smoke-return-token",
                         "/web/index.html#/mypreferencesmenu?lastfm=open&connection=failed",
                         "/jellyfin/web/index.html#/mypreferencesmenu?lastfm=open",
                         "https://attacker.example/web/index.html#/mypreferencesmenu?lastfm=open&connection=failed",
                         "/jellyfin/JellySin/Lastfm/?connection=failed"):
            with self.subTest(location=location), self.assertRaisesRegex(SmokeFailure, "marked as refused and without its token"):
                returned(302, REFUSED | {"Location": location})

    def test_refuses_an_answer_that_may_be_cached_or_names_its_address_to_the_next_page(self):
        for name, value, expected in (("Cache-Control", "private", "must not be cached"), ("Referrer-Policy", "origin", "referrer leakage")):
            with self.subTest(header=name), self.assertRaisesRegex(SmokeFailure, expected):
                returned(302, REFUSED | {name: value})


def authentication_answer(command, path, auth, adapter_status):
    """The planted server's status and body for one request of check_authentication."""
    plugin = "/jellyfin/JellySin/Lastfm"
    if path == plugin + "/Admin/Application":
        if command != "GET":
            return 400, b""
        return (200, json.dumps({"Configured": True}).encode()) if 'Token="admin-token"' in auth else (403, b"")
    if path == plugin + "/Me":
        listener = json.dumps({"Username": "SmokeListener", "IsAdministrator": False}).encode()
        return (200, listener) if 'Token="listener-token"' in auth else (401, b"")
    if path == plugin + "/Me/Favourites":
        return 403, b""
    if path.startswith("/jellyfin/Auth/Keys"):
        keys = json.dumps({"Items": [{"AccessToken": "temp-key", "AppName": "JellySinSmoke"}]}).encode()
        return (200, keys) if command == "GET" else (204, b"")
    if path == plugin + "/Auth/QuickConnect/Status":
        return adapter_status, b'{"Authenticated": true}' if adapter_status == 200 else b""
    return 404, b""


def authenticated(adapter_status=404):
    """Run check_authentication against a local server with the planted adapter status; return what it was asked."""
    asked = []

    class Planted(Quiet):
        def answer(self):
            asked.append((self.command, self.path))
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            status, body = authentication_answer(self.command, self.path, self.headers.get("Authorization", ""), adapter_status)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_DELETE = answer

    with serving(Planted) as origin:
        admin = smoke.Client(
            origin, "/jellyfin", token="admin-token"  # nosec B106  # noqa: S106 - test token, no credential
        )
        listener = smoke.Client(
            origin, "/jellyfin", token="listener-token"  # nosec B106  # noqa: S106 - test token, no credential
        )
        smoke.check_authentication(admin, listener, True)
    return asked


class AuthenticationTests(unittest.TestCase):
    def test_accepts_when_quick_connect_adapter_returns_404(self):
        asked = authenticated(adapter_status=404)
        self.assertIn(("POST", "/jellyfin/JellySin/Lastfm/Auth/QuickConnect/Status"), asked)

    def test_refuses_when_quick_connect_adapter_answers_200(self):
        with self.assertRaisesRegex(SmokeFailure, r"POST /JellySin/Lastfm/Auth/QuickConnect/Status returned HTTP 200; expected \(404,\)"):
            authenticated(adapter_status=200)


def library_options(kinds=("Audio", "MusicAlbum", "MusicArtist")):
    """The options Jellyfin lists for a music library, in the letter case the smoke client reads."""
    return {"metadatasavers": [{"name": "Nfo", "defaultenabled": False}], "metadatareaders": [{"name": "Nfo", "defaultenabled": True}],
            "typeoptions": [{"type": kind, "metadatafetchers": [{"name": "MusicBrainz", "defaultenabled": True}]
                             + ([{"name": "Last.fm", "defaultenabled": True}] if kind in ("MusicAlbum", "MusicArtist") else []),
                             "imagefetchers": [], "similaritemproviders": [{"name": "Local Genre", "defaultenabled": True}]} for kind in kinds]}


class LibraryOptionsTests(unittest.TestCase):
    def test_accepts_options_that_name_the_album_and_artist_fetchers_beside_other_providers(self):
        smoke.check_library_options(library_options())

    def test_refuses_an_entry_of_the_plugin_in_another_list_of_a_type_or_of_the_library(self):
        for name, place in (("JellySin Last.fm", lambda options: options["typeoptions"][1]["similaritemproviders"]),
                            ("Last.fm", lambda options: options["typeoptions"][2]["imagefetchers"]),
                            ("JellySin Last.fm", lambda options: options.setdefault("lyricfetchers", []))):
            options = library_options()
            place(options).append({"name": name, "defaultenabled": False})
            with self.subTest(name=name), self.assertRaisesRegex(SmokeFailure, "offer nothing else in the options of a library, found: " + re.escape(name)):
                smoke.check_library_options(options)

    def test_refuses_a_missing_repeated_or_misplaced_metadata_fetcher(self):
        def remove(options):
            options["typeoptions"][2]["metadatafetchers"].pop()

        def repeat(options):
            options["typeoptions"][1]["metadatafetchers"].append({"name": "Last.fm", "defaultenabled": True})

        def audio(options):
            options["typeoptions"][0]["metadatafetchers"].append({"name": "Last.fm", "defaultenabled": True})

        for change, kind in ((remove, "MusicArtist"), (repeat, "MusicAlbum"), (audio, "Audio")):
            options = library_options()
            change(options)
            with self.subTest(kind=kind), self.assertRaisesRegex(SmokeFailure, "as metadata fetchers of " + kind):
                smoke.check_library_options(options)

    def test_refuses_an_answer_that_does_not_list_the_music_types(self):
        for options in ({}, {"typeoptions": []}, library_options(("Audio", "MusicAlbum"))):
            with self.subTest(options=len(options.get("typeoptions", []))), self.assertRaisesRegex(SmokeFailure, "did not list the options of a music library"):
                smoke.check_library_options(options)

    def test_refuses_a_non_object_type_option(self):
        options = library_options()
        options["typeoptions"].append("not-an-object")
        with self.assertRaisesRegex(SmokeFailure, "library type option that is not a JSON object"):
            smoke.check_library_options(options)


def scheduled_tasks(minutes=(("LastfmFavouriteSync", 5), ("LastfmPlaylistRefresh", 5), ("LastfmScrobbleDelivery", 1))):
    """The tasks Jellyfin lists, in the letter case the smoke client reads: one of the server's own beside the plugin's."""
    own = [{"key": key, "category": "Last.fm", "triggers": [{"type": "StartupTrigger", "intervalticks": None},
                                                             {"type": "IntervalTrigger", "intervalticks": count * 600_000_000}]} for key, count in minutes]
    return [{"key": "RefreshLibrary", "category": "Library", "triggers": []}, *own]


class ScheduledTaskTests(unittest.TestCase):
    def test_accepts_the_three_tasks_at_their_default_intervals(self):
        smoke.check_scheduled_tasks(scheduled_tasks())

    def test_refuses_a_missing_extra_or_repeated_task(self):
        for minutes in ((("LastfmFavouriteSync", 5), ("LastfmPlaylistRefresh", 5)),
                        (("LastfmFavouriteSync", 5), ("LastfmPlaylistRefresh", 5), ("LastfmScrobbleDelivery", 1), ("LastfmScrobbleDelivery", 1)),
                        ()):
            with self.subTest(count=len(minutes)), self.assertRaisesRegex(SmokeFailure, "exactly the plugin's three scheduled tasks"):
                smoke.check_scheduled_tasks(scheduled_tasks(minutes))

    def test_refuses_a_task_at_another_interval_or_without_a_trigger(self):
        tasks = scheduled_tasks((("LastfmFavouriteSync", 5), ("LastfmPlaylistRefresh", 5), ("LastfmScrobbleDelivery", 5)))
        with self.assertRaisesRegex(SmokeFailure, "lacks its startup run or its default interval"):
            smoke.check_scheduled_tasks(tasks)
        tasks = scheduled_tasks()
        tasks[1]["triggers"] = None
        with self.assertRaisesRegex(SmokeFailure, "lacks its startup run or its default interval"):
            smoke.check_scheduled_tasks(tasks)

    def test_refuses_a_task_that_does_not_run_at_startup(self):
        # Jellyfin's interval trigger alone first runs a task an hour after the server starts.
        tasks = scheduled_tasks()
        tasks[2]["triggers"] = tasks[2]["triggers"][1:]
        with self.assertRaisesRegex(SmokeFailure, "lacks its startup run"):
            smoke.check_scheduled_tasks(tasks)

    def test_refuses_a_non_object_task_or_trigger(self):
        with self.assertRaisesRegex(SmokeFailure, "scheduled task that is not a JSON object"):
            smoke.check_scheduled_tasks([*scheduled_tasks(), "not-an-object"])
        tasks = scheduled_tasks()
        tasks[1]["triggers"] = ["not-an-object"]
        with self.assertRaisesRegex(SmokeFailure, "trigger that is not a JSON object"):
            smoke.check_scheduled_tasks(tasks)


if __name__ == "__main__":
    unittest.main()
