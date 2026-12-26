"""Built site HTML and CSS carry no external scripts, styles, fonts, images, frames or Mermaid blocks."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import console
import tools.site_check as site_check
from tools.site_check import (
    EXPECTED_PLANTED,
    Finding,
    SiteCheckError,
    check_site,
    is_external_url,
    main,
    scan_css,
    scan_html,
)


def run(arguments):
    return console.run(main, arguments)


class UrlClassificationTests(unittest.TestCase):
    def test_external_http_https_and_protocol_relative_urls_are_flagged(self):
        flagged = (
            "http://cdn.example.invalid/app.js",
            "https://cdn.example.invalid/app.js?version=1&mode=full#hash",
            "HTTP://CDN.EXAMPLE.INVALID/STYLE.CSS",
            "HTTPS://fonts.example.invalid/css2?family=Inter:wght@400;600&display=swap",
            "//cdn.example.invalid/module.mjs",
            "  //fonts.example.invalid/inter.woff2?subset=latin  ",
            "https://[malformed-ipv6/script.js",
        )
        for target in flagged:
            with self.subTest(target=target):
                self.assertTrue(is_external_url(target))

    def test_local_paths_fragments_and_data_uris_pass(self):
        allowed = (
            "",
            "   ",
            "assets/javascripts/bundle.js",
            "/assets/stylesheets/main.css",
            "../assets/how-it-works.light.svg#only-light",
            "./guide/index.html?search=scrobble",
            "///triple-slash/local.js",
            "#scrobbling",
            "?page=2",
            "assets/chunk-[hash].js",
            "data:image/svg+xml;utf8,%3Csvg%20xmlns='http://www.w3.org/2000/svg'/%3E",
            "mailto:maintainer@example.invalid",
        )
        for target in allowed:
            with self.subTest(target=target):
                self.assertFalse(is_external_url(target))


class HtmlAndCssScanTests(unittest.TestCase):
    def test_reports_each_external_html_element_and_mermaid_class(self):
        html = """<!doctype html>
        <html>
        <head>
          <script src="https://cdn.example.invalid/a.js?x=1&amp;y=2"></script>
          <link rel="stylesheet" href="https://cdn.example.invalid/a.css?v=2">
          <link rel="preload" href="http://cdn.example.invalid/a.woff2" as="font">
          <link rel="preconnect" href="https://fonts.example.invalid">
          <link rel="dns-prefetch" href="//fonts.example.invalid">
          <link rel="shortcut icon" href="https://cdn.example.invalid/icon.png">
          <link rel="modulepreload" href="//cdn.example.invalid/mod.js">
          <style>@import "//cdn.example.invalid/inline.css";</style>
        </head>
        <body>
          <img src="https://cdn.example.invalid/pic.png?size=large" alt="x">
          <iframe src="http://player.example.invalid/frame?id=7"></iframe>
          <div class="diagram mermaid" style="background: url(https://cdn.example.invalid/bg.svg)">A</div>
        </body>
        </html>
        """
        expected = [
            Finding("page.html", "external script src https://cdn.example.invalid/a.js?x=1&y=2"),
            Finding("page.html", "external link (stylesheet) href https://cdn.example.invalid/a.css?v=2"),
            Finding("page.html", "external link (preload) href http://cdn.example.invalid/a.woff2"),
            Finding("page.html", "external link (preconnect) href https://fonts.example.invalid"),
            Finding("page.html", "external link (dns-prefetch) href //fonts.example.invalid"),
            Finding("page.html", "external link (icon) href https://cdn.example.invalid/icon.png"),
            Finding("page.html", "external link (modulepreload) href //cdn.example.invalid/mod.js"),
            Finding("page.html", "external css @import //cdn.example.invalid/inline.css"),
            Finding("page.html", "external img src https://cdn.example.invalid/pic.png?size=large"),
            Finding("page.html", "external iframe src http://player.example.invalid/frame?id=7"),
            Finding("page.html", "mermaid class on <div>"),
            Finding("page.html", "external css url https://cdn.example.invalid/bg.svg"),
        ]
        self.assertEqual(expected, scan_html("page.html", html))

    def test_allows_canonical_link_anchor_href_local_assets_and_code_prose(self):
        html = """<!doctype html>
        <html>
        <head>
          <link rel="canonical" href="https://jellysin.github.io/plugin-lastfm/guide/">
          <link rel="next" href="https://jellysin.github.io/plugin-lastfm/status/">
          <link rel="stylesheet" href="../assets/stylesheets/main.css">
          <link rel="icon" href="/assets/images/favicon.png">
          <script src="../assets/javascripts/bundle.js"></script>
          <script>const note = "url(https://cdn.example.invalid/not-css)";</script>
        </head>
        <body>
          <a href="https://github.com/jellysin/plugin-lastfm/releases">Releases</a>
          <img src="../assets/how-it-works.dark.svg#only-dark" alt="Flow">
          <iframe src="../local/embed.html"></iframe>
          <p class="mermaid-note"><code>background: url(https://cdn.example.invalid/example.png)</code></p>
        </body>
        </html>
        """
        self.assertEqual([], scan_html("guide/index.html", html))

    def test_duplicate_attribute_keeps_first_browser_value(self):
        html = '<script src="https://cdn.example.invalid/first.js" src="assets/second.js"></script>'
        self.assertEqual(
            [Finding("index.html", "external script src https://cdn.example.invalid/first.js")],
            scan_html("index.html", html),
        )

    def test_css_regex_handles_quotes_unquoted_imports_and_empty_values(self):
        css = "\n".join([
            '@import "https://cdn.example.invalid/one.css?raw=1";',
            "@IMPORT '//cdn.example.invalid/two.css';",
            '@import url("https://cdn.example.invalid/three.css");',
            "a { background: url( http://cdn.example.invalid/four.png?w=800 ); }",
            "b { background: url('../local/five.png'); }",
            'c { background: url(""); }',
            "d { background: url(''); }",
            "e { background: url(); }",
            '@import "";',
            "@import '';",
        ])
        expected = [
            Finding("site.css", "external css @import https://cdn.example.invalid/one.css?raw=1"),
            Finding("site.css", "external css @import //cdn.example.invalid/two.css"),
            Finding("site.css", "external css url https://cdn.example.invalid/three.css"),
            Finding("site.css", "external css url http://cdn.example.invalid/four.png?w=800"),
        ]
        self.assertEqual(expected, scan_css("site.css", css))


class DirectoryAndCliTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_clean_directory_exits_zero(self):
        site = self.root / "site"
        (site / "assets").mkdir(parents=True)
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "assets" / "site.css").write_text(site_check.CLEAN_CSS, encoding="utf-8")
        code, output, errors = run([str(site)])
        self.assertEqual(0, code)
        self.assertEqual("", errors)
        self.assertIn("2 file(s)", output)

    def test_findings_exit_one_with_file_colon_finding_lines(self):
        site = self.root / "site"
        (site / "guide").mkdir(parents=True)
        (site / "assets").mkdir(parents=True)
        (site / "guide" / "index.html").write_text(
            '<pre class="mermaid">graph TD</pre><img src="//cdn.example.invalid/x.png">',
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
                "assets/extra.css: external css url https://cdn.example.invalid/bg.png?v=3",
                "guide/index.html: mermaid class on <pre>",
                "guide/index.html: external img src //cdn.example.invalid/x.png",
            ],
            errors.splitlines(),
        )

    def test_missing_empty_or_non_directory_exits_two(self):
        empty = self.root / "empty"
        empty.mkdir()
        non_site = self.root / "non-site"
        non_site.mkdir()
        (non_site / "notes.txt").write_text("no html or css", encoding="utf-8")
        single_file = self.root / "page.html"
        single_file.write_text("<!doctype html><title>x</title>", encoding="utf-8")
        cases = (
            [],
            [str(self.root / "missing")],
            [str(empty)],
            [str(non_site)],
            [str(single_file)],
            [str(empty), "--self-test"],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                code, output, errors = run(arguments)
                self.assertEqual((2, ""), (code, output))
                self.assertIn("Site check failed:", errors)

    def test_symlink_inside_site_directory_is_refused(self):
        outside = self.root / "outside.html"
        outside.write_text('<script src="https://cdn.example.invalid/x.js"></script>', encoding="utf-8")
        site = self.root / "site"
        site.mkdir()
        (site / "linked.html").symlink_to(outside)
        with self.assertRaises(SiteCheckError):
            check_site(site)
        self.assertEqual(2, run([str(site)])[0])


class SelfTestTests(unittest.TestCase):
    def test_self_test_passes_and_fails_when_a_rule_is_removed(self):
        expected_message = f"Site check self-test: {len(EXPECTED_PLANTED) + 3} cases behaved as required\n"
        self.assertEqual((0, expected_message, ""), run(["--self-test"]))
        with patch.object(site_check, "is_external_url", return_value=False):
            code, output, errors = run(["--self-test"])
        self.assertEqual((2, ""), (code, output))
        self.assertIn("planted findings", errors)
        with patch.object(site_check, "scan_css", return_value=[]):
            code, output, errors = run(["--self-test"])
        self.assertEqual((2, ""), (code, output))
        self.assertIn("planted findings", errors)


if __name__ == "__main__":
    unittest.main()
