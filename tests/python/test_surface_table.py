"""Keep the Jellyfin surface table aligned with the browser screenshots and routes."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = ROOT / "tests/integration"
HEADING = "## Surface Integration Table\n"
ROUTE = re.compile(r"#/[\w/-]+")
TABLE_HEADER = (
    HEADING
    + "| Function | Who | Jellyfin surface | Endpoints | Test | Screenshot |\n"
    + "| --- | --- | --- | --- | --- | --- |\n"
)
PAGE_CHECK = """\
const pageChecks = {
  'scheduled tasks': async () => {
    await page.goto(run.origin + '/web/index.html#/dashboard/tasks');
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
await page.goto(run.origin + '/web/index.html#/mypreferencesmenu?lastfm=open');
await page.screenshot({ path: join(run.evidence, '1-user-settings.png') });
// await page.screenshot({ path: join(run.evidence, 'commented-out.png') });
"""
TASK_ROW = (
    "| Tasks | Admin | `#/dashboard/tasks` | None | "
    "`tests/integration/page_check.mjs:scheduled tasks` | `11-scheduled-tasks` |\n"
)
REVIEW_ROW = (
    "| Review | User | `#/mypreferencesmenu` | None | "
    "`tests/integration/page_check.mjs:favourite removal` | `16-favourite-removal-review` |\n"
)


def surface_rows(markdown):
    _, _, section = markdown.partition(HEADING)
    table = section.split("\n## ", 1)[0]
    lines = [line for line in table.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def page_shots(source):
    calls = re.findall(r"""(?m)^\s*await shot\([^,\n]+,\s*(['"`])([^'"`\n]+)\1""", source)
    return {name for _, name in calls if not name.startswith("failed-")}


def shots_by_check(source):
    checks = {}
    for group in re.findall(r"(?ms)^const (?:pageChecks|reviewChecks) = \{\n(.*?)^\};", source):
        parts = re.split(r"""(?m)^  (['"])(.+?)\1: """, group)
        for name, body in zip(parts[2::3], parts[3::3], strict=True):
            checks[name] = page_shots(body)
    return checks


def settings_shots(source):
    return set(re.findall(
        r"""(?m)^\s*await \w+\.screenshot\(\{ path: join\(run\.evidence, ['"]([^'"\n]+)\.png['"]\)""",
        source,
    ))


def opened_routes(source):
    constants = dict(re.findall(r"""(?m)^const (\w+) = ['"]([^'"\n]+)['"];""", source))
    targets = re.findall(r"(?m)^[ \t]*await \w+\.(?:goto|waitForURL)\(([^,\n)]+)", source)
    arguments = [target.removeprefix("run.origin + ") for target in targets]
    return {route for arg in arguments for route in ROUTE.findall(constants.get(arg, arg))}


def route_problems(function, surface, routes):
    problems = []
    for route in ROUTE.findall(surface):
        if route not in {"#/mypreferencesmenu", "#/details", "#/configurationpage"} and not route.startswith("#/dashboard/"):
            problems.append(f"{function}: unexpected Jellyfin route {route}")
        elif route not in routes:
            problems.append(f"{function}: route never opened by the browser check {route}")
    return problems


def check_problems(function, citations, shots, checks):
    names = set(re.findall(r"`tests/integration/page_check\.mjs:([^`]+)`", citations))
    covered = set().union(*(checks[name] for name in names & checks.keys()))
    problems = [f"{function}: unknown page_check check {name}" for name in sorted(names - checks.keys())]
    problems.extend(f"{function}: screenshot {name} not taken by a cited page_check check" for name in sorted(shots - covered))
    return problems


def table_problems(markdown, page_check, settings_entry):
    rows = surface_rows(markdown)
    if not rows:
        return ["empty surface table"]
    pages = page_shots(page_check)
    checks = shots_by_check(page_check)
    routes = opened_routes(page_check) | opened_routes(settings_entry)
    settings = settings_shots(settings_entry)
    problems = []
    documented = set()
    for function, _, surface, _, citations, evidence in rows:
        problems.extend(route_problems(function, surface, routes))
        shots = set(re.findall(r"`([^`]+)`", evidence))
        if evidence != "none" and not shots:
            problems.append(f"{function}: missing screenshot name")
        problems.extend(check_problems(function, citations, shots & pages, checks))
        documented.update(shots)
    problems.extend(f"unknown screenshot {name}" for name in sorted(documented - pages - settings))
    problems.extend(f"undocumented screenshot {name}" for name in sorted(pages - documented))
    return problems


class SurfaceTableTests(unittest.TestCase):
    maxDiff = None

    def test_documented_surfaces_match_browser_screenshots(self):
        markdown = (ROOT / "docs/jellyfin-integration.md").read_text(encoding="utf-8")
        page_check = (INTEGRATION / "page_check.mjs").read_text(encoding="utf-8")
        settings_entry = (INTEGRATION / "settings_entry.mjs").read_text(encoding="utf-8")
        self.assertEqual([], table_problems(markdown, page_check, settings_entry))

    def test_accepts_both_browser_runners_and_rows_without_a_screenshot(self):
        markdown = TABLE_HEADER + TASK_ROW + REVIEW_ROW + (
            "| Settings | User | `#/mypreferencesmenu` | None | Browser | `1-user-settings` |\n"
            "| Assets | Client | None | Assets route | Unit | none |\n"
        )
        self.assertEqual({"1-user-settings"}, settings_shots(SETTINGS_ENTRY))
        self.assertEqual([], table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY))

    def test_rejects_swapped_screenshots(self):
        markdown = TABLE_HEADER + TASK_ROW.replace("11-scheduled-tasks", "16-favourite-removal-review")
        markdown += REVIEW_ROW.replace("16-favourite-removal-review", "11-scheduled-tasks")
        self.assertEqual(
            [
                "Tasks: screenshot 16-favourite-removal-review not taken by a cited page_check check",
                "Review: screenshot 11-scheduled-tasks not taken by a cited page_check check",
            ],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_rejects_dashboard_route_never_opened(self):
        markdown = TABLE_HEADER + TASK_ROW.replace("#/dashboard/tasks", "#/dashboard/taskz") + REVIEW_ROW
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
        markdown = TABLE_HEADER + TASK_ROW + REVIEW_ROW + (
            "| Assets | Client | None | None | `tests/integration/page_check.mjs:unknown` | none |\n"
        )
        self.assertEqual(
            ["Assets: unknown page_check check unknown"],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_rejects_page_check_screenshot_without_citation(self):
        markdown = TABLE_HEADER + TASK_ROW.replace("`tests/integration/page_check.mjs:scheduled tasks`", "Browser") + REVIEW_ROW
        self.assertEqual(
            ["Tasks: screenshot 11-scheduled-tasks not taken by a cited page_check check"],
            table_problems(markdown, PAGE_CHECK, SETTINGS_ENTRY),
        )

    def test_reports_legacy_route_and_screenshot_drift_in_both_directions(self):
        markdown = TABLE_HEADER + "| Tasks | Admin | `#/scheduledtasks` | None | Browser | `unknown-shot` |\n"
        self.assertEqual(
            [
                "Tasks: unexpected Jellyfin route #/scheduledtasks",
                "unknown screenshot unknown-shot",
                "undocumented screenshot 11-scheduled-tasks",
            ],
            table_problems(markdown, PAGE_CHECK.split("const reviewChecks")[0], ""),
        )

    def test_rejects_empty_table(self):
        self.assertEqual(["empty surface table"], table_problems(TABLE_HEADER, "", ""))


if __name__ == "__main__":
    unittest.main()
