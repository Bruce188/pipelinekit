"""Synthetic pairs from gh api -X POST markdown, GFM in Bruce188/pipelinekit."""

import json
from pathlib import Path

import pytest
from test_ship_links import TEAM, onto, passed, release

PAIRS = json.loads(Path(__file__).with_name("places.json").read_text())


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
        body=body,
        bodyHTML=PAIRS[body].replace(
            "github.com/Bruce188/pipelinekit/", "github.com/o/r/"
        ),
    )
    sb.state(pr=pr, release_prs=[release()])
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "left margin" in done.stdout + done.stderr
    assert not sb.edits() and not sb.calls("pr merge")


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
        ):
            for key in ("Closes #4", "Part of #1", "Covers: one"):
                body = f"{place.format(key)}\n\n{hidden}\n\n{key}"
                found, error = declarations(body, PAIRS[body], "Bruce188/pipelinekit")
                if error:
                    continue
                assert place == "{}", body
                assert found.closed_by() == ({4} if key == "Closes #4" else set())
                assert found.parts == ([1] if key == "Part of #1" else [])
                assert list(found.covered_names([])) == (
                    ["one"] if key == "Covers: one" else []
                )
