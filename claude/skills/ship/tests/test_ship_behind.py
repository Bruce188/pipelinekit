"""The up-to-date gate: a branch behind the base its pull request targets.

The next step is a rebase for a branch that is not shared and a merge, with the
reason it is shared, for a shared one; no command ship.py prints holds --force,
and ship.py itself never rebases, merges or pushes to bring a branch up to date.
"""

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import ship_behind
from ship_fixtures import check, gates, last_line, refused, ship

NEW = "feat/2-new"
REBASE = (
    "the branch is not shared: git rebase origin/main, "
    f"run the tests again, then git push -u origin {NEW}"
)
STEP = (
    "git merge origin/main (no rebase, no force push), run the tests again, then push"
)
MERGE = f"the branch is shared (pushed to origin): {STEP}"
PR_MERGE = f"the branch is shared (open pull request #7): {STEP}"
CONFLICT = (
    "conflicts with origin/main: the branch is shared (open pull request #7): "
    "git merge origin/main, resolve the conflicts and say so in the pull request, "
    "run the tests again, then push"
)
DEFAULT = (
    f"{'':19}no pull request yet: compared with main, the default branch; "
    "another base: ship.py status --base BRANCH"
)


def line(name, word, detail):
    return f"  {word:<5} {name:<11} {detail}"


def lines(done):
    return done.stdout.splitlines()


def judged_step(sha):
    return f"the branch is shared (judged at {sha[:7]}): {STEP}"


def unshared(sb, *start):
    """A new branch that is not shared: never pushed, no pull request."""
    sb.git("switch", "-q", "-c", NEW, *(start or ("main",)))
    sb.commit("feat: new")
    sb.state(pr=None)


def other_clone(sb):
    other = sb.tmp / "other"
    if not other.exists():
        sb.git("clone", "-q", str(sb.tmp / "origin.git"), str(other), cwd=sb.tmp)
    return other


def test_a_branch_that_is_not_shared_behind_its_base_is_told_to_rebase(sb):
    unshared(sb)
    sb.advance_base()
    head = sb.head()
    done = sb.ship("status")
    assert done.returncode == 1
    behind = line("up-to-date", "FAIL", f"1 commit behind origin/main: {REBASE}")
    assert behind in lines(done)
    assert lines(done)[lines(done).index(behind) + 1] == DEFAULT
    assert line(
        "pr",
        "FAIL",
        f"no pull request for {NEW}: bring it up to date with its base "
        "(see up-to-date), push, then gh pr create --draft",
    ) in lines(done)
    assert "git merge" not in done.stdout
    assert sb.head() == head and sb.git("status", "--porcelain") == ""


def test_a_branch_pushed_to_origin_behind_its_base_is_told_to_merge(sb):
    sb.state(pr=None)
    sb.advance_base()
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {MERGE}") in (
        lines(done)
    )
    assert "git rebase" not in done.stdout


def test_a_pull_request_behind_its_base_is_told_to_merge(sb):
    sb.passed()
    sb.advance_base()
    done = refused(sb, "up-to-date", 1)
    behind = f"1 commit behind origin/main: {PR_MERGE}"
    assert line("up-to-date", "FAIL", behind) in lines(done)
    assert last_line(done) == f"Not merged: up-to-date: {behind}."


def test_the_count_names_every_missing_commit(sb):
    unshared(sb)
    sb.advance_base()
    other = other_clone(sb)
    sb.git("pull", "-q", "origin", "main", cwd=other)
    sb.git("commit", "-q", "--allow-empty", "-m", "fix: again", cwd=other)
    sb.git("push", "-q", "origin", "main", cwd=other)
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"2 commits behind origin/main: {REBASE}") in (
        lines(done)
    )


@pytest.mark.parametrize("pull_request", [True, False])
def test_an_up_to_date_branch_passes(sb, pull_request):
    if not pull_request:
        unshared(sb)
    done = sb.ship("status")
    assert line("up-to-date", "ok", "contains the tip of origin/main") in lines(done)


def test_an_upstream_on_the_base_does_not_share_the_branch(sb):
    """`git switch -c feat origin/main` sets origin/main as the upstream."""
    unshared(sb, "--track", "origin/main")
    assert sb.git("config", "--get", f"branch.{NEW}.merge") == "refs/heads/main"
    sb.advance_base()
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {REBASE}") in (
        lines(done)
    )


def test_an_upstream_of_the_same_name_shares_the_branch(sb):
    unshared(sb)
    sb.git("config", f"branch.{NEW}.remote", "origin")
    sb.git("config", f"branch.{NEW}.merge", f"refs/heads/{NEW}")
    sb.advance_base()
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {MERGE}") in (
        lines(done)
    )


def dev_base(sb):
    """A `dev` branch on the remote, one commit past main, then a branch from it
    that is not shared, and one more commit on `dev` the branch lacks."""
    other = other_clone(sb)
    sb.git("switch", "-q", "-c", "dev", cwd=other)
    sb.git("commit", "-q", "--allow-empty", "-m", "feat: dev", cwd=other)
    sb.git("push", "-q", "origin", "dev", cwd=other)
    sb.git("fetch", "-q", "origin")
    unshared(sb, "origin/dev", "--no-track")
    sb.git("commit", "-q", "--allow-empty", "-m", "fix: on dev", cwd=other)
    sb.git("push", "-q", "origin", "dev", cwd=other)


def test_the_base_comes_from_the_base_option(sb):
    dev_base(sb)
    done = sb.ship("status", "--base", "dev")
    rebase = REBASE.replace("origin/main", "origin/dev")
    behind = line("up-to-date", "FAIL", f"1 commit behind origin/dev: {rebase}")
    assert behind in lines(done)
    hint = f"{'':19}no pull request yet: compared with dev, from --base"
    assert lines(done)[lines(done).index(behind) + 1] == hint
    data = gates(sb.ship("status", "--json", "--base", "dev"))["up-to-date"]
    assert data["detail"] == f"1 commit behind origin/dev: {rebase}"


def test_the_base_comes_from_gh_merge_base(sb):
    dev_base(sb)
    sb.git("config", f"branch.{NEW}.gh-merge-base", "dev")
    done = sb.ship("status")
    rebase = REBASE.replace("origin/main", "origin/dev")
    behind = line("up-to-date", "FAIL", f"1 commit behind origin/dev: {rebase}")
    assert behind in lines(done)
    hint = (
        f"{'':19}no pull request yet: compared with dev, from "
        f"branch.{NEW}.gh-merge-base; another base: ship.py status --base BRANCH"
    )
    assert lines(done)[lines(done).index(behind) + 1] == hint


def test_the_pull_request_base_wins_over_the_option(sb):
    done = sb.ship("status", "--base", "dev")
    ok = line("up-to-date", "ok", "contains the tip of origin/main")
    assert ok in lines(done)
    hint = f"{'':19}the pull request targets main; --base dev is not used"
    assert lines(done)[lines(done).index(ok) + 1] == hint


@pytest.mark.parametrize(
    "name", ["-x", "a..b", "a b", "a:b", "x\x1b[31m", "x/", "@", "a/.b", "a.lock/b"]
)
@pytest.mark.parametrize("cmd", [("status",), ("record", "--result", "pass")])
def test_the_base_option_takes_only_a_branch_name(sb, name, cmd):
    done = sb.ship(*cmd, f"--base={name}", "--release", "no")
    assert done.returncode == 2 and done.stdout == ""
    shown = repr(name.replace("\x1b", "?"))
    assert done.stderr.splitlines()[-1] == (
        f"ship.py {cmd[0]}: error: argument --base: {shown} is not a branch name; "
        "name the branch the pull request targets, for example --base main"
    )
    assert "\x1b" not in done.stderr


def test_a_base_that_cannot_be_fetched(sb):
    unshared(sb)
    done = sb.ship("status", "--base", "nope")
    assert done.returncode == 1
    (found,) = [x for x in lines(done) if x.startswith("  FAIL  up-to-date  ")]
    assert found == line(
        "up-to-date",
        "FAIL",
        "could not fetch nope from origin: "
        "fatal: couldn't find remote ref refs/heads/nope; "
        "check the base and the remote, then run ship.py status again",
    )


def test_the_base_branch_itself_is_skipped(sb):
    sb.git("switch", "-q", "main")
    sb.state(pr=None)
    done = sb.ship("status")
    assert line("up-to-date", "-", "main is the base branch itself") in lines(done)


# ---------------------------------------------------------------- record


def test_record_refuses_a_pass_while_behind(sb):
    sb.judged()
    sb.advance_base()
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1 and done.stdout == ""
    assert done.stderr == (
        f"ship: not recorded: 1 commit behind origin/main: {PR_MERGE}; "
        "after that, run the acceptance test again\n"
    )
    assert "no test record" in sb.ship("status").stdout
    assert sb.ship("record", "--result", "fail", "--open", "F1").returncode == 0
    sb.git("merge", "-q", "--no-edit", "origin/main")
    sb.git("push", "-q")
    sb.state()
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr


def test_record_names_the_rebase_for_a_branch_that_is_not_shared(sb):
    unshared(sb)
    sb.advance_base()
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1
    assert done.stderr == (
        f"ship: not recorded: 1 commit behind origin/main: {REBASE}; "
        "after that, run the acceptance test again; no pull request yet: compared "
        "with main, the default branch; another base: ship.py record --base BRANCH\n"
    )


def test_record_compares_with_the_base_option(sb):
    dev_base(sb)
    done = sb.ship("record", "--result", "pass", "--release", "no", "--base", "dev")
    assert done.returncode == 1 and done.stdout == ""
    rebase = REBASE.replace("origin/main", "origin/dev")
    assert done.stderr == (
        f"ship: not recorded: 1 commit behind origin/dev: {rebase}; "
        "after that, run the acceptance test again; no pull request yet: "
        "compared with dev, from --base\n"
    )


def test_record_without_a_pull_request_names_the_assumed_base(sb):
    unshared(sb)
    sb.advance_base()
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1 and done.stdout == ""
    assert "compared with main, the default branch" in done.stderr
    assert "another base: ship.py record --base BRANCH" in done.stderr


def test_record_explains_why_it_needs_a_login_even_before_a_pull_request(sb):
    unshared(sb)
    (sb.tmp / "bin" / "gh").write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.exit('not signed in')\n"
    )
    done = sb.ship("record", "--result", "pass", "--release", "no", "--base", "main")
    assert done.returncode == 2 and done.stdout == ""
    assert "gh pr view: not signed in" in done.stderr
    assert "gh auth login" in done.stderr
    assert "pull request" in done.stderr and "base" in done.stderr
    assert not (sb.work / "docs" / "uat" / "feat-2-new.json").exists()


def test_record_asks_for_no_new_test_when_the_base_cannot_be_checked(sb):
    unshared(sb)
    done = sb.ship("record", "--result", "pass", "--release", "no", "--base", "nope")
    assert done.returncode == 1 and done.stdout == ""
    assert done.stderr == (
        "ship: not recorded: the base could not be checked: could not fetch nope "
        "from origin: fatal: couldn't find remote ref refs/heads/nope; check the "
        "base and the remote, then run ship.py status again; once it can, run "
        "record again (the test still counts); no pull request yet: compared "
        "with nope, from --base\n"
    )


# ---------------------------------------------------------------- no --force


SCENARIOS = {
    "not shared": lambda sb: (unshared(sb), sb.advance_base()),
    "pushed to origin": lambda sb: (sb.state(pr=None), sb.advance_base()),
    "pull request": lambda sb: sb.advance_base(),
    "conflict": lambda sb: sb.state(pr=sb.pr(mergeable="CONFLICTING")),
    "GitHub behind": lambda sb: sb.state(pr=sb.pr(mergeStateStatus="BEHIND")),
    "up to date": lambda sb: None,
}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_no_suggested_command_holds_force(sb, scenario):
    SCENARIOS[scenario](sb)
    head = sb.head()
    origin = sb.git("for-each-ref", cwd=sb.tmp / "origin.git")
    outputs = [
        sb.ship("status"),
        sb.ship("status", "--json"),
        sb.ship("record", "--result", "pass", "--release", "no"),
        sb.ship("merge", "--dry-run", "--grace", "0"),
    ]
    for done in outputs:
        text = done.stdout + done.stderr
        assert "--force" not in text and "-f " not in text, text
        assert "push --force" not in text and "force-with-lease" not in text
    detail = json.loads(outputs[1].stdout)["gates"]
    (found,) = [g for g in detail if g["gate"] == "up-to-date"]
    assert ("not shared" in found["detail"]) == (scenario == "not shared")
    assert sb.head() == head
    assert sb.git("for-each-ref", cwd=sb.tmp / "origin.git") == origin


def test_conflicts_and_github_behind_are_told_to_merge(sb):
    sb.state(pr=sb.pr(mergeable="CONFLICTING"))
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", CONFLICT) in lines(done)
    sb.state(pr=sb.pr(mergeStateStatus="BEHIND"))
    done = sb.ship("status")
    assert line(
        "up-to-date", "FAIL", f"behind origin/main, GitHub says: {PR_MERGE}"
    ) in lines(done)


# ---------------------------------------------------------------- shared or not


def test_a_branch_pushed_from_another_clone_is_told_to_merge(sb):
    """The remote has the branch, though this clone never fetched it."""
    unshared(sb)
    sb.git("push", "-q", "origin", NEW)
    sb.git("update-ref", "-d", f"refs/remotes/origin/{NEW}")
    sb.advance_base()
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {MERGE}") in (
        lines(done)
    )
    assert sb.git("for-each-ref", f"refs/remotes/origin/{NEW}") == ""


def test_a_judged_branch_is_shared_and_told_to_merge(sb):
    """The judge results cite the branch's commits: a rebase would void them."""
    unshared(sb)
    sb.judged()
    judged_at = sb.head()
    sb.advance_base()
    done = sb.ship("status")
    behind = f"1 commit behind origin/main: {judged_step(judged_at)}"
    assert line("up-to-date", "FAIL", behind) in lines(done)
    assert "git rebase" not in done.stdout
    sb.git("merge", "-q", "--no-edit", "origin/main")
    done = sb.ship("status")
    assert line("up-to-date", "ok", "contains the tip of origin/main") in lines(done)
    assert line(
        "judged",
        "ok",
        f"done, 10 from 1 judge in 1 round on {judged_at[:7]} (2 commits before "
        "the head); 0 files, 0 lines since",
    ) in lines(done)


@pytest.mark.parametrize(
    "over",
    [
        {"commit": "0" * 40, "rounds": []},
        {"branch": "feat/other"},
        {"kind": "plan"},
    ],
)
def test_a_record_that_cites_no_commit_of_the_branch_does_not_share_it(sb, over):
    unshared(sb)
    sb.judged(**over)
    sb.advance_base()
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {REBASE}") in (
        lines(done)
    )


def test_a_pending_round_shares_the_branch(sb):
    unshared(sb)
    head = sb.head()
    sb.judged("open", commit="", rounds=[], pending={"commit": head})
    sb.advance_base()
    done = sb.ship("status")
    behind = f"1 commit behind origin/main: {judged_step(head)}"
    assert line("up-to-date", "FAIL", behind) in lines(done)


def test_a_skip_is_recorded_again_after_a_merge(sb):
    sb.judged("skip")
    sb.advance_base()
    sb.git("fetch", "-q")
    sb.git("merge", "-q", "--no-edit", "origin/main")
    sb.git("push", "-q")
    sb.state()
    done = sb.ship("status")
    assert line(
        "judged",
        "FAIL",
        "new commits since the skip: judge them with /judge-loop (loop.py start "
        "build), or skip again if there is still nothing to judge",
    ) in lines(done)


# ---------------------------------------------------------------- the base


def test_a_bad_gh_merge_base_is_named_and_ignored(sb):
    unshared(sb)
    sb.git("config", f"branch.{NEW}.gh-merge-base", "a..b")
    done = sb.ship("status")
    ok = line("up-to-date", "ok", "contains the tip of origin/main")
    found = lines(done)[lines(done).index(ok) + 1 :][:2]
    assert found == [
        f"{'':19}branch.{NEW}.gh-merge-base holds 'a..b', not a branch name: ignored",
        DEFAULT,
    ]


def test_no_default_branch_from_github_asks_for_the_base(sb):
    unshared(sb)
    repo = sb.repo()
    del repo["defaultBranchRef"]
    sb.state(pr=None, repo=repo)
    done = sb.ship("status")
    assert line(
        "up-to-date",
        "FAIL",
        "could not tell the base branch (gh repo view names no default branch): "
        "name it with ship.py status --base BRANCH",
    ) in lines(done)


def stub(pr=None, info=None, default="", **answers):
    """A checkout without git: `answers` maps a git command (or a config key's
    last part) to its (exit code, output, error); the rest succeed quietly."""

    def try_git(*args):
        key = args[-1].rsplit(".", 1)[-1] if args[0] == "config" else args[0]
        return answers.get(
            key, (1, "", "") if args[0] in ("config", "rev-parse") else (0, "", "")
        )

    def view():
        if isinstance(info, Exception):
            raise info
        return info if info is not None else {"defaultBranchRef": {"name": "main"}}

    return SimpleNamespace(
        branch="feat/x",
        remote="origin",
        root=Path("/nonexistent/checkout"),
        try_git=try_git,
        info=view,
        default_branch=lambda: default,
        pr=lambda: pr,
    )


FATAL = (128, "", "hint: try again\nfatal: bad object\n")
DOWN = ship.ToolError("gh repo view: HTTP 502")
# An upstream of another name on origin, whose ref exists.
UPSTREAM = {
    "merge": (0, "refs/heads/other", ""),
    "remote": (0, "origin", ""),
    "rev-parse": (0, "abc", ""),
}


@pytest.mark.parametrize(
    "repo, detail",
    [
        (
            stub(info=DOWN),
            "could not tell the base branch (gh repo view: HTTP 502): name it with "
            "ship.py status --base BRANCH",
        ),
        (
            stub(**{"gh-merge-base": FATAL}),
            "could not read branch.feat/x.gh-merge-base: fatal: bad object",
        ),
        (
            stub(**{"for-each-ref": FATAL}),
            "could not tell whether feat/x is shared: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
        (
            stub(**{"merge": FATAL}),
            "could not tell whether feat/x is shared: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
        (
            stub(**{"merge": (0, "refs/heads/other", ""), "remote": FATAL}),
            "could not tell whether feat/x is shared: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
        (
            stub(**{**UPSTREAM, "rev-parse": FATAL}),
            "could not tell whether feat/x is shared: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
        (
            stub(**{**UPSTREAM, "merge-base": FATAL}),
            "could not tell whether feat/x is shared: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
        (
            stub(**{**UPSTREAM, "merge-base": (0, "abc", ""), "rev-list": FATAL}),
            "could not tell whether feat/x is shared: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
        (
            stub(**{"ls-remote": FATAL}),
            "could not tell whether feat/x is shared: git ls-remote origin: "
            "fatal: bad object; check the remote, then run ship.py status again",
        ),
        (
            stub(**{"merge-base": FATAL}),
            "could not compare with origin/main: fatal: bad object; check the "
            "remote, then run ship.py status again",
        ),
    ],
)
def test_a_base_that_cannot_be_checked_is_not_a_reason_to_test_again(repo, detail):
    found, behind = ship_behind.check_base(repo, None)
    assert (found["state"], found["detail"], behind) == ("fail", detail, False)
    said = detail.replace("ship.py status --base", "ship.py record --base")
    hints = "".join(f"; {hint}" for hint in found["hints"])
    assert ship_behind.behind_refusal(repo) == (
        f"the base could not be checked: {said}; once it can, run record again "
        f"(the test still counts){hints.replace('status --base', 'record --base')}"
    )


def test_a_closed_pull_request_does_not_share_the_branch():
    repo = stub(**{"merge-base": (1, "", ""), "rev-list": (0, "1", "")})
    closed = {"number": 7, "state": "CLOSED", "baseRefName": "main"}
    found, behind = ship_behind.check_base(repo, closed)
    assert found["detail"] == (
        "1 commit behind origin/main: the branch is not shared: git rebase "
        "origin/main, run the tests again, then git push -u origin feat/x"
    )
    assert behind


def test_a_count_that_fails_still_says_behind():
    repo = stub(**{"merge-base": (1, "", ""), "rev-list": FATAL})
    found, behind = ship_behind.check_base(repo, None)
    assert found["detail"] == (
        "behind origin/main, could not count the commits: fatal: bad object; "
        "check the remote, then run ship.py status again"
    )
    assert behind


def test_the_default_branch_comes_from_git_when_github_cannot_say():
    found = ship_behind.base_gate(stub(info=DOWN, default="main"), None)
    assert (found["state"], found["hints"]) == (
        "pass",
        [
            "no pull request yet: compared with main, the default branch; "
            "another base: ship.py status --base BRANCH"
        ],
    )


# ---------------------------------------------------------------- after marking ready


@pytest.mark.parametrize(
    "later, detail",
    [
        (
            {"mergeStateStatus": "BEHIND"},
            f"behind origin/main, GitHub says: {PR_MERGE}",
        ),
        ({"mergeStateStatus": "DIRTY"}, CONFLICT),
    ],
)
def test_a_pull_request_behind_after_marking_ready_is_told_to_merge(sb, later, detail):
    sb.passed()
    sb.state(after_ready_sequence=[{}, later])
    done = sb.ship("merge", "--settle", "20")
    assert done.returncode == 1 and sb.calls("pr merge") == []
    assert last_line(done) == f"Not merged: {detail}. #7 is no longer a draft."


def test_merge_checks_the_base_again_after_the_ci_wait(sb):
    """The base gets a commit while the checks run; GitHub still says CLEAN."""
    sb.passed()
    other = other_clone(sb)
    sb.git("commit", "-q", "--allow-empty", "-m", "fix: elsewhere", cwd=other)
    push = ["git", "-C", str(other), "push", "-q", "origin", "main"]
    running = sb.pr(
        isDraft=False,
        mergeStateStatus="CLEAN",
        statusCheckRollup=[check("lint", "", "QUEUED")],
    )
    finished = sb.pr(isDraft=False, mergeStateStatus="CLEAN")
    sb.state(pr_sequence=[running, running, finished], on_view={"1": push})
    done = sb.ship("merge", "--grace", "0")
    assert done.returncode == 1, done.stdout + done.stderr
    assert sb.calls("pr merge") == []
    behind = f"1 commit behind origin/main: {PR_MERGE}"
    assert line("up-to-date", "FAIL", behind) in lines(done)
    assert last_line(done) == f"Not merged: up-to-date: {behind}."


def test_merge_checks_the_base_again_after_marking_ready(sb):
    """The base gets a commit while the ready pull request settles."""
    sb.passed()
    other = other_clone(sb)
    sb.git("commit", "-q", "--allow-empty", "-m", "fix: elsewhere", cwd=other)
    push = ["git", "-C", str(other), "push", "-q", "origin", "main"]
    # The second look after ready: a marked pull request always gets two.
    sb.state(on_ready_view={"1": push})
    done = sb.ship("merge", "--settle", "0.2")
    assert done.returncode == 1, done.stdout + done.stderr
    assert sb.calls("pr merge") == []
    assert sb.calls("pr ready") != []
    assert last_line(done) == (
        f"Not merged: 1 commit behind origin/main: {PR_MERGE}. #7 is no longer a draft."
    )


def test_merge_checks_the_base_again_after_watching_a_ready_pull_request(sb):
    """Not a draft: the base gets a commit while the pull request is watched."""
    sb.passed()
    other = other_clone(sb)
    sb.git("commit", "-q", "--allow-empty", "-m", "fix: elsewhere", cwd=other)
    push = ["git", "-C", str(other), "push", "-q", "origin", "main"]
    ready = sb.pr(isDraft=False, mergeStateStatus="CLEAN")
    # Views 0 and 1 are the gates and the CI wait; view 2 is the first look of the
    # watch, which always happens.
    sb.state(pr=ready, on_view={"2": push})
    done = sb.ship("merge", "--settle", "0.2")
    assert done.returncode == 1, done.stdout + done.stderr
    assert sb.calls("pr merge") == []
    assert last_line(done) == f"Not merged: 1 commit behind origin/main: {PR_MERGE}."


# ---------------------------------------------------------------- hostile names

HOSTILE = ["x$(touch_pwned)", "x;rm", "x`id`", "x|sh", "x'q", 'x"q', "x&y", "x>f"]


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_branch_name_never_reaches_a_command(name):
    repo = stub(**{"merge-base": (1, "", ""), "rev-list": (0, "1", "")})
    repo.branch = repo.remote = name
    found, _ = ship_behind.check_base(repo, None, f"{name}-base")
    hints = " ".join(found["hints"])
    assert name not in found["detail"] + hints
    assert "git rebase" not in found["detail"] and "git push" not in found["detail"]
    assert found["detail"] == (
        "1 commit behind the base: the branch is not shared: rebase onto the base, "
        f"run the tests again, then push {ship_behind.NOT_PLAIN}"
    )


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_branch_alone_keeps_the_base_named(name):
    repo = stub(**{"merge-base": (1, "", ""), "rev-list": (0, "1", "")})
    repo.branch = name
    found, _ = ship_behind.check_base(repo, None, "main")
    assert found["detail"] == (
        "1 commit behind origin/main: the branch is not shared: rebase onto the "
        f"base, run the tests again, then push {ship_behind.NOT_PLAIN}"
    )


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_name_in_a_shared_branch_step(name):
    repo = stub(**{"merge-base": (1, "", ""), "rev-list": (0, "1", "")})
    repo.remote = name
    pr = {"number": 7, "state": "OPEN", "baseRefName": "main"}
    found, _ = ship_behind.check_base(repo, pr)
    assert found["detail"] == (
        "1 commit behind the base: the branch is shared (open pull request #7): "
        "merge the base into it (no rebase, no force push), run the tests again, "
        f"then push {ship_behind.NOT_PLAIN}"
    )
    pr["mergeable"] = "CONFLICTING"
    conflict = ship_behind.check_base(repo, pr)[0]["detail"]
    assert conflict == (
        "conflicts with the base: the branch is shared (open pull request #7): "
        "merge the base into the branch, resolve the conflicts and say so in the "
        f"pull request, run the tests again, then push {ship_behind.NOT_PLAIN}"
    )


@pytest.mark.parametrize(
    ("base", "shown"),
    [
        ("a..b", "'a..b'"),
        ("a b", "'a b'"),
        ("x\x1b[31m", "'x?[31m'"),
        ("", "''"),
        (None, "''"),
        (3, "'3'"),
        ("b" * 90 + "..", repr("b" * 80)),
    ],
)
def test_a_pull_request_base_that_is_no_branch_name_is_refused(base, shown):
    pr = {"number": 7, "state": "OPEN", "baseRefName": base}
    found, behind = ship_behind.check_base(stub(), pr)
    assert found["state"] == "fail" and not behind
    assert found["detail"] == (
        f"the pull request's base {shown} is not a branch name: look at it on GitHub"
    )


def test_a_git_error_is_cleaned_before_it_is_shown():
    loud = (128, "", "fatal: bad\x1b[31m object\u202e here\n")
    found, _ = ship_behind.check_base(stub(**{"merge-base": loud}), None)
    assert found["detail"] == (
        "could not compare with origin/main: fatal: bad [31m object here; check "
        "the remote, then run ship.py status again"
    )


# ---------------------------------------------------------------- on a remote


def test_a_branch_on_another_remote_is_shared(sb):
    unshared(sb)
    sb.git("update-ref", f"refs/remotes/fork/{NEW}", "HEAD")
    sb.advance_base()
    done = sb.ship("status")
    step = MERGE.replace("pushed to origin", "pushed to fork")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {step}") in (
        lines(done)
    )


def test_an_upstream_of_another_name_on_the_remote_shares_the_branch(sb):
    unshared(sb)
    sb.git("push", "-q", "-u", "origin", f"{NEW}:feat/renamed")
    sb.advance_base()
    done = sb.ship("status")
    step = MERGE.replace("pushed to origin", "pushed to origin as feat/renamed")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {step}") in (
        lines(done)
    )


def test_a_stacked_branch_that_only_tracks_its_parent_is_not_shared(sb):
    """feat/5-b tracks origin/feat/4-a, which holds nothing beyond the base."""
    sb.git("push", "-q", "origin", "main:feat/4-a")
    sb.git("fetch", "-q", "origin")
    sb.git("switch", "-q", "-c", "feat/5-b", "--track", "origin/feat/4-a")
    sb.commit("feat: stacked")
    sb.state(pr=None)
    sb.advance_base()
    done = sb.ship("status")
    rebase = REBASE.replace(NEW, "feat/5-b")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {rebase}") in (
        lines(done)
    )


# ---------------------------------------------------------------- a bad record


def build_record(sb):
    return sb.work / "docs" / "loops" / ship.slug(NEW) / "build" / "state.json"


@pytest.mark.parametrize("kind", ["symlink", "not json"])
def test_a_record_that_cannot_be_read_does_not_share_the_branch(sb, kind):
    unshared(sb)
    path = sb.judged()
    if kind == "symlink":
        real = path.with_name("real.json")
        os.replace(path, real)
        path.symlink_to(real)
    else:
        path.write_text("not json")
    sb.advance_base()
    done = sb.ship("status")
    assert line("up-to-date", "FAIL", f"1 commit behind origin/main: {REBASE}") in (
        lines(done)
    )
    assert "Traceback" not in done.stdout + done.stderr


# ---------------------------------------------------------------- the docs

ROOT = Path(ship.__file__).resolve().parents[3]
IN_REPO = (ROOT / "scripts" / "install.sh").is_file()


def repo_text(rel):
    if not IN_REPO:
        pytest.skip("not running from the repository")
    path = ROOT / rel
    assert path.is_file(), path
    return path.read_text()


@pytest.mark.parametrize(
    "rel", ["docs-source/installation.md", "documentation/installation.html"]
)
def test_the_docs_say_a_name_that_is_not_plain_gets_no_command(rel):
    text = " ".join(repo_text(rel).split())
    assert "prints no command" in text and "not plain" in text, rel


@pytest.mark.parametrize(
    "rel",
    ["docs-source/shipping.md", "CHANGELOG.md", "documentation/shipping.html"],
)
def test_the_docs_name_the_up_to_date_gate_and_both_steps(rel):
    text = repo_text(rel)
    assert "`up-to-date`" in text or "<code>up-to-date</code>" in text, rel
    assert "a rebase while" in text and "a merge once" in text, rel
    gate = up_to_date_blocks(text)
    assert gate, rel
    for block in gate:
        assert "--force" not in block and "push -f" not in block, (rel, block)


def up_to_date_blocks(text):
    """The paragraphs, list items and table rows that describe the gate.

    The page also lists the guard's force-push rule, which names the flags
    it asks before; only the text about bringing a branch up to date must
    not tell anyone to force push.
    """
    blocks = re.split(r"\n\s*\n|</tr>|</li>|</p>|\n(?=\| |- )", text)
    return [b for b in blocks if "up-to-date" in b or "rebase" in b]


def test_the_gate_blocks_catch_a_force_push_next_to_the_gate():
    page = (
        "| `git.force-push` | ask | `--force` |\n"
        "| `up-to-date` | behind, it names a rebase, then `git push --force` |\n"
    )
    blocks = up_to_date_blocks(page)
    assert len(blocks) == 1 and "--force" in blocks[0]


@pytest.mark.parametrize("rel", ["docs-source/upgrading.md", "CHANGELOG.md"])
def test_the_upgrade_notes_name_the_new_gates(rel):
    text = " ".join(repo_text(rel).split())
    for needed in (
        "`judged`",
        "`linked`",
        "`up-to-date`",
        "loop.py skip --reason",
        "--user-ok",
        "`Closes #",
        "--base BRANCH",
    ):
        assert needed in text, (rel, needed)
    # The rows on commands the Bash guard stops name them; the advice may not.
    advice = [
        line
        for line in repo_text(rel).splitlines()
        if not line.startswith(("| `git ", "| `gh "))
    ]
    assert "--force" not in " ".join(advice)
    if "| `git push --force" in text:
        assert "merge the base in and push without force" in text
