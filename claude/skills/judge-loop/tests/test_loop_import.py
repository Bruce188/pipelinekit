"""A loop imported from another machine, and gh without its GraphQL API."""

import json

import loop_import
import pytest
from loop_fixtures import loop

SAID = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions"
STAMP = {
    "account": "me",
    "made_in": "a cloud session",
    "exported_at": "2026-01-02T03:04:05Z",
    "commit": "a" * 40,
    "record": "b" * 40,
    "at": "2026-01-02T03:05:05Z",
}


def test_status_names_where_an_imported_loop_came_from(sb):
    sb.start_build()
    assert json.loads(sb.run("status", "--json").out)["imported"] == {}
    sb.set_state(imported=STAMP)
    assert (
        "Imported: made in a cloud session, exported by me at 2026-01-02T03:04:05Z "
        "for aaaaaaa (record bbbbbbb), imported at 2026-01-02T03:05:05Z"
    ) in sb.run("status").lines
    assert json.loads(sb.run("status", "--json").out)["imported"] == STAMP


@pytest.mark.parametrize(
    "stamp", [[], {}, {**STAMP, "at": 1}, {**STAMP, "more": "x"}, "me"]
)
def test_a_stamp_that_is_none_is_not_a_readable_state(sb, stamp):
    sb.start_build()
    sb.set_state(imported=stamp)
    run = sb.run("status")
    assert run.code == 2
    assert "is not a readable loop state" in run.last


def rest_gh(sb, answers):
    """A gh that is refused GraphQL and answers `gh api <path>`."""
    path = sb.bin / "gh"
    path.write_text(
        "#!/usr/bin/env python3\nimport json, sys\n"
        f"answers = json.loads({json.dumps(json.dumps(answers))})\n"
        "if sys.argv[1] != 'api':\n"
        f"    sys.exit({SAID!r})\n"
        "found = answers.get(sys.argv[2].split('&per_page')[0])\n"
        "print(json.dumps(found)) if found is not None else "
        "sys.exit('gh: Not Found (HTTP 404)')\n"
    )
    path.chmod(0o755)
    sb.gh = str(path)


@pytest.fixture
def cloud(sb, monkeypatch):
    monkeypatch.setitem(loop_import.rest().SEEN, "refused", False)
    return sb


def test_the_base_of_the_pull_request_is_read_over_rest(cloud):
    cloud.git("checkout", "-q", "-b", "develop", "main")
    cloud.commit("chore: develop")
    cloud.git("push", "-q", "origin", "develop")
    cloud.git("checkout", "-q", "feat/1-x")
    head = {"ref": "feat/1-x", "sha": "a" * 40, "repo": {"full_name": "o/r"}}
    pull = {
        "number": 7,
        "state": "open",
        "head": head,
        "base": {"ref": "develop", "repo": {"full_name": "o/r"}},
    }
    repo = "repos/{owner}/{repo}"
    rest_gh(
        cloud,
        {
            f"{repo}/pulls?state=all&head={{owner}}%3Afeat%2F1-x": [pull],
            f"{repo}/pulls/7": pull,
        },
    )
    cloud.change()
    run = cloud.run("start", "build")
    assert run.code == 0, run
    assert cloud.state()["base"] == "develop"


def test_gh_failing_for_another_reason_is_not_read_again(cloud):
    cloud.fake_gh(code=1, err="HTTP 401: Bad credentials")
    found = loop.loop_state.Ctx()
    from loop_issues import gh_json

    data, why = gh_json(found, ["issue", "view", "3", "--json", "number"])
    assert data is None
    assert "401" in why


def test_an_issue_is_read_over_rest(cloud):
    from loop_issues import gh_json

    rest_gh(cloud, {"repos/{owner}/{repo}/issues/3": {"number": 3, "labels": []}})
    ctx = loop.loop_state.Ctx()
    assert gh_json(ctx, ["issue", "view", "3", "--json", "number"]) == (
        {"number": 3},
        "",
    )
    data, why = gh_json(ctx, ["issue", "view", "4", "--json", "number"])
    assert data is None
    assert "could not resolve to an issue" in why.lower()  # as finish reads it


def test_the_helper_works_without_the_ship_skill(monkeypatch, tmp_path):
    monkeypatch.setattr(loop_import, "REST", tmp_path / "none.py")
    monkeypatch.setattr(loop_import, "_loaded", {})
    assert loop_import.over_rest(["pr", "view"], None, 5, 1, SAID) is None
