"""Review holds that arrive while the REST merge takes its lock."""

import sys

import pytest
from ship_fixtures import last_line


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            's["reviews"] = [{"state":"CHANGES_REQUESTED","user":{"login":"you"}}]',
            "requested changes",
        ),
        ('s["pulls"]["7"]["labels"] = [{"name":"needs-owner"}]', "needs-owner"),
        ('s["pulls"]["7"]["title"] = "chore: release v2.0.0"', "title changed"),
    ],
)
def test_review_hold_during_lock_stops_merge(cloud, change, reason):
    cloud.ready()
    script = (
        "import json, sys\np = sys.argv[1]\ns = json.load(open(p))\n"
        f"{change}\n"
        "json.dump(s, open(p, 'w'))"
    )
    run = [sys.executable, "-c", script, str(cloud.fake / "state.json")]
    cloud.add(hooks=[{"at": "POST git/commits", "run": run}])
    done = cloud.merge(code=3)
    assert reason in last_line(done)
    assert cloud.merges() == []
