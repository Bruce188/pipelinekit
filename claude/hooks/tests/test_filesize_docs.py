"""The docs and the CLAUDE.md template agree with the file size check
(claude/hooks/filesize.py)."""

from __future__ import annotations

from test_filesize import REPO, filesize

# ---------------------------------------------------------------- docs


def test_the_docs_name_the_limit_and_every_default_pattern():
    docs = (REPO / "docs-source" / "file-size.md").read_text()
    assert "1,500 lines" in docs and "50,000 bytes" in docs
    missing = [p for p in filesize.DEFAULT_EXEMPT if f"`{p}`" not in docs]
    assert not missing, f"default exemptions missing from file-size.md: {missing}"
    assert "`pre-merge-commit`" in docs
    assert f"`{filesize.EXEMPT_FILE}`" in docs


def test_the_upgrade_page_notes_the_file_size_refusal():
    note = upgrade_note()
    for words in (
        "refuses a commit",
        "1,500 lines or 50,000 bytes",
        "already over the limit only warns while it does not grow",
        "`.file-size-exempt`",
        "file-size.html",
        "`pre-merge-commit`",
    ):
        assert words in note, words


CATEGORIES = (
    "generated, vendored, lock and data files, and the project and designer "
    "files an IDE writes"
)
NOT_CHECKED = (
    "`git rebase`",
    "`git cherry-pick`",
    "`git revert`",
    "`git am`",
    "`git stash`",
)


def upgrade_note() -> str:
    page = (REPO / "docs-source" / "upgrading.md").read_text()
    note = page[page.index("## File size limit") :]
    return note[: note.index("\n## ")]


def test_the_docs_name_the_commands_that_are_not_checked():
    for text in ((REPO / "docs-source" / "file-size.md").read_text(), upgrade_note()):
        missing = [c for c in NOT_CHECKED if c not in text]
        assert not missing, missing


def test_the_exempt_kinds_have_one_name_everywhere():
    for text in (
        (REPO / "docs-source" / "file-size.md").read_text(),
        (REPO / "docs-source" / "components.md").read_text(),
        upgrade_note(),
        filesize.__doc__,
    ):
        assert CATEGORIES in " ".join(text.split())


# ---------------------------------------------------------------- CLAUDE.md template


def test_the_claude_md_template_states_the_limit():
    text = (REPO / "claude" / "CLAUDE.md.template").read_text()
    assert "at most 1,500 lines and 50,000 bytes" in text
    assert "New code that would take a file past that goes in a new file" in text
    assert "2,000 lines" not in text


def test_the_warning_and_the_template_agree_on_splitting():
    template = (REPO / "claude" / "CLAUDE.md.template").read_text()
    assert "do not split an existing longer file unless asked" in template
    assert "split this one only when asked" in filesize.ALREADY_OVER
    assert "when you next work on it" not in filesize.ALREADY_OVER
