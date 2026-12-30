"""Synthetic pairs from gh api -X POST markdown, GFM in Bruce188/pipelinekit."""

import json
from pathlib import Path

import pytest
from test_ship_links import TEAM, onto, passed, release

PAIRS = {}
for filename in ("twins.json", "places.json"):
    PAIRS.update(json.loads(Path(__file__).with_name(filename).read_text()))


@pytest.mark.parametrize(
    "body",
    [
        b
        for b in PAIRS
        if "\n\n- <!-- note" in b and b.startswith((">", "#", "<br>", "a|"))
    ],
)
def test_merge_rejects_twins(sb, body):
    base = onto(sb, TEAM, {})
    sb.state(pr=sb.pr(**base, body="Closes #1\nCloses #4"), release_prs=[release()])
    passed(sb, TEAM)
    pr = sb.pr(
        **base,
        isDraft=False,
        mergeStateStatus="CLEAN",
        **fixture_pr(body),
    )
    sb.state(pr=pr, release_prs=[release()])
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1, done.stdout + done.stderr
    message = done.stdout + done.stderr
    declaration = body.splitlines()[-1].split(",")[0]
    assert "Not merged: linked:" in message and "left margin" in message
    assert declaration in message and "Remove any hidden copies" in message
    assert not sb.edits() and not sb.calls("pr merge")
    from ship_links import declarations

    assert not declarations(declaration, PAIRS[declaration], "Bruce188/pipelinekit")[1]


def test_visible_and_hidden_places():
    from ship_links import declarations

    for place in (
        "> {}",
        "# {}",
        "<br>\n{}",
        "a|b\n-|-\n{}|x",
        "> [!NOTE]\n> {}",
        "{}",
    ):
        for hidden in (
            "- <!-- note",
            "> <!-- note",
            "<div>\n<!-- note",
            '<div title="',
            "<!-- note",
        ):
            for key in ("Closes #4", "Part of #1", "Covers: one"):
                body = f"{place.format(key)}\n\n{hidden}\n\n{key}"
                closed = hidden == "<!-- note"
                if closed:
                    body += "\n-->"
                found, error = declarations(body, PAIRS[body], "Bruce188/pipelinekit")
                if error:
                    assert place != "{}" or not closed, body
                    continue
                assert place == "{}", body
                assert found.closed_by() == ({4} if key == "Closes #4" else set())
                assert found.parts == ([1] if key == "Part of #1" else [])
                assert list(found.covered_names([])) == (
                    ["one"] if key == "Covers: one" else []
                )


def fixture_pr(body):
    return {
        "body": body,
        "bodyHTML": PAIRS[body].replace(
            "github.com/Bruce188/pipelinekit/", "github.com/o/r/"
        ),
    }


@pytest.mark.parametrize(
    "body",
    [
        "Closes #4",
        "Closes o/r#4",
        "Closes https://github.com/o/r/issues/4",
        "<p>Closes #4</p>\n\n- <!-- note\n\nCloses #4, #5",
    ],
)
def test_carry_visible_only(sb, body):
    from test_ship_links import merged

    merged(sb, fixture_pr(body), base=TEAM, release_prs=[release(body="Closes #1")])
    assert sb.edits() == [{"number": "12", "body": "Closes #1\n\nCloses #4\n"}]


def test_foreign_manual(sb):
    from test_ship_links import linked, merged

    pr = fixture_pr("Closes other/project#4")
    state, detail = linked(sb, pr, base=TEAM, release_prs=[release()])
    assert state == "pass" and "Closes other/project#4" in detail
    out = merged(sb, pr, base=TEAM, release_prs=[release(body="Closes #1")])
    assert "Closes other/project#4" in out and not sb.edits()


@pytest.mark.parametrize(
    "body",
    [
        "Part of https://github.com/o/r/issues/4",
        "Part of o/r#4",
        "- Part of https://github.com/o/r/issues/4\n- Covers: one",
        "- Part of #1\n- Covers: one",
        "- Closes #1\n- Covers: one",
    ],
)
def test_references_and_lists(body):
    from ship_links import declarations

    found, error = declarations(body, fixture_pr(body)["bodyHTML"], "o/r")
    assert not error, error
    if "Part of" in body:
        assert found.parts == ([4] if "o/r" in body else [1])
    else:
        assert found.closed_by() == {1}
    if "Covers" in body:
        assert list(found.covered_names([])) == ["one"]


@pytest.mark.parametrize(
    "body", [b for b in PAIRS if b.startswith("Covers: ") and "\n" not in b]
)
def test_criterion_markup(body):
    from ship_links import declarations

    found, error = declarations(body, PAIRS[body], "o/r")
    assert not error, error
    assert list(found.covered_names([body[8:]])) == [body[8:]]


def test_distinct_criteria(sb):
    from test_ship_accept import part, record_pass

    part(sb, "Covers: one", "- [ ] one\n- [ ] **one**")
    assert "distinct wording" in record_pass(sb).stderr
    part(sb, "Covers: one", "- [ ] one\n- [ ] two")
    assert record_pass(sb).returncode == 0


@pytest.mark.parametrize(
    ("body", "fix", "fixed"),
    [
        ("<div>Closes #4</div>", "left margin", "Closes #4"),
        ("Text[^1]\n\n[^1]: Closes #4", "left margin", "Closes #4"),
        ("<details><summary>Closes #4</summary></details>", "left margin", "Closes #4"),
        ("Closes #4\n\n- <!-- note\n\nCloses #4", "close the comment", "Closes #4"),
        ("Closes https://github.com/o/r/issues/abc", "Closes #N", "Closes #4"),
    ],
)
def test_repair(body, fix, fixed):
    from ship_links import declarations

    assert fix in declarations(body, PAIRS[body], "Bruce188/pipelinekit")[1]
    assert not declarations(fixed, PAIRS[fixed], "Bruce188/pipelinekit")[1]


def test_response_repairs():
    from ship_links import declarations

    # Simulate missing, truncated and inconsistent responses using recorded HTML.
    body = "Closes #4"
    for html, fix in [(None, "again"), (PAIRS[body][:-4], "Remove the raw HTML")]:
        assert fix in declarations(body, html, "Bruce188/pipelinekit")[1]
        assert not declarations(body, PAIRS[body], "Bruce188/pipelinekit")[1]
    error = declarations("Covers: x < 1", PAIRS["Covers: x > 1"], "o/r")[1]
    assert "plain words" in error and "x > 1" not in error
    assert not declarations("Covers: one", PAIRS["Covers: one"], "o/r")[1]
    error = declarations("unrelated", PAIRS[body], "Bruce188/pipelinekit")[1]
    assert "line 1" not in error and "issue-link" not in error


def test_ordinary_ancestors_and_inert_copies():
    from ship_links import declarations

    for body in (
        "<div>\n\nCloses #4\n\n</div>",
        "<details>\n\nCloses #4\n\n</details>",
        "Closes #4\n\n`Closes #4`\n\n<!-- Closes #4 -->",
    ):
        found, error = declarations(body, PAIRS[body], "Bruce188/pipelinekit")
        assert not error and found.closed_by() == {4}


@pytest.mark.parametrize(
    "body", [b for b in PAIRS if b.startswith("Part of #1\nCovers: one\n\n")]
)
def test_inert_coverage_copy(body):
    from ship_links import declarations

    found, error = declarations(body, PAIRS[body], "Bruce188/pipelinekit")
    assert not error
    errors = []
    assert list(found.covered_names(["one"], errors)) == ["one"]
    assert not errors
