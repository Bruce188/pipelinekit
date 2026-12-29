"""Issue and coverage declarations must be visible to a reader."""

from pathlib import Path

import pytest
from parser_cases import (
    closed_by,
    coverage_lines,
    partial_issues,
    partial_problem,
    wanted,
)


def test_attributes():
    body = 'text <a title="Part of #1">x</a>\n\nCovers: one'
    assert wanted("feat/1-thing", body) == ([1], {}, None)
    assert not closed_by('text <img alt="Closes #4">')


def test_inline_markup():
    for wrapper in (
        '<a title="{}">',
        "<?x {} ?>",
        "<!X {}>",
        "<![CDATA[{}]]>",
    ):
        body = "text " + wrapper.format("Closes #1") + " Closes #2"
        assert not closed_by(body)
        assert "HTML" in partial_problem(body)
    for wrapper in (
        "<!-- {} -->",
        '[label](a(b) "{}")',
        "[label](<{}>)",
    ):
        assert closed_by("text " + wrapper.format("Closes #1") + " Closes #2") == {2}
    assert closed_by("text <a>Closes #3</a>") == {3}


def test_ordered_continuation():
    assert not partial_issues("`a\nPart of #1\n2) x\nend`")


def test_interruptions():
    for marker in ("1)", "1.", "-", "*", "+"):
        body = f"`a\nPart of #1\n{marker} x\nend`"
        assert not partial_issues(body)
        assert "unclosed code span" in partial_problem(body)
    for marker in ("2)", "10.", "    "):
        assert not partial_issues(f"``a\nPart of #1\n{marker} x\nend``")


def test_disputed_definition():
    body = "[a]: b\n2) > Part of #2"
    assert not partial_issues(body)
    assert "line 2" in partial_problem(body)
    assert list(coverage_lines("[a]: b\n2) ```\n\n  Covers: x"))[0][3]
    assert list(coverage_lines("[a]: b\n2) ```\n\n   Covers: x"))[0][3]


def test_reference_titles():
    for body in ('[a]: b "Part of #2"', '[a]: b\n  "Part of #2"', "[a]: <Part of #2>"):
        assert not partial_issues(body)
    assert not partial_issues("[a]: b\nPart of #2")
    assert "link definition" in partial_problem("[a]: b\nPart of #2")


@pytest.mark.parametrize("opening,closing", [("`a", "`"), ('<a title="', '">')])
def test_hidden_coverage(opening, closing):
    rows = list(coverage_lines(f"Covers: {opening}\nCovers: x{closing}"))
    assert len(rows) == 2 and "hidden" in rows[1][3]


def test_multiline_titles():
    for body in (
        '[a]: url "title\nPart of #2\nend"',
        '[x](url "title\nPart of #2\nend")',
    ):
        assert not partial_issues(body)


def test_disputed_paragraph():
    body = "-\t[a]: b\nx ``a\nCloses #37\n10. x\nb``"
    assert not closed_by(body)
    assert not partial_issues('- ```\na\n  <a title="\nPart of #37\n">')


@pytest.mark.parametrize(
    "doc", ["claude/skills/ship/SKILL.md", "docs-source/shipping.md"]
)
def test_final_look(doc):
    text = (Path(__file__).resolve().parents[4] / doc).read_text()
    sentence = next(s for s in text.split(". ") if "final check stops" in s)
    for term in ("unticked", "judge record", "release title", "needs-owner"):
        assert term in sentence
    assert "Only changes after" in text


def test_exact_checklist_markdown():
    from ship_checks import checklist_items

    assert checklist_items("- [ ] [one](target)") == [("[one](target)", True)]


@pytest.mark.parametrize(
    "body",
    [
        "![Part of #1](image.png)",
        "![Part of #1][image]\n\n[image]: url",
        "[link][Part of #1]\n\n[Part of #1]: b",
        "[a\nPart of #1]: b",
    ],
)
def test_hidden_labels(body):
    assert not partial_issues(body)


def test_visible_labels():
    assert partial_issues("[Part of #1](url)") == [1]
    assert not partial_issues("[text][Part of #1]")
    assert "bracket" in partial_problem("[text][Part of #1]")
    assert partial_issues(r"\![Part of #1](url)") == [1]
