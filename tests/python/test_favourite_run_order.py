"""Keep direct favourite run joins in the helper and the disposal test."""

import re
import unittest
from pathlib import Path

HELPER = "Features/HeldFavouriteRun.cs"
DISPOSAL_TESTS = "Features/FavouritesRequestBoundTests.cs"
EXCEPTIONS = {
    DISPOSAL_TESTS: (2, "DisposeDuringHeldRunEndsTheRun ends the run by disposal without releasing the gate."),
}
RUN_TO_END = re.compile(r"\bRunToEndAsync\b")


def find_direct_join_violations(sources: dict[str, str]) -> list[str]:
    """Count every whole-word occurrence, including in comments and method groups."""
    counts = {path: len(RUN_TO_END.findall(source)) for path, source in sources.items()}
    violations = []
    if counts.get(HELPER, 0) == 0:
        violations.append(f"{HELPER}: expected at least one RunToEndAsync occurrence")
    for path, (expected, reason) in EXCEPTIONS.items():
        found = counts.get(path, 0)
        if found != expected:
            violations.append(f"{path}: expected {expected} RunToEndAsync occurrences, found {found}. {reason}")
    for path, count in sorted(counts.items()):
        if count and path != HELPER and path not in EXCEPTIONS:
            violations.append(f"{path}: use ReleaseToEndAsync in place of RunToEndAsync")
    return violations


class FavouriteRunOrderTests(unittest.TestCase):
    def setUp(self):
        self.sources = {
            HELPER: "var ended = runs.RunToEndAsync(userId, ct);",
            DISPOSAL_TESTS: "var ended = runs.RunToEndAsync(userId, ct);\n"
            "await Assert.ThrowsAsync<ObjectDisposedException>(() => runs.RunToEndAsync(userId, ct));",
        }

    def test_test_tree_limits_direct_joins(self):
        root = Path(__file__).resolve().parents[2] / "tests/JellySin.Plugin.Lastfm.Tests"
        sources = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8-sig") for path in root.rglob("*.cs")}
        violations = find_direct_join_violations(sources)
        self.assertEqual(violations, [], "\n".join(violations))

    def test_direct_call_outside_helper_is_rejected(self):
        self.sources["OtherTests.cs"] = "await runs.RunToEndAsync(userId, ct);"
        self.assertEqual(
            find_direct_join_violations(self.sources),
            ["OtherTests.cs: use ReleaseToEndAsync in place of RunToEndAsync"],
        )

    def test_third_call_in_excepted_file_is_rejected(self):
        self.sources[DISPOSAL_TESTS] += "\nawait runs.RunToEndAsync(userId, ct);"
        violation, = find_direct_join_violations(self.sources)
        self.assertIn(f"{DISPOSAL_TESTS}: expected 2 RunToEndAsync occurrences, found 3", violation)

    def test_method_group_is_rejected(self):
        self.sources["OtherTests.cs"] = "var join = runs.RunToEndAsync;"
        self.assertEqual(
            find_direct_join_violations(self.sources),
            ["OtherTests.cs: use ReleaseToEndAsync in place of RunToEndAsync"],
        )

    def test_comment_counts(self):
        self.sources[DISPOSAL_TESTS] += "\n// RunToEndAsync"
        violation, = find_direct_join_violations(self.sources)
        self.assertIn(f"{DISPOSAL_TESTS}: expected 2 RunToEndAsync occurrences, found 3", violation)

    def test_stale_exception_is_rejected(self):
        self.sources[DISPOSAL_TESTS] = "var ended = runs.RunToEndAsync(userId, ct);"
        violation, = find_direct_join_violations(self.sources)
        self.assertIn(f"{DISPOSAL_TESTS}: expected 2 RunToEndAsync occurrences, found 1", violation)

    def test_missing_helper_usage_is_rejected(self):
        self.sources[HELPER] = ""
        self.assertEqual(
            find_direct_join_violations(self.sources),
            [f"{HELPER}: expected at least one RunToEndAsync occurrence"],
        )

    def test_only_allowed_occurrences_pass(self):
        self.sources["OtherTests.cs"] = "var RunToEndAsyncBackup = 0;"
        self.assertEqual(find_direct_join_violations(self.sources), [])
