"""Directory walk, CLI exit code and built-in self-test tests for tools.site_check."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import console
from site_check_cases import CSP_HEAD, XHTML_HEAD
import tools.site_check as site_check
from tools.site_check import Finding, SiteCheckError, check_site, main


def run(arguments):
    return console.run(main, arguments)


class DirectoryAndCliTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_css_surrogate_diagnostic_is_utf8(self):
        (self.root / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (self.root / "site.css").write_text(r'@import "data:text/css,\d800";', encoding="utf-8")
        code, _, errors = run([str(self.root)])
        self.assertEqual(1, code)
        self.assertIn("refused css import data:text/css,\ufffd".encode("utf-8"), errors.encode("utf-8"))

    def test_clean_directory_with_html_htm_css_and_svg_exits_zero(self):
        site = self.root / "site"
        (site / "assets").mkdir(parents=True)
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "legacy.htm").write_text(f"{CSP_HEAD}<title>ok</title></head></html>", encoding="utf-8")
        (site / "assets" / "site.css").write_text(site_check.CLEAN_CSS, encoding="utf-8")
        (site / "assets" / "icon.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<a href="https://github.com/jellysin/plugin-lastfm"><rect width="1" height="1"/></a>'
            "</svg>",
            encoding="utf-8",
        )
        code, output, errors = run([str(site)])
        self.assertEqual(0, code)
        self.assertEqual("", errors)
        self.assertIn("4 file(s)", output)

    def test_svg_and_htm_files_in_site_directory_are_scanned(self):
        site = self.root / "site"
        (site / "assets").mkdir(parents=True)
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "extra.htm").write_text(
            f'{CSP_HEAD}<img src="https://cdn.example.invalid/htm.png">',
            encoding="utf-8",
        )
        (site / "assets" / "diagram.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<image href="https://cdn.example.invalid/ext.png"/></svg>',
            encoding="utf-8",
        )
        code, output, errors = run([str(site)])
        self.assertEqual((1, ""), (code, output))
        self.assertEqual(
            [
                "assets/diagram.svg: external image href https://cdn.example.invalid/ext.png",
                "extra.htm: external img src https://cdn.example.invalid/htm.png",
            ],
            errors.splitlines(),
        )

    def test_findings_exit_one_with_file_colon_finding_lines(self):
        site = self.root / "site"
        (site / "guide").mkdir(parents=True)
        (site / "assets").mkdir(parents=True)
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "guide" / "index.html").write_text(
            f'{CSP_HEAD}<pre class="mermaid">graph TD</pre><img src="//cdn.example.invalid/x.png">',
            encoding="utf-8",
        )
        (site / "assets" / "extra.css").write_text(
            "body { background: url(https://cdn.example.invalid/bg.png?v=3); }",
            encoding="utf-8",
        )
        code, output, errors = run([str(site)])
        self.assertEqual((1, ""), (code, output))
        self.assertEqual(
            [
                "assets/extra.css: external css https://cdn.example.invalid/bg.png?v=3",
                "guide/index.html: mermaid class on <pre>",
                "guide/index.html: external img src //cdn.example.invalid/x.png",
            ],
            errors.splitlines(),
        )

    def test_missing_empty_css_only_or_non_directory_exits_two(self):
        empty = self.root / "empty"
        empty.mkdir()
        non_site = self.root / "non-site"
        non_site.mkdir()
        (non_site / "notes.txt").write_text("no html or css", encoding="utf-8")
        css_only = self.root / "css-only"
        (css_only / "assets").mkdir(parents=True)
        (css_only / "assets" / "site.css").write_text("body { color: inherit; }", encoding="utf-8")
        sub_index_only = self.root / "sub-index"
        (sub_index_only / "guide").mkdir(parents=True)
        (sub_index_only / "guide" / "index.html").write_text("<!doctype html>", encoding="utf-8")
        single_file = self.root / "page.html"
        single_file.write_text("<!doctype html><title>x</title>", encoding="utf-8")
        cases = (
            [],
            [str(self.root / "missing")],
            [str(empty)],
            [str(non_site)],
            [str(css_only)],
            [str(sub_index_only)],
            [str(single_file)],
            [str(empty), "--self-test"],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                code, output, errors = run(arguments)
                self.assertEqual((2, ""), (code, output))
                self.assertIn("Site check failed:", errors)

    def test_unreadable_utf8_index_html_raises_site_check_error(self):
        site = self.root / "bad-utf8"
        site.mkdir()
        (site / "index.html").write_bytes(b"\xff\xfeinvalid")
        with self.assertRaises(SiteCheckError):
            check_site(site)
        self.assertEqual(2, run([str(site)])[0])

    def test_each_page_suffix_is_read(self):
        for suffix in ("html", "htm", "xhtml", "xht", "svg", "css"):
            with self.subTest(suffix=suffix):
                site = self.root / suffix
                site.mkdir()
                (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
                planted = "a { background: url(//cdn.example.invalid/a); }"
                if suffix in {"html", "htm", "xhtml", "xht"}:
                    prefix = XHTML_HEAD if suffix in {"xhtml", "xht"} else CSP_HEAD
                    planted = f"{prefix}<svg><style>{planted}</style></svg></head></html>"
                elif suffix != "css":
                    planted = f"<svg><style>{planted}</style></svg>"
                (site / f"extra.{suffix}").write_text(planted, encoding="utf-8")
                self.assertEqual([Finding(f"extra.{suffix}", "external css //cdn.example.invalid/a")], check_site(site)[0])

    def test_size_and_count_limits_are_refused(self):
        site = self.root / "limits"
        (site / "guide").mkdir(parents=True)
        for name in ("index.html", "guide/index.html"):
            (site / name).write_text(site_check.CLEAN_HTML, encoding="utf-8")
        self.assertEqual(2, check_site(site)[1])
        for limit in ("MAX_FILE_BYTES", "MAX_FILES", "MAX_DIRECTORIES"):
            with self.subTest(limit=limit), patch.object(site_check, limit, 1), self.assertRaises(SiteCheckError):
                check_site(site)

    def test_directory_that_cannot_be_listed_is_refused(self):
        site = self.root / "locked"
        (site / "guide").mkdir(parents=True)
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        real = os.scandir

        def scandir(path):
            if Path(path).name == "guide":
                raise PermissionError("planted")
            return real(path)

        with patch.object(site_check.os, "scandir", scandir):
            self.assertEqual(2, run([str(site)])[0])

    def test_linked_root_is_refused(self):
        site = self.root / "real"
        site.mkdir()
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (self.root / "link").symlink_to(site, target_is_directory=True)
        with self.assertRaises(SiteCheckError):
            check_site(self.root / "link")

    def test_uppercase_suffix_is_read(self):
        site = self.root / "upper"
        site.mkdir()
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "SITE.CSS").write_text('@import "//cdn.example.invalid/a.css";', encoding="utf-8")
        self.assertEqual([Finding("SITE.CSS", "external css //cdn.example.invalid/a.css")], check_site(site)[0])

    def test_linked_directory_is_refused(self):
        site = self.root / "linked"
        site.mkdir()
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (self.root / "elsewhere").mkdir()
        (site / "guide").symlink_to(self.root / "elsewhere", target_is_directory=True)
        with self.assertRaises(SiteCheckError):
            check_site(site)

    def test_symlink_inside_site_directory_is_refused(self):
        outside = self.root / "outside.html"
        outside.write_text('<script src="https://cdn.example.invalid/x.js"></script>', encoding="utf-8")
        site = self.root / "site"
        site.mkdir()
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "linked.html").symlink_to(outside)
        with self.assertRaises(SiteCheckError):
            check_site(site)
        self.assertEqual(2, run([str(site)])[0])


class SelfTestTests(unittest.TestCase):
    def test_self_test_passes_and_fails_when_a_rule_is_removed(self):
        code, output, errors = run(["--self-test"])
        self.assertEqual((0, ""), (code, errors))
        self.assertIn("Site check self-test:", output)
        for attribute, replacement in (
            ("is_external_url", False),
            ("scan_css", []),
            ("check_csp_policy", []),
            ("css_data_imports", ()),
        ):
            with self.subTest(attribute=attribute), patch.object(site_check, attribute, return_value=replacement):
                code, output, errors = run(["--self-test"])
                self.assertEqual((2, ""), (code, output))
                self.assertIn("planted findings", errors)


if __name__ == "__main__":
    unittest.main()
