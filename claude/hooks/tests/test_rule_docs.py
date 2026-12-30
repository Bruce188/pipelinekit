"""The docs lead to the rule ids (#376) and say how a pull request merges (#425)."""

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
ANCHOR = "rule-ids-and-the-event-log"


def test_the_components_page_names_the_newer_rules_and_links_to_the_list():
    text = (REPO / "docs-source" / "components.md").read_text(encoding="utf-8")
    (line,) = [ln for ln in text.splitlines() if f"hooks.html#{ANCHOR}" in ln]
    assert "`git.force-push`" in line and "`git.config-indirect`" in line
    rules = (REPO / "docs-source" / "hooks.md").read_text(encoding="utf-8")
    assert "| `git.force-push` |" in rules and "| `git.config-indirect` |" in rules


def test_the_link_leads_to_the_heading_on_the_rendered_page():
    pages = REPO / "documentation"
    assert f'hooks.html#{ANCHOR}"' in (pages / "components.html").read_text("utf-8")
    assert f'id="{ANCHOR}"' in (pages / "hooks.html").read_text("utf-8")


@pytest.mark.parametrize(
    "page,sentence",
    [
        ("claude/skills/ship/SKILL.md", "Merge only with `ship.py merge`"),
        ("claude/CLAUDE.md.template", "then merge with `ship.py merge` once CI is"),
        ("docs-source/hooks.md", "merges only through `ship.py merge`"),
        ("docs-source/shipping.md", "Claude merges only with `ship.py merge`"),
        ("docs-source/upgrading.md", "## Merges only through ship.py merge"),
    ],
)
def test_the_pages_say_that_only_ship_py_merges(page, sentence):
    assert sentence in (REPO / page).read_text(encoding="utf-8")


def test_the_merge_rule_leads_to_its_section_on_the_rendered_pages():
    pages = REPO / "documentation"
    hooks = (pages / "hooks.html").read_text("utf-8")
    assert 'id="merges-and-github-writes"' in hooks
    assert hooks.count('href="#merges-and-github-writes"') >= 2
    for page in ("shipping.html", "upgrading.html"):
        text = (pages / page).read_text("utf-8")
        assert "hooks.html#merges-and-github-writes" in text, page
