"""Synthetic GFM pairs recorded with gh api -X POST markdown in Bruce188/pipelinekit."""

import json
from pathlib import Path

import pytest
from test_ship_links import TEAM, linked, release

PAIRS = json.loads(Path(__file__).with_name("renderings.json").read_text())


@pytest.mark.parametrize("body", [b for b in PAIRS if "<!-- note" in b])
def test_open_comment(sb, body):
    check_stop(sb, body)


@pytest.mark.parametrize("body", [b for b in PAIRS if b.startswith('<div title="')])
def test_multiline_attribute(sb, body):
    check_stop(sb, body)


@pytest.mark.parametrize(
    "body", ["# Closes #4", "Closes #4\n===", "> Closes #4", "<br>\nCloses #4"]
)
def test_visible_dropped(sb, body):
    check_stop(sb, body)


def check_stop(sb, body):
    state, why = linked(
        sb, {"body": body, "bodyHTML": PAIRS[body]}, base=TEAM, release_prs=[release()]
    )
    assert state == "fail" and "line " in why and "own line between blank lines" in why
