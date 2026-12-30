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
    for message in (run.last, sb.run("status").last):
        assert "push" not in message.split("Next: ")[1]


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


@pytest.mark.parametrize("state", ["OPEN", "MERGED"])
def test_status_only_needs_finish_for_a_published_build(sb, state):
    done_build(sb)
    pushed_with_pr(sb)
    fake_gh(sb, prs=[dict(pr(7, state), headRefOid=sb.head())])
    if state == "MERGED":
        sb.git("update-ref", "-d", f"refs/remotes/origin/{BRANCH}")
    assert sb.run("status").last.endswith(
        "Next: loop.py finish, then the acceptance test."
    )


def test_pushed_branch_with_gh_down(sb):
    done_build(sb)
    pushed_with_pr(sb)
    fake_gh(sb, fail=True)
    for command in ("status", "finish"):
        run = sb.run(command)
        assert "Next: fix gh (gh auth status)" in run.last, run
        assert "push" not in run.last.split("Next: ")[1]


def test_checkout_names_untracked_collision(sb):
    done_build(sb)
    sb.git("checkout", "main")
    sb.write("app.py", "mine")
    for command in ("status", "round", "finish"):
        run = sb.run(command, "--kind", "build")
        assert "move app.py aside" in run.last.split("Next: ")[1], run
        assert run.last.index("move app.py") < run.last.index("check out")


@pytest.mark.parametrize("conflict", [True, False])
def test_checkout_when_stash_would_fail(sb, conflict):
    done_build(sb)
    sb.git("checkout", "main")
    sb.write("app.py", "mine")
    if conflict:
        sb.commit()
        sb.git("merge", BRANCH, check=False)
        assert sb.git("ls-files", "-u")
        first = "resolve"
    else:
        sb.git("add", "-N", "app.py")
        first = "git restore --staged"
    run = sb.run("finish")
    assert f"Next: {first}" in run.last and "git stash" not in run.last
    if not conflict:
        sb.git("restore", "--staged", "--", "app.py")
        assert "move app.py aside" in sb.run("finish").last


def test_restore_lost_branch_from_merged_pull_request(sb):
    done_build(sb)
    fake_gh(sb, prs=[pr(7, "MERGED")])
    sb.set_state(commit="a" * 40)
    sb.git("checkout", "main")
    sb.git("branch", "-D", BRANCH)
    for command in ("status", "finish"):
        next_step = sb.run(command).last.split("Next: ")[1]
        assert "pull request #7" in next_step and "push" not in next_step


@pytest.mark.parametrize("missing", [True, False])
def test_stack_recovery_names_remote_before_update(sb, missing):
    from test_loop_stack import build_stack

    path = build_stack(sb)
    if missing:
        sb.git("push", "origin", "feat/11-a")
        sb.git("remote", "add", "other", sb.git("remote", "get-url", "origin"))
        sb.git("fetch", "other")
        sb.git("branch", "-D", "feat/11-a")
    else:
        sb.git("push", "origin", "feat/12-b")
        sb.git("reset", "--hard", "main")
    run = sb.run("start", "build", "--stack", path)
    assert run.code == 2, run
    if missing:
        assert "git branch --track feat/11-a origin/feat/11-a" in run.last
        sb.git("branch", "--track", "feat/11-a", "origin/feat/11-a")
    else:
        assert run.last.index("git merge origin/feat/12-b") < run.last.index(
            "ship_stack.py update"
        )
        sb.git("merge", "origin/feat/12-b")
    assert sb.run("start", "build", "--stack", path).code == 0


@pytest.mark.parametrize("parent", [True, False])
def test_manual_filing_when_gh_cannot_help(sb, parent):
    if parent:
        done_build(sb)
        sb.git("remote", "set-url", "origin", "https://example.org/o/r")
        folder = sb.loopdir()
    else:
        sb.git("checkout", "-b", "sample")
        sb.start_plan("sample")
        folder = sb.loopdir("plan", "sample")
    (folder / "questions.md").write_text("Q: export?\n")
    run = sb.run("leftovers", "--file")
    assert run.code == 3 and "Next: file each by hand and record it" in run.last, run
    assert "fix gh" not in run.last
