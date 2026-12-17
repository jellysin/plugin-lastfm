"""Keep the Jellyfin surface table aligned with the browser screenshots and routes."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = ROOT / "tests/integration"
HEADING = "## Surface Integration Table\n"
TABLE_HEADER = (
    HEADING
    + "| Function | Who | Jellyfin surface | Endpoints | Test | Screenshot |\n"
    + "| --- | --- | --- | --- | --- | --- |\n"
)


def surface_rows(markdown):
    _, _, section = markdown.partition(HEADING)
    table = section.split("\n## ", 1)[0]
    lines = [line for line in table.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def browser_shots(page_check, settings_entry):
    page_calls = re.findall(r"""(?m)^\s*await shot\([^,\n]+,\s*(['"`])([^'"`\n]+)\1""", page_check)
    pages = {name for _, name in page_calls if not name.startswith("failed-")}
    settings = set(re.findall(
        r"""(?m)^\s*await \w+\.screenshot\(\{ path: join\(run\.evidence, ['"]([^'"\n]+)\.png['"]\)""",
        settings_entry,
    ))
    return pages, settings


def table_problems(markdown, page_shots, settings_shots):
    rows = surface_rows(markdown)
    if not rows:
        return ["empty surface table"]
    problems = []
    documented = set()
    for function, _, surface, _, _, evidence in rows:
        for route in re.findall(r"#/[\w/-]+", surface):
            if route not in {"#/mypreferencesmenu", "#/details", "#/configurationpage"} and not route.startswith("#/dashboard/"):
                problems.append(f"{function}: unexpected Jellyfin route {route}")
        if evidence == "none":
            continue
        shots = re.findall(r"`([^`]+)`", evidence)
        if not shots:
            problems.append(f"{function}: missing screenshot name")
        documented.update(shots)
    problems.extend(f"unknown screenshot {name}" for name in sorted(documented - page_shots - settings_shots))
    problems.extend(f"undocumented screenshot {name}" for name in sorted(page_shots - documented))
    return problems


class SurfaceTableTests(unittest.TestCase):
    maxDiff = None

    def test_documented_surfaces_match_browser_screenshots(self):
        markdown = (ROOT / "docs/jellyfin-integration.md").read_text(encoding="utf-8")
        page_shots, settings_shots = browser_shots(
            (INTEGRATION / "page_check.mjs").read_text(encoding="utf-8"),
            (INTEGRATION / "settings_entry.mjs").read_text(encoding="utf-8"),
        )
        self.assertEqual([], table_problems(markdown, page_shots, settings_shots))

    def test_accepts_both_browser_runners_and_rows_without_a_screenshot(self):
        markdown = TABLE_HEADER + (
            "| Tasks | Admin | `#/dashboard/tasks` | None | Browser | `11-scheduled-tasks` |\n"
            "| Settings | User | `#/mypreferencesmenu` | None | Browser | `1-user-settings` |\n"
            "| Assets | Client | None | Assets route | Unit | none |\n"
        )
        page_shots, settings_shots = browser_shots(
            "await shot(page, '11-scheduled-tasks');\n"
            "await shot(page, `failed-${name}`);\n"
            "// await shot(page, 'commented-out');",
            "await page.screenshot({ path: join(run.evidence, '1-user-settings.png') });\n"
            "// await page.screenshot({ path: join(run.evidence, 'commented-out.png') });",
        )
        self.assertEqual({"11-scheduled-tasks"}, page_shots)
        self.assertEqual({"1-user-settings"}, settings_shots)
        self.assertEqual([], table_problems(markdown, page_shots, settings_shots))

    def test_reports_legacy_route_and_screenshot_drift_in_both_directions(self):
        markdown = TABLE_HEADER + "| Tasks | Admin | `#/scheduledtasks` | None | Browser | `unknown-shot` |\n"
        self.assertEqual(
            [
                "Tasks: unexpected Jellyfin route #/scheduledtasks",
                "unknown screenshot unknown-shot",
                "undocumented screenshot 11-scheduled-tasks",
            ],
            table_problems(markdown, {"11-scheduled-tasks"}, set()),
        )

    def test_rejects_empty_table(self):
        self.assertEqual(["empty surface table"], table_problems(TABLE_HEADER, set(), set()))


if __name__ == "__main__":
    unittest.main()
