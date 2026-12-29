"""Private text cut over prefixed lines, Windows paths, addresses with letters
outside ASCII, and home folders in a diff. Made-up names only."""

import json

import pytest
from records_fixtures import Two

LOGIN = "jan.kwist"


@pytest.fixture
def two(tmp_path):
    found = Two(tmp_path)
    found.cloud.commit()
    found.home.git("pull", "-q")
    found.cloud.judged()
    return found


def test_the_login_in_the_base_ref_and_the_plan_name(two):
    two.cloud.env["LOGNAME"] = LOGIN
    name = f"3-{LOGIN}-plan"
    two.cloud.judged(
        base_ref=f"refs/remotes/{LOGIN}/main",
        plan_loop={"name": name, "sha256": "c" * 64},
    )
    two.cloud.tested()
    two.export()
    files = two.files()
    assert "kwist" not in "".join(files.values())
    state = json.loads(files["state.json"])
    # Both stay in a form that loop.py reads.
    assert state["base_ref"] == "refs/remotes/origin/main"
    assert state["plan_loop"]["name"] == "plan"
    two.bring()
    assert two.home.loop("status").returncode == 0
    two.export()  # the record on the remote is the same work
    assert "nothing" in two.bring().stdout.lower()


def test_a_public_base_ref_and_plan_name_stay(two):
    plan = {"name": "3-thing", "sha256": "c" * 64}
    two.cloud.judged(base_ref="refs/remotes/upstream/main", plan_loop=plan)
    two.export()
    state = json.loads(two.files()["state.json"])
    assert state["base_ref"] == "refs/remotes/upstream/main"
    assert state["plan_loop"] == plan
