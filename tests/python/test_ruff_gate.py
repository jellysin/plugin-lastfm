"""The Ruff gate reads one pinned release, scans only Python files and verifies the Codacy pattern set."""

from datetime import date
import io
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import ruff_gate  # noqa: E402 - module imported after sys.path manipulation
from ruff_gate import (  # noqa: E402 - module imported after sys.path manipulation
    GateError,
    PLANTED_PY,
    checks_executable_bit,
    exception_problems,
    host_checks_executable_bit,
    launcher,
    pinned_version,
    planted_lines,
)
from semgrep_gate import (  # noqa: E402 - module imported after sys.path manipulation
    MAX_TARGETS,
    expected_lines,
)

ENTRY = '".config/lefthook/scripts/common.py" = ["S603"]'
NOTE = "# expires 2026-11-20 (MEL C, entered 2026-11-10): rendered by Praetor"
PY = frozenset({".py"})
COMMON = ".config/lefthook/scripts/common.py"


def config(*lines: str) -> str:
    """Return ruff.toml text with one select code and the given per-file-ignores lines."""
    return "\n".join(['[lint]', 'select = ["S603"]', "", "[lint.per-file-ignores]", *lines, ""])


def refused_rows(text: str) -> list[str]:
    """Return the per-file rows that are not the plain path of a file, or that name common.py."""
    rows = tomllib.loads(text)["lint"].get("per-file-ignores", {})
    paths = {row: (ruff_gate.ROOT / row).resolve() for row in rows}
    return [row for row, path in paths.items() if not path.is_file() or path == ruff_gate.ROOT / COMMON]


class PinTests(unittest.TestCase):
    """The requirements file pins exactly one Ruff release with `==`."""

    def test_committed_requirements_pin_one_release(self):
        """The committed file pins a plain major.minor.patch release."""
        version = pinned_version(
            ruff_gate.REQUIREMENTS.read_text(encoding="utf-8"),
            package="ruff",
            source=ruff_gate.REQUIREMENTS,
        )
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")

    def test_refuses_package_mismatch(self):
        """A pin for another package does not count as a Ruff pin."""
        with self.assertRaises(GateError):
            pinned_version("semgrep==1.183.0\n", package="ruff", source=ruff_gate.REQUIREMENTS)

    def test_refuses_two_pins(self):
        """Two Ruff pins are refused rather than one picked."""
        with self.assertRaises(GateError):
            pinned_version("ruff==0.17.4\nruff==0.17.5\n", package="ruff", source=ruff_gate.REQUIREMENTS)

    def test_refuses_a_missing_pin(self):
        """A range is not a pin."""
        with self.assertRaises(GateError):
            pinned_version("ruff>=0.17.0\n", package="ruff", source=ruff_gate.REQUIREMENTS)


class TargetTests(unittest.TestCase):
    """Only repository Python files reach Ruff, and at most MAX_TARGETS of them."""

    def test_keeps_py_only(self):
        """Files without the .py suffix are dropped, order kept."""
        paths = ["tools/ruff_gate.py", "README.md", "src/Plugin.cs", "tests/python/test_ruff_gate.py", "web/app.js"]
        self.assertEqual(ruff_gate.scanned(paths, suffixes=PY), ["tools/ruff_gate.py", "tests/python/test_ruff_gate.py"])

    def test_empty_list_returns_empty(self):
        """No paths give no targets."""
        self.assertEqual(ruff_gate.scanned([], suffixes=PY), [])

    def test_refuses_a_path_outside_the_repository(self):
        """A path that resolves outside the repository is refused, relative or absolute."""
        for path in ("../outside.py", "/etc/passwd.py", "tools/../../outside.py"):
            with self.subTest(path=path), self.assertRaises(GateError):
                ruff_gate.scanned(["tools/ruff_gate.py", path], suffixes=PY)

    def test_refuses_more_than_the_bound(self):
        """One path over the bound is refused."""
        with self.assertRaises(GateError):
            ruff_gate.scanned(["a.py"] * (MAX_TARGETS + 1), suffixes=PY)

    def test_accepts_exactly_the_bound(self):
        """Exactly MAX_TARGETS paths are accepted."""
        targets = ruff_gate.scanned(["a.py"] * MAX_TARGETS, suffixes=PY)
        self.assertEqual(len(targets), MAX_TARGETS)


class ConfigTests(unittest.TestCase):
    """ruff.toml is the only rule source and holds a plain, sorted pattern list."""

    def test_ruff_toml_structure(self):
        """The select list is non-empty, sorted and unique, with no ignore or extend-select keys."""
        data = tomllib.loads(ruff_gate.CONFIG.read_text(encoding="utf-8"))
        lint = data.get("lint", {})
        select = lint.get("select", [])
        self.assertTrue(select)
        self.assertEqual(select, sorted(select))
        self.assertEqual(len(select), len(set(select)))
        self.assertNotIn("ignore", lint)
        self.assertNotIn("extend-select", lint)
        self.assertNotIn("extend-per-file-ignores", lint)

    def test_committed_exceptions_are_dated_and_current(self):
        """Every committed per-file exception carries a note and has not expired."""
        self.assertEqual(exception_problems(ruff_gate.CONFIG.read_text(encoding="utf-8"), date.today()), [])

    def test_select_holds_the_shebang_rules(self):
        """EXE001 through EXE005 are enabled in the select list."""
        data = tomllib.loads(ruff_gate.CONFIG.read_text(encoding="utf-8"))
        select = data.get("lint", {}).get("select", [])
        for rule in ("EXE001", "EXE002", "EXE003", "EXE004", "EXE005"):
            self.assertIn(rule, select)

    def test_committed_exceptions_name_one_file_other_than_common(self):
        """Every committed per-file row is the plain path of a file other than the hook runner Praetor renders."""
        self.assertEqual(refused_rows(ruff_gate.CONFIG.read_text(encoding="utf-8")), [])

    def test_accepts_the_plain_path_of_another_file(self):
        """A row that names one existing file is allowed."""
        self.assertEqual(refused_rows(config('"tools/ruff_gate.py" = ["S603"]')), [])

    def test_refuses_rows_that_can_cover_common(self):
        """The path of common.py, a folder, a missing file and every pattern form are refused."""
        for row in (
            COMMON, f"./{COMMON}", "common.py", "**/common.py", "*.py", ".config/*", ".config/lefthook/scripts",
            ".config/lefthook/scripts/{common,x}.py", ".config/lefthook/scripts/commo[n].py", "!tools/*.py",
        ):
            with self.subTest(row=row):
                self.assertEqual(refused_rows(config(f'"{row}" = ["S603"]')), [row])


class ExceptionTests(unittest.TestCase):
    """A per-file exception needs a dated note on the line above it and fails after that date."""

    def test_accepts_a_dated_exception_before_expiry(self):
        """A noted exception is valid before its date."""
        self.assertEqual(exception_problems(config(NOTE, ENTRY), date(2026, 11, 10)), [])

    def test_accepts_an_exception_on_its_expiry_day(self):
        """The expiry day itself is still valid."""
        self.assertEqual(exception_problems(config(NOTE, ENTRY), date(2026, 11, 20)), [])

    def test_refuses_an_exception_the_day_after_expiry(self):
        """The day after the date, the exception is reported as expired."""
        problems = exception_problems(config(NOTE, ENTRY), date(2026, 11, 21))
        self.assertEqual(len(problems), 1)
        self.assertIn("expired on 2026-11-20", problems[0])

    def test_refuses_an_exception_without_a_note(self):
        """An exception with no note above it is reported."""
        problems = exception_problems(config("", ENTRY), date(2026, 11, 10))
        self.assertEqual(len(problems), 1)
        self.assertIn("without a", problems[0])

    def test_refuses_a_note_without_category_or_reason(self):
        """A note that lacks the MEL category or the reason is no note."""
        for note in ("# expires 2026-11-20: rendered by Praetor", "# expires 2026-11-20 (MEL C, entered 2026-11-10): "):
            with self.subTest(note=note):
                self.assertEqual(len(exception_problems(config(note, ENTRY), date(2026, 11, 10))), 1)

    def test_no_exceptions_give_no_problems(self):
        """A file without per-file-ignores has nothing to check."""
        self.assertEqual(exception_problems('[lint]\nselect = ["S603"]\n', date(2026, 11, 10)), [])

    def test_refuses_malformed_toml(self):
        """A configuration with TOML syntax errors raises GateError."""
        with self.assertRaises(GateError) as context:
            exception_problems("[lint\n", date(2026, 11, 10))
        self.assertIn("ruff.toml", str(context.exception))
        self.assertIn("not valid TOML", str(context.exception))

    def test_refuses_impossible_calendar_date(self):
        """An impossible calendar date in an exception note raises GateError."""
        note = "# expires 2026-13-40 (MEL B, entered 2026-11-10): reason"
        with self.assertRaises(GateError) as context:
            exception_problems(config(note, ENTRY), date(2026, 11, 10))
        self.assertIn("ruff.toml", str(context.exception))
        self.assertIn("2026-13-40", str(context.exception))

    def test_checks_leap_year_boundary(self):
        """February 29 is refused in a common year and accepted in a leap year."""
        non_leap = "# expires 2026-02-29 (MEL B, entered 2026-11-10): reason"
        with self.assertRaises(GateError) as context:
            exception_problems(config(non_leap, ENTRY), date(2026, 11, 10))
        self.assertIn("ruff.toml", str(context.exception))
        self.assertIn("2026-02-29", str(context.exception))
        leap = "# expires 2028-02-29 (MEL B, entered 2028-01-10): reason"
        self.assertEqual(exception_problems(config(leap, ENTRY), date(2028, 2, 29)), [])

    def test_main_fails_on_an_expired_exception(self):
        """The gate exits 1 before scanning when an exception has expired."""
        with tempfile.TemporaryDirectory() as directory:
            expired = Path(directory) / "ruff.toml"
            expired.write_text(config(NOTE, ENTRY), encoding="utf-8")
            with (
                mock.patch.object(ruff_gate, "CONFIG", expired),
                mock.patch.object(ruff_gate, "launcher", return_value=["ruff"]),
                mock.patch.object(ruff_gate, "date", wraps=date) as today,
                mock.patch.object(ruff_gate, "run") as run,
            ):
                today.today.return_value = date(2026, 11, 21)
                self.assertEqual(ruff_gate.main([]), 1)
                run.assert_not_called()


class LauncherTests(unittest.TestCase):
    """The launcher starts the pinned Ruff through uvx, or pipx when uvx is absent."""

    def test_prefers_uvx_and_pins_ruff(self):
        """uvx wins when both launchers exist."""
        with mock.patch("shutil.which", side_effect=lambda name: f"/bin/{name}"):
            self.assertEqual(
                launcher("1.2.3", package="ruff"),
                ["/bin/uvx", "--quiet", "--python", "3.14", "--from", "ruff==1.2.3", "ruff"],
            )

    def test_falls_back_to_pipx_by_name(self):
        """pipx runs the same pin when uvx is missing."""
        with mock.patch("shutil.which", side_effect=lambda name: "/bin/pipx" if name == "pipx" else None):
            self.assertEqual(
                launcher("1.2.3", package="ruff"),
                ["/bin/pipx", "run", "--python", "3.14", "--fetch-missing-python", "--spec", "ruff==1.2.3", "ruff"],
            )

    def test_refuses_without_a_launcher(self):
        """No uvx and no pipx is a gate error that names Ruff."""
        with mock.patch("shutil.which", return_value=None), self.assertRaisesRegex(GateError, "to run ruff"):
            launcher("1.2.3", package="ruff")


class RunTests(unittest.TestCase):
    """The run helper runs Ruff check, bounds its report size and captures stderr on failure."""

    def test_launcher_failure_without_json_includes_exit_code_and_stderr(self):
        """Exit code 1 with an absent or invalid report preserves the launcher error."""
        for report in (None, "not JSON"):
            def fake_run(arguments, *, stderr, content=report, **kwargs):
                """Return exit code 1 and optionally leave an invalid report."""
                if content is not None:
                    Path(arguments[arguments.index("--output-file") + 1]).write_text(content, encoding="utf-8")
                stderr.write("pipx: API rate limit exceeded")
                return mock.Mock(returncode=1)

            with (
                self.subTest(report=report),
                mock.patch("subprocess.run", side_effect=fake_run),
                self.assertRaisesRegex(GateError, "exited 1 without a JSON report: pipx: API rate limit exceeded"),
            ):
                ruff_gate.run(["ruff"], ["tools/ruff_gate.py"])

    def test_oversized_report_raises_gate_error(self):
        """A report file larger than MAX_REPORT_BYTES raises GateError."""
        def fake_run(arguments, **kwargs):
            out_idx = arguments.index("--output-file") + 1
            Path(arguments[out_idx]).write_bytes(b"[" + b" " * 98 + b"]")
            return mock.Mock(returncode=0)

        with (
            mock.patch.object(ruff_gate, "MAX_REPORT_BYTES", 10),
            mock.patch("subprocess.run", side_effect=fake_run),
            self.assertRaisesRegex(GateError, "exceeds the limit of 10 bytes"),
        ):
            ruff_gate.run(["ruff"], ["tools/ruff_gate.py"])

    def test_rejects_malformed_json_reports_with_stderr(self):
        """Valid JSON with an unexpected report shape preserves the scanner error."""
        for report in ("{}", "[1]"):
            def fake_run(arguments, *, stderr, content=report, **kwargs):
                """Write a malformed report and return exit code 1."""
                Path(arguments[arguments.index("--output-file") + 1]).write_text(content, encoding="utf-8")
                stderr.write("bad Ruff report")
                return mock.Mock(returncode=1)

            with (
                self.subTest(report=report),
                mock.patch("subprocess.run", side_effect=fake_run),
                self.assertRaisesRegex(GateError, "exited 1 with a malformed JSON report: bad Ruff report"),
            ):
                ruff_gate.run(["ruff"], ["tools/ruff_gate.py"])

    def test_exit_code_two_raises_gate_error_with_stderr(self):
        """Exit code 2 raises GateError carrying stderr text."""
        def fake_run(arguments, **kwargs):
            """Simulate a subprocess failure by writing to stderr and returning exit code 2."""
            stderr = kwargs.get("stderr")
            if stderr:
                stderr.write("unexpected failure in ruff check")
                stderr.flush()
            return mock.Mock(returncode=2)

        with (
            mock.patch("subprocess.run", side_effect=fake_run),
            self.assertRaisesRegex(GateError, "unexpected failure in ruff check"),
        ):
            ruff_gate.run(["ruff"], ["tools/ruff_gate.py"])


class MainTests(unittest.TestCase):
    """The gate's exit status separates findings from failures to run."""

    def test_returns_two_when_config_missing(self):
        """A missing ruff.toml is a failure to run, not a clean scan."""
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "ruff.toml"
            with (
                mock.patch.object(ruff_gate, "CONFIG", missing),
                mock.patch.object(ruff_gate, "launcher", return_value=["ruff"]),
            ):
                self.assertEqual(ruff_gate.main([]), 2)

    def test_main_bounds_findings_to_max_printed(self):
        """201 fake findings print 200 lines plus one summary line and return 1."""
        fake_findings = [
            {"filename": "a.py", "location": {"row": i, "column": 1}, "code": "E999", "message": "msg"}
            for i in range(1, 202)
        ]
        stderr = io.StringIO()
        with (
            mock.patch.object(ruff_gate, "launcher", return_value=["ruff"]),
            mock.patch.object(ruff_gate, "run", return_value=fake_findings),
            mock.patch.object(ruff_gate, "scanned", return_value=["a.py"]),
            # Exception expiry has its own tests; this one must not read the clock.
            mock.patch.object(ruff_gate, "exception_problems", return_value=[]),
            mock.patch("sys.stderr", stderr),
        ):
            status = ruff_gate.main(["a.py"])
            self.assertEqual(status, 1)
        lines = [line for line in stderr.getvalue().splitlines() if line]
        self.assertEqual(len(lines), 201)
        self.assertEqual(lines[-1], "ruff-gate: 1 more findings not shown")


class BoundedReadTests(unittest.TestCase):
    """Files read under a size bound are accepted at the bound and refused when larger."""

    def test_read_bounded_refuses_one_byte_over_and_accepts_at_limit(self):
        """read_bounded refuses a file one byte over its limit and accepts one at the limit."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.txt"
            path.write_bytes(b"x" * 10)
            self.assertEqual(ruff_gate.read_bounded(path, 10), "x" * 10)
            with self.assertRaises(GateError):
                ruff_gate.read_bounded(path, 9)


class PlantedTests(unittest.TestCase):
    """The self-test plants cases to verify rule enforcement across platforms."""

    def test_planted_file_starts_with_a_marked_shebang(self):
        """PLANTED_PY begins with a marked shebang on line 1."""
        self.assertTrue(PLANTED_PY.splitlines()[0].startswith("#!"))
        self.assertIn(1, planted_lines(PLANTED_PY, True))

    def test_planted_shebang_is_not_expected_when_the_bit_is_unchecked(self):
        """Line 1 is omitted from expected lines where Ruff skips the executable bit."""
        lines = planted_lines(PLANTED_PY, False)
        self.assertNotIn(1, lines)
        self.assertEqual(lines, expected_lines(PLANTED_PY) - {1})

    def self_test_with(self, rows: set[int], bit_checked: bool) -> list[str]:
        """Run self_test with Ruff reporting the given rows and the host decision given."""
        findings = [{"location": {"row": row}} for row in sorted(rows)]
        with (
            mock.patch.object(ruff_gate, "run", return_value=findings),
            mock.patch.object(ruff_gate, "host_checks_executable_bit", return_value=bit_checked),
        ):
            return ruff_gate.self_test(["ruff"])

    def test_self_test_requires_the_shebang_where_the_bit_is_checked(self):
        """Where the bit is checked, a missing line-1 finding fails the self-test."""
        rows = expected_lines(PLANTED_PY)
        self.assertEqual(self.self_test_with(rows, True), [])
        self.assertEqual(self.self_test_with(rows - {1}, True), ["planted.py:1: planted case not reported"])

    def test_self_test_refuses_the_shebang_where_the_bit_is_unchecked(self):
        """Where the bit is unchecked, a line-1 finding is an unmarked report."""
        rows = expected_lines(PLANTED_PY)
        self.assertEqual(self.self_test_with(rows - {1}, False), [])
        self.assertEqual(self.self_test_with(rows, False), ["planted.py:1: reported but not planted"])


WSL2 = "5.15.167.4-microsoft-standard-WSL2"


class PlatformTests(unittest.TestCase):
    """The executable-bit decision follows Ruff's WSL detection, container exception included."""

    def test_linux_checks_the_bit(self):
        """A Linux kernel without the WSL mark keeps the bit checked."""
        self.assertTrue(checks_executable_bit(True, True, "6.17.0-cachyos", False))

    def test_wsl_outside_a_container_skips_the_bit(self):
        """WSL2 and the capitalised WSL1 kernel string both skip the bit."""
        self.assertFalse(checks_executable_bit(True, True, WSL2, False))
        self.assertFalse(checks_executable_bit(True, True, "4.4.0-19041-Microsoft", False))

    def test_container_on_wsl_checks_the_bit(self):
        """A container on a WSL2 host has Unix file modes, so the bit is checked."""
        self.assertTrue(checks_executable_bit(True, True, WSL2, True))

    def test_boundaries_without_wsl(self):
        """An unreadable kernel or a non-Linux POSIX system checks the bit; a non-POSIX system never does."""
        self.assertTrue(checks_executable_bit(True, True, None, False))
        self.assertTrue(checks_executable_bit(True, False, WSL2, False))
        self.assertFalse(checks_executable_bit(False, False, None, False))

    def host(self, files: dict[str, str], present: frozenset[str] = frozenset()) -> bool:
        """Return the host decision on Linux with the given readable files and existing paths."""
        return host_checks_executable_bit(files.get, present.__contains__, True, "linux")

    def test_host_reads_osrelease_then_version(self):
        """The kernel string comes from osrelease, or from /proc/version when osrelease is unreadable."""
        self.assertFalse(self.host({"/proc/sys/kernel/osrelease": WSL2}))
        self.assertFalse(self.host({"/proc/version": f"Linux version {WSL2}"}))
        self.assertTrue(self.host({"/proc/sys/kernel/osrelease": "6.17.0", "/proc/version": WSL2}))

    def test_host_detects_containers(self):
        """Container files and cgroup marks each turn WSL detection off."""
        wsl = {"/proc/sys/kernel/osrelease": WSL2}
        self.assertTrue(self.host(wsl, frozenset({"/.dockerenv"})))
        self.assertTrue(self.host(wsl, frozenset({"/run/.containerenv"})))
        self.assertTrue(self.host({**wsl, "/proc/self/cgroup": "0::/KubePods/burstable/pod1"}))
        self.assertFalse(self.host({**wsl, "/proc/self/cgroup": "0::/user.slice"}))


if __name__ == "__main__":
    unittest.main()
