"""Page-check evidence is reset even when a new run fails during startup."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "integration"))
import page_check  # noqa: E402


def fail_at_startup(evidence):
    with patch.object(page_check, "StandInContainer") as stand_in, patch.object(page_check, "DockerHost"):
        stand_in.return_value.start.side_effect = page_check.SmokeFailure("fixture startup failure")
        page_check.run("fixture image", Path("fixture.dll"), evidence)


class EvidenceTests(unittest.TestCase):
    def test_early_failure_leaves_only_foreign_entries(self):
        old = {
            "result.json", "result-review.json", "11-scheduled-tasks.png", "16-favourite-removal-review.png",
            "failed-administrator-scheduled-tasks-0.png", "server.log", "stand-in-calls.log", "stand-in-tunnels.log",
        }
        foreign = {"notes.log", "result-other-runner.json", "1-user-settings.png", "failed-another-runner-0.png"}
        with tempfile.TemporaryDirectory() as name:
            evidence = Path(name)
            for entry in old | foreign:
                (evidence / entry).touch()
            nested = evidence / "1-admin-settings.png"
            nested.mkdir()
            (nested / "result-review.json").touch()

            with self.assertRaisesRegex(page_check.SmokeFailure, "fixture startup failure"):
                fail_at_startup(evidence)

            self.assertEqual(foreign | {nested.name}, {entry.name for entry in evidence.iterdir()})
            self.assertTrue((nested / "result-review.json").is_file())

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
