"""The Semgrep gate reads one pinned release, scans only source suffixes and knows which planted lines to expect."""

import ast
import contextlib
from datetime import date, timedelta
import io
import re
import sys
import unittest
from unittest import mock

from tools import semgrep_gate
from tools.semgrep_gate import (
    AUDIT_RULE,
    EXCEPTIONS,
    Exemption,
    GateError,
    PACKS,
    ROOT,
    excepted,
    exception_problems,
    expected_lines,
    launcher,
    pinned_version,
    scanned,
)

EXPECTED_AUDIT_RULES = (
    "r/python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit",
)
COMMON = ".config/lefthook/scripts/common.py"
# The committed common.py exception: its expiry and lines come from tools/semgrep_gate.py, so a renewal or a
# re-adoption that moves the excepted calls does not need a test edit.
COMMON_EXEMPTION = EXCEPTIONS[(COMMON, AUDIT_RULE)]
FIRST_LINE = COMMON_EXEMPTION.lines[0]
SECOND_LINE = COMMON_EXEMPTION.lines[-1]
# A common.py line the exception does not name.
UNEXCEPTED_LINE = max(COMMON_EXEMPTION.lines) + 1
AFTER_COMMITTED_EXPIRY = date.fromisoformat(COMMON_EXEMPTION.expires) + timedelta(days=1)
CI = ROOT / ".github" / "workflows" / "ci.yml"
SEMGREP_SELF_TEST = "          python3 tools/semgrep_gate.py --self-test"
RUFF_SELF_TEST = "          python3 tools/ruff_gate.py --self-test"


def subprocess_popen_lines(source: str) -> list[int]:
    """Return the starting lines of subprocess.Popen calls in Python source."""
    tree = ast.parse(source)
    module_names = set()
    popen_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            module_names.update(alias.asname or alias.name for alias in node.names if alias.name == "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess" and node.level == 0:
            popen_names.update(alias.asname or alias.name for alias in node.names if alias.name == "Popen")

    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Name) and function.id in popen_names:
            lines.append(node.lineno)
        elif (
            isinstance(function, ast.Attribute)
            and function.attr == "Popen"
            and isinstance(function.value, ast.Name)
            and function.value.id in module_names
        ):
            lines.append(node.lineno)
    return lines


def scanners_python_problems(workflow: str) -> list[str]:
    """Check that the scanners job puts the launcher Python on PATH before both scanners."""
    job = re.search(r"^  scanners:$", workflow, re.MULTILINE)
    if job is None:
        return ["missing scanners job"]
    scanners = re.split(r"^  [a-z][a-z0-9_-]*:$", workflow[job.end():], maxsplit=1, flags=re.MULTILINE)[0]
    steps = re.split(r"^      - ", scanners, flags=re.MULTILINE)[1:]
    setup = next(
        (
            (index, step)
            for index, step in enumerate(steps)
            if re.search(r"^(?:        )?uses: actions/setup-python@", step, re.MULTILINE)
        ),
        None,
    )
    if setup is None:
        return ["scanners job is missing actions/setup-python"]
    setup_index, setup_step = setup
    version = re.search(r"^          python-version:([^#\n]+)", setup_step, re.MULTILINE)
    allowed_version = rf"\A{re.escape(semgrep_gate.SEMGREP_PYTHON)}(?:\.[0-9]+)?\Z"
    if version is None or re.fullmatch(allowed_version, version[1].strip().strip("\"'")) is None:
        return [f"scanners setup-python must use Python {semgrep_gate.SEMGREP_PYTHON}"]
    problems = []
    for scanner, command in (("Semgrep", SEMGREP_SELF_TEST), ("Ruff", RUFF_SELF_TEST)):
        self_tests = [index for index, step in enumerate(steps) if command in step.splitlines()]
        if not self_tests or any(index <= setup_index for index in self_tests):
            problems.append(f"scanners setup-python must run before the {scanner} self-test")
    return problems


class ScannersPythonTests(unittest.TestCase):
    def test_committed_workflow_sets_up_the_launcher_python(self):
        """The committed workflow sets up the scanner interpreter before both self-tests."""
        self.assertEqual(scanners_python_problems(CI.read_text(encoding="utf-8")), [])

    def test_refuses_missing_wrong_or_late_setup(self):
        """Removing, changing or moving the setup step each produces a problem."""
        workflow = CI.read_text(encoding="utf-8")
        setup = re.compile(
            r"^      - uses: actions/setup-python@[^\n]+\n        with:\n          python-version:[^\n]+\n",
            re.MULTILINE,
        ).search(workflow, workflow.index("\n  scanners:\n"))
        self.assertIsNotNone(setup)
        without_setup = workflow[:setup.start()] + workflow[setup.end():]
        semgrep_end = without_setup.index("\n      - ", without_setup.index(SEMGREP_SELF_TEST)) + 1
        cases = {
            "missing actions/setup-python": without_setup,
            f"must use Python {semgrep_gate.SEMGREP_PYTHON}": (
                workflow[:setup.start()] + setup[0].replace(semgrep_gate.SEMGREP_PYTHON, "3.13") + workflow[setup.end():]
            ),
            "must run before the Semgrep self-test": (
                without_setup[:semgrep_end] + setup[0] + without_setup[semgrep_end:]
            ),
        }
        for problem, changed in cases.items():
            with self.subTest(problem=problem):
                self.assertNotEqual(workflow, changed)
                self.assertIn(problem, " ".join(scanners_python_problems(changed)))

    def test_refuses_ruff_steps_before_setup(self):
        """Moving or copying the Ruff step before setup-python produces a problem."""
        workflow = CI.read_text(encoding="utf-8")
        scanners_start = workflow.index("\n  scanners:\n")
        setup_start = workflow.index("\n      - uses: actions/setup-python@", scanners_start)
        ruff_start = workflow.rindex("\n      - ", scanners_start, workflow.index(RUFF_SELF_TEST, scanners_start))
        ruff_end = workflow.find("\n      - ", workflow.index(RUFF_SELF_TEST, ruff_start))
        if ruff_end == -1:
            ruff_end = len(workflow)
        ruff_step = workflow[ruff_start:ruff_end]
        for case, suffix in (("moved", workflow[ruff_end:]), ("copied", workflow[ruff_start:])):
            with self.subTest(case=case):
                changed = workflow[:setup_start] + ruff_step + workflow[setup_start:ruff_start] + suffix
                self.assertIn("must run before the Ruff self-test", " ".join(scanners_python_problems(changed)))

    def test_refuses_missing_scanner_self_test(self):
        """Each scanner must have a self-test step."""
        workflow = CI.read_text(encoding="utf-8")
        for scanner, command in (("Semgrep", SEMGREP_SELF_TEST), ("Ruff", RUFF_SELF_TEST)):
            with self.subTest(scanner=scanner):
                changed = workflow.replace(command + "\n", "")
                self.assertNotEqual(workflow, changed)
                self.assertIn(f"must run before the {scanner} self-test", " ".join(scanners_python_problems(changed)))

    def with_scanners_python(self, workflow: str, setting: str) -> str:
        """Return workflow with the scanners setup-python python-version set to setting."""
        setup_at = workflow.index("\n      - uses: actions/setup-python@", workflow.index("\n  scanners:\n"))
        line = re.search(r"^          python-version:[^\n]*$", workflow[setup_at:], re.MULTILINE)
        if line is None:
            self.fail("scanners setup-python is missing python-version")
        suffix = f" {setting}" if setting else ""
        return workflow[:setup_at + line.start()] + f"          python-version:{suffix}" + workflow[setup_at + line.end():]

    @staticmethod
    def launcher_versions() -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return the python-version settings accepted and refused for the launcher line SEMGREP_PYTHON."""
        line = semgrep_gate.SEMGREP_PYTHON
        major, minor = (int(part) for part in line.split("."))
        accepted = (f'"{line}"', f'"{line}.11"', f"'{line}.11'", f"{line}.0")
        refused = (
            f'"{major}.{minor - 1}"', f'"{major}.{minor + 1}"', f'"{line}0"', f'"{line}.x"', f'"{line}rc1"',
            '""', "''", "", f'"{line}."', f'"{line}.11.1"', f'"{major}x{minor}"',
        )
        return accepted, refused

    def check_launcher_versions(self, workflow: str) -> None:
        """Assert that the scanners check accepts and refuses the versions derived from the launcher line."""
        accepted, refused = self.launcher_versions()
        for setting in accepted:
            with self.subTest(line=semgrep_gate.SEMGREP_PYTHON, accepted=setting):
                self.assertEqual(scanners_python_problems(self.with_scanners_python(workflow, setting)), [])
        expected = [f"scanners setup-python must use Python {semgrep_gate.SEMGREP_PYTHON}"]
        for setting in refused:
            with self.subTest(line=semgrep_gate.SEMGREP_PYTHON, refused=setting):
                self.assertEqual(scanners_python_problems(self.with_scanners_python(workflow, setting)), expected)

    def test_accepts_patch_pin_of_the_launcher_python(self):
        """Both the minor line and a patch pin of that minor are accepted."""
        workflow = CI.read_text(encoding="utf-8")
        for accepted in self.launcher_versions()[0]:
            with self.subTest(version=accepted):
                self.assertEqual(scanners_python_problems(self.with_scanners_python(workflow, accepted)), [])

    def test_refuses_python_versions_outside_the_launcher_minor(self):
        """Other minors, pre-releases, non-numeric patches and empty versions are refused."""
        workflow = CI.read_text(encoding="utf-8")
        expected = [f"scanners setup-python must use Python {semgrep_gate.SEMGREP_PYTHON}"]
        for refused in self.launcher_versions()[1]:
            with self.subTest(version=refused):
                self.assertEqual(scanners_python_problems(self.with_scanners_python(workflow, refused)), expected)

    def test_versions_follow_a_moved_launcher_line(self):
        """When SEMGREP_PYTHON moves to another line, the derived versions move with it and the old line is refused."""
        workflow = CI.read_text(encoding="utf-8")
        old_line = semgrep_gate.SEMGREP_PYTHON
        major, minor = (int(part) for part in old_line.split("."))
        for moved in (f"{major}.{minor + 1}", f"{major}.{minor + 10}"):
            with self.subTest(moved=moved), mock.patch.object(semgrep_gate, "SEMGREP_PYTHON", moved):
                self.check_launcher_versions(workflow)
                self.assertEqual(
                    scanners_python_problems(self.with_scanners_python(workflow, f'"{old_line}"')),
                    [f"scanners setup-python must use Python {moved}"],
                )


class PinTests(unittest.TestCase):
    def test_reads_the_single_pin(self):
        self.assertEqual(pinned_version("# comment\nsemgrep==1.183.0\n"), "1.183.0")

    def test_refuses_a_missing_pin(self):
        with self.assertRaises(GateError):
            pinned_version("semgrep>=1.0\n")

    def test_refuses_two_pins(self):
        with self.assertRaises(GateError):
            pinned_version("semgrep==1.0.0\nsemgrep==1.1.0\n")

    def test_committed_requirements_pin_one_release(self):
        self.assertRegex(pinned_version(semgrep_gate.REQUIREMENTS.read_text(encoding="utf-8")), r"^\d+\.\d+\.\d+$")


class TargetTests(unittest.TestCase):
    def test_keeps_scanned_suffixes_in_order(self):
        paths = ["web/a.mjs", "README.md", "src/B.cs", "tools/c.py", ".github/workflows/ci.yml", "LICENSE"]
        self.assertEqual(scanned(paths), ["web/a.mjs", "src/B.cs", "tools/c.py", ".github/workflows/ci.yml"])

    def test_empty_list_scans_nothing(self):
        self.assertEqual(scanned([]), [])

    def test_refuses_a_path_outside_the_repository(self):
        for path in ("../outside.py", "/etc/passwd.py", "src/../../outside.cs"):
            with self.subTest(path=path), self.assertRaises(GateError):
                scanned(["tools/a.py", path])

    def test_keeps_a_dash_name_inside_the_repository(self):
        self.assertEqual(scanned(["-rf.py"]), ["-rf.py"])

    def test_refuses_more_than_the_bound(self):
        with self.assertRaises(GateError):
            scanned(["a.py"] * (semgrep_gate.MAX_TARGETS + 1))


class LauncherTests(unittest.TestCase):
    def test_prefers_uvx_and_pins_the_release(self):
        with mock.patch.object(semgrep_gate.shutil, "which", side_effect=lambda name: f"/bin/{name}"):
            self.assertEqual(launcher("1.2.3")[:6], ["/bin/uvx", "--quiet", "--python", "3.14", "--from", "semgrep==1.2.3"])

    def test_falls_back_to_pipx_by_name(self):
        with mock.patch.object(semgrep_gate.shutil, "which", side_effect=lambda name: "/bin/pipx" if name == "pipx" else None):
            self.assertEqual(
                launcher("1.2.3")[:7],
                ["/bin/pipx", "run", "--python", "3.14", "--fetch-missing-python", "--spec", "semgrep==1.2.3"],
            )

    def test_fails_without_a_launcher(self):
        with mock.patch.object(semgrep_gate.shutil, "which", return_value=None), self.assertRaises(GateError):
            launcher("1.2.3")


class RunTests(unittest.TestCase):
    def test_launcher_failure_without_json_includes_exit_code_and_stderr(self):
        """Exit code 1 with empty stdout preserves the launcher error."""
        completed = semgrep_gate.subprocess.CompletedProcess([], 1, stdout="", stderr="pipx: API rate limit exceeded")
        with (
            mock.patch.object(semgrep_gate.subprocess, "run", return_value=completed),
            self.assertRaisesRegex(GateError, "exited 1 without a JSON report: pipx: API rate limit exceeded"),
        ):
            semgrep_gate.run(["semgrep"], ["tools/semgrep_gate.py"], ())

    def test_rejects_malformed_json_reports_with_stderr(self):
        """Valid JSON with an unexpected report shape preserves the scanner error."""
        reports = (
            "[]", "{}", '{"results": {}}', '{"results": [], "errors": "x"}',
            '{"results": [1]}', '{"results": [], "errors": [1]}',
        )
        for report in reports:
            completed = semgrep_gate.subprocess.CompletedProcess([], 1, stdout=report, stderr="bad Semgrep report")
            with (
                self.subTest(report=report),
                mock.patch.object(semgrep_gate.subprocess, "run", return_value=completed),
                self.assertRaisesRegex(GateError, "exited 1 with a malformed JSON report: bad Semgrep report"),
            ):
                semgrep_gate.run(["semgrep"], ["tools/semgrep_gate.py"], ())

    def test_invalid_utf8_stdout_preserves_stderr(self):
        """Invalid subprocess stdout bytes reach the existing missing-report error."""
        command = [
            sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\xfe'); sys.stderr.write('bad bytes')",
        ]
        with self.assertRaisesRegex(GateError, "exited 0 without a JSON report: bad bytes"):
            semgrep_gate.run(command, ["tools/semgrep_gate.py"], ())


class PlantedTests(unittest.TestCase):
    def test_marks_only_lines_ending_in_the_mark(self):
        self.assertEqual(expected_lines("a // planted\nb\nc planted  \nplanted d\n"), {1, 3})

    def test_every_planted_file_has_a_case_and_a_negative(self):
        for name, text in semgrep_gate.PLANTED.items():
            lines = text.splitlines()
            self.assertTrue(expected_lines(text), f"{name}: no planted line")
            self.assertLess(len(expected_lines(text)), len([line for line in lines if line.strip()]), name)

    def test_keeps_the_fixture_order_regex_from_pr_248(self):
        self.assertIn("(?:\\.[A-Za-z_$][\\w$]*|\\[[^\\]]+\\])+", semgrep_gate.FIXTURE_ORDER_REGEX)


class ExceptionTests(unittest.TestCase):
    def test_finds_subprocess_popen(self):
        """A qualified Popen call is reported."""
        self.assertEqual(subprocess_popen_lines("import subprocess\nsubprocess.Popen([])\n"), [2])

    def test_finds_aliased_subprocess_popen(self):
        """A Popen call through a module alias is reported."""
        self.assertEqual(subprocess_popen_lines("import subprocess as sp\nsp.Popen([])\n"), [2])

    def test_finds_imported_popen(self):
        """A directly imported Popen call is reported."""
        self.assertEqual(subprocess_popen_lines("from subprocess import Popen\nPopen([])\n"), [2])

    def test_finds_aliased_imported_popen(self):
        """A call through a directly imported Popen alias is reported."""
        self.assertEqual(subprocess_popen_lines("from subprocess import Popen as P\nP([])\n"), [2])

    def test_reports_multiline_call_start(self):
        """A multiline call is reported at its starting line."""
        self.assertEqual(subprocess_popen_lines("import subprocess\nsubprocess.Popen(\n    []\n)\n"), [2])

    def test_preserves_multiple_calls_on_one_line(self):
        """Each call on a shared line is reported."""
        source = "import subprocess\nsubprocess.Popen([]); subprocess.Popen([])\n"
        self.assertEqual(subprocess_popen_lines(source), [2, 2])

    def test_ignores_other_popen_attribute(self):
        """A Popen attribute from another module is ignored."""
        self.assertEqual(subprocess_popen_lines("import other\nother.Popen([])\n"), [])

    def test_ignores_os_popen(self):
        """An os.popen call is ignored."""
        self.assertEqual(subprocess_popen_lines("import os\nos.popen('command')\n"), [])

    def test_accepts_before_expiry(self):
        """An exception is accepted before its expiry date."""
        exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "C", "2026-11-10", "reason", (1,))}
        self.assertEqual(exception_problems(exceptions, date(2026, 11, 19)), [])

    def test_accepts_on_expiry_day(self):
        """An exception is accepted on its expiry date."""
        exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "C", "2026-11-10", "reason", (1,))}
        self.assertEqual(exception_problems(exceptions, date(2026, 11, 20)), [])

    def test_refuses_the_day_after_expiry(self):
        """An exception is refused the day after its expiry date."""
        exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "C", "2026-11-10", "reason", (1,))}
        problems = exception_problems(exceptions, date(2026, 11, 21))
        self.assertEqual(len(problems), 1)
        self.assertIn("expired on 2026-11-20", problems[0])

    def test_refuses_category_outside_a_to_d(self):
        """Category E outside A-D is refused."""
        exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "E", "2026-11-10", "reason", (1,))}
        problems = exception_problems(exceptions, date(2026, 11, 10))
        self.assertEqual(len(problems), 1)
        self.assertIn("category 'E' outside A-D", problems[0])

    def test_refuses_unparseable_date(self):
        """An unparseable date in an exception entry is refused."""
        for invalid in ("not-a-date", "2026-13-40", "2026-02-29"):
            with self.subTest(invalid=invalid):
                exceptions = {("a.py", AUDIT_RULE): Exemption(invalid, "C", "2026-11-10", "reason", (1,))}
                problems = exception_problems(exceptions, date(2026, 11, 10))
                self.assertEqual(len(problems), 1)
                self.assertIn("unparseable", problems[0])

    def test_refuses_empty_reason(self):
        """An empty or whitespace reason is refused."""
        for reason in ("", "   "):
            with self.subTest(reason=reason):
                exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "C", "2026-11-10", reason, (1,))}
                problems = exception_problems(exceptions, date(2026, 11, 10))
                self.assertEqual(len(problems), 1)
                self.assertIn("empty reason", problems[0])

    def test_committed_exceptions_give_no_problem(self):
        """The committed EXCEPTIONS give no problem on 2026-11-10."""
        self.assertEqual(exception_problems(EXCEPTIONS, date(2026, 11, 10)), [])

    def test_common_exemption_lines_start_the_excepted_calls(self):
        """The excepted lines equal the subprocess.Popen call lines of common.py."""
        source = (ROOT / COMMON).read_text(encoding="utf-8")
        configured_lines = sorted(COMMON_EXEMPTION.lines)
        call_lines = sorted(subprocess_popen_lines(source))
        self.assertEqual(configured_lines, call_lines, f"{COMMON}: configured lines {configured_lines}, parsed call lines {call_lines}")

    def test_excepted_matches_relative_and_absolute_paths(self):
        """excepted is true for relative path and absolute path under ROOT."""
        rel_finding = {
            "path": ".config/lefthook/scripts/common.py",
            "check_id": AUDIT_RULE,
            "start": {"line": FIRST_LINE},
        }
        abs_finding = {
            "path": str(ROOT / ".config/lefthook/scripts/common.py"),
            "check_id": AUDIT_RULE,
            "start": {"line": SECOND_LINE},
        }
        self.assertTrue(excepted(rel_finding, EXCEPTIONS))
        self.assertTrue(excepted(abs_finding, EXCEPTIONS))

    def test_excepted_false_for_another_rule_or_file(self):
        """excepted is false for another rule on the file and the same rule on another file."""
        other_rule = {
            "path": ".config/lefthook/scripts/common.py",
            "check_id": "other.rule",
            "start": {"line": FIRST_LINE},
        }
        other_file = {
            "path": "tools/semgrep_gate.py",
            "check_id": AUDIT_RULE,
            "start": {"line": FIRST_LINE},
        }
        self.assertFalse(excepted(other_rule, EXCEPTIONS))
        self.assertFalse(excepted(other_file, EXCEPTIONS))

    def test_excepted_false_for_line_outside_lines(self):
        """excepted is false for an excepted file and rule on a line outside lines."""
        finding = {
            "path": ".config/lefthook/scripts/common.py",
            "check_id": AUDIT_RULE,
            "start": {"line": UNEXCEPTED_LINE},
        }
        self.assertFalse(excepted(finding, EXCEPTIONS))

    def test_refuses_empty_lines(self):
        """exception_problems refuses an exception entry with empty lines."""
        exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "C", "2026-11-10", "reason", ())}
        problems = exception_problems(exceptions, date(2026, 11, 10))
        self.assertEqual(problems, ["a.py: no lines"])

    def test_refuses_non_positive_line(self):
        """exception_problems refuses a line number that is not a positive integer."""
        exceptions = {("a.py", AUDIT_RULE): Exemption("2026-11-20", "C", "2026-11-10", "reason", (0,))}
        problems = exception_problems(exceptions, date(2026, 11, 10))
        self.assertEqual(problems, ["a.py: line 0 is not a positive integer"])


class MainTests(unittest.TestCase):
    def main_with(
        self,
        argv: list[str],
        today: date,
        findings: list[dict] | tuple = (),
        targets: tuple[str, ...] | list[str] = ("a.py",),
    ) -> tuple[int, mock.MagicMock, str]:
        """Run main with launcher, date, scanned, run and stderr patched; return status, the run mock and stderr."""
        stderr = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(semgrep_gate, "launcher", return_value=["semgrep"]))
            mock_date = stack.enter_context(mock.patch.object(semgrep_gate, "date", wraps=date))
            mock_date.today.return_value = today
            stack.enter_context(mock.patch.object(semgrep_gate, "scanned", return_value=list(targets)))
            fake_run = stack.enter_context(mock.patch.object(semgrep_gate, "run", return_value=list(findings)))
            stack.enter_context(mock.patch("sys.stderr", stderr))
            status = semgrep_gate.main(argv)
            return status, fake_run, stderr.getvalue()

    def test_main_without_self_test_passes_packs_and_audit_rules(self):
        """main without --self-test passes PACKS + AUDIT_RULES as packs to run."""
        status, fake_run, _ = self.main_with(["a.py"], date(2026, 11, 10))
        self.assertEqual(status, 0)
        fake_run.assert_called_once()
        self.assertEqual(fake_run.call_args.args[2], PACKS + EXPECTED_AUDIT_RULES)

    def test_self_test_passes_audit_rules(self):
        """--self-test passes AUDIT_RULES as packs to run."""
        with mock.patch.object(semgrep_gate, "run", return_value=[]) as fake_run:
            semgrep_gate.self_test(["semgrep"])
            fake_run.assert_called_once()
            self.assertEqual(fake_run.call_args.args[2], EXPECTED_AUDIT_RULES)

    def test_main_fails_on_an_expired_exception(self):
        """main returns 1 and names the entry when an exception has expired."""
        status, fake_run, stderr = self.main_with([], AFTER_COMMITTED_EXPIRY)
        self.assertEqual(status, 1)
        fake_run.assert_not_called()
        self.assertIn(".config/lefthook/scripts/common.py", stderr)

    def test_main_drops_excepted_findings_and_reports_non_excepted(self):
        """main drops an excepted finding and still reports and returns 1 for a non-excepted one."""
        excepted_finding = {
            "path": ".config/lefthook/scripts/common.py",
            "check_id": AUDIT_RULE,
            "start": {"line": FIRST_LINE},
            "extra": {"message": "dangerous subprocess call"},
        }
        active_finding = {
            "path": "tools/other.py",
            "check_id": AUDIT_RULE,
            "start": {"line": 10},
            "extra": {"message": "dangerous subprocess call"},
        }
        status, _, output = self.main_with(
            ["tools/other.py"],
            date(2026, 11, 10),
            findings=[excepted_finding, active_finding],
            targets=["tools/other.py"],
        )
        self.assertEqual(status, 1)
        self.assertNotIn("common.py", output)
        self.assertIn("tools/other.py:10:", output)

    def test_self_test_fails_on_an_expired_exception(self):
        """main with --self-test returns 1 and never calls run when an exception has expired."""
        status, fake_run, stderr = self.main_with(["--self-test"], AFTER_COMMITTED_EXPIRY)
        self.assertEqual(status, 1)
        fake_run.assert_not_called()
        self.assertIn(".config/lefthook/scripts/common.py", stderr)

    def test_main_drops_excepted_line_and_reports_unexcepted_line(self):
        """main drops a common.py finding on an excepted line and reports one on a line the exception omits."""
        excepted_finding = {
            "path": ".config/lefthook/scripts/common.py",
            "check_id": AUDIT_RULE,
            "start": {"line": FIRST_LINE},
            "extra": {"message": "dangerous subprocess call"},
        }
        active_finding = {
            "path": ".config/lefthook/scripts/common.py",
            "check_id": AUDIT_RULE,
            "start": {"line": UNEXCEPTED_LINE},
            "extra": {"message": "dangerous subprocess call"},
        }
        status, _, output = self.main_with(
            [".config/lefthook/scripts/common.py"],
            date(2026, 11, 10),
            findings=[excepted_finding, active_finding],
            targets=[".config/lefthook/scripts/common.py"],
        )
        self.assertEqual(status, 1)
        self.assertNotIn(f":{FIRST_LINE}:", output)
        self.assertIn(f"{COMMON}:{UNEXCEPTED_LINE}:", output)

    def test_self_test_arguments_include_local_and_audit_rules_without_packs(self):
        """self_test invokes semgrep with local rules and audit rule but without registry packs."""
        completed = semgrep_gate.subprocess.CompletedProcess([], 0, '{"results": [], "errors": []}', "")
        with mock.patch.object(semgrep_gate.subprocess, "run", return_value=completed) as fake_sub_run:
            semgrep_gate.self_test(["semgrep"])
            fake_sub_run.assert_called()
            args = fake_sub_run.call_args.args[0]
            pairs = list(zip(args, args[1:]))
            self.assertIn(("--config", str(ROOT / ".config" / "semgrep")), pairs)
            self.assertIn(("--config", EXPECTED_AUDIT_RULES[0]), pairs)
            for pack in PACKS:
                self.assertNotIn(pack, args)


if __name__ == "__main__":
    unittest.main()
