"""The kit's own docs: page sizes, links to sections, and the rendered pages."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
SOURCE = REPO / "docs-source"
PAGES = REPO / "documentation"
RENDER = REPO / "claude" / "skills" / "docs-writer" / "render.py"
# Pygments versions colour and escape code differently; the text is the same.
COLOUR = re.compile(r"</?span\b[^>]*>")
# A link to a section of a page: page.html#id, not inside a longer URL.
LINK = re.compile(r"""(?:^|[\s("'\[=])(?:documentation/)?([a-z0-9-]+)\.html#([\w-]+)""")


def texts():
    files = [REPO / "README.md", REPO / "claude" / "CLAUDE.md.template"]
    files += sorted(PAGES.glob("*.html")) + sorted(SOURCE.glob("*.md"))
    files += sorted((REPO / "claude" / "skills").glob("*/SKILL.md"))
    return [f for f in files if f.is_file()]


@pytest.mark.parametrize("page", sorted(SOURCE.glob("*.md")), ids=lambda p: p.name)
def test_a_docs_source_page_stays_under_the_file_size_limit(page):
    data = page.read_bytes()
    assert len(data) <= 50_000, len(data)
    assert data.count(b"\n") <= 1_500


@pytest.mark.parametrize(
    "message",
    [
        "kit-judge.md has frontmatter keys other than name, description, "
        "model and tools",
        "kit-judge.md does not have the kit's tools line",
    ],
)
def test_install_row_lists_judge_failures(message):
    lines = (SOURCE / "self-check.md").read_text(encoding="utf-8").splitlines()
    install = next(line for line in lines if line.startswith("| Install |"))
    assert message in install


def test_every_link_to_a_section_leads_to_it():
    found, broken = 0, []
    for f in texts():
        for page, anchor in LINK.findall(f.read_text(encoding="utf-8")):
            found += 1
            target = PAGES / f"{page}.html"
            if not target.is_file() or f'id="{anchor}"' not in target.read_text(
                encoding="utf-8"
            ):
                broken.append(f"{f.relative_to(REPO)}: {page}.html#{anchor}")
    assert found, "no link to a section found"
    assert not broken, broken


def plain(page):
    text = COLOUR.sub("", page.read_text(encoding="utf-8"))
    return text.replace("&quot;", '"').replace("&#39;", "'")


def test_the_rendered_pages_match_their_sources(tmp_path):
    pytest.importorskip("markdown", reason="render.py needs the markdown package")
    shutil.copytree(SOURCE, tmp_path / "docs-source")
    subprocess.run(
        [sys.executable, str(RENDER)], cwd=tmp_path, check=True, capture_output=True
    )
    new = tmp_path / "documentation"
    names = sorted(p.name for p in new.iterdir())
    for name in names:
        want, have = (plain(d / name) for d in (new, PAGES))
        assert want == have, f"documentation/{name} is out of date: run render.py"
