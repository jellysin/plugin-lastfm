"""Built site HTML, XHTML, CSS, SVG and Content-Security-Policy scan tests."""

import html
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import time
import unittest

from site_check_cases import (
    CSP_HEAD,
    CSP_META,
    DATA_IMPORT_CASES,
    PLANTED_CSP_POLICY_CASES,
    PLANTED_CSP_POSITION_CASES,
    PLANTED_CSS_CASES,
    PLANTED_HTML_CASES,
    REAL_FILE_CSS_CHARREF_CASES,
    REAL_FILE_PAGE_POLICY_CASES,
    SITE_CSP,
    XHTML_HEAD,
)
import tools.site_check as site_check
from tools.site_check import Finding, is_external_url, scan_css, scan_html

ROOT = Path(__file__).resolve().parents[2]
ALLOWED_SVG_RULE = (
    ".icon { mask-image: url(\"data:image/svg+xml;charset=utf-8,"
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'/>\"); }"
)


def mkdocs_custom_dir(mkdocs_text: str) -> str | None:
    """Read theme.custom_dir from mkdocs.yml using plain indentation scanning."""
    in_theme = False
    for raw_line in mkdocs_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if indent == 0:
            in_theme = stripped == "theme:"
        elif in_theme and indent == 2 and stripped.startswith("custom_dir:"):
            return stripped.partition(":")[2].strip().strip("\"'")
    return None


class _MetaExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.policies: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        mapped = {name.lower(): (value or "") for name, value in attrs}
        if tag.lower() == "meta" and mapped.get("http-equiv", "").lower() == "content-security-policy":
            self.policies.append(mapped.get("content", ""))


class UrlClassificationTests(unittest.TestCase):
    def test_external_schemes_backslashes_controls_and_slashes_are_flagged(self):
        flagged = (
            "http://cdn.example.invalid/app.js",
            "https://cdn.example.invalid/app.js?version=1&mode=full#hash",
            "HTTP://CDN.EXAMPLE.INVALID/STYLE.CSS",
            "HTTPS://fonts.example.invalid/css2?family=Inter:wght@400;600&display=swap",
            "ws://live.example.invalid/events",
            "WSS://live.example.invalid/events",
            "ftp://files.example.invalid/archive.tar.gz",
            "//cdn.example.invalid/module.mjs",
            "///triple-slash.example.invalid/local.js",
            r"\\evil.example.invalid/a.js",
            "  //fonts.example.invalid/inter.woff2?subset=latin  ",
            "ht\ttp\ns://cdn.example.invalid/obfuscated.js",
            "h t t p : / / cdn.example.invalid/spaced.js",
            "https://[malformed-ipv6/script.js",
        )
        for target in flagged:
            with self.subTest(target=target):
                self.assertTrue(is_external_url(target))

    def test_local_paths_fragments_svg_data_uris_and_mailto_pass(self):
        allowed = (
            "",
            "   ",
            "assets/javascripts/bundle.js",
            "/assets/stylesheets/main.css",
            "../assets/how-it-works.light.svg#only-light",
            "./guide/index.html?search=scrobble",
            "#scrobbling",
            "?page=2",
            "assets/chunk-[hash].js",
            "data:image/svg+xml;utf8,%3Csvg%20xmlns='http://www.w3.org/2000/svg'/%3E",
            "mailto:maintainer@example.invalid",
            "myhttp:custom-local-token",
        )
        for target in allowed:
            with self.subTest(target=target):
                self.assertFalse(is_external_url(target))


class HtmlAndCssScanTests(unittest.TestCase):
    def test_pages_serializes_publication_and_keeps_pull_requests_separate(self):
        workflow = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        settings, jobs = workflow.split("\njobs:\n", 1)
        self.assertIn("\nconcurrency:\n", settings)
        self.assertIn("group: pages-${{ github.event.pull_request.number || github.ref }}", settings)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", settings)
        self.assertNotIn("concurrency:", jobs)
        publish = "github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"
        self.assertIn("ref: ${{ " + publish + " && github.ref || github.sha }}", jobs)
        self.assertEqual(2, jobs.count("if: " + publish + "\n"))

    def test_each_planted_html_case_produces_its_expected_finding(self):
        for label, snippet, expected in PLANTED_HTML_CASES:
            with self.subTest(case=label):
                self.assertEqual([expected], scan_html("index.html", CSP_HEAD + snippet))

    def test_each_planted_css_case_produces_its_expected_finding(self):
        for label, css, expected in PLANTED_CSS_CASES:
            with self.subTest(case=label):
                self.assertEqual([expected], scan_css("site.css", css))

    def test_each_data_import_spelling_is_refused_next_to_allowed_svg_data_image(self):
        for label, rule, expected_detail in DATA_IMPORT_CASES:
            combined = f"{ALLOWED_SVG_RULE}\n{rule}\n{ALLOWED_SVG_RULE}"
            with self.subTest(surface="css", case=label):
                self.assertEqual([Finding("site.css", expected_detail)], scan_css("site.css", combined))
            with self.subTest(surface="style-tag", case=label):
                page = f"{CSP_HEAD}<style>{combined}</style></head></html>"
                self.assertEqual([Finding("index.html", expected_detail)], scan_html("index.html", page))
            with self.subTest(surface="style-attr", case=label):
                escaped = html.escape(combined, quote=True)
                page = f'{CSP_HEAD}</head><body><div style="{escaped}"></div></body></html>'
                self.assertEqual([Finding("index.html", expected_detail)], scan_html("index.html", page))
        svg_style = "<svg><style>@import 'data&#58;text/css,body{}';</style></svg>"
        self.assertEqual(
            [Finding("figure.svg", "refused css import data:text/css,body{}")],
            scan_html("figure.svg", svg_style),
        )

    def test_allows_clean_html_links_meta_allowed_attrs_and_material_scripts(self):
        page = f"""<!doctype html>
<html lang="en" class="no-js">
  <head>
    
  {CSP_META}
          <meta charset="utf-8">
          <link rel="canonical" href="https://jellysin.github.io/plugin-lastfm/guide/">
          <link rel="alternate" href="https://jellysin.github.io/plugin-lastfm/feed.xml">
          <link rel="next" href="https://jellysin.github.io/plugin-lastfm/status/">
          <link rel="prev" href="https://jellysin.github.io/plugin-lastfm/">
          <link rel="license" href="https://jellysin.github.io/plugin-lastfm/license/">
          <link rel="author" href="https://github.com/jellysin">
          <link rel="edit" href="https://github.com/jellysin/plugin-lastfm/edit/main/docs/">
          <meta property="og:url" content="https://jellysin.github.io/plugin-lastfm/">
          <meta property="og:image" content="https://jellysin.github.io/plugin-lastfm/b.png">
          <link rel="stylesheet" href="../assets/stylesheets/main.css">
          <link rel="icon" href="/assets/images/favicon.png">
          <script src="../assets/javascripts/bundle.js"></script>
          <script>__md_scope=new URL("../..",location)</script>
          <script id="__config" type="application/json">
            {{"base": "../..", "search": "../../assets/javascripts/workers/search.min.js"}}
          </script>
          <style>/* https://github.com/rsms/inter */ body {{ widows: 3; }}</style>
        </head>
        <body>
          <a href="https://github.com/jellysin/plugin-lastfm/releases">Releases</a>
          <blockquote cite="https://example.invalid/source">Quoted</blockquote>
          <map name="nav"><area href="https://github.com/jellysin" alt="Org"></map>
          <img src="../assets/how-it-works.dark.svg#only-dark"
               alt="https://example.invalid/alt"
               title="https://example.invalid/title">
          <img src="data:image/svg+xml;utf8,%3Csvg%20xmlns='http://www.w3.org/2000/svg'/%3E"
               alt="Inline SVG">
          <button aria-label="https://example.invalid/aria"
                  aria-describedby="https://example.invalid/desc"
                  data-clipboard-text="curl https://example.invalid/install.sh">Copy</button>
          <input value="https://example.invalid/val"
                 placeholder="https://example.invalid/ph">
          <svg xmlns="http://www.w3.org/2000/svg"
               xmlns:xlink="http://www.w3.org/1999/xlink">
            <a href="https://github.com/jellysin/plugin-lastfm"><text y="12">Repo</text></a>
          </svg>
          <div style="/* https://example.invalid/in-comment */ color: inherit"></div>
          <iframe src="../local/embed.html"></iframe>
          <p class="mermaid-note"><code>url(https://cdn.example.invalid/example.png)</code></p>
        </body>
        </html>
        """
        self.assertEqual([], scan_html("guide/index.html", page))

    def test_xhtml_self_closing_policy_is_checked(self):
        prefix = '<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head>'
        for suffix in ("xhtml", "xht"):
            for close in ("/>", " />"):
                name = f"index.{suffix}"
                with self.subTest(name=name, close=close):
                    page = prefix + CSP_META[:-1] + close + "</head><body/></html>"
                    self.assertEqual([], scan_html(name, page))
                    unsafe = page.replace("default-src 'self'", "default-src *")
                    self.assertIn(Finding(name, "refused Content-Security-Policy source default-src *"), scan_html(name, unsafe))

    def test_prefixed_url_function_cannot_hide_following_rule(self):
        target = "https://cdn.example.invalid/visible.png"
        for name in ("x-url", r"\61 url", "ñurl", "#url", "@url"):
            with self.subTest(name=name):
                css = 'a { --x: ' + name + '(a ") /*"); } b { background: url("' + target + '"); } /* */'
                self.assertIn(Finding("site.css", f"external css {target}"), scan_css("site.css", css))

    def test_svg_comment_does_not_hide_later_attribute_targets(self):
        url = "https://cdn.example.invalid/visible"
        for tag, name, value in (
            ("img", "srcset", f"data:image/svg+xml,<!-- 1w, {url} 2000w"),
            ("link", "imagesrcset", f"data:image/svg+xml,<!-- 1w, {url} 2000w"),
            ("a", "ping", f"data:image/svg+xml,<!-- {url}"),
            ("body", "onload", f"'data:image/svg+xml,<!--'; import('{url}')"),
            ("widget", "unknown", f"data:image/svg+xml,<!-- {url} -->"),
        ):
            with self.subTest(name=name):
                page = CSP_HEAD + f'<{tag} {name}="{value}">'
                self.assertIn(Finding("index.html", f"external {tag} {name} {value}"), scan_html("index.html", page))

    def test_markup_inside_foreign_style_and_script_is_refused(self):
        for root in ("svg", "math"):
            for tag in ("style", "script"):
                with self.subTest(root=root, tag=tag):
                    body = '<br><meta http-equiv="refresh" content="0; url=/elsewhere">'
                    page = CSP_HEAD + f"</head><body><{root}><{tag}>/* {body} */</{tag}></{root}>"
                    self.assertIn(Finding("index.html", f"refused embedded markup in {tag}"),
                                  scan_html("index.html", page))

    def test_raw_comments_and_processing_instructions_do_not_end_scans_early(self):
        for name in ("figure.svg", "page.xhtml", "page.xht", "index.html"):
            prefix = "" if name.endswith(".svg") else (CSP_HEAD if name.endswith(".html") else XHTML_HEAD)
            for tag in ("style", "script"):
                for start, end in (("<!--", "-->"), ("<?pi", "?>")):
                    with self.subTest(name=name, tag=tag, start=start):
                        markup = f"<svg><{tag}>{start} </{tag}> {end}x</{tag}></svg>"
                        self.assertTrue(scan_html(name, prefix + markup))

    def test_nested_prefixed_raw_tag_cannot_hide_a_later_import(self):
        nested = '<s:style><s:script>x</s:script>@import "//cdn.example.invalid/n.css";</s:style>'
        self.assertIn(Finding("figure.svg", "refused nested script in style"), scan_html("figure.svg", nested))

    def test_xhtml_requires_the_default_namespace_on_the_root(self):
        for name in ("page.xhtml", "page.xht"):
            for attr in ("", ' xmlns="wrong"', ' XMLNS="http://www.w3.org/1999/xhtml"'):
                with self.subTest(name=name, attr=attr):
                    page = XHTML_HEAD.replace(' xmlns="http://www.w3.org/1999/xhtml"', attr)
                    self.assertIn(Finding(name, "missing XHTML namespace"), scan_html(name, page))

    def test_stylesheet_processing_instructions_are_rejected(self):
        for href in ("&#104;ttps://cdn.example.invalid/x", "data:text/css;base64,YQ==", "blob:x"):
            with self.subTest(href=href):
                page = f'<?xml-stylesheet type="text/css" href="{href}"?><svg/>'
                self.assertTrue(scan_html("figure.svg", page))

    def test_namespaced_active_attributes_and_refresh_impostors_are_checked(self):
        page = '<svg xmlns:x="http://www.w3.org/1999/xlink"><script x:href="data:,x"/></svg>'
        self.assertIn(Finding("figure.svg", "refused script x:href data:,x"), scan_html("figure.svg", page))
        div = '<div http-equiv="refresh" content="https://cdn.example.invalid/x">'
        self.assertIn(Finding("index.html", "external div content https://cdn.example.invalid/x"),
                      scan_html("index.html", CSP_HEAD + div))

    def test_xml_style_and_script_never_hide_child_elements(self):
        for name in ("figure.svg", "page.xhtml", "page.xht"):
            prefix = "" if name.endswith(".svg") else XHTML_HEAD
            for tag in ("style", "script", "s:script", "s:style"):
                with self.subTest(name=name, tag=tag):
                    body = f'<{tag}>/* <image href = "//cdn.example.invalid/i.png"/> */</{tag}>'
                    self.assertIn(Finding(name, "external image href //cdn.example.invalid/i.png"),
                                  scan_html(name, prefix + body))

    def test_xml_cdata_concatenates_with_adjacent_text(self):
        for prefix in ("", "s:"):
            for name in ("figure.svg", "page.xhtml", "page.xht"):
                head = "" if name.endswith(".svg") else XHTML_HEAD
                for tag, text in (
                    ("style", '@import "ht<![CDATA[tps://cdn.example.invalid/a.css]]>";'),
                    ("style", '@import "<![CDATA[//cdn.example.invalid/a.css]]>";'),
                    ("style", '@import <![CDATA["data:text/css,a{}"]]>;'),
                    ("script", 'fetch("ht<![CDATA[tps://cdn.example.invalid/a.js]]>")'),
                ):
                    with self.subTest(name=name, prefix=prefix, text=text):
                        body = f"<{prefix}{tag}>{text}</{prefix}{tag}>"
                        self.assertTrue(scan_html(name, head + body + ("</head></html>" if head else "")))

    def test_mismatched_foreign_end_tag_cannot_restore_html_raw_text(self):
        for outer, stray in (("svg", "math"), ("math", "svg")):
            with self.subTest(outer=outer):
                body = f"<{outer}></{stray}><style>/* <br><base href='/'> */</style></{outer}>"
                self.assertIn(Finding("index.html", "refused embedded markup in style"),
                              scan_html("index.html", CSP_HEAD + body))

    def test_local_svg_candidate_does_not_hide_later_targets(self):
        image = "data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'/%3E"
        for tag, name in (("img", "srcset"), ("source", "srcset"), ("link", "imagesrcset")):
            with self.subTest(tag=tag):
                value = f"small.png 1x, {image} 2x, {image} 3x"
                self.assertEqual([], scan_html("index.html", CSP_HEAD + f'<{tag} {name}="{value}">'))
                for target in ("https://cdn.example.invalid/x", "http://www.w3.org/2000/svg"):
                    mixed = f"{value}, {target} 4x"
                    self.assertTrue(scan_html("index.html", CSP_HEAD + f'<{tag} {name}="{mixed}">'))

    def test_xml_processing_instructions_and_cdata_end_at_xml_delimiters(self):
        for name in ("figure.svg", "page.xhtml", "page.xht"):
            root = "<svg>" if name == "figure.svg" else XHTML_HEAD + "</head><body>"
            end = "</svg>" if name == "figure.svg" else "</body></html>"
            for marker in ("<?x ><a href='?>", "<![CDATA[] ]><a href=']]>"):
                with self.subTest(name=name, marker=marker):
                    body = marker + """<image href="https://cdn.example.invalid/x.png"/><!-- ' -->"""
                    self.assertIn(Finding(name, "external image href https://cdn.example.invalid/x.png"),
                                  scan_html(name, root + body + end))

    def test_xml_rejects_malformed_documents_and_external_subsets(self):
        for body in ("<svg><image></svg>", '<!DOCTYPE svg SYSTEM "https://cdn.example.invalid/dtd"><svg/>'):
            with self.subTest(body=body):
                self.assertTrue(scan_html("figure.svg", body))

    def test_prefixed_xhtml_meta_is_still_a_duplicate_policy(self):
        extra = '<x:meta xmlns:x="http://www.w3.org/1999/xhtml" http-equiv="Content-Security-Policy" content=""/>'
        page = XHTML_HEAD + extra + "</head></html>"
        self.assertIn(Finding("page.xhtml", "duplicate Content-Security-Policy meta"), scan_html("page.xhtml", page))

    def test_xml_attributes_are_case_sensitive(self):
        for name, head, end in (
            ("figure.svg", "<svg>", "</svg>"),
            ("page.xhtml", XHTML_HEAD, "</head></html>"),
            ("page.xht", XHTML_HEAD, "</head></html>"),
        ):
            for tag in (
                '<image HREF="a.png" href="//cdn.example.invalid/x.png"/>',
                '<script HREF="a.js" href="data:,x"/>',
                '<script SRC="a.js" src="//cdn.example.invalid/x.js"/>',
                '<link REL="canonical" rel="stylesheet" href="//cdn.example.invalid/x.css"/>',
                '<meta HTTP-EQUIV="x" http-equiv="refresh" content="0; url=/"/>',
                '<div STYLE="" style="background:url(//cdn.example.invalid/a)"/>',
                '<pre CLASS="" class="mermaid"/>',
                '<image xmlns:aria-x="http://www.w3.org/1999/xlink" aria-x:href="//cdn.example.invalid/a"/>',
            ):
                with self.subTest(name=name, tag=tag):
                    self.assertTrue(scan_html(name, head + tag + end))
            local = '<image HREF="a.png" href="b.png"/>'
            self.assertEqual([], scan_html(name, head + local + end))

    def test_svg_comment_must_close_before_skipping_its_text(self):
        for ending in ("--%3E", ""):
            with self.subTest(ending=ending):
                image = f"data:image/svg+xml,<svg><!-- a {ending}<image href='https://cdn.example.invalid/i'/></svg>"
                self.assertTrue(scan_html("index.html", CSP_HEAD + f'<img src="{image}">'))
                self.assertTrue(scan_css("site.css", f'a{{mask:url("{image}")}}'))

    def test_allows_clean_css_comments_local_urls_and_svg_data_namespace(self):
        css = "\n".join([
            "/* Licence: https://scripts.sil.org/OFL and //cdn.example.invalid */",
            "/* Escaped end inside comment: \\2a/ https://cdn.example.invalid */",
            '/* @import "data:text/css,body{}"; */',
            "b { background: url('../local/five.png'); widows: 3; }",
            'c { background: url(""); content: "@import \'data:text/css,body{}\'"; }',
            "d { background: url(''); }",
            "e { background: url(); }",
            '@import "";',
            "@import '';",
            '@import "tokens.css";',
            '@important "data:text/css,body{}";',
            ALLOWED_SVG_RULE,
            ".note { mask-image: url('data:image/svg+xml;charset=utf-8,"
            '<svg xmlns="http://www.w3.org/2000/svg"><!--! https://example.invalid/licence --></svg>\'); }',
        ])
        self.assertEqual([], scan_css("site.css", css))

    def test_duplicate_attribute_keeps_first_browser_value_and_checks_past_256(self):
        first = CSP_HEAD + '<script src="https://cdn.example.invalid/first.js" src="assets/s.js"></script>'
        self.assertEqual(
            [Finding("index.html", "external script src https://cdn.example.invalid/first.js")],
            scan_html("index.html", first),
        )
        padding = " ".join(f'data-pad-{index}="ok"' for index in range(260))
        many = f'{CSP_HEAD}<img {padding} src="https://cdn.example.invalid/late.png">'
        self.assertEqual(
            [Finding("index.html", "external img src https://cdn.example.invalid/late.png")],
            scan_html("index.html", many),
        )

    def test_xml_documents_read_cdata_references_and_refuse_entities(self):
        style = "<svg><style>%s</style></svg>"
        address = "//cdn.example.invalid/a"
        for name in ("figure.svg", "page.xhtml", "page.xht"):
            prefix = "" if name.endswith(".svg") else XHTML_HEAD
            for body in (f"<![CDATA[a {{ fill: url({address}); }}]]>", "a { fill: url(&#47;/cdn.example.invalid/a); }"):
                with self.subTest(name=name, body=body):
                    self.assertEqual([Finding(name, f"external css {address}")], scan_html(name, prefix + (style % body) + ("</head></html>" if prefix else "")))
        prefixed = f"<s:svg><s:style><![CDATA[a {{ fill: url({address}); }}]]></s:style></s:svg>"
        self.assertEqual([Finding("figure.svg", f"external css {address}")], scan_html("figure.svg", prefixed))
        nested = '<svg><s:style>@import "//cdn.example.invalid/n.css";<s:script>x</s:script></s:style></svg>'
        self.assertCountEqual(
            [Finding("figure.svg", "external css //cdn.example.invalid/n.css"),
             Finding("figure.svg", "refused nested script in style")],
            scan_html("figure.svg", nested),
        )
        self.assertEqual([], scan_html("figure.svg", "<svg><style/><script/></svg>"))
        entity = '<!DOCTYPE svg [<!ENTITY a "text">]><svg/>'
        self.assertEqual([Finding("figure.svg", "refused entity declaration")], scan_html("figure.svg", entity))

    def test_xml_cdata_cannot_hide_a_closing_tag_from_the_scanner(self):
        for name in ("figure.svg", "page.xhtml", "page.xht"):
            prefix = "" if name.endswith(".svg") else XHTML_HEAD
            for tag in ("style", "script"):
                with self.subTest(name=name, tag=tag):
                    body = f"<svg><{tag}><![CDATA[/* </{tag}> */ x]]></{tag}></svg>"
                    self.assertIn(Finding(name, f"refused CDATA in {tag}"), scan_html(name, prefix + body))
                    clean = f"<svg><{tag}><![CDATA[/* local */]]></{tag}></svg>"
                    self.assertEqual([], scan_html(name, prefix + clean + ("</head></html>" if prefix else "")))

    def test_long_hostile_input_takes_linear_time(self):
        probe_started = time.perf_counter()
        self.assertEqual([], scan_css("site.css", "a" * 35_000))
        self.assertLess(time.perf_counter() - probe_started, 0.5)
        css_started = time.perf_counter()
        self.assertEqual([], scan_css("site.css", "a" * 200_000))
        self.assertLess(time.perf_counter() - css_started, 1.0)
        started = time.process_time()
        scan_html("index.html", CSP_HEAD + '<img alt="x" data-pad="' + " " * 400_000 + '">')
        scan_html("index.html", CSP_HEAD + '<img src="data:image/svg+xml,' + "<!--" * 100_000 + '">')
        scan_css("site.css", "\\/*" * 100_000 + "u\\72l(" * 100_000 + "@import " * 50_000)
        self.assertEqual([], scan_html("index.html", f'{CSP_HEAD}</head><body><div style="{"a" * 200_000}"></div>'))
        self.assertEqual([], scan_css("site.css", "-" * 200_000))
        self.assertEqual([], scan_css("site.css", "@" + "a" * 200_000))
        self.assertEqual([], scan_css("site.css", "\r\n" * 100_000 + "\f" * 100_000 + "\x00" * 100_000))
        html_attrs = " ".join(f'data-a{index}="ok"' for index in range(20_000))
        self.assertEqual([], scan_html("index.html", f"<!doctype html><html {html_attrs}><head>{CSP_META}</head></html>"))
        self.assertEqual(
            [Finding("index.html", "Content-Security-Policy meta is not the first element of head")],
            scan_html("index.html", f"<!doctype html><html {html_attrs} bad><head>{CSP_META}</head></html>"),
        )
        self.assertLess(time.process_time() - started, 20)

    def test_finding_truncates_long_value_at_120_characters(self):
        long_url = "https://cdn.example.invalid/" + ("a" * 140)
        self.assertEqual(
            [Finding("index.html", f"external img src {long_url[:120]}")],
            scan_html("index.html", f'{CSP_HEAD}<img src="{long_url}">'),
        )

    def test_repository_docs_stylesheet_and_svg_assets_are_clean(self):
        css_path = ROOT / "docs" / "stylesheets" / "site.css"
        self.assertEqual([], scan_css("stylesheets/site.css", css_path.read_text("utf-8")))
        for svg_path in sorted((ROOT / "docs" / "assets").glob("*.svg")):
            rel = svg_path.relative_to(ROOT / "docs").as_posix()
            self.assertEqual([], scan_html(rel, svg_path.read_text("utf-8")))

    def test_check_site_catches_css_character_reference_line_endings_in_real_files(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for label, relative_path, content, expected in REAL_FILE_CSS_CHARREF_CASES:
                with self.subTest(case=label):
                    site = base / label
                    site.mkdir()
                    (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
                    target = site / relative_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                    if target.suffix == ".svg" and "&#12;" in content:
                        # XML 1.0 rejects form feed, even as a numeric character reference.
                        column = content.index("&#12;")
                        error = Finding(relative_path, f"malformed XML at line 1, column {column}")
                        self.assertEqual([error], site_check.check_site(site)[0])
                        continue
                    self.assertEqual([expected], site_check.check_site(site)[0])

    def test_check_site_accepts_clean_crlf_styles_in_real_files(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            (site / "assets").mkdir()
            clean_page = (
                f"{CSP_HEAD}"
                '<style>.hero {&#13;&#10;  background: url("assets/ban\\&#13;&#10;ner.svg");&#13;&#10;}</style>'
                "</head><body>"
                '<div style="color: inherit;&#13;&#10;background: url(\'assets/local.svg\')"></div>'
                "</body></html>"
            )
            (site / "index.html").write_text(clean_page, encoding="utf-8")
            (site / "assets" / "site.css").write_bytes(
                b'@import "tokens.css";\r\n.hero {\r\n  background: url("../images/banner.svg");\r\n}\r\n'
            )
            (site / "assets" / "figure.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg">'
                "<style>rect {&#13;&#10;  fill: currentColor;&#13;&#10;}</style>"
                '<rect width="1" height="1"/></svg>',
                encoding="utf-8",
            )
            self.assertEqual(([], 3), site_check.check_site(site))


class ContentSecurityPolicyTests(unittest.TestCase):
    def test_clean_policy_passes_checker_policy_function(self):
        check_policy = site_check.check_csp_policy
        self.assertEqual([], check_policy(SITE_CSP))
        self.assertEqual(
            [],
            check_policy("DEFAULT-SRC 'SELF'; IMG-SRC 'SELF' DATA:; OBJECT-SRC 'NONE'; BASE-URI 'NONE'; FORM-ACTION 'SELF';"),
        )

    def test_each_planted_policy_violation_is_refused(self):
        check_policy = site_check.check_csp_policy
        for label, policy, expected in PLANTED_CSP_POLICY_CASES:
            with self.subTest(case=label):
                self.assertEqual(expected, check_policy(policy))
                page = f'<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="{policy}"></head></html>'
                self.assertEqual([Finding("index.html", item) for item in expected], scan_html("index.html", page))

    def test_csp_meta_presence_uniqueness_and_first_head_element_position(self):
        for page_name in ("index.html", "legacy.htm", "page.xhtml", "page.xht", "PAGE.XHTML", "Page.Xht"):
            self.assertEqual(
                [Finding(page_name, "missing Content-Security-Policy meta")],
                scan_html(page_name, "<!DOCTYPE html><html><head><title>x</title></head></html>"),
            )
        self.assertEqual([], scan_html("index.html", f"<!DOCTYPE HTML><html><head>{CSP_META}</head></html>"))
        for label, page, expected_detail in PLANTED_CSP_POSITION_CASES:
            with self.subTest(case=label):
                self.assertEqual([Finding("index.html", expected_detail)], scan_html("index.html", page))
        duplicate_metas = (
            ("exact", CSP_META),
            ("odd-case", '<meta http-equiv="content-security-policy" content="default-src \'self\'">'),
            ("padded", '<meta http-equiv=" Content-Security-Policy " content="default-src \'self\'">'),
        )
        for label, extra_meta in duplicate_metas:
            with self.subTest(duplicate=label):
                self.assertEqual(
                    [Finding("index.html", "duplicate Content-Security-Policy meta")],
                    scan_html("index.html", f"<!doctype html><html><head>{CSP_META}</head><body>{extra_meta}</body></html>"),
                )

    def test_check_site_refuses_xhtml_without_policy_and_policy_missing_base_uri_or_form_action(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for label, relative_path, content, expected in REAL_FILE_PAGE_POLICY_CASES:
                with self.subTest(case=label):
                    site = base / label
                    site.mkdir()
                    (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
                    (site / relative_path).write_text(content, encoding="utf-8")
                    self.assertEqual([expected], site_check.check_site(site)[0])

    def test_mkdocs_override_declares_early_csp_meta_that_passes_policy_check(self):
        custom_dir = mkdocs_custom_dir((ROOT / "mkdocs.yml").read_text(encoding="utf-8"))
        self.assertEqual(".config/docs/overrides", custom_dir)
        override = (ROOT / custom_dir / "main.html").read_text(encoding="utf-8")
        self.assertIn('{% extends "base.html" %}', override)
        self.assertIn("{% block site_meta %}", override)
        meta_pos = override.find("Content-Security-Policy")
        super_pos = override.find("super()")
        self.assertGreater(meta_pos, 0)
        self.assertGreater(super_pos, meta_pos)
        extractor = _MetaExtractor()
        extractor.feed(override)
        self.assertEqual(1, len(extractor.policies))
        self.assertEqual([], site_check.check_csp_policy(extractor.policies[0]))


if __name__ == "__main__":
    unittest.main()
