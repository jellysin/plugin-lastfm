"""Page-check evidence matches the browser runner and is reset on startup failure."""

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_surface_table import INTEGRATION, page_shots, shots_by_check

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "integration"))
import page_check  # noqa: E402


def evidence_problems(source):
    screenshots = {f"{name}.png" for name in page_shots(source)}
    checks = shots_by_check("page_check", source, page_shots)
    # Match the browser's name.replaceAll(/[^a-z]+/g, '-') before adding the failure prefix and index.
    failure_slugs = {re.sub(r"[^a-z]+", "-", name) for _, name in checks}
    evidence_pngs = {name for name in page_check.EVIDENCE_FILES if name.endswith(".png")}
    problems = []
    for label, expected, actual in (
        ("EVIDENCE_FILES", screenshots, evidence_pngs),
        ("FAILURE_CHECKS", failure_slugs, page_check.FAILURE_CHECKS),
    ):
        if not expected:
            problems.append(f"{label}: no names found in page_check.mjs")
        problems.extend(f"{label}: missing {name}" for name in sorted(expected - actual))
        problems.extend(f"{label}: unexpected {name}" for name in sorted(actual - expected))
    return problems


def fail_at_startup(evidence):
    with patch.object(page_check, "StandInContainer") as stand_in, patch.object(page_check, "DockerHost"):
        stand_in.return_value.start.side_effect = page_check.SmokeFailure("fixture startup failure")
        page_check.run("fixture image", Path("fixture.dll"), evidence)


class EvidenceTests(unittest.TestCase):
    def test_evidence_names_match_browser_runner(self):
        source = (INTEGRATION / "page_check.mjs").read_text(encoding="utf-8")
        self.assertEqual([], evidence_problems(source))

        screenshot = min(name for name in page_check.EVIDENCE_FILES if name.endswith(".png"))
        slug = min(page_check.FAILURE_CHECKS)
        with (
            patch.object(page_check, "EVIDENCE_FILES", page_check.EVIDENCE_FILES - {screenshot}),
            patch.object(page_check, "FAILURE_CHECKS", page_check.FAILURE_CHECKS - {slug}),
        ):
            self.assertEqual(
                [f"EVIDENCE_FILES: missing {screenshot}", f"FAILURE_CHECKS: missing {slug}"],
                evidence_problems(source),
            )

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
