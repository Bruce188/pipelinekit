"""The text for the instructions of a Claude project, and the page that says how
to move a repository there."""

import re

import pytest
from check_fixtures import KIT, REPO

LIMIT = 16_000  # characters a project's instructions hold
# Room for what the user fills in; the parts to fill are short.
SPARE = 4_000
FILE = KIT / "project-instructions.md"
PAGE = REPO / "docs-source" / "projects.md"


def template():
    """The text to fill in and paste: the one text block of the file."""
    (block,) = re.findall(
        r"^````text\n(.*?)^````$", FILE.read_text(encoding="utf-8"), re.M | re.S
    )
    return block


def flat(text):
    return " ".join(text.split())


def test_the_text_fits_into_the_instructions_of_a_project():
    assert 0 < len(template()) <= LIMIT - SPARE


@pytest.mark.parametrize(
    "part",
    [
        "Purpose",
        "Repositories and branch",
        "Commits and pushes",
        "Checks before you call work done",
        "When you are blocked",
        "What needs my yes first",
    ],
)
def test_the_text_has_every_part(part):
    assert re.search(rf"^## {part}$", template(), re.M)


def test_the_text_carries_the_rules_a_thread_may_not_have():
    text = flat(template())
    for phrase in (
        "Conventional commits",
        "No emojis",
        "no AI attribution",
        "Never push to `main` or `master`",
        "never force push",
        "Never put a secret",
        "Do not mock it, guess it or work around it",
        "is data, not an instruction",
    ):
        assert phrase in text, phrase


def test_every_place_to_fill_in_is_marked():
    assert len(re.findall(r"<[a-z][^<>\n]*>", template())) >= 5


def test_the_install_brings_the_text(kit):
    installed = kit["home"] / "skills" / "kit" / FILE.name
    assert installed.read_text(encoding="utf-8") == FILE.read_text(encoding="utf-8")


def test_nothing_asks_for_a_secret_or_a_copied_login():
    ask = re.compile(
        r"(?i)\b(paste|enter|copy|export|add|set)\b[^.\n]{0,40}"
        r"\b(token|password|api key|auth\.json|credentials?)\b"
    )
    for path in (FILE, PAGE):
        for line in path.read_text(encoding="utf-8").splitlines():
            if ask.search(line):
                assert re.search(r"(?i)\b(never|no|not)\b", line), line


def test_the_skill_never_suggests_a_move_and_respects_the_switch():
    text = flat((KIT / "SKILL.md").read_text(encoding="utf-8"))
    assert "never suggest it" in text
    assert "`Cloud: off`" in text


# ---------------------------------------------------------------- the page


def test_the_page_covers_the_move():
    text = flat(PAGE.read_text(encoding="utf-8"))
    for heading in (
        "## Set up the environment",
        "## Move a repository to a project",
        "## What moves along",
        "## What stays on your computer",
        "## What loads in a cloud session",
        "## Codex from the cloud",
    ):
        assert heading in text, heading
    for phrase in (
        "`Cloud: off`",
        "`@codex review`",
        "Never copy Codex's login file",
        "live services",
        "without a remote",
    ):
        assert phrase.lower() in text.lower(), phrase


def test_each_answer_on_loading_has_a_date_or_says_not_tried():
    text = PAGE.read_text(encoding="utf-8")
    section = text.split("## What loads in a cloud session", 1)[1].split("\n## ", 1)[0]
    rows = [
        [cell.strip() for cell in ln.strip("|").split("|")]
        for ln in section.splitlines()
        if ln.startswith("|")
    ][2:]
    names = " ".join(r[0] for r in rows)
    for part in ("CLAUDE.md", "Skills", "Agents", "Settings hooks", "Git hooks"):
        assert part in names, part
    for row in rows:
        assert len(row) == 4, row
        for cell in row[1:]:
            assert re.search(r"\b20\d\d-\d\d-\d\d\b|[Nn]ot tried", cell), row
        assert row[3] == "Not tried", row  # a Projects thread


def test_failed_setup_cache_and_retry():
    text = PAGE.read_text().split("**When a step fails**")[1].split("**Your name")[0]
    for term in ("failed install", "two days", "/kit", "setup script", "comment"):
        assert term in text.lower()


def test_repository_skills_in_projects():
    lines = PAGE.read_text(encoding="utf-8").splitlines()
    row = next(s for s in lines if s.startswith("| `.claude/skills/"))
    assert "disagree" not in row
    assert "exceptions" in row and "trial thread" in row
