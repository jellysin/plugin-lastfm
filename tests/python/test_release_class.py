"""Release-triggering pull requests need a changed file in the packaged plugin."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import console
import tools.release_class as release_class
from tools.attribution import AttributionError
from tools.release_class import PRODUCT_PATHS, changed_files, check, git, judged_message, main, plant, product_files, release_as_footer, releasing_lines

ROOT = Path(__file__).resolve().parents[2]


class LineTests(unittest.TestCase):
    def test_release_please_header_title_forms_in_both_directions(self):
        """Accept release-please's type, scope, mark and separator grammar."""
        cases = (
            ("1!: d", True),
            ("ci/x!: d", True),
            ("ci.x!: d", True),
            ("\u00e9!: d", True),
            ("fix:", True),
            ("fix:\u00a0b", True),
            ("fix #12 in ci", True),
            ("ci(a)BREAKING CHANGE: g", True),
            ("fix(a \u2028): b", True),
            ("ci #12 in fix", False),
            ("fix(): u", False),
            ("fix(ci (actions)): u", False),
            ("chore()!: d", False),
            ("fix :b", False),
            ("fix (ci): b", False),
            ("ci ok!: d", False),
        )
        for title, releases in cases:
            with self.subTest(title=title):
                self.assertEqual([title] if releases else [], releasing_lines(title, ""))

    def test_release_please_description_forms_in_both_directions(self):
        """Reparse hash footers while leaving ordinary references and URLs safe."""
        cases = (
            ("Closes #1ci!: b", True),
            ("> #1ci!: b", True),
            ("f #ix: b", True),
            ("BREAKING CHANGE #1", True),
            ("\u2028f #\tix: b", True),
            ("Fixes #12", False),
            ("fix #12", False),
            ("Closes #12 fix: b", False),
            ("Closes: fix: b", False),
            ("see https://example.invalid/a!b", False),
        )
        for body, releases in cases:
            with self.subTest(body=body):
                self.assertEqual([body.lstrip()] if releases else [], releasing_lines("ci: a", body))

    def test_visible_types_release_without_regard_to_scope_or_case(self):
        """feat, fix, perf and revert release with any scope, case or spacing."""
        for title in ("feat: add view", "FIX(ci): update check", "perf(web): speed up", "Revert: restore plugin", "fix:no space"):
            with self.subTest(title=title):
                self.assertEqual([title], releasing_lines(title, ""))

    def test_feature_type_releases_with_or_without_scope(self):
        """Release-please 17.6.0 treats feature as a releasing type."""
        for title in ("feature: add view", "feature(ci): add check"):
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

    def test_headers_and_breaking_markers_after_leading_space_count(self):
        """Indented headers and breaking markers count, but prose does not."""
        text = "before fix: prose\n fix: indented\n```\nfix: fenced line\n```\nBREAKING CHANGE: fenced or not"
        self.assertEqual(["fix: indented", "fix: fenced line", "BREAKING CHANGE: fenced or not"], releasing_lines("BREAKING CHANGE: title prose", text))
        self.assertEqual([], releasing_lines("prefix fix: not a header", "BREAKING CHANGE without colon"))

    def test_indented_footer_triggers_and_nontriggers(self):
        """Indented release triggers count while list items, quotes and prose do not."""
        cases = (
            ("Refs: x\n    fix: b", ["fix: b"], None),
            ("Refs: x\n\n    fix: b", ["fix: b"], None),
            ("Refs: x\n    plain\n    fix: b", ["fix: b"], None),
            ("Refs: x\n  feat!: b", ["feat!: b"], None),
            ("Refs: x\n  - fix: b", [], None),
            ("Refs: x\n\n> fix: b", [], None),
            ("Refs: fix: b", [], None),
            ("text\n\n    fix: b", ["fix: b"], None),
            ("Refs: x\n\ufefffix: b", ["fix: b"], None),
            ("Refs: x\n    BREAKING CHANGE: gone", ["BREAKING CHANGE: gone"], None),
            ("Refs: x\n    Release-As: 1.2.3", [], "1.2.3"),
            ("Release-As: 1.2.3END_NESTED_COMMIT", [], "1.2.3"),
        )
        for body, expected_lines, expected_footer in cases:
            with self.subTest(body=body):
                self.assertEqual(expected_lines, releasing_lines("ci: a", body))
                self.assertEqual(expected_footer, release_as_footer(body))

    def test_hyphenated_breaking_marker_counts_inside_prose(self):
        """Only the hyphenated breaking marker also releases within a text line."""
        self.assertEqual(["This is BREAKING-CHANGE: gone"], releasing_lines("ci: update", "This is BREAKING-CHANGE: gone"))
        self.assertEqual([], releasing_lines("ci: update", "This is BREAKING CHANGE: gone\nThis is BREAKING-CHANGE gone"))

    def test_nested_commits_use_release_please_split_order(self):
        """Nested headers and bodies release once, after the joined main message."""
        cases = (
            ("BEGIN_NESTED_COMMIT\n    fix: b\nEND_NESTED_COMMIT", ["fix: b"]),
            ("BEGIN_NESTED_COMMIT fix: b END_NESTED_COMMIT", ["fix: b"]),
            ("BEGIN_NESTED_COMMIT\nci: b\n\nfix: c\nEND_NESTED_COMMIT", ["fix: c"]),
            ("BEGIN_NESTED_COMMIT fix: b", ["fix: b"]),
            ("BEGIN_NESTED_COMMIT\nci: b\nEND_NESTED_COMMIT", []),
            ("x\n\nBEGIN_NESTED_COMMITci: b\nEND_NESTED_COMMITfix: c", ["fix: c"]),
            ("fix: main\nBEGIN_NESTED_COMMIT fix: nested END_NESTED_COMMIT", ["fix: main", "fix: nested"]),
        )
        for body, expected in cases:
            with self.subTest(body=body):
                self.assertEqual(expected, releasing_lines("ci: a", body))


class ProductTests(unittest.TestCase):
    def test_each_package_path_exists(self):
        """A moved source tree fails here instead of silently leaving the list."""
        for path in PRODUCT_PATHS:
            with self.subTest(path=path):
                target = ROOT / path
                self.assertTrue(target.is_dir() if path.endswith("/") else target.is_file())

    def test_exact_files_and_descendants_are_product(self):
        """Every packaged tree and metadata file is a product file."""
        files = ["src/JellySin.Plugin.Lastfm/Plugin.cs", "web/account.ts", "plugin.json", "runtime-dependencies.json", "Directory.Build.props", "tsconfig.json", "tools/bundle-catalogs.mjs", "LICENSE"]
        self.assertEqual(files, product_files(files))

    def test_every_web_build_script_that_writes_files_is_product(self):
        """A new generator in the web build must join the list."""
        build = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["scripts"]["build"]
        scripts = [word for word in build.split() if word.startswith("tools/")]
        writers = [script for script in scripts if "writeFile" in (ROOT / script).read_text(encoding="utf-8")]
        self.assertEqual(["tools/bundle-catalogs.mjs"], writers)
        self.assertEqual(writers, product_files(writers))

    def test_toolchain_pins_are_not_product(self):
        """Updating a build tool alone cuts no release."""
        self.assertEqual([], product_files(["global.json", "package.json", "package-lock.json", ".node-version"]))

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
        self.assertEqual(([], [], None), check(self.repository, self.event("ci: update", "")))

    def test_commit_override_replaces_title_and_body_only_when_nonempty(self):
        """The first non-empty override replaces the entire squash message."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        cases = (
            ("fix: releasing title", "fix: outer body\nBEGIN_COMMIT_OVERRIDE\nci: safe\nEND_COMMIT_OVERRIDE", []),
            ("ci: safe title", "BEGIN_COMMIT_OVERRIDE\nfeature: inner release", ["feature: inner release"]),
            ("fix: releasing title", "prefix BEGIN_COMMIT_OVERRIDE END_COMMIT_OVERRIDE suffix", ["fix: releasing title"]),
        )
        for title, body, expected in cases:
            with self.subTest(title=title, body=body):
                lines, products, release_as = check(self.repository, self.event(title, body))
                self.assertEqual((expected, [], None), (lines, products, release_as))

    def test_second_override_start_ends_first_override(self):
        """Only text before a second start marker belongs to the first override."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        cases = (
            ("BEGIN_COMMIT_OVERRIDE\nci: x\nBEGIN_COMMIT_OVERRIDE\nfix: y\nEND_COMMIT_OVERRIDE", []),
            ("BEGIN_COMMIT_OVERRIDE\nci: x", []),
            ("BEGIN_COMMIT_OVERRIDE\nci: x\nBEGIN_NESTED_COMMIT fix: b END_NESTED_COMMIT", ["fix: b"]),
        )
        for body, expected in cases:
            with self.subTest(body=body):
                self.assertEqual((expected, [], None), check(self.repository, self.event("fix: a", body)))

    def test_blank_forms_around_a_block_are_trimmed_like_javascript(self):
        """A hash header counts only on the first line, so a leftover blank line would hide it."""
        for blank in ("\ufeff", "\u00a0", "\u2028", "\u3000"):
            with self.subTest(blank=blank):
                override = f"BEGIN_COMMIT_OVERRIDE\n{blank}\nfix #12\n{blank}END_COMMIT_OVERRIDE"
                self.assertEqual(["fix #12"], releasing_lines(*judged_message("ci: safe", override)))
                nested = f"BEGIN_NESTED_COMMIT\n{blank}\nfix #12\n{blank}END_NESTED_COMMIT"
                self.assertEqual(["fix #12"], releasing_lines("ci: safe", nested))
                empty = f"BEGIN_COMMIT_OVERRIDE\n{blank}\nEND_COMMIT_OVERRIDE"
                self.assertEqual(("fix: title", empty), judged_message("fix: title", empty))

    def test_blank_forms_only_python_knows_are_kept(self):
        """JavaScript trims neither form, so the word next to one is no release type there."""
        for blank in ("\u0085", "\u001c", "\u001f"):
            with self.subTest(blank=blank):
                self.assertEqual([], releasing_lines(f"{blank}fix: note", f"fix{blank}: note"))
                self.assertIsNone(release_as_footer(f"{blank}Release-As: 1.2.3"))
                override = f"BEGIN_COMMIT_OVERRIDE\n{blank}\nfix #12\nEND_COMMIT_OVERRIDE"
                self.assertEqual([], releasing_lines(*judged_message("ci: safe", override)))
        self.assertEqual([], releasing_lines("fix\u3000: note", ""))

    def test_release_as_on_the_first_override_line_is_reported(self):
        """The footer also counts when it is the whole override block."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        body = "BEGIN_COMMIT_OVERRIDE\nRelease-As: 1.0.0\nEND_COMMIT_OVERRIDE"
        self.assertEqual(([], [], "1.0.0"), check(self.repository, self.event("ci: prepare", body)))

    def test_override_marker_in_the_title_has_no_effect(self):
        """Release-please reads the block from the description only."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        self.assertEqual(([], [], None), check(self.repository, self.event("ci: BEGIN_COMMIT_OVERRIDE fix: cut", "")))

    def test_product_commit_on_a_diverged_base_is_not_counted(self):
        """Only the changes of the pull request count, not later ones on main."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        git(self.repository, "checkout", "--quiet", "--detach", self.base)
        moved = plant(self.repository, "web/account.ts", "later\n")
        self.assertEqual([".github/workflows/ci.yml"], changed_files(self.repository, moved, self.head))

    def test_unknown_commit_is_an_error(self):
        """A well-formed SHA that the repository lacks never passes silently."""
        with self.assertRaises(AttributionError):
            changed_files(self.repository, "f" * 40, self.base)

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
        event = self.event("ci: update workflow", "This is Release-As: 1.2.3")
        self.assertEqual((0, "Release class check: non-releasing title and text; 0 product file(s)\n", ""), console.run(main, ["--repository", str(self.repository), "--event", str(event)]))
        event = self.event("chore: update workflow", "fix: hidden release")
        code, output, errors = console.run(main, ["--repository", str(self.repository), "--event", str(event)])
        self.assertEqual((1, ""), (code, output))
        self.assertIn("fix: hidden release", errors)

    def test_release_as_footer_warns_with_only_strict_version(self):
        """A Release-As footer passes, but never without a safe warning."""
        self.head = plant(self.repository, ".github/workflows/ci.yml", "name: CI\n")
        warning = "::warning title=Release-As footer::A Release-As footer forces release 1.2.3\n"
        summary = "Release class check: releasing title and text; 0 product file(s)\n"
        for body in (
            "Release-As: 1.2.3",
            "notes\n\nrelease-as: 1.2.3",
            "Release-As:1.2.3",
            "Release-As #1.2.3",
            "Release-As # 1.2.3",
            "Release-As:\u00a01.2.3",
            "Release-As #\ufeff1.2.3",
            "Release-As: 1.2.3 please",
            "Release-As: 1.2.3please",
            "Release-As: soon 1.2.3",
            "Release-As:\u30001.2.3",
            "Release-As: ::error title=Injected::1.2.3",
            "Release-As: 1.2.3\ufeff",
            "Release-As: 1.2.3\u00a0please",
            "BEGIN_NESTED_COMMIT\nci: x\n\nRelease-As: 1.2.3\u3000END_NESTED_COMMIT",
            "Release-As: 1.2.3::error title=Injected::bad",
            "Release-As: 1.2.3\n\nCloses #5",
            " Release-As: 1.2.3",
            "Release-As: 9.9.9\nBEGIN_COMMIT_OVERRIDE\nci: safe\n\nRelease-As: 1.2.3\nEND_COMMIT_OVERRIDE",
        ):
            with self.subTest(body=body):
                event = self.event("ci: update", body)
                self.assertEqual((0, warning + summary, ""), console.run(main, ["--repository", str(self.repository), "--event", str(event)]))
        for body in (
            "This is Release-As: 1.2.3",
            "- Release-As: 1.2.3",
            "Release-As: soon",
            "Release-As: ::error title=Injected::bad",
        ):
            with self.subTest(body=body):
                event = self.event("ci: update", body)
                self.assertEqual((0, "Release class check: non-releasing title and text; 0 product file(s)\n", ""), console.run(main, ["--repository", str(self.repository), "--event", str(event)]))
        event = self.event("fix: releasing title", "Release-As: 1.2.3")
        code, output, errors = console.run(main, ["--repository", str(self.repository), "--event", str(event)])
        self.assertEqual((1, ""), (code, output))
        self.assertIn("CI check keeps the old title", errors)

    def test_release_as_footer_reads_every_accepted_version_form(self):
        """Release-please also takes a v prefix, a prerelease and build data."""
        for version in ("v1.2.3", "1.2", "1.2.3-rc.1", "1.2.3+b1"):
            with self.subTest(version=version):
                self.assertEqual(version, release_as_footer(f"Release-As:  {version}"))
        self.assertIsNone(release_as_footer("BREAKING CHANGE: gone"))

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
        self.assertEqual((0, "Release class self-test: 7 cases behaved as required\n", ""), (code, output, errors))

    def test_self_test_fails_when_a_rule_is_removed(self):
        """Dropping either half of the decision is noticed by the self-test."""
        for name, broken in (("releasing_lines", []), ("product_files", ["web/account.ts"]), ("product_files", [])):
            with self.subTest(name=name, broken=broken), patch.object(release_class, name, return_value=broken):
                code, _, errors = console.run(main, ["--self-test"])
                self.assertEqual(2, code)
                self.assertIn("wrong decision", errors)

    def test_edited_text_workflow_rechecks_both_tools_without_long_ci(self):
        """Text edits get a separate short run and do not cancel the CI run."""
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        workflow = (ROOT / ".github/workflows/pr-text.yml").read_text(encoding="utf-8")
        self.assertIn("name: Pull request text\n", workflow)
        self.assertIn("types: [opened, synchronize, edited, reopened, ready_for_review]", workflow)
        self.assertNotIn("edited", ci.split("  pull_request:\n", 1)[1].split("\n  workflow_dispatch:", 1)[0])
        self.assertIn("permissions:\n  contents: read\n  pull-requests: read\n", workflow)
        self.assertIn("timeout-minutes: 5", workflow)
        self.assertIn("group: pr-text-${{ github.event.pull_request.number }}", workflow)
        self.assertIn("cancel-in-progress: true", workflow)
        self.assertIn("runs-on: ubuntu-24.04", workflow)
        for line in ("uses: actions/checkout@", "uses: actions/setup-python@"):
            pin = next(part.strip() for part in ci.splitlines() if line in part)
            self.assertIn(pin, workflow)
        for line in ("fetch-depth: 0", "persist-credentials: false", "python-version-file: .python-version", 'python tools/attribution.py --event "$RUNNER_TEMP/pull-request.json"', 'python tools/release_class.py --event "$RUNNER_TEMP/pull-request.json"'):
            self.assertIn(line, workflow)
        self.assertIn('"context": "Pull request text"', (ROOT / ".github/rulesets/main.json").read_text(encoding="utf-8"))
        self.assertNotIn("${{ github.event.pull_request.title", workflow)
        self.assertNotIn("${{ github.event.pull_request.body", workflow)

    def test_text_workflow_reads_live_request_before_both_checks(self):
        """Live text replaces only title and body, retaining event commit SHAs."""
        workflow = (ROOT / ".github/workflows/pr-text.yml").read_text(encoding="utf-8")
        read_step = workflow.split("      - name: Read current pull request text\n", 1)[1].split("      - name:", 1)[0]
        self.assertIn("GH_TOKEN: ${{ github.token }}", read_step)
        self.assertIn("NUMBER: ${{ github.event.pull_request.number }}", read_step)
        self.assertIn('gh api "repos/$GITHUB_REPOSITORY/pulls/$NUMBER" > "$RUNNER_TEMP/live.json"', read_step)
        self.assertIn('jq --slurpfile live "$RUNNER_TEMP/live.json" \'.pull_request.title = $live[0].title | .pull_request.body = $live[0].body\' "$GITHUB_EVENT_PATH" > "$RUNNER_TEMP/pull-request.json"', read_step)
        self.assertLess(workflow.index("      - name: Read current pull request text"), workflow.index("      - name: Refuse credit lines"))
        self.assertLess(workflow.index("      - name: Read current pull request text"), workflow.index("      - name: Refuse release triggers"))
        self.assertNotIn("--jq '{pull_request: .}'", workflow)


if __name__ == "__main__":
    unittest.main()
