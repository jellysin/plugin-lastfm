"""The catalog check's package matches the release shape, and its judgement refuses a canary that still loads."""

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "integration"))
import catalog_over_canary  # noqa: E402
from catalog_over_canary import CANARY_FOLDER, DESCRIPTOR, RELEASE_VERSION, judge_listing, write_repository  # noqa: E402
from smoke import SmokeFailure  # noqa: E402

RELEASE = {"name": DESCRIPTOR["name"], "version": RELEASE_VERSION, "status": "Active"}


def folder(status):
    return {"files": ["JellySin.Plugin.Lastfm.dll", "meta.json"], "meta": {"version": "0.0.5.0", "status": status}}


class RepositoryTests(unittest.TestCase):
    def test_the_manifest_names_the_archive_by_its_checksum(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            (directory / "plugin.dll").write_bytes(b"assembly")
            write_repository(directory / "plugin.dll", directory)
            plugin = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))[0]
            version = plugin["versions"][0]
            archive = directory / version["sourceUrl"].rsplit("/", 1)[1]
            self.assertEqual(DESCRIPTOR["guid"], plugin["guid"])
            self.assertEqual(hashlib.md5(archive.read_bytes(), usedforsecurity=False).hexdigest(), version["checksum"])
            with zipfile.ZipFile(archive) as bundle:
                self.assertEqual([DESCRIPTOR["assemblyFile"], "LICENSE"], bundle.namelist())
                self.assertEqual({zipfile.ZIP_STORED}, {entry.compress_type for entry in bundle.infolist()})
                self.assertEqual(b"assembly", bundle.read(DESCRIPTOR["assemblyFile"]))


class JudgeListingTests(unittest.TestCase):
    def test_the_release_alone_passes_with_the_canary_folder_removed_or_not_loading(self):
        for folders in ({}, {CANARY_FOLDER: folder("Superseded")}, {CANARY_FOLDER: folder("Deleted")}):
            with self.subTest(folders):
                judge_listing({"plugins": [RELEASE], "folders": folders})

    def test_a_canary_folder_that_still_loads_is_refused(self):
        with self.assertRaisesRegex(SmokeFailure, "canary folder still loads"):
            judge_listing({"plugins": [RELEASE], "folders": {CANARY_FOLDER: folder("Active")}})

    def test_a_second_entry_or_another_version_is_refused(self):
        canary = {"name": DESCRIPTOR["name"], "version": "0.0.5.0", "status": "Superseded"}
        for plugins in ([RELEASE, canary], [canary], [{**RELEASE, "status": "Restart"}], []):
            with self.subTest(plugins), self.assertRaisesRegex(SmokeFailure, "not the release alone"):
                judge_listing({"plugins": plugins, "folders": {}})


class RestartTests(unittest.TestCase):
    def test_restart_reports_last_failure_after_exhausting_retries(self):
        """Include the final sign-in failure after both restart attempts fail."""
        host = mock.Mock()
        host.name = "fixture-host"
        failures = [SmokeFailure("First sign-in failure."), SmokeFailure("POST /Users/AuthenticateByName returned HTTP 503.")]
        with mock.patch.object(catalog_over_canary, "docker"), \
                mock.patch.object(catalog_over_canary, "RESTART_SECONDS", len(failures)), \
                mock.patch.object(catalog_over_canary, "signed_in", side_effect=failures) as sign_in, \
                mock.patch.object(catalog_over_canary.time, "sleep") as sleep, \
                self.assertRaises(SmokeFailure) as caught:
            catalog_over_canary.restart(host, "fixture-password")

        self.assertEqual(str(caught.exception), f"The server did not come back after the restart; last failure: {failures[-1]}")
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertEqual(sign_in.call_args_list, [mock.call(host, "fixture-password", "SmokeAdmin")] * 2)
        self.assertEqual(sleep.call_args_list, [mock.call(1)] * 2)


class RunOrderTests(unittest.TestCase):
    def setUp(self):
        self.host = mock.Mock(image="fixture-image", version="12.4")
        self.host.name = "fixture-host"
        self.stand_in = mock.Mock()
        self.report = {}
        self.steps = mock.Mock()
        for step in ("connect", "snapshot", "install", "restart", "wait_settled", "judge", "docker"):
            self.enterContext(mock.patch.object(catalog_over_canary, step, getattr(self.steps, step)))
        self.steps.restart.return_value = mock.sentinel.restarted_admin

    def assert_restart_order(self):
        admin = mock.sentinel.restarted_admin
        self.steps.wait_settled.assert_called_once_with(admin, tracks=catalog_over_canary.LIBRARY_TRACKS)
        self.steps.assert_has_calls([
            mock.call.restart(self.host, mock.ANY),
            mock.call.snapshot(self.host, admin),
            mock.call.wait_settled(admin, tracks=catalog_over_canary.LIBRARY_TRACKS),
            mock.call.judge(self.report, self.stand_in, self.host, mock.ANY),
        ])

    def test_waits_with_restarted_admin_before_judging(self):
        catalog_over_canary.run(self.host, self.stand_in, plant=None, report=self.report)

        self.assert_restart_order()
        self.assertIs(self.report["passed"], True)

    def test_settle_failure_prevents_judgement_and_pass(self):
        self.steps.wait_settled.side_effect = SmokeFailure("The library did not settle.")

        with self.assertRaisesRegex(SmokeFailure, "library did not settle"):
            catalog_over_canary.run(self.host, self.stand_in, plant=None, report=self.report)

        self.steps.judge.assert_not_called()
        self.assertIs(self.report["after-restart"], self.steps.snapshot.return_value)
        self.assertNotIn("passed", self.report)

    def test_keys_plant_still_waits_before_judging(self):
        catalog_over_canary.run(self.host, self.stand_in, plant="keys", report=self.report)

        self.steps.docker.assert_called_once()
        self.assert_restart_order()


if __name__ == "__main__":
    unittest.main()
