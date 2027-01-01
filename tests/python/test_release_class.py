"""Release-triggering pull requests need a changed file in the packaged plugin."""

import json
import tempfile
import unittest
from pathlib import Path

import console
from tools.attribution import AttributionError
from tools.release_class import PRODUCT_PATHS, changed_files, check, git, main, plant, product_files, releasing_lines

ROOT = Path(__file__).resolve().parents[2]


class LineTests(unittest.TestCase):
    def test_visible_types_release_without_regard_to_scope_or_case(self):
        """feat, fix, perf and revert release with any scope, case or spacing."""
        for title in ("feat: add view", "FIX(ci): update check", "perf(web): speed up", "Revert: restore plugin", "fix:no space"):
            with self.subTest(title=title):
                self.assertEqual([title], releasing_lines(title, ""))

    def test_any_type_with_bang_and_breaking_body_releases(self):
        """A breaking mark releases whatever the commit type is."""
        text = "chore!: change build\nBREAKING CHANGE: remove API\nBREAKING-CHANGE: remove option"
        self.assertEqual(["chore!: change build", "BREAKING CHANGE: remove API", "BREAKING-CHANGE: remove option"], releasing_lines("docs: notes", text))
        self.assertEqual(["build(ci)!: change build"], releasing_lines("build(ci)!: change build", ""))

    def test_safe_types_and_release_as_are_not_judged(self):
        """Other types and an explicit Release-As footer are left alone."""
        self.assertEqual([], releasing_lines("ci: update workflow", "Release-As: 1.2.3\nThis fixes a bug."))
        self.assertEqual([], releasing_lines("docs: guide", "build(ci): ordinary build change"))

    def test_only_headers_and_breaking_markers_at_line_start_count(self):
        """Prose and indented text never count; a fenced line does, the stricter reading."""
        text = "before fix: prose\n fix: indented\n```\nfix: fenced line\n```\nBREAKING CHANGE: fenced or not"
        self.assertEqual(["fix: fenced line", "BREAKING CHANGE: fenced or not"], releasing_lines("BREAKING CHANGE: title prose", text))
        self.assertEqual([], releasing_lines("prefix fix: not a header", "BREAKING CHANGE without colon"))


class ProductTests(unittest.TestCase):
    def test_each_package_path_exists(self):
        """A moved source tree fails here instead of silently leaving the list."""
        for path in PRODUCT_PATHS:
            with self.subTest(path=path):
                target = ROOT / path
                self.assertTrue(target.is_dir() if path.endswith("/") else target.is_file())

    def test_exact_files_and_descendants_are_product(self):
        """Every packaged tree and metadata file is a product file."""
        files = ["src/JellySin.Plugin.Lastfm/Plugin.cs", "web/account.ts", "plugin.json", "runtime-dependencies.json", "Directory.Build.props", "LICENSE"]
        self.assertEqual(files, product_files(files))

    def test_near_matches_and_support_paths_are_not_product(self):
        """Similar names, CI, tests, tools and docs are not product files."""
        files = ["web/", "webhook/x", "plugin.json.bak", "src/JellySin.Plugin.Lastfm/", "src/JellySin.Plugin.LastfmExtra/x", ".github/workflows/ci.yml", "tests/python/test_release_class.py", "tools/release_class.py", "docs/guide.md", "lefthook.yml", "renovate.json"]
        self.assertEqual([], product_files(files))


class GitFixture(unittest.TestCase):
    def setUp(self):
        """Create a scratch repository with one commit as the base."""
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.repository = Path(scratch.name)
        git(self.repository, "init", "--quiet")
        self.base = plant(self.repository, "README.md", "first\n")

    def event(self, title, body, base=None, head=None):
        """Write a pull request event between two commits and return its path."""
        path = self.repository / "event.json"
        before = self.base if base is None else base
        after = self.head if head is None else head
        path.write_text(json.dumps({"pull_request": {"title": title, "body": body, "base": {"sha": before}, "head": {"sha": after}}}), encoding="utf-8")
        return path


class DiffTests(GitFixture):
    def test_diff_uses_event_base_and_head_and_names_changed_files(self):
        """The changed files come from the two commits the event names."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        self.assertEqual([".github/workflows/ci.yml"], changed_files(self.repository, self.base, self.head))
        self.assertEqual(([], []), check(self.repository, self.event("ci: update", "")))

    def test_invalid_sha_and_empty_diff_fail_closed(self):
        """A short or foreign commit name and an empty diff are errors."""
        self.head = self.base
        for bad in ("HEAD", "f" * 39, "g" * 40, "f" * 65, None):
            with self.subTest(bad=bad), self.assertRaisesRegex(AttributionError, "full base and head"):
                changed_files(self.repository, bad, self.head)
        with self.assertRaisesRegex(AttributionError, "no changed files"):
            changed_files(self.repository, self.base, self.head)

    def test_renamed_product_file_still_counts_as_changed(self):
        """Moving a file out of the package still changes the package."""
        old = plant(self.repository, "web/old.ts", "old\n")
        (self.repository / "docs").mkdir()
        git(self.repository, "mv", "web/old.ts", "docs/old.ts")
        git(self.repository, "-c", "user.name=Self Test", "-c", "user.email=self-test@example.invalid", "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "test: rename")
        new = git(self.repository, "rev-parse", "HEAD").strip()
        self.assertEqual(["docs/old.ts", "web/old.ts"], changed_files(self.repository, old, new))
        self.assertEqual(["web/old.ts"], product_files(changed_files(self.repository, old, new)))


class CliTests(GitFixture):
    def test_workflow_only_fix_is_refused_with_remedy(self):
        """The title of pull request 387 is refused and the message says what to do."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        for title in ("fix(ci): update workflow", "ci!: change process"):
            with self.subTest(title=title):
                code, output, errors = console.run(main, ["--repository", str(self.repository), "--event", str(self.event(title, ""))])
                self.assertEqual((1, ""), (code, output))
                self.assertIn(title, errors)
                self.assertIn("use ci:, build:, test:, docs: or chore:", errors)
                self.assertIn("push again or close and reopen", errors)

    def test_safe_title_passes_and_body_trigger_is_refused(self):
        """A ci title passes, but a fix line in the description does not."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        event = self.event("ci: update workflow", "Release-As: 1.2.3")
        self.assertEqual((0, "Release class check: non-releasing title and text; 0 product file(s)\n", ""), console.run(main, ["--repository", str(self.repository), "--event", str(event)]))
        event = self.event("chore: update workflow", "fix: hidden release")
        code, output, errors = console.run(main, ["--repository", str(self.repository), "--event", str(event)])
        self.assertEqual((1, ""), (code, output))
        self.assertIn("fix: hidden release", errors)

    def test_product_change_allows_releasing_title(self):
        """A fix that changes the plugin may release."""
        self.head = plant(self.repository, "src/JellySin.Plugin.Lastfm/Plugin.cs", "plugin\n")
        event = self.event("fix: correct plugin", "")
        self.assertEqual((0, "Release class check: releasing title and text; 1 product file(s)\n", ""), console.run(main, ["--repository", str(self.repository), "--event", str(event)]))

    def test_non_pull_request_event_passes_without_git_diff(self):
        """A push event has nothing to judge."""
        event = self.repository / "event.json"
        event.write_text('{"ref":"refs/heads/main"}', encoding="utf-8")
        self.assertEqual((0, "Release class check: no pull request to judge\n", ""), console.run(main, ["--repository", str(self.repository / "missing"), "--event", str(event)]))

    def test_unreadable_input_and_missing_event_return_two(self):
        """Missing or unreadable input is an error, never a pass."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        event = self.event("fix: update", "", base="HEAD")
        cases = (["--repository", str(self.repository)], ["--event", str(self.repository / "missing.json")], ["--repository", str(self.repository), "--event", str(event)])
        for arguments in cases:
            with self.subTest(arguments=arguments):
                code, output, errors = console.run(main, arguments)
                self.assertEqual((2, ""), (code, output))
                self.assertIn("Release class check failed", errors)

    def test_empty_diff_returns_two(self):
        """A pull request without changed files is an error."""
        self.head = self.base
        event = self.event("fix: update", "")
        code, output, errors = console.run(main, ["--repository", str(self.repository), "--event", str(event)])
        self.assertEqual((2, ""), (code, output))
        self.assertIn("no changed files", errors)


class WiringTests(unittest.TestCase):
    def test_ci_runs_self_test_before_event_check(self):
        """CI proves the check on planted commits before it trusts it."""
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("python tools/release_class.py --self-test\n          python tools/release_class.py --event \"$GITHUB_EVENT_PATH\"", workflow)
        self.assertLess(workflow.index("python tools/attribution.py --event"), workflow.index("python tools/release_class.py --self-test"))

    def test_planted_self_test_is_available_without_leaking_output(self):
        """The self-test prints its result line only."""
        code, output, errors = console.run(main, ["--self-test"])
        self.assertEqual((0, "Release class self-test: 5 cases behaved as required\n", ""), (code, output, errors))


if __name__ == "__main__":
    unittest.main()
