"""Side session instructions in the template, resume reminder, /kit and docs."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
KEEP = (
    "still working",
    "the user drove themself",
    "pinned",
    "open pull request of its own",
    "waiting on the user",
)
SETTING = "archives a session when its pull request closes"


def read(rel):
    return (REPO / rel).read_text(encoding="utf-8")


def section(text, heading):
    match = re.search(rf"^## {heading}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, heading
    return match.group(1)


def test_template_has_the_side_session_rule():
    template = read("claude/CLAUDE.md.template")
    headings = re.findall(r"^## (.+)$", template, re.M)
    i = headings.index("Side sessions")
    assert headings[i - 1].startswith("GitHub")
    assert "Deploy platforms" in headings[i + 1 :]
    rule = " ".join(section(template, "Side sessions").split())
    for phrase in (
        "side session you started",
        "pull request merged or closed",
        "reported done and you checked the result",
        "in the same turn you learn of it",
        "without asking the user",
        "Never archive",
        *KEEP,
        "opened again",
        "in one line",
        "With none to archive, say nothing",
        "Without them, as in the CLI, skip it and say nothing about it",
    ):
        assert phrase in rule


def test_hook_and_template_agree():
    hook = read("claude/hooks/session-check.py")
    rule = section(read("claude/CLAUDE.md.template"), "Side sessions")
    for phrase in KEEP:
        assert phrase in hook and phrase in rule


def test_kit_mentions_the_desktop_setting_even_when_healthy():
    steps = section(read("claude/skills/kit/SKILL.md"), "How to answer")
    first = re.search(r"^1\. (.*)$", steps, re.M).group(1)
    assert "step 8" in first and first.endswith("and stop.")
    last = re.search(r"^8\. (.*)$", steps, re.M).group(1)
    assert SETTING in last and "extra" in last


def test_sessions_page_explains_the_rule():
    page = " ".join(read("docs-source/sessions.md").split())
    for phrase in (
        "pull request merged or closed",
        "reported done",
        *KEEP,
        "startup|resume",
        "PIPELINEKIT_SESSION_CHECK=0",
        "In the CLI and anywhere else without the tools",
        "Claude skips this rule silently",
        "Claude says nothing",
        SETTING,
    ):
        assert phrase in page


def test_sessions_page_is_published():
    assert "[Sessions](sessions.html)" in read("docs-source/index.md")
    assert "<h1>Side sessions</h1>" in read("documentation/sessions.html")


def test_hook_tables_cover_both_events():
    for path in ("README.md", "docs-source/components.md"):
        assert "| `session-check.py` | SessionStart `startup`, `resume` |" in read(path)
