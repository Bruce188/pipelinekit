"""Synthetic GFM pairs recorded with gh api -X POST markdown in Bruce188/pipelinekit."""

import json
from pathlib import Path

import pytest
from test_ship_links import TEAM, linked, release

PAIRS = json.loads(Path(__file__).with_name("renderings.json").read_text())


@pytest.mark.parametrize("body", [b for b in PAIRS if "<!-- note" in b])
def test_open_comment(sb, body):
    check_stop(sb, body, "close the comment")


@pytest.mark.parametrize("body", [b for b in PAIRS if b.startswith('<div title="')])
def test_multiline_attribute(sb, body):
    check_stop(sb, body, "Run the command again")


@pytest.mark.parametrize(
    "body", ["# Closes #4", "Closes #4\n===", "> Closes #4", "<br>\nCloses #4"]
)
def test_visible_dropped(sb, body):
    check_stop(sb, body)


def check_stop(sb, body, fix="left margin"):
    state, why = linked(sb, {"body": body}, base=TEAM, release_prs=[release()])
    assert state == "fail" and "line " in why and fix in why


def test_count_each_copy():
    from ship_links import declarations

    body = "Closes #4\n\n- <!-- note\n\nCloses #4"
    found, error = declarations(body, PAIRS[body], "Bruce188/pipelinekit")
    assert (
        found is None
        and "Closes #4" in error
        and "line 5" not in error
        and "missing from GitHub" in error
    )


def test_recorded_visible_forms():
    from ship_links import declarations

    for body in (
        "_Closes #4_",
        "__Part of #1__",
        "[Part of #1](url)",
        "Closes https://github.com/Bruce188/pipelinekit/issues/4",
        "Covers: run `x` with [one](target) **now**",
    ):
        found, problem = declarations(body, PAIRS[body], "Bruce188/pipelinekit")
        assert not problem, problem
        if body.startswith("_Closes"):
            assert found.closed_by() == {4}
        elif "Part of" in body:
            assert found.parts == [1]
        elif body.startswith("Covers"):
            assert list(found.covered_names([])) == [body[8:]]
        else:
            assert found.closing == {("bruce188/pipelinekit", 4)}


@pytest.mark.parametrize("html", [None, "", 42, "  "])
def test_unavailable_rendering(html):
    from ship_links import declarations

    assert declarations("Note", html, "o/r")[1] == ""
    assert "line 2" in declarations("Note\n`Closes #4`", html, "o/r")[1]


def test_missing_field_and_more_pages():
    from ship_links import read_links
    from test_ship_links import fake_repo

    refs = {"nodes": [], "pageInfo": {"hasNextPage": False}}
    data = {"body": "Closes #4", "closingIssuesReferences": refs}
    for more in (False, True):
        refs["pageInfo"]["hasNextPage"] = more
        repo = fake_repo((0, json.dumps(data), ""))
        assert ("page" if more else "rendering") in read_links(repo, 7)[1]


def test_hidden_issue_never_carried():
    from ship_links import after_merge
    from test_ship_links import answering

    body = "- <!-- note\n\nCloses #4"
    data = dict(
        body=body,
        bodyHTML=PAIRS[body],
        closingIssuesReferences=dict(nodes=[], pageInfo=dict(hasNextPage=False)),
    )
    repo = answering((0, json.dumps(data), ""))
    lines = after_merge(
        repo, dict(number=7, baseRefName=TEAM, headRefName="feat/1-work")
    )
    assert "line 3" in lines[0] and lines[-1] == "  Closes #1"


def test_read_back_waits_for_rendering(monkeypatch):
    import ship_links
    from test_ship_links import answering

    monkeypatch.setattr(ship_links.time, "sleep", lambda delay: None)

    def read(html):
        return 0, json.dumps(dict(body="Closes #4", body_html=html)), ""

    repo = answering(
        (0, json.dumps([release(body="")]), ""),
        (0, "", ""),
        read("<p>old</p>"),
        read("<p>Closes #4</p>"),
    )
    assert ship_links.carry(repo, TEAM, "main", [4])[0].startswith("Added to")


def test_only_body_and_closing_issues_watched(monkeypatch):
    from types import SimpleNamespace

    import ship_links
    from ship_fixtures import ship
    from test_ship_links import fake_repo

    def snapshot(attr):
        data = dict(
            body="Closes #4",
            bodyHTML=f'<p id="{attr}">Closes #4</p>',
            closingIssuesReferences=dict(nodes=[], pageInfo=dict(hasNextPage=False)),
        )
        repo = fake_repo((0, json.dumps(data), ""))
        repo.branch, repo.head = TEAM, "abc"
        repo.issue_states, repo.pr_change, repo.merge_pr = {}, "", None
        return repo

    before, after = snapshot("old"), snapshot("new")
    monkeypatch.setattr(ship, "Repo", lambda: after)
    gates = [ship.gate("linked", "pass", ""), ship.gate("ci", "pass", "")]
    monkeypatch.setattr(ship, "evaluate", lambda *_: gates)
    _, result = ship.recheck(
        before, {"number": 7}, SimpleNamespace(allow_no_checks=False)
    )
    assert result == gates
    assert "bodyHTML" not in ship_links.links(after, 7)[0]


# Hand-written fragments below exercise malformed or modified API responses.
def test_unsafe_nesting_and_hidden_followups():
    from ship_links import declarations

    for html in ("<div hidden>Closes #4", "<div><b></div>Closes #4</b>"):
        assert "nesting" in declarations("Closes #4", html, "o/r")[1]
    found, error = declarations(
        "See #4 and #5", "<p>See <span hidden>#4</span> and #5</p>", "o/r"
    )
    assert not error and found.listed == {5}


def test_keyword_mask_and_link_title():
    from ship_links import declarations

    body = "Closes #4\nThis covers: x\n`Covers:` one"
    html = (
        '<p>Closes <a class="issue-link" href="https://github.com/o/r/issues/4">'
        "Title Closes #7</a><br>This covers: x<br><code>Covers:</code> one</p>"
    )
    found, error = declarations(body, html, "o/r")
    assert not error and found.closed_by() == {4}
