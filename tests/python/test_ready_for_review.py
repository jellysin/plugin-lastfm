"""Pull request workflows must run again when a draft is marked ready.

The suite runs on the standard library only, so this reads the `on:` block of
each workflow line by line. It accepts the trigger forms GitHub documents:
`on: pull_request`, `on: [push, pull_request]`, a mapping with plain or quoted
keys, and `types` as a flow list or a block sequence.
"""

import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
MAX_WORKFLOWS = 200

ON_KEY = re.compile(r"""^(?:on|'on'|"on"):[ \t]*(.*?)[ \t]*(?:#.*)?$""")
PR_KEY = re.compile(r"""^(?:pull_request|'pull_request'|"pull_request"):[ \t]*(.*?)[ \t]*(?:#.*)?$""")
PR_ITEM = re.compile(r"""^-[ \t]*(?:pull_request|'pull_request'|"pull_request")[ \t]*(?:#.*)?$""")
PR_WORD = re.compile(r"""(?<![\w-])['"]?pull_request['"]?(?![\w-])""")
TYPES_KEY = re.compile(r"""^(?:types|'types'|"types"):[ \t]*(.*?)[ \t]*(?:#.*)?$""")
FLOW_TYPES = re.compile(r"""(?:types|'types'|"types")[ \t]*:[ \t]*\[([^\]]*)\]""")


def unquote(item):
    return item.strip().strip("'\"")


def flow_items(text):
    return [unquote(item) for item in text.split(",") if unquote(item)]


def indented_block(lines, start):
    """Lines after `start` that are indented deeper than lines[start], with
    their indentation; blank and comment lines are skipped."""
    base = len(lines[start]) - len(lines[start].lstrip())
    block = []
    for line in lines[start + 1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= base:
            break
        block.append((indent, stripped))
    return block


def block_types(block):
    """Types from the body of a pull_request mapping, or [] without a list."""
    for index, (indent, text) in enumerate(block):
        match = TYPES_KEY.match(text)
        if match is None:
            continue
        value = match.group(1)
        if value.startswith("["):
            return flow_items(value.strip("[]"))
        items = []
        for item_indent, item in block[index + 1:]:
            if item_indent < indent or not item.startswith("-"):
                break
            items.append(unquote(item[1:]))
        return items
    return []


def event_types(block):
    """pull_request types inside the event mapping, None without the event."""
    event_indent = block[0][0]
    for index, (indent, text) in enumerate(block):
        if indent != event_indent:
            continue
        if PR_ITEM.match(text):
            return []
        match = PR_KEY.match(text)
        if match is None:
            continue
        value = match.group(1)
        if value.startswith("{"):
            flow = FLOW_TYPES.search(value)
            return flow_items(flow.group(1)) if flow else []
        body = []
        for entry in block[index + 1:]:
            if entry[0] <= event_indent:
                break
            body.append(entry)
        return block_types(body)
    return None


def pull_request_types(text):
    """Return the pull_request types list, [] when GitHub's default types apply,
    or None when the workflow has no pull_request trigger."""
    lines = text.splitlines()
    for number, line in enumerate(lines):
        match = ON_KEY.match(line)
        if match is None:
            continue
        inline = match.group(1)
        if inline:
            return [] if PR_WORD.search(inline) else None
        block = indented_block(lines, number)
        return event_types(block) if block else None
    return None


def missing_ready_for_review(text):
    types = pull_request_types(text)
    return types is not None and "ready_for_review" not in types


def workflow_files(folder=WORKFLOWS, bound=MAX_WORKFLOWS):
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    if len(files) > bound:
        raise AssertionError(f"{len(files)} workflows exceed the bound {bound}")
    return files


class ReadyForReviewTests(unittest.TestCase):
    def test_every_pull_request_workflow_names_ready_for_review(self):
        files = workflow_files()
        self.assertTrue(files)
        missing = [path.name for path in files
                   if missing_ready_for_review(path.read_text(encoding="utf-8"))]
        self.assertEqual(missing, [])

    def test_refuses_triggers_without_ready_for_review(self):
        planted = {
            "default types": "on:\n  pull_request:\n  push:\n",
            "explicit list": "on:\n  pull_request:\n    types: [opened, synchronize]\n",
            "quoted key": "'on':\n  \"pull_request\":\n    types: [opened]\n",
            "block list": "on:\n  pull_request:\n    types:\n      - opened\n      - synchronize\n",
            "flow mapping": "on:\n  pull_request: {types: [opened]}\n",
            "scalar event": "on: pull_request\n",
            "event list": "on: [push, pull_request]\n",
            "block event list": "on:\n  - push\n  - pull_request\n",
        }
        for name, text in planted.items():
            with self.subTest(name):
                self.assertTrue(missing_ready_for_review(text))

    def test_accepts_every_form_that_names_ready_for_review(self):
        accepted = {
            "flow list": "on:\n  pull_request:\n    types: [opened, ready_for_review]\n",
            "quoted": "\"on\":\n  'pull_request':\n    types: ['ready_for_review']\n",
            "block list": "on:\n  pull_request:\n    types:\n      - opened\n      - ready_for_review\n",
            "flow mapping": "on:\n  pull_request: {types: [ready_for_review]}\n",
            "next event after": "on:\n  pull_request:\n    types: [ready_for_review]\n  push:\n",
        }
        for name, text in accepted.items():
            with self.subTest(name):
                self.assertFalse(missing_ready_for_review(text))

    def test_ignores_workflows_without_pull_request(self):
        ignored = {
            "push only": "on:\n  push:\n    branches: [main]\n",
            "target event": "on:\n  pull_request_target:\n    types: [opened]\n",
            "target scalar": "on: pull_request_target\n",
            "types of another event": "on:\n  push:\n  workflow_run:\n    types: [completed]\n",
        }
        for name, text in ignored.items():
            with self.subTest(name):
                self.assertIsNone(pull_request_types(text))

    def test_reads_both_extensions_and_refuses_more_than_the_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "a.yml").write_text("on: push\n", encoding="utf-8")
            (path / "b.yaml").write_text("on: pull_request\n", encoding="utf-8")
            self.assertEqual([file.name for file in workflow_files(path)], ["a.yml", "b.yaml"])
            with self.assertRaises(AssertionError):
                workflow_files(path, bound=1)


if __name__ == "__main__":
    unittest.main()
