"""Built site HTML, CSS and SVG carry no external loads, unsafe tags or Mermaid."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import console
import tools.site_check as site_check
from tools.site_check import (
    Finding,
    SiteCheckError,
    check_site,
    is_external_url,
    main,
    scan_css,
    scan_html,
)

ROOT = Path(__file__).resolve().parents[2]

PLANTED_HTML_CASES = (
    (
        "title-inside-svg",
        "<svg><title><img src=//cdn.example.invalid/t.png></title></svg>",
        Finding("index.html", "external img src //cdn.example.invalid/t.png"),
    ),
    (
        "css-escape-in-presentation-attribute",
        r'<svg><rect fill="u\72l(\68ttps://cdn.example.invalid/f)"/></svg>',
        Finding("index.html", r"external rect fill u\72l(\68ttps://cdn.example.invalid/f)"),
    ),
    (
        "character-reference-in-svg-style",
        "<svg><style>a { fill: url(&#47;&#47;cdn.example.invalid/a); }</style></svg>",
        Finding("index.html", "external css //cdn.example.invalid/a"),
    ),
    (
        "unquoted-source-in-script-markup",
        '<script>a.innerHTML = "<img src=//cdn.example.invalid/x.png>"</script>',
        Finding("index.html", "external inline script //cdn.example.invalid/x.png"),
    ),
    (
        "self-closing-script",
        '<script/>fetch("https://cdn.example.invalid/x")</script>',
        Finding("index.html", "refused self-closing <script>"),
    ),
    (
        "self-closing-style",
        '<style />@import "https://cdn.example.invalid/x";</style>',
        Finding("index.html", "refused self-closing <style>"),
    ),
    (
        "frame-data-source",
        '<frame src="data:text/html,x">',
        Finding("index.html", "refused frame src data:text/html,x"),
    ),
    (
        "blob-source",
        '<script src="blob:x"></script>',
        Finding("index.html", "refused script src blob:x"),
    ),
    (
        "javascript-source",
        '<iframe src="java&#10;script:x()"></iframe>',
        Finding("index.html", "refused iframe src java script:x()"),
    ),
    (
        "vbscript-source",
        '<iframe src="vbscript:x"></iframe>',
        Finding("index.html", "refused iframe src vbscript:x"),
    ),
    (
        "padded-refresh",
        '<meta http-equiv=" refresh " content="0; url=/a">',
        Finding("index.html", "refused meta http-equiv 0; url=/a"),
    ),
    (
        "address-hidden-when-references-are-decoded",
        '<style>a { content: "&quot;/*"; background: url(//cdn.example.invalid/r.png); }</style>',
        Finding("index.html", "external css //cdn.example.invalid/r.png"),
    ),
    (
        "unclosed-style",
        '<style>@import "//cdn.example.invalid/u.css";',
        Finding("index.html", "external css //cdn.example.invalid/u.css"),
    ),
    (
        "marked-section",
        "<![CDATA[ > <p>text</p> ]]>",
        Finding("index.html", "refused marked section"),
    ),
    (
        "line-break-inside-embedded-scheme",
        '<img srcset="a.png 1x, ht&#10;tps://cdn.example.invalid/n.png 2x">',
        Finding("index.html", "external img srcset a.png 1x, ht tps://cdn.example.invalid/n.png 2x"),
    ),
    (
        "base-href",
        '<base href="https://cdn.example.invalid/">',
        Finding("index.html", "refused base href https://cdn.example.invalid/"),
    ),
    (
        "base-local",
        '<base href="/docs/">',
        Finding("index.html", "refused base href /docs/"),
    ),
    (
        "script-backslash",
        r'<script src="\\evil.example.invalid/a.js"></script>',
        Finding("index.html", r"external script src \\evil.example.invalid/a.js"),
    ),
    (
        "svg-script-href",
        '<svg><script href="https://cdn.example.invalid/svg.js">',
        Finding("index.html", "external script href https://cdn.example.invalid/svg.js"),
    ),
    (
        "iframe-srcdoc",
        '<iframe srcdoc="&lt;script src=https://cdn.example.invalid/a.js&gt;"></iframe>',
        Finding(
            "index.html",
            "refused iframe srcdoc <script src=https://cdn.example.invalid/a.js>",
        ),
    ),
    (
        "inline-module-https",
        '<script type="module">import "https://cdn.example.invalid/mod.mjs";</script>',
        Finding(
            "index.html",
            "external inline script https://cdn.example.invalid/mod.mjs",
        ),
    ),
    (
        "inline-module-slashes",
        '<script type="module">import "//cdn.example.invalid/mod.mjs";</script>',
        Finding("index.html", "external inline script //cdn.example.invalid/mod.mjs"),
    ),
    (
        "inline-json-config",
        '<script type="application/json">{"api":"https://cdn.example.invalid/v1"}</script>',
        Finding("index.html", "external inline script https://cdn.example.invalid/v1"),
    ),
    (
        "srcset-second-candidate",
        '<img srcset="assets/one.png 1x, //cdn.example.invalid/two.png 2x" alt="x">',
        Finding(
            "index.html",
            "external img srcset assets/one.png 1x, //cdn.example.invalid/two.png 2x",
        ),
    ),
    (
        "link-imagesrcset-second",
        '<link rel="preload" as="image" '
        'imagesrcset="a.png 1x, //cdn.example.invalid/b.png 2x">',
        Finding(
            "index.html",
            "external link imagesrcset a.png 1x, //cdn.example.invalid/b.png 2x",
        ),
    ),
    (
        "source-src",
        '<video><source src="https://cdn.example.invalid/clip.mp4"></video>',
        Finding("index.html", "external source src https://cdn.example.invalid/clip.mp4"),
    ),
    (
        "video-poster",
        '<video poster="https://cdn.example.invalid/poster.jpg"></video>',
        Finding(
            "index.html",
            "external video poster https://cdn.example.invalid/poster.jpg",
        ),
    ),
    (
        "object-data",
        '<object data="https://cdn.example.invalid/doc.pdf"></object>',
        Finding("index.html", "external object data https://cdn.example.invalid/doc.pdf"),
    ),
    (
        "embed-src",
        '<embed src="https://cdn.example.invalid/widget.swf">',
        Finding(
            "index.html",
            "external embed src https://cdn.example.invalid/widget.swf",
        ),
    ),
    (
        "svg-image-href",
        '<svg><image href="https://cdn.example.invalid/pic.png"/></svg>',
        Finding("index.html", "external image href https://cdn.example.invalid/pic.png"),
    ),
    (
        "svg-image-xlink-href",
        '<svg xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<image xlink:href="https://cdn.example.invalid/pic.png"/></svg>',
        Finding(
            "index.html",
            "external image xlink:href https://cdn.example.invalid/pic.png",
        ),
    ),
    (
        "svg-use-href",
        '<svg><use href="https://cdn.example.invalid/icons.svg#play"/></svg>',
        Finding(
            "index.html",
            "external use href https://cdn.example.invalid/icons.svg#play",
        ),
    ),
    (
        "input-type-image",
        '<input type="image" src="https://cdn.example.invalid/go.png" alt="Go">',
        Finding("index.html", "external input src https://cdn.example.invalid/go.png"),
    ),
    (
        "link-prefetch",
        '<link rel="prefetch" href="https://cdn.example.invalid/next.js">',
        Finding("index.html", "external link href https://cdn.example.invalid/next.js"),
    ),
    (
        "link-apple-touch-icon",
        '<link rel="apple-touch-icon" href="https://cdn.example.invalid/touch.png">',
        Finding("index.html", "external link href https://cdn.example.invalid/touch.png"),
    ),
    (
        "link-mixed-rel",
        '<link rel="alternate stylesheet" href="https://cdn.example.invalid/alt.css">',
        Finding("index.html", "external link href https://cdn.example.invalid/alt.css"),
    ),
    (
        "link-empty-rel",
        '<link href="https://cdn.example.invalid/untyped">',
        Finding("index.html", "external link href https://cdn.example.invalid/untyped"),
    ),
    (
        "meta-refresh",
        '<meta http-equiv="refresh" content="0; url=https://cdn.example.invalid/">',
        Finding(
            "index.html",
            "refused meta http-equiv 0; url=https://cdn.example.invalid/",
        ),
    ),
    (
        "meta-refresh-local",
        '<meta http-equiv="REFRESH" content="5; url=/local">',
        Finding("index.html", "refused meta http-equiv 5; url=/local"),
    ),
    (
        "meta-http-equiv-external",
        '<meta http-equiv="default-style" content="https://cdn.example.invalid/a.css">',
        Finding(
            "index.html",
            "external meta content https://cdn.example.invalid/a.css",
        ),
    ),
    (
        "scheme-with-tab",
        '<img src="ht&#9;tps://cdn.example.invalid/tab.png" alt="x">',
        Finding("index.html", "external img src ht tps://cdn.example.invalid/tab.png"),
    ),
    (
        "scheme-with-newline",
        '<img src="ht&#10;tps://cdn.example.invalid/nl.png" alt="x">',
        Finding("index.html", "external img src ht tps://cdn.example.invalid/nl.png"),
    ),
    (
        "uppercase-scheme",
        '<script src="HTTPS://CDN.EXAMPLE.INVALID/APP.JS"></script>',
        Finding("index.html", "external script src HTTPS://CDN.EXAMPLE.INVALID/APP.JS"),
    ),
    (
        "unknown-data-src",
        '<div data-src="https://cdn.example.invalid/lazy.png"></div>',
        Finding(
            "index.html",
            "external div data-src https://cdn.example.invalid/lazy.png",
        ),
    ),
    (
        "svg-namespaced-script",
        '<svg:script href="https://cdn.example.invalid/ns.js"></svg:script>',
        Finding("index.html", "external script href https://cdn.example.invalid/ns.js"),
    ),
    (
        "event-attribute-import",
        """<body onload="import('https://cdn.example.invalid/on.mjs')">""",
        Finding("index.html", "external body onload import('https://cdn.example.invalid/on.mjs')"),
    ),
    (
        "link-passive-rel-in-srcset",
        '<link rel="canonical" imagesrcset="https://cdn.example.invalid/c.png 1x">',
        Finding("index.html", "external link imagesrcset https://cdn.example.invalid/c.png 1x"),
    ),
    (
        "anchor-ping",
        '<a href="https://github.com/jellysin/plugin-lastfm" '
        'ping="https://tracker.example.invalid/hit">Repo</a>',
        Finding("index.html", "external a ping https://tracker.example.invalid/hit"),
    ),
    (
        "form-action-ws",
        '<form action="wss://live.example.invalid/socket"></form>',
        Finding("index.html", "external form action wss://live.example.invalid/socket"),
    ),
    (
        "button-formaction-ftp",
        '<button formaction="ftp://files.example.invalid/upload">Send</button>',
        Finding(
            "index.html",
            "external button formaction ftp://files.example.invalid/upload",
        ),
    ),
    (
        "audio-track",
        '<audio src="ws://audio.example.invalid/stream"></audio>',
        Finding("index.html", "external audio src ws://audio.example.invalid/stream"),
    ),
    (
        "track-src",
        '<video><track src="https://cdn.example.invalid/subs.vtt"></video>',
        Finding("index.html", "external track src https://cdn.example.invalid/subs.vtt"),
    ),
    (
        "body-background",
        '<body background="https://cdn.example.invalid/tile.png"></body>',
        Finding(
            "index.html",
            "external body background https://cdn.example.invalid/tile.png",
        ),
    ),
    (
        "html-manifest",
        '<html manifest="https://cdn.example.invalid/app.appcache"></html>',
        Finding(
            "index.html",
            "external html manifest https://cdn.example.invalid/app.appcache",
        ),
    ),
    (
        "data-script",
        '<script src="data:text/javascript,alert(1)"></script>',
        Finding("index.html", "refused script src data:text/javascript,alert(1)"),
    ),
    (
        "data-iframe",
        '<iframe src="data:text/html,<h1>hi</h1>"></iframe>',
        Finding("index.html", "refused iframe src data:text/html,<h1>hi</h1>"),
    ),
    (
        "data-object",
        '<object data="data:text/html,<h1>hi</h1>"></object>',
        Finding("index.html", "refused object data data:text/html,<h1>hi</h1>"),
    ),
    (
        "data-embed",
        '<embed src="data:text/html,<h1>hi</h1>">',
        Finding("index.html", "refused embed src data:text/html,<h1>hi</h1>"),
    ),
    (
        "data-link-stylesheet",
        '<link rel="stylesheet" href="data:text/css,body{}">',
        Finding("index.html", "refused link href data:text/css,body{}"),
    ),
    (
        "existing-script-src",
        '<script src="https://cdn.example.invalid/a.js?x=1&amp;y=2"></script>',
        Finding("index.html", "external script src https://cdn.example.invalid/a.js?x=1&y=2"),
    ),
    (
        "existing-link-stylesheet",
        '<link rel="stylesheet" href="https://cdn.example.invalid/a.css?v=2">',
        Finding("index.html", "external link href https://cdn.example.invalid/a.css?v=2"),
    ),
    (
        "existing-link-preload",
        '<link rel="preload" href="http://cdn.example.invalid/a.woff2" as="font">',
        Finding("index.html", "external link href http://cdn.example.invalid/a.woff2"),
    ),
    (
        "existing-link-preconnect",
        '<link rel="preconnect" href="https://fonts.example.invalid">',
        Finding("index.html", "external link href https://fonts.example.invalid"),
    ),
    (
        "existing-link-dns-prefetch",
        '<link rel="dns-prefetch" href="//fonts.example.invalid">',
        Finding("index.html", "external link href //fonts.example.invalid"),
    ),
    (
        "existing-link-shortcut-icon",
        '<link rel="shortcut icon" href="https://cdn.example.invalid/icon.png">',
        Finding("index.html", "external link href https://cdn.example.invalid/icon.png"),
    ),
    (
        "existing-link-modulepreload",
        '<link rel="modulepreload" href="//cdn.example.invalid/mod.js">',
        Finding("index.html", "external link href //cdn.example.invalid/mod.js"),
    ),
    (
        "existing-inline-style-tag",
        '<style>@import "//cdn.example.invalid/inline.css";</style>',
        Finding("index.html", "external css //cdn.example.invalid/inline.css"),
    ),
    (
        "existing-img-src",
        '<img src="https://cdn.example.invalid/pic.png?size=large" alt="x">',
        Finding(
            "index.html",
            "external img src https://cdn.example.invalid/pic.png?size=large",
        ),
    ),
    (
        "existing-iframe-src",
        '<iframe src="http://player.example.invalid/frame?id=7"></iframe>',
        Finding("index.html", "external iframe src http://player.example.invalid/frame?id=7"),
    ),
    (
        "existing-mermaid-class",
        '<pre class="mermaid">flowchart LR; A --&gt; B;</pre>',
        Finding("index.html", "mermaid class on <pre>"),
    ),
    (
        "existing-style-attribute",
        '<div style="background: url(https://cdn.example.invalid/bg.svg)">A</div>',
        Finding("index.html", "external div style https://cdn.example.invalid/bg.svg"),
    ),
)

PLANTED_CSS_CASES = (
    (
        "line-continuation-inside-address",
        'a { background: url("ht\\\ntps://cdn.example.invalid/c.png"); }',
        Finding("site.css", "external css https://cdn.example.invalid/c.png"),
    ),
    (
        "tab-inside-address",
        'a { background: url("ht\ttps://cdn.example.invalid/t.png"); }',
        Finding("site.css", "external css https://cdn.example.invalid/t.png"),
    ),
    (
        "escaped-slash-is-no-comment",
        r"a { b: \/*} b { background: url(//cdn.example.invalid/esc.png); }",
        Finding("site.css", "external css //cdn.example.invalid/esc.png"),
    ),
    (
        "import-without-space",
        '@import"https://cdn.example.invalid/no-space.css";',
        Finding("site.css", "external css https://cdn.example.invalid/no-space.css"),
    ),
    (
        "import-with-comment",
        '@import/**/"https://cdn.example.invalid/comment.css";',
        Finding("site.css", "external css https://cdn.example.invalid/comment.css"),
    ),
    (
        "escaped-url-function",
        r".a { background: u\72l(https://cdn.example.invalid/escaped-fn.png); }",
        Finding("site.css", "external css https://cdn.example.invalid/escaped-fn.png"),
    ),
    (
        "escaped-scheme-in-string",
        r'.a { background: url("\68ttps://cdn.example.invalid/escaped.png"); }',
        Finding("site.css", "external css https://cdn.example.invalid/escaped.png"),
    ),
    (
        "escaped-fake-comment",
        r"\2f\2a https://cdn.example.invalid/not-a-comment.css \2a\2f",
        Finding(
            "site.css",
            "external css https://cdn.example.invalid/not-a-comment.css",
        ),
    ),
    (
        "comment-marker-inside-string",
        'a { content: "/*"; background: url("https://cdn.example.invalid/live.png"); '
        'b: "*/"; }',
        Finding("site.css", "external css https://cdn.example.invalid/live.png"),
    ),
    (
        "image-set",
        '.hero { background-image: image-set("https://cdn.example.invalid/h.avif" 1x); }',
        Finding("site.css", "external css https://cdn.example.invalid/h.avif"),
    ),
    (
        "svg-ns-outside-data-uri",
        '.bad { background: url("http://www.w3.org/2000/svg"); }',
        Finding("site.css", "external css http://www.w3.org/2000/svg"),
    ),
    (
        "svg-ns-with-path-inside-data-uri",
        '.bad { background: url("data:image/svg+xml,'
        '<svg xmlns=\'http://www.w3.org/2000/svg/track\'/>"); }',
        Finding("site.css", "external css http://www.w3.org/2000/svg/track"),
    ),
    (
        "after-comment-inside-data-uri",
        '.bad { background: url("data:image/svg+xml,'
        "<svg><!-- a --><image href='https://cdn.example.invalid/in.png'/><!-- b --></svg>\"); }",
        Finding("site.css", "external css https://cdn.example.invalid/in.png"),
    ),
    (
        "comment-marker-inside-bare-url",
        ".a { background: url(x/*y.png); } .b { background: url(https://cdn.example.invalid/b.png); } /* z */",
        Finding("site.css", "external css https://cdn.example.invalid/b.png"),
    ),
    (
        "line-break-escape-inside-scheme",
        '.a { background: url("ht\\a tps://cdn.example.invalid/nl.png"); }',
        Finding("site.css", "external css https://cdn.example.invalid/nl.png"),
    ),
    (
        "existing-import-double-quote",
        '@import "https://cdn.example.invalid/one.css?raw=1";',
        Finding("site.css", "external css https://cdn.example.invalid/one.css?raw=1"),
    ),
    (
        "existing-import-uppercase",
        "@IMPORT '//cdn.example.invalid/two.css';",
        Finding("site.css", "external css //cdn.example.invalid/two.css"),
    ),
    (
        "existing-import-url",
        '@import url("https://cdn.example.invalid/three.css");',
        Finding("site.css", "external css https://cdn.example.invalid/three.css"),
    ),
    (
        "existing-background-url",
        "a { background: url( http://cdn.example.invalid/four.png?w=800 ); }",
        Finding("site.css", "external css http://cdn.example.invalid/four.png?w=800"),
    ),
)


def run(arguments):
    return console.run(main, arguments)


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
    def test_each_planted_html_case_produces_its_expected_finding(self):
        for label, snippet, expected in PLANTED_HTML_CASES:
            with self.subTest(case=label):
                self.assertEqual([expected], scan_html("index.html", snippet))

    def test_each_planted_css_case_produces_its_expected_finding(self):
        for label, css, expected in PLANTED_CSS_CASES:
            with self.subTest(case=label):
                self.assertEqual([expected], scan_css("site.css", css))

    def test_allows_clean_html_links_meta_allowed_attrs_and_material_scripts(self):
        html = """<!doctype html>
        <html lang="en">
        <head>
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
            {"base": "../..", "search": "../../assets/javascripts/workers/search.min.js"}
          </script>
          <style>/* https://github.com/rsms/inter */ body { widows: 3; }</style>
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
        self.assertEqual([], scan_html("guide/index.html", html))

    def test_allows_clean_css_comments_local_urls_and_svg_data_namespace(self):
        css = "\n".join([
            "/* Licence: https://scripts.sil.org/OFL and //cdn.example.invalid */",
            "/* Escaped end inside comment: \\2a/ https://cdn.example.invalid */",
            "b { background: url('../local/five.png'); widows: 3; }",
            'c { background: url(""); }',
            "d { background: url(''); }",
            "e { background: url(); }",
            '@import "";',
            "@import '';",
            ".icon { mask-image: url('data:image/svg+xml;charset=utf-8,"
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"/>\'); }',
            ".note { mask-image: url('data:image/svg+xml;charset=utf-8,"
            '<svg xmlns="http://www.w3.org/2000/svg"><!--! https://example.invalid/licence --></svg>\'); }',
        ])
        self.assertEqual([], scan_css("site.css", css))

    def test_duplicate_attribute_keeps_first_browser_value_and_checks_past_256(self):
        first = '<script src="https://cdn.example.invalid/first.js" src="assets/s.js"></script>'
        self.assertEqual(
            [Finding("index.html", "external script src https://cdn.example.invalid/first.js")],
            scan_html("index.html", first),
        )
        padding = " ".join(f'data-pad-{index}="ok"' for index in range(260))
        many = f'<img {padding} src="https://cdn.example.invalid/late.png">'
        self.assertEqual(
            [Finding("index.html", "external img src https://cdn.example.invalid/late.png")],
            scan_html("index.html", many),
        )

    def test_xml_documents_read_cdata_references_and_refuse_entities(self):
        style = "<svg><style>%s</style></svg>"
        address = "//cdn.example.invalid/a"
        for name in ("figure.svg", "page.xhtml", "page.xht"):
            for body in (f"<![CDATA[a {{ fill: url({address}); }}]]>", "a { fill: url(&#47;/cdn.example.invalid/a); }"):
                with self.subTest(name=name, body=body):
                    self.assertEqual([Finding(name, f"external css {address}")], scan_html(name, style % body))
        prefixed = f"<s:svg><s:style><![CDATA[a {{ fill: url({address}); }}]]></s:style></s:svg>"
        self.assertEqual([Finding("figure.svg", f"external css {address}")], scan_html("figure.svg", prefixed))
        nested = '<svg><s:style>@import "//cdn.example.invalid/n.css";<s:script>x</s:script></s:style></svg>'
        self.assertEqual([Finding("figure.svg", "external css //cdn.example.invalid/n.css")], scan_html("figure.svg", nested))
        self.assertEqual([], scan_html("figure.svg", "<svg><style/><script/></svg>"))
        entity = '<!DOCTYPE svg [<!ENTITY a "text">]><svg/>'
        self.assertEqual([Finding("figure.svg", "refused entity declaration")], scan_html("figure.svg", entity))

    def test_long_hostile_input_takes_linear_time(self):
        started = time.process_time()
        scan_html("index.html", '<img alt="x" data-pad="' + " " * 400_000 + '">')
        scan_html("index.html", '<img src="data:image/svg+xml,' + "<!--" * 100_000 + '">')
        scan_css("site.css", "\\/*" * 100_000 + "u\\72l(" * 100_000)
        self.assertLess(time.process_time() - started, 20)

    def test_finding_truncates_long_value_at_120_characters(self):
        long_url = "https://cdn.example.invalid/" + ("a" * 140)
        self.assertEqual(
            [Finding("index.html", f"external img src {long_url[:120]}")],
            scan_html("index.html", f'<img src="{long_url}">'),
        )

    def test_repository_docs_stylesheet_and_svg_assets_are_clean(self):
        css_path = ROOT / "docs" / "stylesheets" / "site.css"
        self.assertEqual([], scan_css("stylesheets/site.css", css_path.read_text("utf-8")))
        for svg_path in sorted((ROOT / "docs" / "assets").glob("*.svg")):
            rel = svg_path.relative_to(ROOT / "docs").as_posix()
            self.assertEqual([], scan_html(rel, svg_path.read_text("utf-8")))


class DirectoryAndCliTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_clean_directory_with_html_htm_css_and_svg_exits_zero(self):
        site = self.root / "site"
        (site / "assets").mkdir(parents=True)
        (site / "index.html").write_text(site_check.CLEAN_HTML, encoding="utf-8")
        (site / "legacy.htm").write_text("<!doctype html><title>ok</title>", encoding="utf-8")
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
            '<img src="https://cdn.example.invalid/htm.png">',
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
                if suffix != "css":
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
