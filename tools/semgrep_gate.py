"""Run the repository's Semgrep rules: the registry packs CI used before, the audit rule Codacy applies and local rules.

`make verify-all`, the lefthook pre-commit job and the CI scanners job all start Semgrep through this file, so the
three run one pinned release (.config/semgrep/requirements.txt) with one rule set. With no file arguments it scans
every tracked source file; with arguments it scans those that have a scanned suffix. The scan also runs the audit rule
Codacy applies (issue #271). `--self-test` writes planted cases to a temporary directory and requires the local rules
plus that rule to report exactly the planted lines. The planted cases are not committed, so the repository's own
scanners never see them.
"""

import argparse
from datetime import date
import json
from pathlib import Path
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from textwrap import indent
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / ".config" / "semgrep" / "requirements.txt"
LOCAL_RULES = ROOT / ".config" / "semgrep"
PACKS = ("p/csharp", "p/typescript", "p/javascript", "p/python", "p/github-actions")
# Codacy applies this Opengrep audit rule and none of PACKS holds it (issue #271).
# Registry reference; the rule text is not copied here.
AUDIT_RULE = "python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit"
AUDIT_RULES = (f"r/{AUDIT_RULE}",)


class Exemption(NamedTuple):
    """One declared exception: expiry, MEL category, entry date, reason and the excepted lines."""

    expires: str
    category: str
    entered: str
    reason: str
    lines: tuple[int, ...]


EXCEPTIONS: dict[tuple[str, str], Exemption] = {}
SUFFIXES = frozenset({".cs", ".js", ".mjs", ".cjs", ".ts", ".mts", ".py", ".yml", ".yaml"})
# Two scans (self-test, then the tree) plus the earlier steps fit the CI scanners job's 15 minutes; both took 25 s
# together on ubuntu-24.04 (run 41312005329).
SCAN_TIMEOUT_SECONDS = 300
MAX_TARGETS = 20000
MARK = "planted"

# The fixture-order check's first regex (#248, commit 7452095), which Codacy reported as a ReDoS shape. Kept as text
# so that no committed file holds it as a live regex.
FIXTURE_ORDER_REGEX = (
    r"^\s*(?:(?:\+\+|--)\s*state\b|state(?:\.[A-Za-z_$][\w$]*|\[[^\]]+\])+\s*(?:[-+*/%&|^]?=(?!=)|\+\+|--|"
    r"\.(?:push|pop|shift|unshift|splice|set|delete|clear|add)\()|Object\.assign\(\s*state\b)"
)

# Each invalid branch is followed by a mapping read in both single-variable and tuple loops.
EXIT_BRANCHES = (
    ("if strict:\n    continue", True),
    ("if strict:\n    continue\nelse:\n    break", True),
    ("for item in other:\n    continue", True),
    ("while strict:\n    break", True),
    ("try:\n    raise ValueError(entry)\nexcept ValueError:\n    pass", True),
    ("with context:\n    raise ValueError(entry)", True),
    ("match entry:\n    case _:\n        continue", True),
    ("def inner():\n    return None", True),
    ("async def inner():\n    return", True),
    ("class Inner:\n    raise ValueError(entry)", True),
    ("log(entry)\ncontinue", False),
    ("if strict:\n    log(entry)\nbreak", False),
    ("log(entry)\nraise ValueError(entry)", False),
    ("log(entry)\nraise", False),
    ("log(entry)\nreturn None", False),
    ("log(entry)\nreturn", False),
)


def exit_guard_cases() -> list[str]:
    """Plant reads after negated guards with direct and nested exits."""
    lines = []
    for kind, loop in (("single", "entry in rows"), ("pair", "index, entry in enumerate(rows)")):
        for number, (branch, marked) in enumerate(EXIT_BRANCHES):
            lines.extend([
                f"def exit_{kind}_{number}(rows, other, strict, context, log):",
                f"    for {loop}:",
                "        if not isinstance(entry, dict):",
                indent(branch, "            "),
                '        entry["name"]' + (f"  # {MARK}" if marked else ""),
            ])
    return lines


PLANTED = {
    "planted.mjs": "\n".join([
        f"const stateWrite = /{FIXTURE_ORDER_REGEX}/; // {MARK}",
        "export const racy = line => stateWrite.test(line); // " + MARK,
        "export const safe = line => /^state\\.[a-z]+ = /.test(line);",
        'export const built = new RegExp("^(a+)+$"); // ' + MARK,
        "",
    ]),
    "planted.py": "\n".join([
        "import re",
        "import subprocess",
        'COMMAND = ["git", "status"]',
        'NESTED = re.compile("^(a+)+$")  # ' + MARK,
        'SAFE = re.compile("^[a-z]+$")',
        f"subprocess.run(COMMAND, check=False, timeout=5)  # {MARK}",
        'subprocess.run(["git", "status"], check=False, timeout=5)',
        'ENTRIES = [{"name": "ok"}]',
        "for entry in ENTRIES:",
        f'    entry.get("name")  # {MARK}',
        f'    entry["name"]  # {MARK}',
        "for entry in ENTRIES:",
        "    if isinstance(entry, dict):",
        '        entry.get("name")',
        '        entry["name"]',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, dict):",
        "        continue",
        '    entry.get("name")',
        '    entry["name"]',
        "for _, entry in enumerate(ENTRIES):",
        "    if not isinstance(entry, dict):",
        "        continue",
        '    entry.get("name")',
        "for entry in ENTRIES:",
        "    if isinstance(entry, (dict, list)):",
        f'        entry.get("name")  # {MARK}',
        "for entry in ENTRIES:",
        "    if isinstance(entry, dict | str):",
        f'        entry["name"]  # {MARK}',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, (dict, list)):",
        "        continue",
        f'    entry.get("name")  # {MARK}',
        "for entry in ENTRIES:",
        f'    "ok" if isinstance(entry, dict) else entry["name"]  # {MARK}',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, dict):",
        f'        entry.get("name")  # {MARK}',
        "        continue",
        '    entry["name"]',
        "def inner_guard(entries):",
        "    for entry in entries:",
        "        if not isinstance(entry, dict):",
        "            return",
        '        entry.get("name")',
        'globals()["raised_entry"] = ENTRIES[0]',
        "if not isinstance(raised_entry, dict):",
        '    raise ValueError("not an object")',
        "for raised_entry in ENTRIES:",
        f'    raised_entry["name"]  # {MARK}',
        "def outer_guard(entries):",
        "    if not isinstance(outer_entry, dict):",
        "        return",
        "    for outer_entry in entries:",
        f'        outer_entry.get("name")  # {MARK}',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, dict):",
        "        pass",
        "    else:",
        '        entry.get("name")',
        "for entry in ENTRIES:",
        "    if isinstance(entry, dict):",
        "        pass",
        "    else:",
        f'        entry.get("name")  # {MARK}',
        "for entry in ENTRIES:",
        f'    if entry.get("name") and isinstance(entry, dict):  # {MARK}',
        "        pass",
        "for entry in ENTRIES:",
        '    if isinstance(entry, dict) and entry.get("name"):',
        "        pass",
        'PAIRS = [({"name": "ok"}, {"name": "label"})]',
        "for entry, label in PAIRS:",
        f'    entry.get("name")  # {MARK}',
        f'    label["name"]  # {MARK}',
        "for entry, label in PAIRS:",
        "    if not isinstance(entry, dict):",
        "        continue",
        '    entry.get("name")',
        'TRIPLES = [(1, 2, {"name": "ok"})]',
        "for first, second, entry in TRIPLES:",
        f'    entry["name"]  # {MARK}',
        "def rebound(entry, entries):",
        "    if isinstance(entry, dict):",
        "        for entry in entries:",
        f'            entry.get("name")  # {MARK}',
        'for entry in DOCUMENT.findall("item"):',
        "    if not isinstance(entry, dict):",
        f'        entry.get("name")  # {MARK}',
        '        entry.attrib.get("name")',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, dict):",
        '        isinstance(entry, Mapping) and entry.get("name")',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, dict):",
        "        if isinstance(entry, Mapping):",
        '            entry.get("name")',
        "        else:",
        f'            entry["name"]  # {MARK}',
        f'        entry.get("name")  # {MARK}',
        "        continue",
        "for entry, label in PAIRS:",
        "    if not isinstance(entry, dict):",
        "        if isinstance(entry, Mapping):",
        '            entry["name"]',
        "        else:",
        f'            entry.get("name")  # {MARK}',
        f'        entry["name"]  # {MARK}',
        "        continue",
        "for entry in ENTRIES:",
        "    if not isinstance(entry, Mapping):",
        "        if isinstance(entry, dict):",
        '            entry["name"]',
        "for entry in PAGES.iter():",
        f'    entry["name"]  # {MARK}',
        'for entry in DOCUMENT.iter("PackageReference"):',
        f'    entry.get("Include")  # {MARK}',
        '    entry.attrib.get("Include")',
        'for entry in PAGES.findall("item", options):',
        f'    entry.get("name")  # {MARK}',
        "for _, entry in PAGES.iter():",
        f'    entry.get("name")  # {MARK}',
        'TAG = "item"',
        "items = PAGES.iter(TAG)",
        "for entry in items:",
        f'    entry["name"]  # {MARK}',
        'packages = DOCUMENT.iter("PackageReference")',
        "for entry in packages:",
        f'    entry.get("Include")  # {MARK}',
        '    entry.attrib.get("Include")',
        'xml_items = DOCUMENT.findall("item")',
        "for entry in xml_items:",
        f'    entry.get("name")  # {MARK}',
        '    entry.attrib["name"]',
        "page_items = PAGES.findall(tag)",
        "for entry in page_items:",
        f'    entry.get("name")  # {MARK}',
        "try:",
        "    rows = PAGES.iter()",
        "    pairs = PAGES.findall(tag)",
        "except ValueError:",
        "    raise",
        "for entry in rows:",
        f'    entry.get("name")  # {MARK}',
        "for _, entry in pairs:",
        f'    entry["name"]  # {MARK}',
        "for entry in pairs:",
        f'    entry["name"]  # {MARK}',
        "try:",
        '    xml_packages = DOCUMENT.iter("PackageReference")',
        '    xml_lines = DOCUMENT.findall("./line")',
        "except ValueError:",
        "    raise",
        "for entry in xml_packages:",
        f'    entry.get("Include")  # {MARK}',
        '    entry.attrib.get("Include")',
        "for entry in xml_lines:",
        f'    entry.get("name")  # {MARK}',
        '    entry.attrib["name"]',
        "for entry in ENTRIES:",
        '    if ready and isinstance(entry, dict) and entry.get("name"):',
        '        entry["name"]',
        "for entry, label in PAIRS:",
        "    if (",
        f'        entry.get("before")  # {MARK}',
        "        and isinstance(entry, Mapping)",
        '        and entry.get("after")',
        "    ):",
        '        entry["name"]',
        f'        label["name"]  # {MARK}',
        "for entry in ENTRIES:",
        "    if (",
        "        ready and enabled and (allowed and isinstance(entry, dict))",
        '        and (loaded and valid and entry["name"])',
        '        and entry.get("name")',
        "    ):",
        '        entry["name"]',
        "for entry, label in PAIRS:",
        f'    if ready and (fallback or isinstance(entry, dict)) and entry.get("name"):  # {MARK}',
        f'        entry["name"]  # {MARK}',
        "for entry in ENTRIES:",
        "    if not isinstance(entry, dict):",
        '        if ready and isinstance(entry, Mapping) and entry.get("name"):',
        '            entry["name"]',
        "        else:",
        f'            entry.get("name")  # {MARK}',
        "        continue",
        "for entry, label in PAIRS:",
        "    if not isinstance(entry, dict):",
        "        if (",
        f'            entry.get("before")  # {MARK}',
        "            and isinstance(entry, Mapping)",
        '            and entry.get("after")',
        "        ):",
        '            entry["name"]',
        f'        entry.get("name")  # {MARK}',
        "        continue",
        "for entry in ENTRIES:",
        "    try:",
        "        work()",
        "    except ValueError:",
        "        if not isinstance(entry, dict):",
        f'            entry["name"]  # {MARK}',
        "            raise",
        '        entry.get("name")',
        "for entry, label in PAIRS:",
        "    try:",
        "        work()",
        "    except ValueError:",
        "        if not isinstance(entry, Mapping):",
        f'            entry.get("name")  # {MARK}',
        "            raise",
        '        entry["name"]',
        "",
    ]),
    "exits/planted.py": "\n".join([*exit_guard_cases(), ""]),
    "planted.cs": "\n".join([
        "using System.Text.RegularExpressions;",
        "public static class Planted",
        "{",
        '    public static readonly Regex Nested = new Regex("^(a+)+$"); // ' + MARK,
        '    public static readonly Regex Safe = new Regex("^(a+)+$", RegexOptions.NonBacktracking);',
        '    public static bool Static(string input) => Regex.IsMatch(input, "^(\\\\w+\\\\s?)*$"); // ' + MARK,
        '    public static bool Plain(string input) => Regex.IsMatch(input, "^[a-z]+$");',
        "}",
        "",
    ]),
}


# Semgrep 1.183.0 publishes wheels tagged cp310 to cp314 only (PyPI file list); the repository's .python-version is
# newer, and without a wheel the launcher builds the sdist, which has no semgrep-core binary. Raise this together with
# the version in the requirements file once a release ships wheels for a newer interpreter.
SEMGREP_PYTHON = "3.14"


class GateError(RuntimeError):
    """Semgrep did not run to completion, or the self-test found the rules wrong."""


def pinned_version(text: str, package: str = "semgrep", source: Path = REQUIREMENTS) -> str:
    """Return the package version the requirements file pins with `==`."""
    prefix = f"{package}=="
    versions = [line.split("==", 1)[1].strip() for line in text.splitlines() if line.startswith(prefix)]
    if len(versions) != 1 or not versions[0]:
        rel = source.relative_to(ROOT) if source.is_relative_to(ROOT) else source
        raise GateError(f"{rel}: expected one `{package}==<version>` line")
    return versions[0]


def launcher(version: str, package: str = "semgrep", python: str = SEMGREP_PYTHON) -> list[str]:
    """Return the command that starts the pinned tool; uvx first, pipx second, and say which one runs.

    Only these two launchers are accepted, each resolved once to an absolute path on PATH, the same trust any
    developer tool on the machine gets; the version comes from the committed requirements file.
    """
    uvx, pipx = shutil.which("uvx"), shutil.which("pipx")
    if uvx:
        command = [uvx, "--quiet", "--python", python, "--from", f"{package}=={version}", package]
    elif pipx:
        command = [pipx, "run", "--python", python, "--fetch-missing-python", "--spec", f"{package}=={version}", package]
    else:
        raise GateError(f"neither uvx nor pipx found; install uv (https://docs.astral.sh/uv/) to run {package}")
    print(f"{package}-gate: {package} {version} on Python {python} via {command[0]}", file=sys.stderr)
    return command


def read_bounded(path: Path | str, limit: int) -> str:
    """Read the file as UTF-8 text if its size does not exceed the limit; fail with GateError when larger."""
    target = Path(path)
    size = target.stat().st_size
    if size > limit:
        raise GateError(f"{target.name}: file size {size} exceeds the limit of {limit} bytes")
    return target.read_text(encoding="utf-8")


def scanned(paths: list[str], suffixes: frozenset[str] = SUFFIXES) -> list[str]:
    """Return the paths with a scanned suffix, in order.

    Targets are files of this repository (staged or tracked names): a path that resolves outside the repository, or a
    list longer than MAX_TARGETS, is refused. They reach the scanner after `--`, as list elements without a shell, so a
    name cannot become an option or a command.
    """
    if len(paths) > MAX_TARGETS:
        raise GateError(f"{len(paths)} targets exceed the bound of {MAX_TARGETS}")
    outside = [path for path in paths if not (ROOT / path).resolve().is_relative_to(ROOT)]
    if outside:
        raise GateError(f"targets outside the repository: {', '.join(outside[:5])}")
    return [path for path in paths if Path(path).suffix in suffixes]


def tracked() -> list[str]:
    """Return every tracked file of the repository; git is resolved once to an absolute path on PATH."""
    executable = shutil.which("git")
    if executable is None:
        raise GateError("git not found; the tracked files cannot be listed")
    # Fixed arguments, absolute executable path, no shell.
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(  # nosec B603  # noqa: S603 - fixed argv with absolute git executable
        [executable, "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, timeout=60
    )
    return [name for name in result.stdout.decode().split("\0") if name]


def is_object_list(value: object) -> bool:
    """Return whether a JSON value is a list containing only objects."""
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def run(command: list[str], targets: list[str], packs: tuple[str, ...]) -> list[dict]:
    """Run Semgrep on the targets and return its findings; fail on scan errors and unexpected exit codes."""
    configs = [part for pack in packs for part in ("--config", pack)]
    arguments = [
        *command, "scan", "--metrics=off", "--disable-version-check", "--quiet", "--json",
        "--config", str(LOCAL_RULES), *configs, "--", *targets,
    ]
    # The launcher is uvx or pipx at an absolute path, the version comes from the committed requirements file, and the
    # targets are repository paths (scanned() refuses any other) after `--`; no shell. Tests: TargetTests, LauncherTests.
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(  # nosec B603  # noqa: S603 - fixed launcher with validated target paths
        arguments, check=False, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
        timeout=SCAN_TIMEOUT_SECONDS,
    )
    if result.returncode not in (0, 1):
        raise GateError(f"semgrep exited {result.returncode}: {result.stderr.strip()[-2000:]}")
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise GateError(
            f"semgrep exited {result.returncode} without a JSON report: {result.stderr.strip()[-2000:]}"
        ) from error
    if (
        not isinstance(report, dict)
        or not is_object_list(report.get("results"))
        or not is_object_list(report.get("errors", []))
    ):
        raise GateError(
            f"semgrep exited {result.returncode} with a malformed JSON report: {result.stderr.strip()[-2000:]}"
        )
    errors = report.get("errors", [])
    fatal = [error for error in errors if error.get("level") != "warn"]
    if fatal:
        messages = "; ".join(error.get("message", str(error))[:300] for error in fatal[:5])
        raise GateError(f"semgrep reported {len(fatal)} scan errors: {messages}")
    # Syntax Semgrep's parsers do not know yet (C# primary constructors, for one) leaves part of a file unscanned;
    # the gate names those files instead of passing them silently.
    unparsed = sorted({span["file"] for error in errors for span in error.get("spans", []) if "file" in span})
    if unparsed:
        print(f"semgrep-gate: {len(unparsed)} files only partly parsed: {', '.join(unparsed)}", file=sys.stderr)
    return report["results"]


def describe(finding: dict) -> str:
    """Return one line for a finding: path, line, rule and the first line of its message."""
    message = finding["extra"]["message"].strip().splitlines()[0]
    return f"{finding['path']}:{finding['start']['line']}: {finding['check_id']}: {message}"


def expected_lines(text: str) -> set[int]:
    """Return the numbers of the lines that carry the planted mark."""
    return {number for number, line in enumerate(text.splitlines(), 1) if line.rstrip().endswith(MARK)}


def exception_problems(exceptions: dict[tuple[str, str], Exemption], today: date) -> list[str]:
    """Return a problem for an unparseable date, a category outside A-D, an empty reason, no or non-positive lines,
    or today after expiry."""
    problems = []
    for (path, _rule), exemption in exceptions.items():
        if exemption.category not in {"A", "B", "C", "D"}:
            problems.append(f"{path}: category {exemption.category!r} outside A-D")
        if not exemption.reason or not exemption.reason.strip():
            problems.append(f"{path}: empty reason")
        if not exemption.lines:
            problems.append(f"{path}: no lines")
        for line in exemption.lines:
            if not isinstance(line, int) or isinstance(line, bool) or line < 1:
                problems.append(f"{path}: line {line} is not a positive integer")
        try:
            date.fromisoformat(exemption.entered)
        except ValueError:
            problems.append(f"{path}: unparseable entered date {exemption.entered!r}")
        try:
            expiry = date.fromisoformat(exemption.expires)
        except ValueError:
            problems.append(f"{path}: unparseable expiry date {exemption.expires!r}")
            continue
        if expiry < today:
            problems.append(f"{path}: exception expired on {exemption.expires}")
    return problems


def excepted(finding: dict, exceptions: dict[tuple[str, str], Exemption]) -> bool:
    """Return True when the finding's path relative to ROOT and check_id form an exception key and its line is listed."""
    raw = Path(finding["path"])
    try:
        rel = raw.resolve().relative_to(ROOT) if raw.is_absolute() else raw
    except ValueError:
        rel = raw
    entry = exceptions.get((rel.as_posix(), finding.get("check_id", "")))
    if entry is None:
        return False
    line = finding.get("start", {}).get("line") if isinstance(finding.get("start"), dict) else None
    return line in entry.lines


def self_test(command: list[str]) -> list[str]:
    """Return a problem for every planted case the local and audit rules miss and every unmarked line they report."""
    problems = []
    with tempfile.TemporaryDirectory(prefix="semgrep-gate-") as directory:
        files = {}
        for name, text in PLANTED.items():
            path = Path(directory) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            files[str(path)] = text
        findings = run(command, list(files), AUDIT_RULES)
        for path, text in files.items():
            reported = {finding["start"]["line"] for finding in findings if finding["path"] == path}
            name = Path(path).relative_to(directory).as_posix()
            problems += [f"{name}:{line}: planted case not reported" for line in sorted(expected_lines(text) - reported)]
            problems += [f"{name}:{line}: reported but not planted" for line in sorted(reported - expected_lines(text))]
    return problems


def main(argv: list[str]) -> int:
    """Scan given or tracked files with the packs and audit rule Codacy applies, or self-test; return exit status."""
    parser = argparse.ArgumentParser(description="Run the repository's pinned Semgrep rules.")
    parser.add_argument("--self-test", action="store_true", help="check the local rules against planted cases")
    parser.add_argument("files", nargs="*", help="files to scan; every tracked file when none is given")
    arguments = parser.parse_args(argv)
    try:
        problems = exception_problems(EXCEPTIONS, date.today())
        for problem in problems:
            print(f"semgrep-gate: {problem}", file=sys.stderr)
        if problems:
            return 1
        command = launcher(pinned_version(read_bounded(REQUIREMENTS, 64 * 1024)))
        if arguments.self_test:
            problems = self_test(command)
            for problem in problems:
                print(f"semgrep-gate self-test: {problem}", file=sys.stderr)
            return 1 if problems else 0
        targets = scanned(arguments.files or tracked())
        if not targets:
            return 0
        findings = run(command, targets, PACKS + AUDIT_RULES)
    except (GateError, subprocess.SubprocessError, OSError, json.JSONDecodeError) as error:
        print(f"semgrep-gate: {error}", file=sys.stderr)
        return 2
    active = [finding for finding in findings if not excepted(finding, EXCEPTIONS)]
    for finding in active:
        print(describe(finding), file=sys.stderr)
    return 1 if active else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
