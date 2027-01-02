"""Refuse release-triggering pull requests that change no packaged plugin file."""

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

if __package__:
    from .attribution import AttributionError, event_texts, git
else:
    from attribution import AttributionError, event_texts, git


# The package is built from these source trees, root metadata files and the two
# files that turn web/ into the shipped scripts. Toolchain pins and lock files
# at the root (global.json, package.json, package-lock.json) are left out on
# purpose: an update of a build tool alone is not a release.
PRODUCT_PATHS = (
    "src/JellySin.Plugin.Lastfm/",
    "web/",
    "plugin.json",
    "runtime-dependencies.json",
    "Directory.Build.props",
    "tsconfig.json",
    "tools/bundle-catalogs.mjs",
    "LICENSE",
)
VISIBLE_TYPES = frozenset({"feat", "feature", "fix", "perf", "revert"})
# What JavaScript's trim() removes; Python's strip() keeps U+FEFF.
JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
LEADING_SPACE = re.compile(f"^[{JS_SPACE}]+")
HEADER = re.compile(rf"^[{JS_SPACE}]*" r"(?P<type>[^\ufeff\t\v\f \u00a0()!:\r\n]+)(?:\([^()\r\n]+\))?(?P<breaking>!|BREAKING CHANGE|BREAKING-CHANGE)?(?P<separator>:| #).*", re.DOTALL)
BREAKING_SPACE = re.compile(r"^BREAKING(?: CHANGE|-CHANGE)(?::| #)")
BREAKING_HYPHEN = re.compile(r"BREAKING-CHANGE:")
LINE_BREAK = re.compile(r"[\r\n]")
HASH_FOOTER = re.compile(r" #[\ufeff\t\v\f \u00a0]*")
RELEASE_AS = re.compile(r"Release-As(?::| #).*?(?<![0-9])(?P<version>v?[0-9]+(?:\.[0-9]+){1,2}(?:[-+][0-9A-Za-z.+-]+)?)", re.IGNORECASE)
FULL_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.IGNORECASE)


def judged_message(title, text):
    """Use a non-empty first commit override as the entire judged message.

    Release-please looks for the block in the pull request description only, so
    a marker in the title has no effect there or here.
    """
    if "BEGIN_COMMIT_OVERRIDE" not in text:
        return title, text
    override = text.split("BEGIN_COMMIT_OVERRIDE")[1].split("END_COMMIT_OVERRIDE", 1)[0].strip(JS_SPACE)
    if not override:
        return title, text
    first, _, rest = override.partition("\n")
    return first, rest


def releasing_line(line, first):
    """Reparse later hash footers because release-please removes their separator."""
    header = HEADER.fullmatch(line)
    if header and header["separator"] == " #" and not first:
        header = HEADER.fullmatch(HASH_FOOTER.sub("", line, count=1))
        if header and header["separator"] != ":":
            header = None
    if header and (header["type"].lower() in VISIBLE_TYPES or header["breaking"]):
        return True
    return not first and bool(BREAKING_SPACE.match(LEADING_SPACE.sub("", line)) or BREAKING_HYPHEN.search(line))


def releasing_lines(title, text):
    """Return title and text lines that release-please treats as release triggers.

    Leading white space is skipped: release-please also reads an indented line
    below a footer as a commit of its own.
    """
    parts = f"{title}\n\n{text}".split("BEGIN_NESTED_COMMIT")
    main = parts[0]
    nested_messages = []
    for part in parts[1:]:
        nested, *rest = part.split("END_NESTED_COMMIT")
        nested_messages.append(nested.strip(JS_SPACE))
        main += "END_NESTED_COMMIT".join(rest)
    found = []
    for message in (main, *nested_messages):
        for number, line in enumerate(LINE_BREAK.split(message)):
            if releasing_line(line, number == 0):
                found.append(LEADING_SPACE.sub("", line))
    return found


def release_as_footer(text):
    """Return the version of the first line that starts with a Release-As footer.

    Release-please decides whether such a line is a footer from the whole
    message. Every one of them counts here: a warning too many is harmless, a
    missed release is not. Text around the version is ignored, as it is
    there.
    """
    for line in re.split(r"BEGIN_NESTED_COMMIT|END_NESTED_COMMIT|[\r\n]", text):
        match = RELEASE_AS.match(LEADING_SPACE.sub("", line))
        if match:
            return match["version"]
    return None


def product_files(files):
    """Return changed files that are shipped as plugin code or package metadata."""
    return [
        file for file in files
        if any(file == path for path in PRODUCT_PATHS if not path.endswith("/"))
        or any(file.startswith(path) and file != path for path in PRODUCT_PATHS if path.endswith("/"))
    ]


def changed_files(repository, base, head):
    """Read changed paths between full pull request SHAs without rename detection."""
    if not all(isinstance(sha, str) and FULL_SHA.fullmatch(sha) for sha in (base, head)):
        raise AttributionError("the pull request needs full base and head commit SHAs")
    files = [file for file in git(repository, "diff", "--name-only", "-z", "--no-renames", f"{base}...{head}").split("\0") if file]
    if not files:
        raise AttributionError("the pull request has no changed files")
    return files


def check(repository, event):
    """Return release lines, product files and footer version, or None for other events."""
    texts = event_texts(event)
    if not texts:
        return None
    request = json.loads(Path(event).read_text(encoding="utf-8"))["pull_request"]
    base = request.get("base")
    head = request.get("head")
    files = changed_files(repository, base.get("sha") if isinstance(base, dict) else None, head.get("sha") if isinstance(head, dict) else None)
    title, text = judged_message(texts[0][1], texts[1][1])
    return releasing_lines(title, text), product_files(files), release_as_footer(f"{title}\n{text}")


def plant(repository, path, content):
    """Commit one file in a temporary repository and return the full commit SHA."""
    target = Path(repository) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repository, "add", "--", path)
    git(repository, "-c", "user.name=Self Test", "-c", "user.email=self-test@example.invalid", "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "test: planted file")
    return git(repository, "rev-parse", "HEAD").strip()


def self_test():
    """Prove product and workflow-only decisions against planted commits."""
    with tempfile.TemporaryDirectory() as root:
        git(root, "init", "--quiet")
        base = plant(root, "README.md", "first\n")
        workflow = plant(root, ".github/workflows/ci.yml", "name: CI\n")
        event = Path(root) / "event.json"
        cases = (
            ("fix(ci): re-adopt engine", "", base, workflow, True),
            ("ci: re-adopt engine", "", base, workflow, False),
            ("ci!: change process", "", base, workflow, True),
            ("chore: update process", "fix: hidden release", base, workflow, True),
            ("feature: add view", "", base, workflow, True),
            ("fix: change process", "BEGIN_COMMIT_OVERRIDE\nci: process only\nEND_COMMIT_OVERRIDE", base, workflow, False),
        )
        product = plant(root, "src/JellySin.Plugin.Lastfm/Plugin.cs", "plugin\n")
        cases += (("fix: change plugin", "", workflow, product, False),)
        for title, body, before, after, refused in cases:
            event.write_text(json.dumps({"pull_request": {"title": title, "body": body, "base": {"sha": before}, "head": {"sha": after}}}), encoding="utf-8")
            lines, products, _ = check(root, event)
            if bool(lines and not products) != refused:
                raise AttributionError(f"self-test: wrong decision for {title!r}")
    print(f"Release class self-test: {len(cases)} cases behaved as required")


def main(arguments=None):
    """Run the self-test or judge one event: 0 passes, 1 refuses, 2 is an error."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path("."))
    parser.add_argument("--event", help="The GitHub event file to judge.")
    parser.add_argument("--self-test", action="store_true")
    options = parser.parse_args(arguments)
    if not options.self_test and not options.event:
        print("Release class check failed: --event is required", file=sys.stderr)
        return 2
    try:
        if options.self_test:
            self_test()
            return 0
        result = check(options.repository, options.event)
    except (AttributionError, OSError, json.JSONDecodeError, UnicodeDecodeError, KeyError) as error:
        print(f"Release class check failed: {error}", file=sys.stderr)
        return 2
    if result is None:
        print("Release class check: no pull request to judge")
        return 0
    lines, products, release_as = result
    if lines and not products:
        print(f"Release class check refused: {lines[0]!r} triggers a release without a packaged plugin change. Remove release-triggering text lines and use ci:, build:, test:, docs: or chore: for the title; after editing the title, push again or close and reopen because the CI check keeps the old title until then.", file=sys.stderr)
        return 1
    if release_as:
        print(f"::warning title=Release-As footer::A Release-As footer forces release {release_as}")
    decision = "releasing" if lines or release_as else "non-releasing"
    print(f"Release class check: {decision} title and text; {len(products)} product file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
