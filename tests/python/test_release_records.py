"""Every release record's `gh release view` read-back asks for `assets`, and its `catalog_install.py` commands parse."""

import contextlib
import io
import re
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "docs" / "validation"
READ_BACK = re.compile(r"gh release view \S+(?: -R \S+)? --json ([A-Za-z,]+)")
SHELL_BLOCK = re.compile(r"^```sh\n(.*?)^```$", re.MULTILINE | re.DOTALL)
SCRIPT = "tests/integration/catalog_install.py"
PINNED_IMAGE = "jellyfin/jellyfin:12.4@sha256:" + "a" * 64

sys.path.insert(0, str(ROOT / "tests" / "integration"))
import catalog_install


class _Parsed(Exception):
    """Stops catalog_install.main after argument parsing and image digest validation."""


def missing_assets(text):
    """The `--json` field lists of `gh release view` commands in text that lack `assets`."""
    return [fields for fields in READ_BACK.findall(text) if "assets" not in fields.split(",")]


def catalog_install_commands(text):
    """The argument lists of every `catalog_install.py` command in the fenced `sh` blocks of text."""
    found = []
    for block in SHELL_BLOCK.findall(text):
        for line in block.replace("\\\n", " ").splitlines():
            tokens = shlex.split(line, comments=True)
            if SCRIPT in tokens:
                found.append(tokens[tokens.index(SCRIPT) + 1:])
    return found


def parse_catalog_install(arguments):
    """Parse one `catalog_install.py` argument list with its real parser and `chosen_image`, starting no server."""
    real_chosen_image = catalog_install.chosen_image
    captured = {}

    def check_image(parser, args):
        """Run the real digest check and record the parsed namespace and chosen image."""
        image = real_chosen_image(parser, args)
        captured["args"], captured["image"] = args, image
        return image

    def stop_before_server(_plugin, _image):
        """Stop main before DockerHost creates temporary directories or containers."""
        raise _Parsed

    with (
        contextlib.redirect_stdout(io.StringIO()),
        contextlib.redirect_stderr(io.StringIO()),
        mock.patch.object(sys, "argv", [SCRIPT, *arguments]),
        mock.patch.object(catalog_install, "chosen_image", side_effect=check_image),
        mock.patch.object(catalog_install, "DockerHost", side_effect=stop_before_server),
    ):
        try:
            catalog_install.main()
        except _Parsed:
            return captured["args"], captured["image"]
    raise RuntimeError("catalog_install.main finished without reaching DockerHost")


class ReleaseRecordTests(unittest.TestCase):
    """The committed release records and the checks that guard their read-back and install commands."""

    def test_every_record_reads_back_its_assets(self):
        """Each docs/validation/release-*.md has a read-back, and every read-back asks for assets."""
        records = sorted(RECORDS.glob("release-*.md"))
        self.assertTrue(records, f"no release record under {RECORDS}")
        for record in records:
            text = record.read_text(encoding="utf-8")
            with self.subTest(record=record.name):
                self.assertTrue(READ_BACK.search(text), "record has no gh release view read-back")
                self.assertEqual(missing_assets(text), [])

    def test_field_list_without_assets_is_reported(self):
        """A field list without assets is returned as missing."""
        text = "`gh release view v9.9.9 -R jellysin/plugin-lastfm --json isDraft,isImmutable,publishedAt`"
        self.assertEqual(missing_assets(text), ["isDraft,isImmutable,publishedAt"])

    def test_assets_at_the_end_of_the_field_list_is_accepted(self):
        """assets as the last field still counts."""
        text = "`gh release view v9.9.9 --json isDraft,assets`"
        self.assertEqual(missing_assets(text), [])

    def test_every_record_catalog_install_command_is_accepted(self):
        """Every catalog_install.py command across docs/validation/release-*.md is accepted by the script."""
        records = sorted(RECORDS.glob("release-*.md"))
        self.assertTrue(records, f"no release record under {RECORDS}")
        total = 0
        for record in records:
            text = record.read_text(encoding="utf-8")
            with self.subTest(record=record.name):
                commands = catalog_install_commands(text)
                self.assertEqual(len(commands), text.count(f"python3 {SCRIPT}"), "a command outside a readable sh block")
            total += len(commands)
            for index, arguments in enumerate(commands, 1):
                with self.subTest(record=record.name, command=index):
                    _, image = parse_catalog_install(arguments)
                    self.assertIn("@sha256:", image)
        self.assertGreater(total, 0, "no catalog_install.py command found in release records")

    def test_planted_server_release_name_is_refused(self):
        """A command that still names a release such as `--server 12.4` is refused, directly or behind expect_refusal."""
        cases = {
            "direct": (
                "```sh\n"
                "python3 tests/integration/catalog_install.py --version 0.6.1.0 --server 12.4 "
                "--report build/catalog-install-0.6.1.json\n"
                "```\n"
            ),
            "expect_refusal": (
                "```sh\n"
                "python3 tools/expect_refusal.py --report build/planted.json --expect 'lists []' "
                "-- python3 tests/integration/catalog_install.py --version 0.6.1.0 --server 12.4 "
                "--plant none-installed --report build/planted.json\n"
                "```\n"
            ),
        }
        for label, text in cases.items():
            with self.subTest(case=label):
                commands = catalog_install_commands(text)
                self.assertEqual(len(commands), 1)
                with self.assertRaises(SystemExit) as stopped:
                    parse_catalog_install(commands[0])
                self.assertEqual(stopped.exception.code, 2)

    def test_planted_image_without_digest_is_refused(self):
        """An `--image` argument without a `@sha256:` digest is refused by `chosen_image`."""
        text = (
            "```sh\n"
            "python3 tests/integration/catalog_install.py --version 0.6.1.0 "
            "--image jellyfin/jellyfin:12.4 --report build/catalog-install-0.6.1.json\n"
            "```\n"
        )
        commands = catalog_install_commands(text)
        self.assertEqual(len(commands), 1)
        with self.assertRaises(SystemExit) as stopped:
            parse_catalog_install(commands[0])
        self.assertEqual(stopped.exception.code, 2)

    def test_two_line_command_with_backslash_is_read_whole(self):
        """A backslash-continued `catalog_install.py` command is joined before tokenization and parsing."""
        accepted = (
            "```sh\n"
            "python3 tests/integration/catalog_install.py --version 0.6.1.0 \\\n"
            f"  --image {PINNED_IMAGE} --report build/catalog-install-0.6.1.json\n"
            "```\n"
        )
        commands = catalog_install_commands(accepted)
        self.assertEqual(len(commands), 1)
        args, image = parse_catalog_install(commands[0])
        self.assertEqual((args.version, image, args.report), ("0.6.1.0", PINNED_IMAGE, Path("build/catalog-install-0.6.1.json")))

        refused_on_second_line = (
            "```sh\n"
            "python3 tests/integration/catalog_install.py --version 0.6.1.0 --report build/r.json \\\n"
            "  --server 12.4\n"
            "```\n"
        )
        refused_commands = catalog_install_commands(refused_on_second_line)
        self.assertEqual(len(refused_commands), 1)
        with self.assertRaises(SystemExit) as stopped:
            parse_catalog_install(refused_commands[0])
        self.assertEqual(stopped.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
