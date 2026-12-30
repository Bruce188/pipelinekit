#!/usr/bin/env python3
"""docs-writer ToC integrity checker.

Audits every documentation/**/*.html under the current directory (recursive) for:
  1. Sidebar ToC `href="#xxx"` links that don't resolve to a heading id in the body.
  2. Duplicate heading ids (two `<h2 id="X">` is a bug).
  3. Links to missing anchors on other local HTML pages.

Snippet-internal headings (class="pkit-*") are intentionally excluded from
the page ToC by the renderer and from this audit — they're visual sub-headings
inside embedded snippets and never appear in the sidebar.

Exits 0 if every page is clean; exits 1 with a per-page report on any failure.

Usage:
    verify_toc.py            # scan ./documentation/ (run from the project root)
    verify_toc.py path...    # scan specific .html files
"""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

_TOC_ASIDE_RE = re.compile(r'<aside[^>]*class="toc"[^>]*>(.+?)</aside>', re.DOTALL)
_TOC_LINK_RE = re.compile(r'href="#([^"]+)"')
_HEADING_ID_RE = re.compile(r'<h[234]\s+id="([^"]+)"')


class PageLinks(HTMLParser):
    """Read real links and ids, ignoring examples in comments and scripts."""

    def __init__(self, html: str):
        super().__init__()
        self.ids: set[str] = set()
        self.links: set[str] = set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if anchor := attributes.get("id"):
            self.ids.add(anchor)
        if tag == "a" and (anchor := attributes.get("name")):
            self.ids.add(anchor)
        if tag == "a" and (href := attributes.get("href")) and "#" in href:
            self.links.add(href)


def cross_page_links(path: Path, links: set[str]):
    """Yield each relative HTML link with a fragment and whether it resolves."""
    targets: dict[Path, set[str]] = {}
    for href in links:
        try:
            url = urlsplit(href)
        except ValueError:
            continue
        page = Path(unquote(url.path))
        if (
            url.scheme
            or url.netloc
            or not url.fragment
            or page.is_absolute()
            or page.suffix.lower() not in (".html", ".htm")
        ):
            continue
        target = path.parent / page
        if target not in targets:
            try:
                content = (
                    target.read_text(encoding="utf-8", errors="replace")
                    if target.is_file()
                    else ""
                )
                targets[target] = PageLinks(content).ids
            except (OSError, ValueError):
                targets[target] = set()
        yield href, unquote(url.fragment) in targets[target]


def check_file(path: Path) -> tuple[int, list[str], list[tuple[str, int]]]:
    """Return (links checked, broken links, [(id, count)] of duplicates)."""
    html = path.read_text(encoding="utf-8", errors="replace")
    aside = _TOC_ASIDE_RE.search(html)
    toc_links = set(_TOC_LINK_RE.findall(aside.group(1))) if aside else set()
    body_ids = set(_HEADING_ID_RE.findall(html))
    broken = [f"#{anchor}" for anchor in toc_links - body_ids]

    checked = len(toc_links)
    for href, found in cross_page_links(path, PageLinks(html).links):
        checked += 1
        if not found:
            broken.append(href)

    id_counts: dict[str, int] = {}
    for m in _HEADING_ID_RE.finditer(html):
        id_counts[m.group(1)] = id_counts.get(m.group(1), 0) + 1
    dups = sorted([(k, v) for k, v in id_counts.items() if v > 1])

    return checked, sorted(broken), dups


def main() -> int:
    if len(sys.argv) > 1:
        targets = [Path(p).resolve() for p in sys.argv[1:]]
    else:
        doc_dir = Path.cwd() / "documentation"
        if not doc_dir.is_dir():
            print(
                f"error: {doc_dir} not found (run from the project root or pass files)",
                file=sys.stderr,
            )
            return 2
        targets = sorted(doc_dir.rglob("*.html"))

    total_pages = 0
    total_links = 0
    total_broken = 0
    issues: list[tuple[Path, int, list[str], list[tuple[str, int]]]] = []

    for path in targets:
        if not path.exists():
            continue
        total_pages += 1
        n_links, broken, dups = check_file(path)
        total_links += n_links
        total_broken += len(broken)
        if broken or dups:
            try:
                rel = path.relative_to(Path.cwd())
            except ValueError:
                rel = path
            issues.append((rel, n_links, broken, dups))

    for rel, n_links, broken, dups in issues:
        print(f"\n{rel}  ({n_links} links checked)")
        if broken:
            print(f"  {len(broken)} broken links:")
            for b in broken[:10]:
                print(f"    {b}")
            if len(broken) > 10:
                print(f"    ... and {len(broken) - 10} more")
        if dups:
            print(f"  {len(dups)} duplicate heading ids:")
            for k, n in dups[:10]:
                print(f"    id={k!r} appears {n}x")
            if len(dups) > 10:
                print(f"    ... and {len(dups) - 10} more")

    print(f"\n{'=' * 60}")
    print(
        f"Scanned {total_pages} pages, {total_links} links total, {total_broken} broken"
    )
    print(f"Pages with issues: {len(issues)}")

    return 0 if not issues else 1


if __name__ == "__main__":
    sys.exit(main())
