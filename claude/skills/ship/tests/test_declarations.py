"""Ambiguous declarations must stop every gate that reads them."""

import pytest
from parser_cases import closed_by, covered_names, partial_issues, partial_problem

CASES = {
    "open": '[r]: ( "{}"',
    "target": '[r]: u( "{}"',
    "tight": "[r]:( '{}'",
    "spread": '[r\ns]:\nu(\n"{}"',
    "footnote": "[^1]: {}",
    "continuation": "[^1]: note\n\n  {}",
    "table": '- a|b\n -|-\n[r]: u "{}"',
    "nested_table": '- a|b\n  -|-\n[r]: u "{}"',
    "overflow": "a|b\n-|-\nx|y|{}",
    "repeat": "[^1]: first\n\n[^1]: {}",
    "list": "- [^1]: {}",
    **{
        tag: f"text <{tag}>{{}}</{tag.split()[0]}>"
        for tag in ["style", "script", "title", "textarea", "template", "svg", "iframe"]
        + ["span hidden"]
    },
}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("key", ["Part of #1", "Closes #4", "Covers: one"])
def test_uncertain(case, key):
    body = CASES[case].format(key)
    assert not partial_issues(body)
    assert not closed_by(body)
    assert not list(covered_names(body, []))
    problem = partial_problem(body)
    assert f"line {body.count(chr(10)) + 1} (" in problem
    assert "own line between blank lines" in problem


def test_footnote_exit():
    assert partial_issues("[^1]: note\n\nPart of #1") == [1]


@pytest.mark.parametrize(
    "opening", ["m<iframe>$", "<iframe", "c <svg>alt=", "+%alt=O<style>("]
)
def test_open_element(opening):
    body = opening + "\n\nCovers: alpha"
    assert not list(covered_names(body, []))
    assert "line 3" in partial_problem(body)


def test_no_declaration():
    assert not partial_problem("[^1]: note\n\n  text\n\nunknown <tag>")


def test_release_carry(monkeypatch):
    import ship_links
    from test_ship_links import fake_repo

    other = {"number": 2, "body": "Closes #1\n[^1]: note"}
    monkeypatch.setattr(ship_links, "release_pr", lambda *_: (other, ""))
    assert "line 1" in ship_links.carry(fake_repo(), "release", "main", [1])[0]


@pytest.mark.parametrize("case", ["open", "footnote", "nested_table", "overflow"])
def test_partial_cannot_narrow_acceptance(sb, case):
    from test_ship_accept import record_pass

    body = CASES[case].format("Part of #1") + "\n\nCovers: one"
    sb.state(
        pr=sb.pr(body=body, closingIssuesReferences=[]),
        bodies={"1": "- [ ] one\n- [ ] two\n- [ ] three"},
    )
    result = record_pass(sb)
    assert result.returncode == 1
    assert "own line between blank lines" in result.stderr


@pytest.mark.parametrize(
    "context", ["x\x01", "x\ttext", "<span hidden>\n\n", "[a](u", "text\n | - | - |"]
)
def test_whole_block(context):
    body = context + "\nPart of #1"
    assert not partial_issues(body)
    assert partial_problem(body)


def test_presentation():
    for text in (
        "now **Part of #1**.",
        "- Part of #1",
        "<b>Part of #1</b>",
        "[Part of #1](url)",
        "Part of #1 <!-- note -->",
    ):
        assert partial_issues(text) == [1]


@pytest.mark.parametrize("delimiter", [":-", "-:", ":--:"])
def test_one_column(delimiter):
    body = f"header\n{delimiter}\nx|Closes #1"
    assert not closed_by(body)
    assert "table delimiter" in partial_problem(body)


def test_bold_coverage_problem():
    assert "line 1" in partial_problem("__Covers:__ one\n[x]")


def test_code_does_not_open_html():
    assert partial_issues("[x] `<style>`\n\nPart of #1") == [1]


def test_extra_parenthesis():
    assert "link" in partial_problem("[Part of #1](url))")


def test_undecided_coverage_reports_the_line():
    errors = []
    assert not list(covered_names('[r]: ( "Covers: one"', [], errors))
    assert "line 1" in errors[0] and "link definition" in errors[0]
