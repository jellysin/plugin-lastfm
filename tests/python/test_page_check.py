"""Test evidence directory isolation without starting containers; tests/web/page-check.test.mjs covers the browser assertions."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "integration"))
import page_check  # noqa: E402


def fail_at_startup(evidence):
    with patch.object(page_check, "StandInContainer") as stand_in, patch.object(page_check, "DockerHost"):
        stand_in.return_value.start.side_effect = page_check.SmokeFailure("fixture startup failure")
        page_check.run("fixture image", Path("fixture.dll"), evidence)


class EvidenceTests(unittest.TestCase):
    def test_refuses_foreign_evidence_without_constructing_containers(self):
        with (
            tempfile.TemporaryDirectory() as name,
            patch.object(page_check, "StandInContainer") as stand_in,
            patch.object(page_check, "DockerHost") as host,
        ):
            evidence = Path(name)
            settings_result = evidence / "result.json"
            settings_result.write_text('{"runner": "settings_entry"}', encoding="utf-8")
            stand_in.return_value.start.side_effect = page_check.SmokeFailure("fixture startup failure")

            with self.assertRaises(page_check.SmokeFailure) as refused:
                page_check.run("fixture image", Path("fixture.dll"), evidence)

            self.assertEqual([settings_result], list(evidence.iterdir()))
            self.assertEqual('{"runner": "settings_entry"}', settings_result.read_text(encoding="utf-8"))
            self.assertIn(str(evidence), str(refused.exception))
            self.assertIn("new or empty", str(refused.exception))
            stand_in.assert_not_called()
            host.assert_not_called()

    def test_refuses_evidence_directory_containing_only_a_subfolder(self):
        with tempfile.TemporaryDirectory() as name:
            evidence = Path(name)
            nested = evidence / "nested"
            nested.mkdir()

            with self.assertRaisesRegex(page_check.SmokeFailure, "new or empty"):
                fail_at_startup(evidence)

            self.assertTrue(nested.is_dir())

    def test_missing_and_empty_evidence_directories(self):
        with tempfile.TemporaryDirectory() as name:
            evidence = Path(name)
            empty = evidence / "empty"
            empty.mkdir()
            for folder in (evidence / "missing", empty):
                with self.subTest(folder=folder):
                    with self.assertRaisesRegex(page_check.SmokeFailure, "fixture startup failure"):
                        fail_at_startup(folder)
                    self.assertTrue(folder.is_dir())
                    self.assertEqual([], list(folder.iterdir()))


class MusicItemTests(unittest.TestCase):
    def test_returns_the_id_of_the_awaited_item(self):
        admin = Mock()
        admin.request.return_value = {"items": [{"name": "Other", "id": "1"}, {"name": "Artist", "id": "2"}]}
        self.assertEqual("2", page_check.wait_for_music_item(admin, "/Artists", "Artist"))

    def test_an_entry_that_is_not_an_object_fails_with_the_awaited_name(self):
        for entry in ("text", 7, None, ["name"]):
            with self.subTest(entry=entry):
                admin = Mock()
                admin.request.return_value = {"items": [entry]}
                with self.assertRaisesRegex(page_check.SmokeFailure, "not an object while 'Artist' was awaited"):
                    page_check.wait_for_music_item(admin, "/Artists", "Artist")
