"""Detect tests that release a held favourite run before joining it."""

import re
import unittest
from pathlib import Path

NON_CODE = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\\n])*"')
RUN_ORDER = re.compile(
    r"\bvar\s+(?P<inferred>\w+)\s*=\s*new\s+ManualResetEventSlim\s*\("
    r"|\bManualResetEventSlim\s+(?P<typed>\w+)\s*(?=[=;])"
    r"|(?<![\w.])(?P<released>\w+)\s*\.\s*Set\s*\(\s*\)\s*;"
    r"|\b(?P<join>RunToEndAsync)\s*\("
)


def find_run_order_violations(source: str) -> tuple[list[int], int]:
    """Return offending call lines and the count of calls within tests."""
    code = NON_CODE.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), source)
    violations = []
    calls = 0
    events = set()
    in_test = released = False
    for line_number, line in enumerate(code.splitlines(), start=1):
        if line.strip().startswith(("[Fact", "[Theory")):
            in_test = True
            events.clear()
            released = False
        if in_test:
            for token in RUN_ORDER.finditer(line):
                event = token["inferred"] or token["typed"]
                if event:
                    events.add(event)
                elif token["released"] in events:
                    released = True
                elif token["join"]:
                    calls += 1
                    if released:
                        violations.append(line_number)
    return violations, calls


class FavouriteRunOrderTests(unittest.TestCase):
    def test_test_tree_joins_before_releasing(self):
        root = Path(__file__).resolve().parents[2]
        test_tree = root / "tests/JellySin.Plugin.Lastfm.Tests"
        violations = []
        calls = 0
        for path in sorted(test_tree.rglob("*.cs")):
            lines, found = find_run_order_violations(path.read_text(encoding="utf-8-sig"))
            calls += found
            violations.extend(f"{path.relative_to(root)}:{line}" for line in lines)
        self.assertGreater(calls, 0, "No RunToEndAsync calls found in C# tests")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_planted_old_order_reports_call_line(self):
        source = """[Fact]
        using var release = new ManualResetEventSlim();
        release.Set();
        await runs.RunToEndAsync(userId, ct);
        """
        self.assertEqual(find_run_order_violations(source), ([4], 1))

    def test_join_before_release_passes(self):
        source = """[Fact]
        using ManualResetEventSlim release = new();
        var ended = runs.RunToEndAsync(userId, ct);
        release.Set();
        await ended;
        """
        self.assertEqual(find_run_order_violations(source), ([], 1))

    def test_release_in_another_test_passes(self):
        source = """[Fact]
        using var release = new ManualResetEventSlim();
        release.Set();
        [Theory]
        await runs.RunToEndAsync(userId, ct);
        """
        self.assertEqual(find_run_order_violations(source), ([], 1))

    def test_commented_out_code_is_ignored(self):
        source = """[Fact]
        using var release = new ManualResetEventSlim();
        // release.Set();
        /* release.Set();
         * await runs.RunToEndAsync(userId, ct);
         */
        // using var other = new ManualResetEventSlim();
        other.Set();
        var ended = runs.RunToEndAsync(userId, ct);
        release.Set();
        // await runs.RunToEndAsync(userId, ct);
        """
        self.assertEqual(find_run_order_violations(source), ([], 1))
