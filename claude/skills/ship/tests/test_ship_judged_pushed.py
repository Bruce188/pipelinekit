"""The judged gate on the pull request path: the branch on the remote must
hold the judged commit, or nothing merges."""

from ship_fixtures import BRANCH, gates, last_line, refused

AGAIN = "judge what was pushed with /judge-loop (loop.py start build)"


def unpushed(sb):
    """A judged and tested commit that only this checkout holds; its sha."""
    sb.commit("feat: not pushed")
    sb.state()  # the pull request's head, faked to the local commit
    sb.passed(push=False)
    return sb.head()


def judged_detail(sb):
    return gates(sb.ship("status", "--json"))["judged"]


def test_merge_refuses_a_judged_commit_the_remote_does_not_hold(sb):
    sb.judged()  # pushes the branch as it is now
    sha = unpushed(sb)
    sb.judged(push=False)
    done = refused(sb, "judged", 1)
    assert last_line(done) == (
        f"Not merged: judged: the judged commit {sha} is not on origin/{BRANCH}; "
        f"the worktree {sb.work} holds it: push it from there, or {AGAIN}."
    )
    assert sb.calls("pr merge") == []


def test_the_refusal_names_the_worktree_that_holds_the_commit(sb):
    other = sb.tmp / "other-worktree"
    sb.git("worktree", "add", "-q", "-b", "side", str(other))
    sb.git("commit", "-q", "--allow-empty", "-m", "feat: elsewhere", cwd=other)
    sha = sb.git("rev-parse", "HEAD", cwd=other)
    sb.judged(commit=sha)
    gate = judged_detail(sb)
    assert gate["state"] == "fail"
    assert gate["detail"] == (
        f"the judged commit {sha} is not on origin/{BRANCH}; the worktree "
        f"{other} holds it: push it from there, or {AGAIN}"
    )


def test_a_judged_commit_no_worktree_holds(sb):
    tree = sb.git("rev-parse", "HEAD^{tree}")
    sha = sb.git("commit-tree", tree, "-m", "nowhere")
    sb.judged(commit=sha)
    assert judged_detail(sb)["detail"] == (
        f"the judged commit {sha} is not on origin/{BRANCH}; no local worktree "
        f"holds it: {AGAIN}"
    )


def test_a_pushed_judged_commit_merges_as_before(sb):
    sb.judged()
    sb.commit("fix: after the judge")
    sb.git("push", "-q", "origin", BRANCH)
    sb.state()
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr
    head = sb.head()
    done = sb.ship("merge", "--grace", "0")
    assert done.returncode == 0, done.stdout + done.stderr
    (call,) = sb.calls("pr merge")
    assert call[call.index("--match-head-commit") + 1] == head


def test_a_branch_missing_on_the_remote_cannot_be_checked(sb):
    sb.judged()
    sb.git("push", "-q", "origin", "--delete", BRANCH)
    gate = judged_detail(sb)
    assert gate["state"] == "fail"
    assert gate["detail"].startswith(f"could not fetch {BRANCH} from origin: ")
    assert gate["detail"].endswith("; push the branch first")


def test_status_shows_the_same_refusal(sb):
    sb.judged()
    sha = unpushed(sb)
    sb.judged(push=False)
    done = sb.ship("status")
    assert "FAIL  judged " in done.stdout
    assert f"the judged commit {sha} is not on origin/{BRANCH}" in done.stdout


def test_a_branch_pushed_under_another_name_is_checked_there(sb):
    """The pull request's head branch names the branch on the remote."""
    sb.judged(push=False)
    sb.git("push", "-q", "-u", "origin", f"{BRANCH}:renamed")
    sb.git("push", "-q", "origin", "--delete", BRANCH)
    sb.state(pr=sb.pr(headRefName="renamed"))
    assert judged_detail(sb)["state"] == "pass"
    sb.commit("feat: not pushed")
    sha = sb.head()
    sb.state(pr=sb.pr(headRefName="renamed"))
    sb.judged(push=False)
    assert judged_detail(sb)["detail"].startswith(
        f"the judged commit {sha} is not on origin/renamed; "
    )


def test_a_branch_tracking_the_base_is_checked_under_its_own_name(sb):
    sb.judged()
    sb.git("config", f"branch.{BRANCH}.merge", "refs/heads/main")
    assert judged_detail(sb)["state"] == "pass"


def test_the_pull_requests_head_branch_wins_over_an_upstream_elsewhere(sb):
    """`git switch -c feat origin/develop`, pushed without -u: the upstream is
    develop, but the pull request's head branch holds the judged commit."""
    sb.judged()
    sb.git("push", "-q", "origin", "main:develop")
    sb.git("config", f"branch.{BRANCH}.merge", "refs/heads/develop")
    gate = judged_detail(sb)
    assert gate["state"] == "pass", gate


def test_without_a_head_branch_the_upstream_is_checked(sb):
    sb.judged(push=False)
    sb.git("push", "-q", "-u", "origin", f"{BRANCH}:renamed")
    sb.git("push", "-q", "origin", "--delete", BRANCH)
    sb.state(pr=sb.pr(headRefName=""))
    assert judged_detail(sb)["state"] == "pass"
