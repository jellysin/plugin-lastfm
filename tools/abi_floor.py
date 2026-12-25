"""Keep the Jellyfin references of the test projects and the floor test server at the ABI floor recorded in plugin.json.

The plugin project's own references and runtime-dependencies.json are held by the release helper's package step;
tools/floor_proof.py shows that the pinned helper refuses them above and below the floor.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from xml.etree import ElementTree

DESCRIPTOR = "plugin.json"
PLUGIN = "src/JellySin.Plugin.Lastfm/JellySin.Plugin.Lastfm.csproj"
SERVERS = "tools/smoke.py"
UPDATES = "renovate.json"
HOST_PREFIX = "Jellyfin."
TARGET_ABI = re.compile(r"(\d+\.\d+\.\d+)\.0")
FLOOR_IMAGE = re.compile(r'"floor":\s*"jellyfin/jellyfin:(\d+\.\d+(?:\.\d+)?)@sha256:[a-f0-9]{64}"')
SKIPPED = {"bin", "obj", "build", "dist", "node_modules"}
MAX_PROJECTS = 64
MAX_FILE_BYTES = 1024 * 1024
MINOR_CANDIDATES = 30


class FloorError(ValueError):
    """The descriptor or a project cannot be read, so there is no result to act on."""


def read(path):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise FloorError(f"{path.name} is too large")
    return path.read_text(encoding="utf-8")


def floor(root):
    """Return the package version of the lowest Jellyfin server the descriptor accepts."""
    match = TARGET_ABI.fullmatch(str(json.loads(read(Path(root) / DESCRIPTOR)).get("targetAbi")))
    if not match:
        raise FloorError(f"{DESCRIPTOR} names no targetAbi of the form X.Y.Z.0")
    return match.group(1)


def projects(root):
    found = []
    for directory, names, files in os.walk(root):
        names[:] = sorted(name for name in names if name not in SKIPPED and not name.startswith("."))
        found += [Path(directory) / name for name in sorted(files) if name.endswith(".csproj")]
        if len(found) > MAX_PROJECTS:
            raise FloorError("more project files than the check supports")
    return found


def references(root):
    """Return (file, package, version) for every Jellyfin package a project other than the plugin's names."""
    found = projects(root)
    # The split with the release helper holds only while the plugin project is where the helper is pointed.
    if Path(root) / PLUGIN not in found:
        raise FloorError(f"{PLUGIN} is not where the release helper checks it")
    listed = []
    for path in found:
        if path == Path(root) / PLUGIN:
            continue
        text = read(path)
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise FloorError(f"{path.name} declares a document type or entity; project files carry neither")
        try:
            # nosemgrep: python_xml_rule-element - DTD and entity declarations are refused before the parse
            elements = ElementTree.fromstring(  # nosec B314  # noqa: S314 - parsing repository C# project XML file
                text
            ).iter("PackageReference")
        except ElementTree.ParseError as error:
            raise FloorError(f"{path.name} is not a readable project file") from error
        for element in elements:
            if element.attrib.get("Include", "").startswith(HOST_PREFIX):
                listed.append((path.relative_to(root).as_posix(), element.attrib.get("Include"), element.attrib.get("Version")))
    # A check that finds nothing to compare would pass on a renamed package or a moved project.
    if not listed:
        raise FloorError("no Jellyfin reference found in the projects beside the plugin's")
    return listed


def update_rule(root):
    """Return the version pattern the update bot applies to the floor server image."""
    rules = [rule for rule in json.loads(read(Path(root) / UPDATES))["packageRules"] if rule.get("matchDepTypes") == ["floor"]]
    pattern = rules[0].get("allowedVersions") if len(rules) == 1 else None
    if not isinstance(pattern, str) or len(pattern) < 3 or not pattern.startswith("/") or not pattern.endswith("/"):
        raise FloorError(f"{UPDATES} holds no single version pattern for the floor server image")
    try:
        return re.compile(pattern[1:-1])
    except re.error as error:
        raise FloorError(f"{UPDATES} holds an unreadable version pattern for the floor server image") from error


def server_mismatches(root):
    """Return what would let the floor test server run another release than the floor."""
    expected = floor(root)
    major, minor, _ = expected.split(".")
    line = f"{major}.{minor}"
    image = FLOOR_IMAGE.search(read(Path(root) / SERVERS))
    if not image:
        raise FloorError(f"{SERVERS} names no pinned floor server image")
    wrong = [] if image.group(1) in (line, expected) else [f"{SERVERS}: floor server image {image.group(1)}, the floor is {expected}"]
    allowed = update_rule(root)
    major_number, minor_number = int(major), int(minor)
    candidates = (
        expected,
        line,
        *(
            candidate
            for candidate_major in range(major_number - 1, major_number + 2)
            for candidate_minor in range(minor_number + MINOR_CANDIDATES + 1)
            for candidate in (
                f"{candidate_major}.{candidate_minor}",
                f"{candidate_major}.{candidate_minor}.0",
                f"{candidate_major}.{candidate_minor}.7",
                f"{candidate_major}.{candidate_minor}0",
            )
        ),
    )
    if any(bool(allowed.search(candidate)) != (candidate == line or candidate.startswith(f"{line}.")) for candidate in candidates):
        wrong.append(f"{UPDATES}: the floor server image rule {allowed.pattern} does not hold updates to {line}")
    return wrong


def mismatches(root):
    """Return what would compile the plugin's tests against, or run its floor test on, another release than the floor."""
    expected = floor(root)
    packages = [f"{file}: {package} {version}, the floor is {expected}" for file, package, version in references(root) if version != expected]
    return packages + server_mismatches(root)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("."))
    options = parser.parse_args(arguments)
    try:
        wrong = mismatches(options.directory)
    except (FloorError, OSError, json.JSONDecodeError, KeyError, TypeError) as error:
        print(f"ABI floor check failed: {error}", file=sys.stderr)
        return 2
    for line in wrong:
        print(f"Above or below the ABI floor: {line}", file=sys.stderr)
    print(f"ABI floor: {len(wrong)} reference(s) differ from {DESCRIPTOR}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
