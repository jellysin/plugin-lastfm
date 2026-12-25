"""Keep the Jellyfin surface table aligned with the browser screenshots and routes."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = ROOT / "tests/integration"
HEADING = "## Surface Integration Table\n"
ADDRESS = re.compile(r"""(?:#/|/JellySin/)[^\s"'`<>(){}$]*""")
CITATION = re.compile(r"`tests/integration/(page_check|settings_entry)\.mjs:([^`]+)`")
TABLE_HEADER = HEADING + (
    "| Function | Who | Jellyfin surface | Endpoints | Test | Screenshot |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)
PAGE_CHECK = """\
const settingsPage = '/web/index.html#/configurationpage?name=jellysin-lastfm';
const pageChecks = {
  'scheduled tasks': async () => {
    await page.goto(run.origin + '/web/index.html#/dashboard/tasks');
    await page.goto(run.origin + settingsPage);
    await page.goto(run.origin + '/JellySin/Lastfm/');
    await page.goto(`${run.origin}/web/index.html#/details?${query}`);
    await shot(page, '11-scheduled-tasks');
    // await shot(page, 'commented-out');
  },
};
const reviewChecks = {
  'favourite removal': async () => {
    await shot(page, '16-favourite-removal-review');
  },
};
await shot(page, `failed-${name}`);
"""
SETTINGS_ENTRY = """\
const checks = {
  'Last.fm row in user settings': async () => {
    await page.goto(run.origin + '/web/index.html#/mypreferencesmenu');
    await page.goto(run.origin + '/web/index.html#/mypreferencesmenu?lastfm=open');
    await page.screenshot({ path: join(run.evidence, '1-user-settings.png') });
    // await page.screenshot({ path: join(run.evidence, 'commented-out.png') });
  },
};
"""
TASK_ROW = (
    "| Tasks | Admin | `#/dashboard/tasks` | None | "
    "`tests/integration/page_check.mjs:scheduled tasks` | `11-scheduled-tasks` |\n"
)
REVIEW_ROW = (
    "| Review | User | `#/mypreferencesmenu` | None | "
    "`tests/integration/page_check.mjs:favourite removal` | `16-favourite-removal-review` |\n"
)
VALID_TABLE = TABLE_HEADER + TASK_ROW + REVIEW_ROW + (
    "| Settings | User | `#/mypreferencesmenu` > `#connection` > `#library-exclusions` | None | "
    "`tests/integration/settings_entry.mjs:Last.fm row in user settings` | `1-user-settings` |\n"
    "| Standalone | User | `/JellySin/Lastfm/` | None | Browser | none |\n"
    "| Admin settings | Admin | `#/configurationpage?name=jellysin-lastfm` | None | Browser | none |\n"
    "| Item details | User | `#/details` | None | Browser | none |\n"
    "| Assets | Client | None | Assets route | Unit | none |\n"
)


def surface_rows(markdown):
    _, _, section = markdown.partition(HEADING)
    table = section.split("\n## ", 1)[0]
    lines = [line for line in table.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def page_shots(source):
    calls = re.findall(r"""(?m)^\s*await shot\([^,\n]+,\s*(['"`])([^'"`\n]+)\1""", source)
    return {name for _, name in calls if not name.startswith("failed-")}


def shots_by_check(runner, source, read_shots):
    checks = {}
    for group in re.findall(r"(?ms)^const (?:pageChecks|reviewChecks|checks) = \{\n(.*?)^\};", source):
        parts = re.split(r"""(?m)^  (['"])(.+?)\1: """, group)
        for name, body in zip(parts[2::3], parts[3::3], strict=True):
            checks[runner, name] = read_shots(body)
    return checks


def settings_shots(source):
    pattern = r"""(?m)^\s*await \w+\.screenshot\(\{ path: join\(run\.evidence, ['"]([^'"\n]+)\.png['"]\)"""
    return set(re.findall(pattern, source))


def addresses(source):
    for match in ADDRESS.finditer(source):
        address = match.group()
        if source.startswith("${", match.end()):
            address = address.split("?", 1)[0]
        yield address


def opened_addresses(source):
    constants = dict(re.findall(r"""(?m)^const (\w+) = ['"]([^'"\n]+)['"];""", source))
    navigation = r"""(?m)^[ \t]*await \w+\.(?:goto|waitForURL)\((?:run\.origin \+ )?(?:(['"`])([^\n]*?)\1|(\w+))"""
    targets = re.findall(navigation, source)
    return {address for _, literal, name in targets for address in addresses(constants.get(name, literal))}


def check_problems(function, citations, shots, checks):
    names = set(CITATION.findall(citations))
    covered = set().union(*(checks[key] for key in names & checks.keys()))
    problems = [f"{function}: unknown {runner} check {name}" for runner, name in sorted(names - checks.keys())]
    problems.extend(f"{function}: screenshot {name} not taken by a cited browser check" for name in sorted(shots - covered))
    return problems


def table_problems(markdown, page_check, settings_entry):
    rows = surface_rows(markdown)
    if not rows:
        return ["empty surface table"]
    known = page_shots(page_check) | settings_shots(settings_entry)
    checks = shots_by_check("page_check", page_check, page_shots) | shots_by_check(
        "settings_entry", settings_entry, settings_shots,
    )
    opened = opened_addresses(page_check) | opened_addresses(settings_entry)
    problems = []
    documented = set()
    for function, _, surface, _, citations, evidence in rows:
        problems.extend(
            f"{function}: route never opened by the browser check {address}"
            for address in addresses(surface) if address not in opened
        )
        shots = set(re.findall(r"`([^`]+)`", evidence))
        if evidence != "none" and not shots:
            problems.append(f"{function}: missing screenshot name")
        problems.extend(check_problems(function, citations, shots & known, checks))
        documented.update(shots)
    problems.extend(f"unknown screenshot {name}" for name in sorted(documented - known))
    problems.extend(f"undocumented screenshot {name}" for name in sorted(known - documented))
    return problems


class SurfaceTableTests(unittest.TestCase):
    maxDiff = None

    def test_documented_surfaces_match_browser_screenshots(self):
        markdown = (ROOT / "docs/jellyfin-integration.md").read_text(encoding="utf-8")
        page_check = (INTEGRATION / "page_check.mjs").read_text(encoding="utf-8")
        settings_entry = (INTEGRATION / "settings_entry.mjs").read_text(encoding="utf-8")
        self.assertEqual([], table_problems(markdown, page_check, settings_entry))

    def test_accepts_both_browser_runners_and_rows_without_a_screenshot(self):
        self.assertEqual({"1-user-settings"}, settings_shots(SETTINGS_ENTRY))
        self.assertEqual([], table_problems(VALID_TABLE, PAGE_CHECK, SETTINGS_ENTRY))

    def test_rejects_undocumented_settings_screenshot(self):
        source = SETTINGS_ENTRY.replace("    // await", "    await").replace("commented-out.png", "2-extra-settings.png")
        self.assertEqual(
            ["undocumented screenshot 2-extra-settings"],
            table_problems(VALID_TABLE, PAGE_CHECK, source),
        )

    def test_requires_exact_addresses(self):
        plants = (
            ("Admin settings", "#/configurationpage?name=jellysin-lastfm", "#/configurationpage?name=wrong-plugin"),
            ("Standalone", "/JellySin/Lastfm/", "/JellySin/Lastfm/Wrong"),
            ("Item details", "#/details", "#/details?id=wrong"),
        )
        for function, address, wrong in plants:
            with self.subTest(address=wrong):
                markdown = VALID_TABLE.replace(f"`{address}`", f"`{wrong}`")
                expected = f"{function}: route never opened by the browser check {wrong}"
                self.assertEqual([expected], table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY))

    def test_extra_query_does_not_cover_plain_address(self):
        source = SETTINGS_ENTRY.replace("#/mypreferencesmenu'", "#/mypreferencesmenu?lastfm=open'")
        self.assertEqual(
            [
                "Review: route never opened by the browser check #/mypreferencesmenu",
                "Settings: route never opened by the browser check #/mypreferencesmenu",
            ],
            table_problems(VALID_TABLE, PAGE_CHECK, source),
        )

    def test_rejects_settings_screenshot_in_a_task_row(self):
        markdown = VALID_TABLE.replace("`11-scheduled-tasks`", "`11-scheduled-tasks`<br>`1-user-settings`")
        self.assertEqual(
            ["Tasks: screenshot 1-user-settings not taken by a cited browser check"],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_rejects_unknown_settings_entry_check(self):
        markdown = VALID_TABLE + "| Assets | Client | None | None | `tests/integration/settings_entry.mjs:unknown` | none |\n"
        self.assertEqual(["Assets: unknown settings_entry check unknown"], table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY))

    def test_rejects_swapped_screenshots(self):
        markdown = VALID_TABLE.replace(TASK_ROW, TASK_ROW.replace("11-scheduled-tasks", "16-favourite-removal-review"))
        markdown = markdown.replace(REVIEW_ROW, REVIEW_ROW.replace("16-favourite-removal-review", "11-scheduled-tasks"))
        self.assertEqual(
            [
                "Tasks: screenshot 16-favourite-removal-review not taken by a cited browser check",
                "Review: screenshot 11-scheduled-tasks not taken by a cited browser check",
            ],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_rejects_dashboard_route_never_opened(self):
        markdown = VALID_TABLE.replace("#/dashboard/tasks", "#/dashboard/taskz")
        source = PAGE_CHECK + "const unusedRoute = '/web/index.html#/dashboard/taskz';\n"
        self.assertEqual(
            ["Tasks: route never opened by the browser check #/dashboard/taskz"],
            table_problems(markdown, source, SETTINGS_ENTRY),
        )

    def test_requires_listener_route_to_be_opened_in_either_runner(self):
        self.assertEqual(
            ["Review: route never opened by the browser check #/mypreferencesmenu"],
            table_problems(TABLE_HEADER + TASK_ROW + REVIEW_ROW, PAGE_CHECK, ""),
        )

    def test_rejects_unknown_check_even_without_a_screenshot(self):
        markdown = VALID_TABLE + (
            "| Assets | Client | None | None | `tests/integration/page_check.mjs:unknown` | none |\n"
        )
        self.assertEqual(
            ["Assets: unknown page_check check unknown"],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_rejects_page_check_screenshot_without_citation(self):
        markdown = VALID_TABLE.replace("`tests/integration/page_check.mjs:scheduled tasks`", "Browser")
        self.assertEqual(
            ["Tasks: screenshot 11-scheduled-tasks not taken by a cited browser check"],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_reports_legacy_route_and_screenshot_drift_in_both_directions(self):
        markdown = TABLE_HEADER + "| Tasks | Admin | `#/scheduledtasks` | None | Browser | `unknown-shot` |\n"
        self.assertEqual(
            [
                "Tasks: route never opened by the browser check #/scheduledtasks",
                "unknown screenshot unknown-shot",
                "undocumented screenshot 11-scheduled-tasks",
            ],
            table_problems(markdown, PAGE_CHECK.split("const reviewChecks")[0], ""),
        )

    def test_rejects_empty_table(self):
        self.assertEqual(["empty surface table"], table_problems(TABLE_HEADER, "", ""))


if __name__ == "__main__":
    unittest.main()
