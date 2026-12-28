"""Branch warnings on build stops and the checks that block finish and abandon."""

import json

import pytest
from loop_fixtures import BRANCH, nine, play
from test_loop_issues import creates, done_build, fake_gh, gh_calls, pr, pushed_with_pr


@pytest.mark.parametrize(
    "outcome", ["done", "accepted", "budget", "blocked", "spent", "stalled"]
)
def test_stop_and_status_name_missing_pr_without_changing_the_outcome(sb, outcome):
    done_build(sb)
    sb.set_state(outcome=outcome)
    pushed_with_pr(sb)
    (sb.bin / "gh.prs").write_text("[]")
    before = sb.state()
    run = sb.run("status")
    assert run.code == 0 and f"branch {BRANCH}: no pull request" in run.last, run
    assert len(gh_calls(sb)) == 1
    assert json.loads(sb.run("status", "--json").out)["outcome"] == outcome
    assert len(gh_calls(sb)) == 1
    assert sb.state() == before


def test_stalled_round_names_unpushed_commits(sb):
    run = play(sb, "build", 4, [9, 9, 9])
    assert run.code == 3 and f"branch {BRANCH}: not pushed" in run.last, run


def test_stop_and_abandon_check_every_branch_even_with_an_unfiled_item(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    sb.git("branch", "fix/2-y")
    sb.set_state(
        stack={
            "base": "main",
            "prs": [
                {"branch": "fix/2-y", "pr": 8, "issue": 2},
                {"branch": BRANCH, "pr": 7, "issue": 1},
            ],
        }
    )
    pushed_with_pr(sb)
    (sb.bin / "gh.prs").write_text("[]")
    abandon = sb.run("abandon", "--note", "stop")
    assert abandon.code == 3 and "open item" in abandon.out, abandon
    accepted = sb.run("accept", "--note", "ok")
    assert accepted.code == 0, accepted
    for text in (abandon.out, accepted.last):
        assert f"branch {BRANCH}: no pull request #7" in text
        assert "branch fix/2-y: not pushed" in text


@pytest.mark.parametrize("deleted", [False, True])
def test_merged_pr_does_not_cover_new_local_commits(sb, deleted):
    done_build(sb)
    sb.git("push", "-q", "-u", "origin", BRANCH)
    fake_gh(sb, prs=[dict(pr(3, "MERGED"), headRefOid=sb.head())])
    if deleted:
        sb.git("update-ref", "-d", f"refs/remotes/origin/{BRANCH}")
    assert sb.run("finish").code == 0
    sb.change("app.py", 5, tag="more")
    run = sb.run("finish")
    assert run.code == 3 and f"branch {BRANCH}: 1 commit not pushed" in run.out, run
    assert "finished" not in sb.state()


@pytest.mark.parametrize(
    "url", ["git@github-work:o/r", "ssh://git@github-work/o/r.git"]
)
def test_alias_targets_the_named_repo_and_owner_for_filing_and_checks(sb, url):
    done_build(sb)
    pushed_with_pr(sb)
    sb.git("remote", "set-url", "origin", url)
    (sb.loopdir() / "questions.md").write_text("Q: export?\n")
    run = sb.run("leftovers", "--file")
    assert run.code == 0, run
    assert "--assignee=o" in creates(sb)[0]
    run = sb.run("status")
    assert "pull request #7 is missing follow-ups #100" in run.last, run
    fake_gh(sb, prs=[pr(7, body="#100")])
    run = sb.run("finish")
    assert run.code == 3 and "not assigned" in run.out, run
    (sb.bin / "gh.assignees").write_text("O")
    assert sb.run("finish").code == 0
    assert all(c[-2:] == ["--repo", "o/r"] for c in gh_calls(sb))
