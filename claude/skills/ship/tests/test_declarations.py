"""Ambiguous declarations must stop every gate that reads them."""

import pytest
from ship_checks import covered_names
from ship_links import closed_by, partial_issues, partial_problem

CASES = {
    "open": '[r]: ( "{}"',
    "target": '[r]: u( "{}"',
    "tight": "[r]:( '{}'",
    "spread": '[r\ns]:\nu(\n"{}"',
    "footnote": "[^1]: {}",
    "continuation": "[^1]: note\n\n  {}",
    "table": '- a|b\n -|-\n[r]: u "{}"',
    "overflow": "a|b\n-|-\nx|y|{}",
    "repeat": "[^1]: first\n\n[^1]: {}",
    "list": "- [^1]: {}",
    **{
        tag: f"text <{tag}>{{}}</{tag.split()[0]}>"
        for tag in "style script title textarea template svg iframe".split()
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
