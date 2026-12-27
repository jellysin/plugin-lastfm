"""Refuse a built site whose HTML, XHTML, styles or SVG figures load from another host.

The check is an allow-list over HTML, XHTML, CSS and SVG files: a web address may stand only where
a browser never loads it, such as the target of a link or a canonical address. Everywhere else it
is a finding, also in an element or attribute this file does not know. Script files (.js) are not
read. Every HTML or XHTML page must start with the HTML doctype and carry a
Content-Security-Policy meta tag (with default-src, base-uri and form-action) as the first element
of <head> so the browser refuses loads from other hosts on the page itself, while allowing
same-origin files, inline theme scripts and styles, and inline data: images. A dedicated worker
takes its policy from its own response headers, not from the page, so the search worker is not
covered.
"""

import argparse
from collections.abc import Iterator
from dataclasses import dataclass
import html
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import sys
import tempfile
from xml.parsers import expat

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_FILES = 10_000
MAX_DIRECTORIES = 2_048
MAX_DETAIL = 120
PAGE_SUFFIXES = (".html", ".htm", ".xhtml", ".xht")
SITE_SUFFIXES = (*PAGE_SUFFIXES, ".css", ".svg")

# Where a web address is text or a link a reader follows, never a load.
LINK_TARGETS = frozenset({"href", "xlink:href"})
LINK_ELEMENTS = frozenset({"a", "area"})
PASSIVE_RELS = frozenset({"canonical", "alternate", "next", "prev", "license", "author", "edit"})
TEXT_ATTRIBUTES = frozenset({"alt", "cite", "title", "value", "placeholder", "data-clipboard-text"})
# Elements that run or render the content of a data:, blob: or javascript: address.
ACTIVE_ATTRIBUTES = {
    "script": frozenset({"src", "href"}),
    "iframe": frozenset({"src"}),
    "frame": frozenset({"src"}),
    "object": frozenset({"data"}),
    "embed": frozenset({"src"}),
    "link": frozenset({"href"}),
}
CSP_DIRECTIVES = frozenset({
    "base-uri",
    "child-src",
    "connect-src",
    "default-src",
    "fenced-frame-src",
    "font-src",
    "form-action",
    "frame-src",
    "img-src",
    "manifest-src",
    "media-src",
    "navigate-to",
    "object-src",
    "prefetch-src",
    "script-src",
    "script-src-attr",
    "script-src-elem",
    "style-src",
    "style-src-attr",
    "style-src-elem",
    "worker-src",
})
CSP_SOURCES = frozenset({"'self'", "'none'", "'unsafe-inline'", "data:"})
REQUIRED_CSP_DIRECTIVES = ("default-src", "base-uri", "form-action")
SITE_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'"
)

HEAD_CSP_META = re.compile(
    r"\A[ \t\r\n\f]*+(?i:<!doctype html>)[ \t\r\n\f]*+"
    r'(?P<root><html(?:[ \t\r\n\f]++[a-zA-Z_:][a-zA-Z0-9:._-]*+="[^"<>]*+")*+[ \t\r\n\f]*+>)'
    r"[ \t\r\n\f]*+<head>[ \t\r\n\f]*+"
    r'<meta http-equiv="Content-Security-Policy" content="(?P<policy>[^"<>]*+)"[ \t\r\n\f]*+/?>'
)
CSP_SPACE = re.compile(r"[ \t\r\n\f]+")
IGNORED_IN_URL = re.compile(r"[\x00-\x20]+")
EXTERNAL_START = re.compile(r"(?:https?|wss?|ftp):|//", re.IGNORECASE)
ACTIVE_START = re.compile(r"(?:data|blob|javascript|vbscript):", re.IGNORECASE)
DATA_START = re.compile(r"data:", re.IGNORECASE)
SCHEME = r"(?<![a-z0-9+.-])(?:https?|wss?|ftp):"
# An address inside a longer value; "//" counts only where an address can begin.
EMBEDDED = re.compile(
    SCHEME + r"""[^\s"'()<>]*|(?<![^\s"'`(,;=>])[\\/]{2}[^\s"'()<>]*""", re.IGNORECASE
)
# In a script "// text" is a comment, so "//" counts only right after a quote or "=".
SCRIPT_EMBEDDED = re.compile(
    SCHEME + r"""[^\s"'`()<>]*|(?<=["'`=])(?:\\?/){2}[^\s"'`()<>]*""", re.IGNORECASE
)
SVG_DATA = re.compile(r"""\s*+["']?\s*+data:image/svg\+xml[;,]""", re.IGNORECASE)
SVG_NAMESPACE = re.compile(r"""http://www\.w3\.org/(?:2000/svg|1999/xlink)(?=["'\s>%\\]|$)""")
SVG_CANDIDATE = re.compile(r"(?<![^, \t\n\f\r])data:image/svg\+xml[;,][^ \t\n\f\r]*+", re.IGNORECASE)
SVG_DECLARATION = re.compile(
    r"""xmlns(?:(?::|%3a)[\w.-]+)?(?:=|%3d)(?:["']|%22|%27)"""
    r"""http://www\.w3\.org/(?:2000/svg|1999/xlink)(?=["']|%22|%27)""",
    re.IGNORECASE,
)
XML_COMMENT = re.compile(r"<!--(?:(?!-->|<!--).)*+-->", re.DOTALL)
# url( with each letter plain or as a CSS escape, after CSS input preprocessing.
CSS_URL_NAME = (
    r"(?:\\?u|\\0{0,4}[57]5[ \t\n]?)"
    r"(?:\\?r|\\0{0,4}[57]2[ \t\n]?)"
    r"(?:\\?l|\\0{0,4}[46]c[ \t\n]?)\("
)
CSS_ESCAPE_PATTERN = r"\\(?:[0-9a-f]{1,6}+[ \t\n]?+|.)"
# Consume the whole name so the tail of a function like x-url( never
# starts a bare URL. Hash and at-keyword tokens also consume their name.
CSS_NAME = r"[@#]?(?:[a-z0-9_-]|[^\x00-\x7f]|" + CSS_ESCAPE_PATTERN + r")++"
CSS_TOKEN = re.compile(
    r"(?P<comment>/\*.*?(?:\*/|\Z))"
    r"|(?P<name>" + CSS_URL_NAME + r""")(?P<bare>\s*+(?!["'])(?P<bare_body>(?:\\.|[^)\\])*+)\)?)"""
    r"|(?P<identifier>" + CSS_NAME + r")"
    r'|(?P<string>"(?P<dq>(?:' + CSS_ESCAPE_PATTERN + r'|[^"\\\n])*+)"?'
    r"|'(?P<sq>(?:" + CSS_ESCAPE_PATTERN + r"|[^'\\\n])*+)'?)",
    re.IGNORECASE | re.DOTALL,
)
CSS_ESCAPE = re.compile(r"\\(?:([0-9a-f]{1,6})[ \t\n]?|(\n)|(.))", re.IGNORECASE)
CSS_WORD = re.compile(r"@[\w-]++|[\w-]++\(?|[^\s]")

CLEAN_HTML = f"""<!doctype html>
<html lang="en">
<head>
  <meta http-equiv="Content-Security-Policy" content="{SITE_CSP}">
  <meta charset="utf-8">
  <link rel="canonical" href="https://jellysin.github.io/plugin-lastfm/">
  <link rel="stylesheet" href="assets/site.css">
  <link rel="icon" href="assets/favicon.svg">
  <script src="assets/bundle.js"></script>
</head>
<body>
  <div class="vx-hero">
    <a href="https://github.com/jellysin/plugin-lastfm">Repository</a>
    <img src="assets/how-it-works.light.svg#only-light" alt="Diagram">
    <iframe src="local-frame.html"></iframe>
  </div>
</body>
</html>
"""

CLEAN_CSS = """
@import "tokens.css";
.hero { background-image: url("../images/banner.svg"); }
.icon { mask-image: url("data:image/svg+xml,%3Csvg/%3E"); }
"""

CLEAN_SVG = """<svg xmlns="http://www.w3.org/2000/svg">
<a href="https://github.com/jellysin/plugin-lastfm"><rect width="1" height="1"/></a></svg>
"""

PLANTED_HTML = """<!doctype html>
<html lang="en">
<head>
  <base href="/docs/">
  <meta http-equiv="refresh" content="5; url=/elsewhere">
  <link rel="canonical" href="https://jellysin.github.io/plugin-lastfm/">
  <script src="https://cdn.example.invalid/app.js?v=1"></script>
  <script src="data:text/javascript,run()"></script>
  <script type="module">import "//cdn.example.invalid/entry.mjs";</script>
  <link rel="alternate stylesheet" href="https://cdn.example.invalid/theme.css?v=1">
  <style>@import"https://cdn.example.invalid/inline.css";</style>
</head>
<body>
  <a href="https://github.com/jellysin/plugin-lastfm">Repository</a>
  <img src="\\\\cdn.example.invalid/figure.svg" alt="Figure">
  <img srcset="one.png 1x, //cdn.example.invalid/two.png 2x" alt="Figure">
  <div data-unknown="ht&#9;tps://cdn.example.invalid/lazy.png"></div>
  <div style="background: url(&quot;ht\\&#13;&#10;tps://cdn.example.invalid/crlf.png&quot;)"></div>
  <iframe srcdoc="text"></iframe>
  <pre class="mermaid">flowchart LR; A --&gt; B;</pre>
</body>
</html>
"""

PLANTED_LATE_CSP_HTML = (
    '<!doctype html><html><head><link rel="stylesheet" href="assets/site.css">'
    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'"></head></html>'
)
PLANTED_WIDE_CSP_HTML = (
    "<!doctype html><html><head>"
    '<meta http-equiv="Content-Security-Policy" '
    'content="default-src \'self\' https:; base-uri \'none\'; form-action \'self\'">'
    "</head></html>"
)
PLANTED_NO_DEFAULT_CSP_HTML = (
    "<!doctype html><html><head>"
    '<meta http-equiv="Content-Security-Policy" '
    'content="script-src \'self\'; base-uri \'none\'; form-action \'self\'">'
    "</head></html>"
)
PLANTED_NO_BASE_CSP_HTML = (
    "<!doctype html><html><head>"
    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'; form-action \'self\'">'
    "</head></html>"
)
PLANTED_NO_FORM_CSP_HTML = (
    '<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head>'
    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'; base-uri \'none\'"/>'
    "</head></html>"
)
PLANTED_XHTML = '<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head></html>'

PLANTED_CSS = r"""
body { background-image: u\72l(http://cdn.example.invalid/bg.png?x=1); }
@font-face { src: url("\68ttps://cdn.example.invalid/inter.woff2"); }
.a { content: "/*"; background: image-set("//cdn.example.invalid/h.avif" 1x); }
@import "data:text/css,@import '%68ttps%3A//cdn.example.invalid/d.css'";
"""

PLANTED_SVG = """<?xml-stylesheet href="https://cdn.example.invalid/figure.css"?>
<svg xmlns="http://www.w3.org/2000/svg"><use href="https://cdn.example.invalid/icons.svg#a"/></svg>
"""


class SiteCheckError(ValueError):
    """The site directory could not be read completely, so nothing is concluded from it."""


@dataclass(frozen=True)
class Finding:
    file: str
    detail: str


EXPECTED_PLANTED = (
    Finding("assets/figure.svg", "external processing instruction https://cdn.example.invalid/figure.css"),
    Finding("assets/figure.svg", "external use href https://cdn.example.invalid/icons.svg#a"),
    Finding("assets/site.css", "external css http://cdn.example.invalid/bg.png?x=1"),
    Finding("assets/site.css", "external css https://cdn.example.invalid/inter.woff2"),
    Finding("assets/site.css", "external css //cdn.example.invalid/h.avif"),
    Finding("assets/site.css", "refused css import data:text/css,@import '%68ttps%3A//cdn.example.invalid/d.css'"),
    Finding("index.html", "refused base href /docs/"),
    Finding("index.html", "refused meta http-equiv 5; url=/elsewhere"),
    Finding("index.html", "external script src https://cdn.example.invalid/app.js?v=1"),
    Finding("index.html", "refused script src data:text/javascript,run()"),
    Finding("index.html", "external inline script //cdn.example.invalid/entry.mjs"),
    Finding("index.html", "external link href https://cdn.example.invalid/theme.css?v=1"),
    Finding("index.html", "external css https://cdn.example.invalid/inline.css"),
    Finding("index.html", r"external img src \\cdn.example.invalid/figure.svg"),
    Finding("index.html", "external img srcset one.png 1x, //cdn.example.invalid/two.png 2x"),
    Finding("index.html", "external div data-unknown ht tps://cdn.example.invalid/lazy.png"),
    Finding("index.html", "external div style https://cdn.example.invalid/crlf.png"),
    Finding("index.html", "refused iframe srcdoc text"),
    Finding("index.html", "mermaid class on <pre>"),
    Finding("index.html", "missing Content-Security-Policy meta"),
    Finding("late.html", "Content-Security-Policy meta is not the first element of head"),
    Finding("wide.html", "refused Content-Security-Policy source default-src https:"),
    Finding("without-base.html", "Content-Security-Policy without base-uri"),
    Finding("without-csp.xhtml", "missing Content-Security-Policy meta"),
    Finding("without-default.htm", "Content-Security-Policy without default-src"),
    Finding("without-form.xht", "Content-Security-Policy without form-action"),
)


def is_external_url(value: str) -> bool:
    """True when a browser resolves the address to another host.

    Browsers drop tabs and line breaks and read a backslash as a slash, so both are undone first.
    """
    cleaned = IGNORED_IN_URL.sub("", value).replace("\\", "/")
    return EXTERNAL_START.match(cleaned) is not None


def is_data_url(value: str) -> bool:
    """True when an address uses the data: scheme."""
    return DATA_START.match(IGNORED_IN_URL.sub("", value)) is not None


def shown(value: str) -> str:
    """One line of at most MAX_DETAIL characters for a finding."""
    return " ".join(value.split())[:MAX_DETAIL]


def embedded_urls(text: str, pattern: re.Pattern[str] = EMBEDDED) -> Iterator[str]:
    """Yield each external address inside a longer text."""
    for match in pattern.finditer(text):
        if is_external_url(match.group()):
            yield match.group()


def without_svg_text(value: str) -> str:
    """Drop comments and the two SVG namespace names from an inline SVG image; neither loads."""
    return SVG_NAMESPACE.sub("", XML_COMMENT.sub("", value)) if SVG_DATA.match(value) else value


def value_is_external(tag: str, name: str, value: str) -> bool:
    """True when an attribute value is, or contains, an external address."""
    # A data URI in a list or script must never hide the next target.
    single_image = (tag, name) in {("img", "src"), ("image", "href"), ("image", "xlink:href")}
    cleaned = without_svg_text(value) if single_image and value.lstrip().lower().startswith("data:") else value
    if name in {"srcset", "imagesrcset"}:
        # Only the declaration in a single data URL is inert. Never strip
        # comments across candidates or hide a real request to that host.
        cleaned = SVG_CANDIDATE.sub(lambda match: SVG_DECLARATION.sub("", match.group()), value)
    joined = re.sub(r"[\t\r\n]", "", cleaned)
    if is_external_url(cleaned) or any(
        next(embedded_urls(text), None) is not None for text in (cleaned, joined)
    ):
        return True
    # SVG presentation attributes such as fill hold CSS, where an escape can hide the address.
    return "\\" in value and next(css_urls(value), None) is not None


def preprocess_css(text: str) -> str:
    """Normalize CSS line breaks and NUL characters before tokenizing (CSS Syntax Level 3 section 3.3)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n").replace("\x00", "\ufffd")


def decode_css_escape(match: re.Match[str]) -> str:
    digits, line_break, literal = match.groups()
    if digits:
        code = int(digits, 16)
        if 0 < code < 0x20:
            return ""
        return chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd"
    return "" if line_break else literal


def plain_css_token(match: re.Match[str]) -> str:
    """Return a CSS comment as a space and any other token with its escapes decoded."""
    if match.group("comment") is not None:
        return " "
    if match.group("identifier") is not None:
        return CSS_ESCAPE.sub(decode_css_escape, match.group("identifier"))
    if match.group("string") is not None:
        return without_svg_text(CSS_ESCAPE.sub(decode_css_escape, match.group("string")))
    return "url(" + without_svg_text(CSS_ESCAPE.sub(decode_css_escape, match.group("bare")))


def css_urls(text: str) -> Iterator[str]:
    """Yield each external address in CSS text outside comments."""
    text = preprocess_css(text)
    pieces: list[str] = []
    position = 0
    for match in CSS_TOKEN.finditer(text):
        pieces.append(CSS_ESCAPE.sub(decode_css_escape, text[position:match.start()]))
        pieces.append(plain_css_token(match))
        position = match.end()
    pieces.append(CSS_ESCAPE.sub(decode_css_escape, text[position:]))
    yield from embedded_urls("".join(pieces).replace("\t", ""))


def css_import_tokens(text: str) -> Iterator[tuple[str, str]]:
    """Yield ('word', token), ('string', value) or ('url', value) outside CSS comments."""
    text = preprocess_css(text)
    chunk: list[str] = []
    position = 0
    for match in CSS_TOKEN.finditer(text):
        chunk.append(text[position:match.start()])
        position = match.end()
        if match.group("identifier") is not None:
            chunk.append(CSS_ESCAPE.sub(decode_css_escape, match.group("identifier")))
            continue
        if chunk:
            for word in CSS_WORD.finditer("".join(chunk)):
                yield ("word", word.group())
            chunk.clear()
        if match.group("string") is not None:
            body = match.group("dq") if match.group("dq") is not None else match.group("sq") or ""
            yield ("string", CSS_ESCAPE.sub(decode_css_escape, body))
        elif match.group("bare_body") is not None:
            yield ("url", CSS_ESCAPE.sub(decode_css_escape, match.group("bare_body")).strip())
    chunk.append(text[position:])
    for word in CSS_WORD.finditer("".join(chunk)):
        yield ("word", word.group())


def css_data_imports(text: str) -> Iterator[str]:
    """Yield each data: target of a CSS @import rule."""
    state = "idle"
    for kind, value in css_import_tokens(text):
        lower = value.lower()
        if state == "import" and kind in {"string", "url"}:
            if is_data_url(value):
                yield value
            state = "idle"
        elif state == "import" and kind == "word" and lower == "url(":
            state = "import_url"
        elif state == "import_url" and kind == "string":
            if is_data_url(value):
                yield value
            state = "idle"
        elif kind == "word" and lower == "@import":
            state = "import"
        else:
            state = "idle"


def scan_css(source: str, text: str) -> list[Finding]:
    """Return a finding for each external address or data: @import in CSS text."""
    findings = [Finding(source, f"external css {shown(url)}") for url in css_urls(text)]
    findings.extend(
        Finding(source, f"refused css import {shown(target)}") for target in css_data_imports(text)
    )
    return findings


def _check_csp_directive(name: str, sources: list[str], problems: list[str]) -> None:
    if name not in CSP_DIRECTIVES:
        problems.append(f"refused Content-Security-Policy directive {shown(name)}")
        return
    if not sources:
        problems.append(f"empty Content-Security-Policy directive {shown(name)}")
        return
    for source in sources:
        lower = source.lower()
        if lower not in CSP_SOURCES or (lower == "data:" and name != "img-src"):
            problems.append(shown(f"refused Content-Security-Policy source {name} {source}"))


def check_csp_policy(policy: str) -> list[str]:
    """Return findings for a Content-Security-Policy meta value; requires default-src, base-uri and form-action."""
    problems: list[str] = []
    seen: set[str] = set()
    for raw_directive in policy.split(";"):
        tokens = [token for token in CSP_SPACE.split(raw_directive) if token]
        if not tokens:
            continue
        name = tokens[0].lower()
        if name in seen:
            problems.append(f"duplicate Content-Security-Policy directive {shown(name)}")
        seen.add(name)
        _check_csp_directive(name, tokens[1:], problems)
    for required in REQUIRED_CSP_DIRECTIVES:
        if required not in seen:
            problems.append(f"Content-Security-Policy without {required}")
    return problems


def attribute_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
    """Keep the first value. HTMLParser already folds case, while Expat preserves distinct XML names."""
    mapped: dict[str, str] = {}
    for name, value in attrs:
        mapped.setdefault(name, value or "")
    return mapped


def address_allowed(tag: str, name: str, attributes: dict[str, str]) -> bool:
    """True where a web address is text or a link a reader follows."""
    if name == "xmlns" or name.startswith("xmlns:"):
        return True
    if name in TEXT_ATTRIBUTES or (name.startswith("aria-") and ":" not in name):
        return True
    if tag in LINK_ELEMENTS:
        return name in LINK_TARGETS
    if tag == "link" and name == "href":
        rels = set(attributes.get("rel", "").lower().split())
        return bool(rels) and rels <= PASSIVE_RELS
    return tag == "meta" and name == "content" and "http-equiv" not in attributes


def refused_attribute(tag: str, name: str, attributes: dict[str, str]) -> str | None:
    """Return the value to show when the attribute is refused whatever host it names."""
    value = attributes[name]
    if (tag, name) in {("base", "href"), ("iframe", "srcdoc")}:
        return value
    if (tag, name) == ("meta", "http-equiv") and value.strip().lower() == "refresh":
        return attributes.get("content", "")
    local_name = name.rpartition(":")[2]
    if local_name in ACTIVE_ATTRIBUTES.get(tag, ()) and ACTIVE_START.match(IGNORED_IN_URL.sub("", value)):
        return value
    return None


class HTMLScanner(HTMLParser):
    """Collect the findings of one HTML, XHTML or SVG document."""

    # Inside SVG a browser reads elements in <title>, so none is taken as plain text here.
    RCDATA_CONTENT_ELEMENTS = ()

    def __init__(self, source: str, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.source = source
        lower_source = source.lower()
        self.is_xml = lower_source.endswith((".svg", ".xhtml", ".xht"))
        self.needs_csp = lower_source.endswith(PAGE_SUFFIXES)
        self.findings: list[Finding] = []
        self._raw_tag: str | None = None
        self._raw_chunks: list[str] = []
        self._foreign_roots: list[str] = []
        self._csp_count = 0
        self._head_csp_matched = False
        if self.needs_csp:
            head_csp = HEAD_CSP_META.match(text)
            if head_csp is not None:
                self._head_csp_matched = True
                if self.is_xml and re.findall(r'\sxmlns="([^"]*)"', head_csp.group("root")) != [
                    "http://www.w3.org/1999/xhtml"
                ]:
                    self._add("missing XHTML namespace")
                for detail in check_csp_policy(head_csp.group("policy")):
                    self._add(detail)

    def _add(self, detail: str) -> None:
        self.findings.append(Finding(self.source, detail))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        name = lower_tag.rpartition(":")[2]
        if name in {"svg", "math"}:
            self._foreign_roots.append(name)
        if name == "plaintext" and (self.is_xml or self._foreign_roots):
            self._add("refused plaintext in foreign content")
        attributes = attribute_map(attrs)
        is_csp = (
            self.needs_csp
            and (name if self.is_xml else lower_tag) == "meta"
            and attributes.get("http-equiv", "").strip().lower() == "content-security-policy"
        )
        if is_csp:
            self._csp_count += 1
            if self._csp_count > 1:
                self._add("duplicate Content-Security-Policy meta")
        if "mermaid" in attributes.get("class", "").lower().split():
            self._add(f"mermaid class on <{name}>")
        refresh = name == "meta" and attributes.get("http-equiv", "").strip().lower() == "refresh"
        for attribute in attributes:
            if (attribute == "content" and (refresh or is_csp)) or (is_csp and attribute == "http-equiv"):
                continue
            self._check_attribute(name, attribute, attributes)
        if name in {"script", "style"}:
            if self._raw_tag is not None:
                self._add(f"refused nested {name} in {self._raw_tag}")
                self._finish_raw()
            self._raw_tag = name

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        super().handle_startendtag(tag, attrs)
        # HTML ignores the slash and reads what follows as script or style; only XML closes here.
        if not self.is_xml and tag.lower().rpartition(":")[2] in {"script", "style"}:
            self._add(f"refused self-closing <{tag.lower()}>")

    def _check_attribute(self, tag: str, name: str, attributes: dict[str, str]) -> None:
        refused = refused_attribute(tag, name, attributes)
        if refused is not None:
            self._add(f"refused {tag} {name} {shown(refused)}")
        elif name == "style":
            for url in css_urls(attributes[name]):
                self._add(f"external {tag} style {shown(url)}")
            for target in css_data_imports(attributes[name]):
                self._add(f"refused css import {shown(target)}")
        elif not address_allowed(tag, name, attributes) and value_is_external(tag, name, attributes[name]):
            self._add(f"external {tag} {name} {shown(attributes[name])}")

    def handle_data(self, data: str) -> None:
        if self._raw_tag is not None:
            self._raw_chunks.append(data)

    def handle_comment(self, data: str) -> None:
        if self._raw_tag is not None:
            self._add(f"refused HTML comment in {self._raw_tag}")

    def handle_pi(self, data: str) -> None:
        if self._raw_tag is not None:
            self._add(f"refused processing instruction in {self._raw_tag}")
        urls = list(embedded_urls(html.unescape(data)))
        for url in urls:
            self._add(f"external processing instruction {shown(url)}")
        if not urls and data.lower().startswith("xml-stylesheet"):
            self._add("refused xml-stylesheet processing instruction")

    def handle_decl(self, decl: str) -> None:
        if "<!entity" in decl.lower():
            self._add("refused entity declaration")

    def unknown_decl(self, data: str) -> None:
        self._add("refused marked section")

    def read_xml(self, text: str) -> None:
        """Tokenize XML with Expat. No DTD subsets or external resources are needed."""
        parser = expat.ParserCreate()
        parser.StartDoctypeDeclHandler = check_xml_doctype
        parser.StartElementHandler = lambda tag, attrs: self.handle_starttag(tag, list(attrs.items()))
        parser.EndElementHandler = self.handle_endtag
        parser.CharacterDataHandler = self.handle_data
        parser.CommentHandler = self.handle_comment
        parser.ProcessingInstructionHandler = lambda target, data: self.handle_pi(f"{target} {data}")
        try:
            parser.Parse(text, True)
        except expat.ExpatError as error:
            self._add(f"malformed XML at line {error.lineno}, column {error.offset}")
        except SiteCheckError as error:
            self._add(str(error))

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower().rpartition(":")[2]
        if self._foreign_roots and name == self._foreign_roots[-1]:
            self._foreign_roots.pop()
        if name == self._raw_tag:
            self._finish_raw()

    def _finish_raw(self) -> None:
        # Character references count in XML and in SVG inside HTML, so both readings are scanned.
        text = "".join(self._raw_chunks)
        # A foreign CDATA section can contain a literal HTML closing tag.
        if (not self.is_xml and "<![CDATA[" in text) or (
            self.is_xml and self._raw_tag and re.search(rf"</(?:[^\s<>:]+:)?{self._raw_tag}(?=[\s>])", text.lower())
        ):
            self._add(f"refused CDATA in {self._raw_tag}")
        if "<!--" in text:
            self._add(f"refused HTML comment in {self._raw_tag}")
        if "<?" in text and (self.is_xml or self._foreign_roots):
            self._add(f"refused processing instruction in {self._raw_tag}")
        # Browsers can parse child tags in foreign style/script elements
        # even where HTMLParser would return only CSS or JavaScript text.
        if self._foreign_roots and not self.is_xml and re.search(r"<[A-Za-z]", text):
            self._add(f"refused embedded markup in {self._raw_tag}")
        found: list[Finding] = []
        for reading in dict.fromkeys((text, html.unescape(text))):
            if self._raw_tag == "style":
                found.extend(scan_css(self.source, reading))
            elif self._raw_tag == "script":
                found.extend(
                    Finding(self.source, f"external inline script {shown(url)}")
                    for url in embedded_urls(reading, SCRIPT_EMBEDDED)
                )
        self.findings.extend(dict.fromkeys(found))
        self._raw_tag = None
        self._raw_chunks = []

    def finish(self) -> list[Finding]:
        self.close()
        self._finish_raw()
        if self.needs_csp and not self._head_csp_matched:
            if self._csp_count == 0:
                self._add("missing Content-Security-Policy meta")
            else:
                self._add("Content-Security-Policy meta is not the first element of head")
        return self.findings


def check_xml_doctype(name: str, system: str | None, public: str | None, internal: int) -> None:
    """Reject the subset before Expat reads any entity declaration."""
    if system is not None or public is not None or internal:
        raise SiteCheckError("refused entity declaration")


def scan_html(source: str, text: str) -> list[Finding]:
    """Return the findings of one HTML, XHTML or SVG document."""
    scanner = HTMLScanner(source, text)
    if scanner.is_xml:
        scanner.read_xml(text)
    else:
        scanner.feed(text)
    return scanner.finish()


def read_text(path: Path) -> str:
    """Read a site file as UTF-8 within MAX_FILE_BYTES."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise SiteCheckError(f"{path.name} exceeds {MAX_FILE_BYTES} bytes")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise SiteCheckError(f"{path.name} is not UTF-8 text") from error


def refuse_unreadable(error: OSError) -> None:
    """Stop the walk; os.walk would skip a directory it cannot list."""
    raise error


def site_files(root: Path) -> list[Path]:
    """List the files to read under root; refuse links and a directory without index.html."""
    root = Path(root)
    if root.is_symlink() or not root.exists() or not root.is_dir():
        raise SiteCheckError(f"{root} is not a readable directory")
    found: list[Path] = []
    directory_count = 0
    for current, directories, files in os.walk(root, onerror=refuse_unreadable, followlinks=False):
        directory_count += 1
        if directory_count > MAX_DIRECTORIES:
            raise SiteCheckError("site directory exceeds the directory limit")
        current_path = Path(current)
        for name in directories:
            if (current_path / name).is_symlink():
                raise SiteCheckError(f"symbolic link in site directory: {name}")
        directories.sort()
        for name in sorted(files):
            candidate = current_path / name
            if candidate.is_symlink():
                raise SiteCheckError(f"symbolic link in site directory: {name}")
            if name.lower().endswith(SITE_SUFFIXES):
                found.append(candidate)
                if len(found) > MAX_FILES:
                    raise SiteCheckError("site directory exceeds the file limit")
    if root / "index.html" not in found:
        raise SiteCheckError(f"{root} has no index.html")
    return sorted(found, key=lambda item: item.relative_to(root).as_posix())


def check_site(root: Path) -> tuple[list[Finding], int]:
    """Scan the site under root and return (findings, checked_file_count)."""
    root = Path(root)
    files = site_files(root)
    found: list[Finding] = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        text = read_text(path)
        if path.suffix.lower() == ".css":
            found.extend(scan_css(relative, text))
        else:
            found.extend(scan_html(relative, text))
    return found, len(files)


def _write_site(directory: Path, html_text: str, css_text: str, svg_text: str) -> Path:
    assets = directory / "assets"
    assets.mkdir(parents=True)
    (directory / "index.html").write_text(html_text, encoding="utf-8")
    (assets / "site.css").write_text(css_text, encoding="utf-8")
    (assets / "figure.svg").write_text(svg_text, encoding="utf-8")
    return directory


def self_test() -> None:
    """Prove the check against one planted case of each kind and a clean page."""
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        clean_found, clean_count = check_site(
            _write_site(base / "clean", CLEAN_HTML, CLEAN_CSS, CLEAN_SVG)
        )
        if clean_count != 3 or clean_found:
            raise SiteCheckError(f"self-test: clean site reported {clean_found}")
        planted_dir = _write_site(base / "planted", PLANTED_HTML, PLANTED_CSS, PLANTED_SVG)
        extra_pages = (
            ("late.html", PLANTED_LATE_CSP_HTML),
            ("wide.html", PLANTED_WIDE_CSP_HTML),
            ("without-base.html", PLANTED_NO_BASE_CSP_HTML),
            ("without-csp.xhtml", PLANTED_XHTML),
            ("without-default.htm", PLANTED_NO_DEFAULT_CSP_HTML),
            ("without-form.xht", PLANTED_NO_FORM_CSP_HTML),
        )
        for name, page_text in extra_pages:
            (planted_dir / name).write_text(page_text, encoding="utf-8")
        planted_found, planted_count = check_site(planted_dir)
        if planted_count != 3 + len(extra_pages) or tuple(planted_found) != EXPECTED_PLANTED:
            raise SiteCheckError(f"self-test: planted findings {planted_found} != {list(EXPECTED_PLANTED)}")
        empty = base / "empty"
        empty.mkdir()
        for invalid in (base / "missing", empty):
            try:
                check_site(invalid)
            except SiteCheckError:
                continue
            raise SiteCheckError(f"self-test: {invalid.name} directory was not refused")
    print(f"Site check self-test: {len(EXPECTED_PLANTED) + 3} cases behaved as required")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site_dir", nargs="?", type=Path, help="Built site directory to inspect.")
    parser.add_argument("--self-test", action="store_true", help="Run built-in planted and clean checks.")
    options = parser.parse_args(arguments)
    try:
        if options.self_test:
            if options.site_dir is not None:
                raise SiteCheckError("pass either a site directory or --self-test, not both")
            self_test()
            return 0
        if options.site_dir is None:
            raise SiteCheckError("missing site directory")
        found, checked = check_site(options.site_dir)
    except (SiteCheckError, OSError) as error:
        print(f"Site check failed: {error}", file=sys.stderr)
        return 2
    for finding in found:
        print(f"{finding.file}: {finding.detail}", file=sys.stderr)
    if found:
        return 1
    print(f"Site check: {checked} file(s) load nothing from another host")
    return 0


if __name__ == "__main__":
    sys.exit(main())
