"""Pull request workflows must run again when a draft is marked ready."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
MAX_WORKFLOWS = 200


def pull_request_types(text):
    """Return the pull_request types list, [] when the list is absent,
    or None when the workflow has no pull_request trigger."""
    block = re.search(r"^  pull_request:[^\n]*\n((?:    [^\n]*\n)*)", text, re.MULTILINE)
    if block is None:
        return None
    types = re.search(r"^    types:\s*\[([^\]]*)\]", block.group(1), re.MULTILINE)
    if types is None:
        return []
    return [item.strip() for item in types.group(1).split(",") if item.strip()]


def missing_ready_for_review(text):
    types = pull_request_types(text)
    return types is not None and "ready_for_review" not in types


class ReadyForReviewTests(unittest.TestCase):
    def test_every_pull_request_workflow_names_ready_for_review(self):
        files = sorted(WORKFLOWS.glob("*.yml"))[:MAX_WORKFLOWS]
        self.assertTrue(files)
        missing = [path.name for path in files
                   if missing_ready_for_review(path.read_text(encoding="utf-8"))]
        self.assertEqual(missing, [])

    def test_refuses_lists_without_ready_for_review(self):
        planted = {
            "default types": "on:\n  pull_request:\n  push:\n",
            "explicit list": "on:\n  pull_request:\n    types: [opened, synchronize]\n",
        }
        for name, text in planted.items():
            with self.subTest(name):
                self.assertTrue(missing_ready_for_review(text))

    def test_accepts_listed_type_and_ignores_other_triggers(self):
        self.assertFalse(missing_ready_for_review(
            "on:\n  pull_request:\n    types: [opened, ready_for_review]\n"))
        self.assertFalse(missing_ready_for_review("on:\n  push:\n    branches: [main]\n"))
        self.assertFalse(missing_ready_for_review(
            "on:\n  pull_request_target:\n    types: [opened]\n"))


if __name__ == "__main__":
    unittest.main()
