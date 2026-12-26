"""Refuse built site files that load external scripts, styles, fonts, images, frames or Mermaid."""

import argparse
from dataclasses import dataclass
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_FILES = 10_000
MAX_DIRECTORIES = 2_048
MAX_ATTRIBUTES = 256
SITE_SUFFIXES = (".html", ".css")
LINK_RELS = frozenset({"stylesheet", "preload", "preconnect", "dns-prefetch", "icon", "modulepreload"})
# One linear-time expression matching CSS url(...) and direct @import "..." / '...' strings.
CSS_REFERENCE = re.compile(
    r"""url\(\s*(?:"([^"]*)"\s*|'([^']*)'\s*|([^'")\s][^)]*))\)"""
    r"""|@import\s+(?:"([^"]*)"|'([^']*)')""",
    re.IGNORECASE,
)

CLEAN_HTML = """<!doctype html>
<html lang="en">
<head>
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

PLANTED_HTML = """<!doctype html>
<html lang="en">
<head>
  <link rel="canonical" href="https://jellysin.github.io/plugin-lastfm/">
  <script src="https://cdn.example.invalid/app.js?v=1"></script>
  <link rel="stylesheet" href="https://cdn.example.invalid/theme.css?v=1">
  <link rel="preload" href="https://cdn.example.invalid/font.woff2" as="font">
  <link rel="preconnect" href="https://fonts.example.invalid">
  <link rel="dns-prefetch" href="//fonts.example.invalid">
  <link rel="icon" href="https://cdn.example.invalid/favicon.png">
  <link rel="modulepreload" href="//cdn.example.invalid/entry.mjs">
</head>
<body>
  <a href="https://github.com/jellysin/plugin-lastfm">Repository</a>
  <img src="http://cdn.example.invalid/figure.svg" alt="Figure">
  <iframe src="//player.example.invalid/embed?clip=1"></iframe>
  <pre class="mermaid">flowchart LR; A --&gt; B;</pre>
</body>
</html>
"""

PLANTED_CSS = """
body { background-image: url("http://cdn.example.invalid/bg.png?x=1"); }
@font-face { src: url(//cdn.example.invalid/inter.woff2); }
@import "https://cdn.example.invalid/extra.css";
"""


class SiteCheckError(ValueError):
    """The site directory could not be read completely, so nothing is concluded from it."""


@dataclass(frozen=True)
class Finding:
    file: str
    detail: str


EXPECTED_PLANTED = (
    Finding("assets/site.css", "external css url http://cdn.example.invalid/bg.png?x=1"),
    Finding("assets/site.css", "external css url //cdn.example.invalid/inter.woff2"),
    Finding("assets/site.css", "external css @import https://cdn.example.invalid/extra.css"),
    Finding("index.html", "external script src https://cdn.example.invalid/app.js?v=1"),
    Finding("index.html", "external link (stylesheet) href https://cdn.example.invalid/theme.css?v=1"),
    Finding("index.html", "external link (preload) href https://cdn.example.invalid/font.woff2"),
    Finding("index.html", "external link (preconnect) href https://fonts.example.invalid"),
    Finding("index.html", "external link (dns-prefetch) href //fonts.example.invalid"),
    Finding("index.html", "external link (icon) href https://cdn.example.invalid/favicon.png"),
    Finding("index.html", "external link (modulepreload) href //cdn.example.invalid/entry.mjs"),
    Finding("index.html", "external img src http://cdn.example.invalid/figure.svg"),
    Finding("index.html", "external iframe src //player.example.invalid/embed?clip=1"),
    Finding("index.html", "mermaid class on <pre>"),
)


def is_external_url(value: str) -> bool:
    """True when a URL targets an HTTP(S) origin or a scheme-relative //host origin."""
    cleaned = value.strip()
    if not cleaned:
        return False
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        lowered = cleaned.lower()
        return lowered.startswith(("http://", "https://", "//"))
    return parsed.scheme in {"http", "https"} or (not parsed.scheme and bool(parsed.netloc))


def attribute_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
    """Collect lowercased HTML attributes, keeping the first occurrence as browsers do."""
    mapped: dict[str, str] = {}
    for name, value in attrs[:MAX_ATTRIBUTES]:
        key = name.lower()
        if key not in mapped:
            mapped[key] = value or ""
    return mapped


def scan_css(source: str, text: str) -> list[Finding]:
    """Return findings for external url(...) and @import targets in CSS text."""
    found: list[Finding] = []
    for match in CSS_REFERENCE.finditer(text):
        url_groups = match.groups()[:3]
        import_groups = match.groups()[3:]
        if any(group is not None for group in url_groups):
            target = next(group for group in url_groups if group is not None).strip()
            kind = "css url"
        else:
            target = next(group for group in import_groups if group is not None).strip()
            kind = "css @import"
        if is_external_url(target):
            found.append(Finding(source, f"external {kind} {target}"))
    return found


class HTMLScanner(HTMLParser):
    """Collect external asset references and Mermaid elements from one HTML document."""

    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=True)
        self.source = source
        self.findings: list[Finding] = []
        self._style_chunks: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attributes = attribute_map(attrs)
        classes = {token.lower() for token in attributes.get("class", "").split()}
        if "mermaid" in classes:
            self.findings.append(Finding(self.source, f"mermaid class on <{lower}>"))
        self._check_element_url(lower, attributes)
        inline_style = attributes.get("style", "")
        if inline_style:
            self.findings.extend(scan_css(self.source, inline_style))
        if lower == "style":
            self._style_chunks = []

    def _check_element_url(self, tag: str, attributes: dict[str, str]) -> None:
        if tag in {"script", "img", "iframe"}:
            target = attributes.get("src", "").strip()
            if is_external_url(target):
                self.findings.append(Finding(self.source, f"external {tag} src {target}"))
            return
        if tag == "link":
            rels = sorted({token.lower() for token in attributes.get("rel", "").split()} & LINK_RELS)
            target = attributes.get("href", "").strip()
            if rels and is_external_url(target):
                self.findings.append(Finding(self.source, f"external link ({'/'.join(rels)}) href {target}"))

    def handle_data(self, data: str) -> None:
        if self._style_chunks is not None:
            self._style_chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "style" and self._style_chunks is not None:
            self.findings.extend(scan_css(self.source, "".join(self._style_chunks)))
            self._style_chunks = None

    def finish(self) -> list[Finding]:
        self.close()
        if self._style_chunks is not None:
            self.findings.extend(scan_css(self.source, "".join(self._style_chunks)))
            self._style_chunks = None
        return self.findings


def scan_html(source: str, text: str) -> list[Finding]:
    """Parse one HTML document and return its external asset and Mermaid findings."""
    scanner = HTMLScanner(source)
    scanner.feed(text)
    return scanner.finish()


def read_text(path: Path) -> str:
    """Read a site file as UTF-8 within MAX_FILE_BYTES."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise SiteCheckError(f"{path.name} exceeds {MAX_FILE_BYTES} bytes")
    return path.read_text(encoding="utf-8")


def site_files(root: Path) -> list[Path]:
    """List every .html and .css file under root; fail on missing, symlinked or empty trees."""
    root = Path(root)
    if root.is_symlink() or not root.exists() or not root.is_dir():
        raise SiteCheckError(f"{root} is not a readable directory")
    found: list[Path] = []
    directory_count = 0
    for current, directories, files in os.walk(root, followlinks=False):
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
    if not found:
        raise SiteCheckError(f"{root} contains no .html or .css files")
    return sorted(found, key=lambda item: item.relative_to(root).as_posix())


def check_site(root: Path) -> tuple[list[Finding], int]:
    """Scan every .html and .css file under root and return (findings, checked_file_count)."""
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


def _write_site(directory: Path, html_text: str, css_text: str) -> Path:
    assets = directory / "assets"
    assets.mkdir(parents=True)
    (directory / "index.html").write_text(html_text, encoding="utf-8")
    (assets / "site.css").write_text(css_text, encoding="utf-8")
    return directory


def self_test() -> None:
    """Prove the check against one planted case of each kind and a clean page."""
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        clean_found, clean_count = check_site(_write_site(base / "clean", CLEAN_HTML, CLEAN_CSS))
        if clean_count != 2 or clean_found:
            raise SiteCheckError(f"self-test: clean site reported {clean_found}")
        planted_found, planted_count = check_site(_write_site(base / "planted", PLANTED_HTML, PLANTED_CSS))
        if planted_count != 2 or tuple(planted_found) != EXPECTED_PLANTED:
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
    except (SiteCheckError, OSError, UnicodeDecodeError) as error:
        print(f"Site check failed: {error}", file=sys.stderr)
        return 2
    for finding in found:
        print(f"{finding.file}: {finding.detail}", file=sys.stderr)
    if found:
        return 1
    print(f"Site check: {checked} file(s) carry no external asset or Mermaid element")
    return 0


if __name__ == "__main__":
    sys.exit(main())
