"""components.md leads to the rule id list, which is in hooks.md (#376)."""

from pathlib import Path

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
