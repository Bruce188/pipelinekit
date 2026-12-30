"""Review holds that arrive while the REST merge takes its lock."""

import sys

import pytest
from ship_fixtures import last_line


@pytest.mark.parametrize(
    ("when", "change", "reason"),
    [
        (
            "POST git/commits",
            's["reviews"] = [{"state":"CHANGES_REQUESTED","user":{"login":"you"}}]',
            "requested changes",
        ),
        (
            "POST git/commits",
            's["pulls"]["7"]["labels"] = [{"name":"needs-owner"}]',
            "needs-owner",
        ),
        (
            "POST git/commits",
            's["pulls"]["7"]["title"] = "chore: release v2.0.0"',
            "title changed",
        ),
        (
            "GET pulls",
            's["pulls"]["7"]["title"] = "chore: release v2.0.0"',
            "title changed",
        ),
    ],
)
def test_review_hold_stops_merge(cloud, when, change, reason):
    cloud.ready()
    script = (
        "import json, sys\np = sys.argv[1]\ns = json.load(open(p))\n"
        f"{change}\n"
        "json.dump(s, open(p, 'w'))"
    )
    run = [sys.executable, "-c", script, str(cloud.fake / "state.json")]
    cloud.add(
        seen={}, hooks=[{"at": when, "n": 2 if when == "GET pulls" else 1, "run": run}]
    )
    done = cloud.merge(code=3)
    assert reason in last_line(done)
    assert cloud.merges() == []
