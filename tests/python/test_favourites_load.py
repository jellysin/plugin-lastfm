"""The favourites load check validates recorded phase run shapes before reading or summarizing them."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _entry in (ROOT / "tests" / "integration", ROOT / "tools"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from tools.favourites_load import SmokeFailure, check_unchanged_runs, summary_lines  # noqa: E402 - imported after the sys.path setup above


def sample_runs() -> list[dict]:
    """Return four recorded favourite synchronization phase runs."""
    return [
        {"run": "initial", "seconds": 12.4, "runs": 5, "lovedPageReads": 5, "pendingRemovals": 0},
        {"run": "unchanged", "seconds": 2.1, "runs": 5, "lovedPageReads": 5, "pendingRemovals": 0},
        {"run": "one favourite", "seconds": 1.3, "runs": 2, "lovedPageReads": 2, "pendingRemovals": 0},
        {
            "run": "one removal",
            "seconds": 2.8,
            "runs": 5,
            "lovedPageReads": 5,
            "pendingRemovals": 1,
            "reviewSeconds": 0.4,
            "reviewLovedPageReads": 1,
        },
    ]


class FavouritesLoadTests(unittest.TestCase):
    def test_valid_phase_runs_pass_and_format_summary_lines(self):
        runs = sample_runs()
        check_unchanged_runs(runs)
        self.assertEqual(
            [
                "initial: 12.4 s, 5 runs, 5 loved pages read",
                "unchanged: 2.1 s, 5 runs, 5 loved pages read",
                "one favourite: 1.3 s, 2 runs, 2 loved pages read",
                "one removal: 2.8 s, 5 runs, 5 loved pages read",
                "review: 0.4 s, 1 loved pages read",
            ],
            summary_lines({"runs": runs}),
        )

    def test_refuses_a_non_object_phase_run_entry(self):
        runs = sample_runs()
        runs[1] = "not-an-object"
        with self.assertRaisesRegex(SmokeFailure, "recorded phase run is not a JSON object"):
            check_unchanged_runs(runs)
        with self.assertRaisesRegex(SmokeFailure, "recorded phase run is not a JSON object"):
            summary_lines({"runs": ["not-an-object"]})

    def test_refuses_missing_unchanged_run_fields(self):
        for key in ("run", "pendingRemovals"):
            runs = sample_runs()
            del runs[1][key]
            with self.subTest(key=key), self.assertRaisesRegex(SmokeFailure, "missing run or pendingRemovals"):
                check_unchanged_runs(runs)


if __name__ == "__main__":
    unittest.main()
