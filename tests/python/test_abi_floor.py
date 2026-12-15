"""The references beside the plugin's and the floor server stay at the ABI floor, and a check that finds nothing refuses to pass."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tools.abi_floor import PLUGIN, FloorError, floor, main, mismatches, references, server_mismatches

ROOT = Path(__file__).resolve().parents[2]
PROJECT = '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup>{}</ItemGroup></Project>'
REFERENCE = '<PackageReference Include="{}" Version="{}" PrivateAssets="all" />'
SERVERS = 'IMAGES = {{\n    "floor": "jellyfin/jellyfin:{}@sha256:' + "a" * 64 + '",\n    "newest": "jellyfin/jellyfin:12.4@sha256:' + "b" * 64 + '",\n}}\n'
PATTERN = "/^12\\.4(?:\\.|$)/"


def planted(root, compiled="12.4.0", plugin="12.4.0", target="12.4.0.0", package="Jellyfin.Controller", image="12.4", pattern=PATTERN, moved=None):
    """Write the smallest tree the check reads: a descriptor, the plugin project, a test project, the server images and their update rule."""
    root = Path(root)
    project = root / (moved or PLUGIN)
    project.parent.mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "tools").mkdir()
    (root / "tools" / "smoke.py").write_text(SERVERS.format(image), encoding="utf-8")
    rules = [{"matchPackageNames": ["jellyfin/jellyfin"], "allowedVersions": "/^12(?:\\.|$)/"}]
    rules += [{"matchDepTypes": ["floor"], "allowedVersions": pattern}] if pattern is not None else []
    (root / "renovate.json").write_text(json.dumps({"packageRules": rules}), encoding="utf-8")
    (root / "obj").mkdir()
    (root / "plugin.json").write_text(json.dumps({"targetAbi": target}), encoding="utf-8")
    other = REFERENCE.format("Moq", "4.20.72")
    project.write_text(PROJECT.format(REFERENCE.format("Jellyfin.Controller", plugin)), encoding="utf-8")
    (root / "tests" / "Tests.csproj").write_text(PROJECT.format(REFERENCE.format(package, compiled) + other), encoding="utf-8")
    (root / "obj" / "Restored.csproj").write_text(PROJECT.format(REFERENCE.format("Jellyfin.Controller", "9.9.9")), encoding="utf-8")
    return root


class FloorTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = scratch.name

    def test_repository_references_equal_its_floor(self):
        self.assertEqual("12.4.0", floor(ROOT))
        self.assertEqual([], mismatches(ROOT))
        self.assertEqual(3, len(references(ROOT)))
        self.assertNotIn(PLUGIN, [file for file, _, _ in references(ROOT)])

    def test_matching_tree_passes_and_ignores_build_output(self):
        self.assertEqual([], mismatches(planted(self.root)))

    def test_newer_or_older_compile_reference_is_reported(self):
        for version in ("12.3.0", "12.5.0"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as root:
                found = mismatches(planted(root, compiled=version))
                self.assertEqual([f"tests/Tests.csproj: Jellyfin.Controller {version}, the floor is 12.4.0"], found)

    def test_the_plugin_project_is_left_to_the_release_helper(self):
        for version in ("12.3.0", "12.5.0"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as root:
                self.assertEqual([], mismatches(planted(root, plugin=version)))

    def test_raising_the_floor_alone_reports_every_place_that_names_it(self):
        found = mismatches(planted(self.root, target="12.5.0.0"))
        self.assertEqual(["tests/Tests.csproj", "tools/smoke.py", "renovate.json"], [line.split(":")[0] for line in found])

    def test_floor_server_on_a_newer_or_older_release_is_reported(self):
        for version in ("12.3", "12.5"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as root:
                self.assertEqual([f"tools/smoke.py: floor server image {version}, the floor is 12.4.0"], mismatches(planted(root, image=version)))
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual([], server_mismatches(planted(root, image="12.4.0")))

    def test_update_rule_that_lets_the_floor_server_move_is_reported(self):
        loose = {
            "any Jellyfin 12": "/^12(?:\\.|$)/",
            "older release allowed": "/^12\\.[34](?:\\.|$)/",
            "another release": "/^12\\.3(?:\\.|$)/",
            "unanchored minor": "/^12\\.4/",
            "next major": "/^1[23]\\.4(?:\\.|$)/",
        }
        for label, pattern in loose.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as root:
                (found,) = mismatches(planted(root, pattern=pattern))
                self.assertTrue(found.startswith("renovate.json: the floor server image rule"), found)

    def assert_refused_floor_rules(self, *patterns, line="12.4"):
        release = f"{line}.0"
        for pattern in patterns:
            with self.subTest(pattern=pattern), tempfile.TemporaryDirectory() as root:
                tree = planted(root, compiled=release, plugin=release, target=f"{release}.0", image=line, pattern=pattern)
                self.assertEqual(
                    [f"renovate.json: the floor server image rule {pattern[1:-1]} does not hold updates to {line}"],
                    mismatches(tree),
                )

    def test_update_rule_also_admitting_12_7_is_refused(self):
        self.assert_refused_floor_rules("/^12\\.4(?:\\.|$)|^12\\.7/", "/^12\\.(?:4|7)(?:\\.|$)/")

    def test_update_rule_admitting_12_40_is_refused(self):
        self.assert_refused_floor_rules("/^12\\.40?(?:\\.|$)/", "/^12\\.4/")

    def test_high_floor_minor_checks_adjacent_minors(self):
        self.assert_refused_floor_rules("/^12\\.3[01](?:\\.|$)/", line="12.30")
        self.assertEqual(
            [],
            mismatches(
                planted(
                    self.root,
                    compiled="12.30.0",
                    plugin="12.30.0",
                    target="12.30.0.0",
                    image="12.30",
                    pattern="/^12\\.30(?:\\.|$)/",
                )
            ),
        )

    def test_current_floor_update_rule_passes(self):
        self.assertEqual([], server_mismatches(ROOT))
        self.assertEqual([], mismatches(planted(self.root, pattern=PATTERN)))

    def test_refuses_a_tree_it_cannot_compare(self):
        refused = {
            "no Jellyfin reference beside the plugin's": {"package": "MediaBrowser.Controller"},
            "plugin project not where the release helper checks it": {"moved": "src/Plugin.csproj"},
            "descriptor without a target": {"target": None},
            "target with a revision": {"target": "12.4.0.1"},
            "target without a revision": {"target": "12.4.0"},
            "no floor server image": {"image": "latest"},
            "no update rule for the floor server": {"pattern": None},
            "update rule that is not a pattern": {"pattern": "12.4"},
            "update rule with a broken pattern": {"pattern": "/^12\\.4(/"},
        }
        for label, changes in refused.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as root, self.assertRaises(FloorError):
                mismatches(planted(root, **changes))

    def test_refuses_an_unreadable_project(self):
        root = planted(self.root)
        (root / "tests" / "Tests.csproj").write_text("<Project>", encoding="utf-8")
        with self.assertRaises(FloorError):
            mismatches(root)

    def test_refuses_a_project_that_declares_an_entity(self):
        """A project file that declares an XML entity or doctype is refused."""
        root = planted(self.root)
        project = root / "tests" / "Tests.csproj"
        project.write_text('<!DOCTYPE Project [<!ENTITY a "x">]>' + project.read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaisesRegex(FloorError, "declares a document type or entity"):
            mismatches(root)

    def test_exit_status_separates_findings_from_errors(self):
        statuses = {}
        for label, changes in {"clean": {}, "finding": {"compiled": "12.5.0"}, "error": {"target": None}}.items():
            with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                statuses[label] = main(["--directory", str(planted(root, **changes))])
        self.assertEqual({"clean": 0, "finding": 1, "error": 2}, statuses)


if __name__ == "__main__":
    unittest.main()
