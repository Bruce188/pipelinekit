"""`ship.py merge` in a cloud session, where GitHub answers over REST only."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import ship_cloud
import ship_rest
import ship_rules
from ship_fixtures import BRANCH, SHIP, last_line

PUT = "PUT pulls/7/merge"


# ------------------------------------------------ 7: every gate, then the merge


def test_a_ready_pull_request_is_merged_through_rest(cloud):
    cloud.ready()
    head, base = cloud.head(), cloud.remote()
    done = cloud.merge("--method", "merge")
    assert cloud.merges() == [
        {"sha": head, "merge_method": "merge", "commit_title": f"chore: merge {BRANCH}"}
    ]
    assert cloud.writes() == [PUT]
    assert cloud.calls("pr merge") == []
    parents = cloud.git("rev-parse", "main^1", "main^2", cwd=cloud.tmp / "origin.git")
    assert parents.split() == [base, head]
    assert last_line(done).startswith("Merged #7 into main (merge) at ")
    assert "Result: ready to merge" in done.stdout


def test_a_draft_is_marked_ready_first(cloud):
    cloud.ready(pulls={"7": cloud.pull(draft=True)})
    cloud.merge()
    assert cloud.writes() == ["POST pulls/7/ccr/ready_for_review", PUT]


def test_a_dry_run_names_the_rest_call_and_changes_nothing(cloud):
    cloud.ready()
    done = cloud.merge("--dry-run")
    assert f"-X PUT repos/{{owner}}/{{repo}}/pulls/7/merge -f sha={cloud.head()}" in (
        last_line(done).replace("'", "")
    )
    assert cloud.writes() == []


def test_a_newer_commit_makes_github_refuse_the_merge(cloud):
    """The commit lands after the last look, just before the merge call."""
    cloud.ready()
    checked = cloud.head()
    push = ["bash", "-c", f"git commit -q --allow-empty -m 'feat: late' && "
            f"git push -q origin {BRANCH}"]  # fmt: skip
    cloud.add(hooks=[{"at": PUT, "run": push, "cwd": str(cloud.work)}])
    base = cloud.remote()
    done = cloud.merge(code=1)
    assert [m["sha"] for m in cloud.merges()] == [checked]
    assert cloud.remote() == base
    assert "Head branch was modified" in last_line(done)
    assert last_line(done).startswith("Not merged: ")


def broken(cloud, what):
    """One broken gate each; the state GitHub is put in, or a local change."""
    if what == "tested":
        cloud.judged()
    elif what == "judged":
        cloud.passed()
        cloud.judged(outcome="")
    elif what == "green":
        cloud.workflow()
        cloud.git("add", ".github")
        cloud.git("commit", "-q", "-m", "ci: add")
        cloud.git("push", "-q", "origin", BRANCH)
        cloud.passed()
        cloud.add(run_results={"main": "failure"})
    elif what == "current":
        cloud.passed()
        cloud.commit("feat: not pushed")
    elif what == "up-to-date":
        cloud.passed()
        cloud.advance_base()
    else:
        cloud.passed()
        pull, more = {
            "own": ({"user": "you"}, {}),
            "release": ({"title": "chore: release 1.2.0"}, {}),
            "linked": ({"body": "no issue"}, {}),
            "criteria": (
                {},
                {"issues": {"1": {"state": "open", "body": "- [x] a\n- [ ] it works"}}},
            ),
            "review": ({"asked": [{"login": "you"}]}, {}),
            "ci": ({}, {"checks": [["lint", "completed", "failure"]]}),
        }[what]
        cloud.add(pulls={"7": cloud.pull(**pull)}, **more)


GATES = ("own", "release", "linked", "criteria", "review", "current", "up-to-date",
         "green", "tested", "judged", "ci")  # fmt: skip


@pytest.mark.parametrize("name", GATES)
def test_every_gate_that_fails_stops_the_merge(cloud, name):
    broken(cloud, name)
    cloud.fake.joinpath("rest.jsonl").unlink(missing_ok=True)
    done = cloud.ship("merge", "--grace", "0", "--timeout", "0")
    assert done.returncode in (1, 3), done.stdout + done.stderr
    assert f"FAIL  {name} " in done.stdout, done.stdout
    assert cloud.writes() == []


@pytest.mark.parametrize(
    "at",
    [
        "GET issues/7/timeline",
        "GET issues/1",
        "GET pulls/7/reviews",
        "GET rules/branches/main",
        "GET branches/main",
        "GET commits/[0-9a-f]+/check-runs",
        "GET commits/[0-9a-f]+/status",
        "GET git/ref/heads/main",
        "GET ",
    ],
)
def test_a_fact_that_cannot_be_read_stops_the_merge(cloud, at):
    cloud.ready()
    cloud.add(answers=[{"at": at, "code": 500, "message": "Server Error"}])
    done = cloud.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode in (1, 2, 3), done.stdout + done.stderr
    assert "Traceback" not in done.stderr
    assert cloud.writes() == []


def test_an_answer_that_got_lost_is_looked_up(cloud):
    """The merge happened, and the answer to it did not arrive."""
    cloud.ready()
    cloud.add(lose_answer=True)
    done = cloud.merge()
    assert last_line(done).startswith("Merged #7 into main (squash) at ")
    assert len(cloud.merges()) == 1


# ------------------------------------------------ 8: two sessions, one base

BASE = "GET git/ref/heads/main"


def merge_of(other):
    """The command with which a second session merges its own pull request."""
    return {
        "run": [sys.executable, str(SHIP), "merge", "--stay", "--grace", "0"],
        "cwd": str(other.work),
    }


def test_the_second_of_two_sessions_checks_again_first(cloud):
    """#8 merges while the merge of #7 is past its gates and about to happen."""
    cloud.ready()
    other = cloud.second()
    other.passed()
    cloud.fake.joinpath("rest.jsonl").unlink()
    cloud.add(seen={}, hooks=[{"at": "GET git/ref/ship-locks/main", **merge_of(other)}])
    done = cloud.merge(code=1)
    assert cloud.writes() == ["PUT pulls/8/merge"]
    assert "main moved" in done.stdout
    assert "FAIL  up-to-date " in done.stdout
    assert last_line(done).startswith("Not merged: up-to-date: 1 commit behind")
    # once it holds the new base and was tested again, it merges
    cloud.git("fetch", "-q", "origin")
    cloud.git("merge", "-q", "--no-edit", "origin/main")
    cloud.git("push", "-q", "origin", BRANCH)
    cloud.add(hooks=[])
    cloud.passed()
    cloud.merge()
    assert cloud.writes() == ["PUT pulls/8/merge", PUT]


def test_two_sessions_at_the_same_time_never_lose_one_silently(cloud):
    """Both run for real, side by side, with nothing that puts them in order."""
    cloud.ready()
    other = cloud.second()
    other.passed()
    with ThreadPoolExecutor(2) as pool:
        runs = [
            pool.submit(s.ship, "merge", "--stay", "--grace", "0")
            for s in (cloud, other)
        ]
        done = [r.result() for r in runs]
    clean = [d for d in done if d.returncode == 0]
    held = [d for d in done if d.returncode]
    assert len(clean) == 1, [d.stdout for d in done]
    last = last_line(held[0])
    assert last.startswith("Not merged: ")
    assert len(cloud.merges()) == 1


def test_a_base_that_moved_within_the_branch_is_checked_again(cloud):
    """The new tip is in the branch already: every gate again, then the merge."""
    cloud.commit("feat: more")
    cloud.git("push", "-q", "origin", BRANCH)
    cloud.ready()
    first = cloud.git("rev-parse", "HEAD~1")
    move = ["git", "push", "-q", "origin", f"{first}:refs/heads/main"]
    cloud.add(hooks=[{"at": BASE, "run": move, "cwd": str(cloud.work)}])
    done = cloud.merge()
    assert "main moved" in done.stdout
    assert done.stdout.count("Result: ready to merge") == 2
    assert len(cloud.merges()) == 1
    assert last_line(done).startswith("Merged #7 ")


def test_a_gate_that_no_longer_holds_stops_the_second_look(cloud):
    cloud.commit("feat: more")
    cloud.git("push", "-q", "origin", BRANCH)
    cloud.ready()
    first = cloud.git("rev-parse", "HEAD~1")
    unticked = {"1": {"state": "open", "body": "- [x] it works\n- [ ] more"}}
    script = (
        f"git push -q origin {first}:refs/heads/main && {sys.executable} -c "
        "'import json,sys; p=sys.argv[1]; s=json.load(open(p)); "
        's["issues"]=json.loads(sys.argv[2]); json.dump(s, open(p,"w"))\' '
        f"{cloud.fake}/state.json '{json.dumps(unticked)}'"
    )
    run = ["bash", "-c", script]
    cloud.add(hooks=[{"at": BASE, "run": run, "cwd": str(cloud.work)}])
    done = cloud.merge(code=1)
    assert last_line(done).startswith("Not merged: criteria: ")
    assert cloud.writes() == []


def test_a_base_that_moves_in_the_last_moment_is_reported(cloud):
    """After the last look, before GitHub merges: nothing can stop that."""
    cloud.ready()
    cloud.add(hooks=[{"at": PUT, "run": cloud.push_to_main()}])
    done = cloud.merge(code=1)
    last = last_line(done)
    assert last.startswith("Merged #7 into main (squash) at ")
    assert "1 commit came onto main between the last check and the merge" in last
    assert "were not tested together" in last


def test_github_that_saw_the_base_move_is_asked_again_after_a_new_look(cloud):
    cloud.ready()
    said = "Base branch was modified. Review and try the merge again."
    cloud.add(answers=[{"at": PUT, "n": 1, "code": 405, "message": said}])
    done = cloud.merge()
    assert done.stdout.count("Result: ready to merge") == 2
    assert len(cloud.merges()) == 2


def test_a_merge_refused_because_the_base_just_moved_is_no_missing_permission(cloud):
    """The other session's merge conflicts with this one: a plain 405."""
    cloud.ready()
    said = "Pull Request is not mergeable"
    cloud.add(
        hooks=[{"at": PUT, "run": cloud.push_to_main()}],
        answers=[{"at": PUT, "code": 405, "message": said}],
    )
    done = cloud.merge(code=1)
    assert "main moved" in done.stdout
    assert last_line(done).startswith("Not merged: up-to-date: 1 commit behind")
    assert len(cloud.merges()) == 1


def test_a_base_that_never_holds_still_ends(cloud):
    cloud.ready()
    said = "Base branch was modified. Review and try the merge again."
    cloud.add(answers=[{"at": PUT, "code": 405, "message": said}])
    done = cloud.merge(code=1)
    assert "keeps moving" in last_line(done)
    assert len(cloud.merges()) == 3


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_a_merge_on_the_checked_base_is_told_from_another(cloud, method):
    """`landed` reads the history GitHub made, whatever the merge method."""
    repo = SimpleNamespace(
        root=cloud.work, remote="origin", head=cloud.head(),
        try_git=lambda *a: ship_cloud.run(["git", *a], cwd=cloud.work),
    )  # fmt: skip
    tip, head = cloud.remote(), cloud.head()
    parents = ["-p", tip, "-p", head] if method == "merge" else ["-p", tip]

    def made(*more):
        tree = cloud.git("rev-parse", f"{more[0] if more else head}^{{tree}}")
        sha = cloud.git("commit-tree", tree, *parents, "-m", "x")
        cloud.git("push", "-q", "-f", "origin", f"{sha}:refs/heads/main")
        return sha

    assert ship_cloud.landed(repo, "main", made(), tip, method) == ""
    cloud.git("commit", "-q", "--allow-empty", "-m", "feat: elsewhere")
    between = cloud.git("commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "between")
    parents[1] = between
    said = ship_cloud.landed(repo, "main", made(), tip, method)
    assert "1 commit came onto main" in said


# ------------------------------------------------ 9: a session that may not merge

READY = "POST pulls/7/ccr/ready_for_review"
BACK = "POST pulls/7/ccr/convert_to_draft"
HAND_OVER = "Run ship.py export here, then ship.py import and ship.py merge on"


def may_not(cloud, *words):
    """The merge ends on one line that says so, and the checkout stays put."""
    before = (cloud.head(), cloud.remote(), cloud.git("branch", "--show-current"))
    done = cloud.ship("merge", "--grace", "0", "--timeout", "2")
    assert "Traceback" not in done.stderr, done.stderr
    assert done.returncode == 1, done.stdout + done.stderr
    last = last_line(done)
    assert last.startswith("Not merged: this session may not merge #7: "), last
    assert HAND_OVER in last
    for word in words:
        assert word in last, last
    after = (cloud.head(), cloud.remote(), cloud.git("branch", "--show-current"))
    assert after == before
    return done


@pytest.mark.parametrize(
    ("over", "word"),
    [
        ({"permissions": {"push": False, "pull": True}}, "cannot write to o/r"),
        ({"permissions": {}}, "cannot write to o/r"),
        ({"archived": True}, "o/r is archived"),
    ],
)
def test_without_write_access_nothing_is_tried(cloud, over, word):
    cloud.ready(pulls={"7": cloud.pull(draft=True)}, repo_over=over)
    may_not(cloud, word, "Nothing was changed.")
    assert cloud.writes() == []


@pytest.mark.parametrize("code", [403, 404, 405])
def test_a_refused_merge_changes_nothing_else(cloud, code):
    cloud.ready()
    said = "Resource not accessible by integration"
    cloud.add(answers=[{"at": PUT, "code": code, "message": said}])
    may_not(cloud, f"{said} (HTTP {code})", "Nothing was changed.")
    assert cloud.writes() == [PUT]


def test_a_draft_is_a_draft_again_after_a_refused_merge(cloud):
    cloud.ready(pulls={"7": cloud.pull(draft=True)})
    refused = {"at": PUT, "code": 403, "message": "Forbidden"}
    cloud.add(answers=[refused])
    may_not(cloud, "#7 is a draft again.")
    assert cloud.writes() == [READY, PUT, BACK]
    assert cloud.now()["pulls"]["7"]["draft"] is True


def test_a_draft_that_stays_ready_is_said_so(cloud):
    cloud.ready(pulls={"7": cloud.pull(draft=True)})
    codes = [{"at": at, "code": 403, "message": "Forbidden"} for at in (PUT, BACK)]
    cloud.add(answers=codes)
    may_not(cloud, "#7 is no longer a draft.")


def test_a_session_that_may_not_mark_a_draft_ready_stops_there(cloud):
    cloud.ready(pulls={"7": cloud.pull(draft=True)})
    cloud.add(answers=[{"at": READY, "code": 403, "message": "Forbidden"}])
    may_not(cloud, "Forbidden (HTTP 403)", "Nothing was changed.")
    assert cloud.writes() == [READY]


def test_a_rate_limit_is_no_missing_permission(cloud):
    cloud.ready()
    said = "You have exceeded a secondary rate limit"
    cloud.add(answers=[{"at": PUT, "code": 403, "message": said}])
    last = last_line(cloud.merge(code=1))
    assert "may not merge" not in last
    assert said in last


def test_a_block_that_shows_once_the_draft_is_ready_puts_it_back(cloud):
    cloud.ready(pulls={"7": cloud.pull(draft=True)}, mergeable_state="blocked")
    last = last_line(cloud.merge(code=3))
    assert last.startswith("STOP: branch protection blocks the merge")
    assert last.endswith("#7 is a draft again. Ask the user.")
    assert cloud.writes() == [READY, BACK]


# ------------------------------------------------ 10: what stays with the user


def the_users(cloud, name):
    """The merge stops at the gate `name` and asks; nothing is written."""
    done = cloud.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode == 3, done.stdout + done.stderr
    last = last_line(done)
    assert last.startswith("STOP: ") and last.endswith("Ask the user."), last
    assert f"FAIL  {name} " in done.stdout or name == "rules", done.stdout
    assert cloud.writes() == []
    return last


@pytest.mark.parametrize(
    "pull",
    [
        {"title": "chore: release 1.2.0"},
        {"head": "release/1.2.0"},
        {"base": "production"},
    ],
)
def test_a_release_stays_with_the_user(cloud, pull):
    cloud.ready()
    for name in ("head", "base"):
        if name in pull:
            at = cloud.head() if name == "head" else cloud.remote()
            cloud.git("push", "-q", "origin", f"{at}:refs/heads/{pull[name]}")
            cloud.git("fetch", "-q", "origin")
    if "head" in pull:
        name = pull["head"]
        cloud.git("checkout", "-q", "-b", name, "--track", f"origin/{name}")
        cloud.judged()
    cloud.add(pulls={"7": cloud.pull(**pull)})
    the_users(cloud, "release")


@pytest.mark.parametrize("line", ["Release files: app.cfg", "Release branches: feat/*"])
def test_the_projects_release_lines_count(cloud, line):
    cloud.on_main("CLAUDE.md", f"{line}\n")
    (cloud.work / "app.cfg").write_text("x\n")
    cloud.git("add", "app.cfg")
    cloud.git("commit", "-q", "-m", "feat: config")
    cloud.git("push", "-q", "origin", BRANCH)
    cloud.ready()
    the_users(cloud, "release")


def test_a_project_that_asks_first_is_asked(cloud):
    """Also when the branch itself dropped the line."""
    cloud.on_main("CLAUDE.md", "Merges: ask first\n")
    cloud.git("rm", "-q", "CLAUDE.md")
    cloud.git("commit", "-q", "-m", "docs: drop the rules")
    cloud.git("push", "-q", "origin", BRANCH)
    cloud.ready()
    the_users(cloud, "policy")


def test_the_environment_of_the_session_can_ask_first(cloud):
    cloud.ready()
    cloud.merge(code=3, PIPELINEKIT_MERGE="ask")
    assert cloud.writes() == []


def test_somebody_elses_or_a_forks_pull_request_stays(cloud):
    cloud.ready()
    for over in ({"user": "you"}, {"head_repo": {"full_name": "x/r"}}):
        cloud.add(pulls={"7": cloud.pull(**over)})
        the_users(cloud, "own")


def test_a_pull_request_that_waits_for_the_owner_stays(cloud):
    cloud.ready()
    cloud.add(pulls={"7": cloud.pull(labels=[{"name": "needs-owner"}])})
    the_users(cloud, "review")


def test_a_protected_branch_that_cannot_be_read_stays(cloud):
    cloud.ready(protection="unreadable")
    the_users(cloud, "review")


def unmet(rules=(), protection=None, required=None):
    """ship_rules.unmet for a squash of #7 into main, with `lint` passed."""
    head = "a" * 40
    run = {"name": "lint", "status": "completed", "conclusion": "success"}
    said = {
        "rules/branches/main": list(rules),
        "branches/main": {"protected": protection is not None},
        "branches/main/protection": protection,
        f"commits/{head}/check-runs": {
            "check_runs": [dict(run, head_sha=head)],
            "total_count": 1,
        },
        f"commits/{head}/status": {
            "statuses": [],
            "total_count": 0,
            "sha": head,
            "state": "pending",
        },
    }

    def gh(args, cwd, timeout):
        path = args[1].partition("?")[0].removeprefix("repos/{owner}/{repo}/")
        return 0, json.dumps(said[path]), ""

    rest = ship_rest.Rest(["pr", "merge"], None, 30, gh)
    return ship_rules.unmet(rest, "main", "squash", 7, head, required)


def pull_rule(**parameters):
    parameters.setdefault("required_approving_review_count", 0)
    return {"type": "pull_request", "parameters": parameters}


def checks_rule(*names):
    found = [{"context": n} for n in names]
    return {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": found},
    }


ONE = {"required_approving_review_count": 1}


def approved(head, who="you", **over):
    return {
        "state": "APPROVED",
        "user": {"login": who},
        "commit_id": head,
        "author_association": "COLLABORATOR",
        **over,
    }


@pytest.mark.parametrize(
    "rule",
    [
        {"type": "update"},
        {"type": "merge_queue"},
        {"type": "required_signatures"},
        {"type": "a_rule_of_next_year"},
        pull_rule(require_code_owner_review=True),
        pull_rule(required_review_thread_resolution=True),
        pull_rule(require_last_push_approval=True),
        pull_rule(required_reviewers=[{"minimum_approvals": 1}]),
        pull_rule(allowed_merge_methods=["rebase"]),
        checks_rule("lint", "deploy-preview"),
    ],
)
def test_a_rule_the_session_would_bypass_is_never_met(rule):
    assert unmet(rules=[rule]).startswith("main ")


def test_an_admin_never_merges_past_a_rule(cloud):
    """GitHub lets an admin's merge through REST past a rule: never use that."""
    over = {"permissions": {"admin": True, "push": True}}
    cloud.ready(rules=[{"type": "update"}], repo_over=over)
    assert "main has a rule" in the_users(cloud, "rules")
    # a check it asks for is looked for right before the merge
    cloud.add(rules=[checks_rule("lint", "deploy-preview")])
    assert "did not pass: deploy-preview" in the_users(cloud, "rules")


def test_an_unmet_block_is_never_overridden_by_an_admin(cloud):
    over = {"permissions": {"admin": True, "push": True}}
    cloud.ready(mergeable_state="blocked", repo_over=over)
    the_users(cloud, "review")


def test_rules_that_hold_let_the_merge_through(cloud):
    cloud.ready(
        rules=[
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {"type": "required_linear_history"},
            pull_rule(
                required_approving_review_count=0,
                require_code_owner_review=False,
                allowed_merge_methods=["merge", "squash"],
            ),
            checks_rule("lint"),
        ]
    )
    last = the_users_method(cloud, "merge")
    assert "linear history" in last
    cloud.merge("--method", "squash")


def the_users_method(cloud, method):
    done = cloud.merge("--method", method, code=3)
    assert cloud.writes() == []
    return last_line(done)


def test_a_required_review_counts_on_the_checked_commit_only(cloud):
    cloud.ready(rules=[pull_rule(**ONE)])
    head = cloud.head()
    the_users(cloud, "review")
    for review in (
        approved("0" * 40),
        approved(head, author_association="NONE"),
    ):
        cloud.add(reviews=[review])
        assert "approv" in the_users(cloud, "rules")
    cloud.add(reviews=[approved(head)])
    cloud.merge()


def protected(**over):
    return {"required_status_checks": None, **over}


@pytest.mark.parametrize(
    "found",
    [
        protected(lock_branch={"enabled": True}),
        protected(required_signatures={"enabled": True}),
        protected(required_conversation_resolution={"enabled": True}),
        protected(restrictions={"users": []}),
        protected(required_status_checks={"contexts": ["deploy-preview"]}),
        protected(a_setting_of_next_year={"enabled": True}),
    ],
)
def test_a_protection_the_session_would_bypass_is_never_met(found):
    assert unmet(protection=found).startswith("main ")


def test_a_protection_that_holds_is_met():
    assert not unmet(
        protection=protected(
            url="https://api.github.com/x",
            required_status_checks={"strict": True, "contexts": ["lint"]},
            enforce_admins={"enabled": True},
            allow_force_pushes={"enabled": False},
            lock_branch={"enabled": False},
        )
    )


def test_nothing_here_asks_for_an_admin_merge():
    for path in sorted(SHIP.parent.glob("ship*.py")):
        text = path.read_text(encoding="utf-8")
        assert '"--admin"' not in text, path.name
        assert "bypass_rules" not in text and "auto_merge" not in text, path.name


# ------------------------------------------------ the issues a merge closes


def closes(cloud, body, **more):
    cloud.state(pulls={"7": cloud.pull(body=body)}, **more)
    done = cloud.ship("status")
    row = next(x for x in done.stdout.splitlines() if x[8:].startswith("linked"))
    return row.split(None, 2)


def test_the_issues_a_merge_closes_are_read_from_the_body(cloud):
    issue = {"state": "open", "body": "- [x] it works"}
    assert closes(cloud, "Closes #1")[0] == "ok"
    for body in ("Closes o/r#1", "Fixes GH-1",
                 "resolves: https://github.com/o/r/issues/1"):  # fmt: skip
        assert "closes #1 on the merge" in closes(cloud, body)[2], body
    assert closes(cloud, "`Closes #1`")[0] == "FAIL"
    assert closes(cloud, "Closes x/y#1")[0] == "FAIL"
    # an issue that is not there, and a number that is a pull request
    assert "does not list #5" in closes(cloud, "Closes #1\nCloses #5")[2]
    assert "does not list #7" in closes(cloud, "Closes #1\nCloses #7")[2]
    assert "closes #1 and #2" in closes(
        cloud, "Closes #1\nCloses #2", issues={"1": issue, "2": issue}
    )[2]  # fmt: skip


def test_an_issue_linked_by_hand_stops_the_merge(cloud):
    """REST says that an issue was linked in the sidebar, and not which one."""
    found = closes(cloud, "Closes #1", timeline={"7": ["connected"]})
    assert found[0] == "FAIL"
    assert "linked by hand" in found[2]
    undone = {"7": ["connected", "disconnected"]}
    assert closes(cloud, "Closes #1", timeline=undone)[0] == "ok"


# ------------------------------------------------ after the merge


def test_the_pull_request_above_moves_down_after_the_merge(cloud):
    cloud.ready()
    cloud.git("push", "-q", "origin", f"HEAD:refs/heads/{'feat/2-other'}")
    above = cloud.pull(number=8, head="feat/2-other", base=BRANCH)
    cloud.add(pulls={"7": cloud.pull(), "8": above})
    done = cloud.merge()
    assert "Moved #8 to main" in done.stdout
    assert cloud.writes() == [PUT, "PATCH pulls/8", "PUT pulls/8/update-branch"]
    assert cloud.now()["pulls"]["8"]["base"] == "main"


# ------------------------------------------------ the calls that write


class Api:
    """`gh api` that keeps what was sent; every other command is refused."""

    def __init__(self, fail=()):
        self.sent, self.fail = [], fail

    def __call__(self, args, cwd, timeout):
        if args[0] != "api":
            return 1, "", "HTTP 403: GitHub GraphQL is not available from here"
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        path = args[1].removeprefix("repos/{owner}/{repo}/")
        data = None
        if "--input" in args:
            with open(args[args.index("--input") + 1], encoding="utf-8") as fh:
                data = json.load(fh)
        self.sent.append((method, path, data))
        if (method, path) in self.fail:
            return 1, "", "gh: Validation Failed (HTTP 422)"
        return 0, "{}", ""


@pytest.mark.parametrize(
    ("args", "sent"),
    [
        (
            ("label", "create", "a", "--color", "D93F0B", "--description", "b c"),
            ("POST", "labels", {"name": "a", "color": "D93F0B", "description": "b c"}),
        ),
        (
            ("pr", "edit", "7", "--add-label", "a"),
            ("POST", "issues/7/labels", {"labels": ["a"]}),
        ),
        (("pr", "edit", "7", "--base", "x"), ("PATCH", "pulls/7", {"base": "x"})),
        (
            ("issue", "comment", "3", "--body", "$(x) `y`"),
            ("POST", "issues/3/comments", {"body": "$(x) `y`"}),
        ),
        (("pr", "update-branch", "7"), ("PUT", "pulls/7/update-branch", {})),
        (("pr", "ready", "7"), ("POST", "pulls/7/ccr/ready_for_review", {})),
    ],
)
def test_a_command_that_writes_goes_over_rest(monkeypatch, args, sent):
    monkeypatch.setitem(ship_rest.SEEN, "refused", False)
    api = Api()
    assert ship_rest.call(args, None, 30, api)[0] == 0
    assert api.sent == [sent]


def test_a_body_is_sent_from_its_file(monkeypatch, tmp_path):
    monkeypatch.setitem(ship_rest.SEEN, "refused", False)
    (tmp_path / "b.md").write_text("Closes #1\n")
    api = Api()
    args = ("pr", "edit", "7", "--body-file", str(tmp_path / "b.md"))
    assert ship_rest.call(args, None, 30, api)[0] == 0
    assert api.sent == [("PATCH", "pulls/7", {"body": "Closes #1\n"})]


def test_a_label_that_is_there_already_reads_as_gh_says_it(monkeypatch):
    monkeypatch.setitem(ship_rest.SEEN, "refused", False)
    api = Api(fail=[("POST", "labels")])
    rc, _, err = ship_rest.call(("label", "create", "a"), None, 30, api)
    assert rc == 1
    assert "already exists" in err
    monkeypatch.setitem(ship_rest.SEEN, "refused", False)
    api = Api(fail=[("POST", "labels"), ("GET", "labels/a")])
    rc, _, err = ship_rest.call(("label", "create", "a"), None, 30, api)
    assert rc == 1
    assert "already exists" not in err


def test_overlap_after_last_base_read_sends_only_one_merge(cloud):
    cloud.ready()
    other = cloud.second()
    other.passed()
    result = cloud.tmp / "second.json"
    cloud.add(hooks=[{"at": PUT, "capture": str(result), **merge_of(other)}])
    cloud.merge()
    assert len(cloud.merges()) == 1
    code, output = json.loads(result.read_text())
    assert code == 1
    assert "merge lock" in output and "Run ship.py merge again" in output


@pytest.mark.parametrize("at", ["POST git/refs", "GET git/ref/ship-locks/.*"])
def test_unavailable_lock_refuses_before_merge(cloud, at):
    cloud.ready(answers=[{"at": at, "code": 500, "message": "unavailable"}])
    done = cloud.merge(code=1)
    assert "lock" in last_line(done)
    assert not cloud.merges()


@pytest.mark.parametrize(
    "answer",
    [
        {
            "check_runs": [
                {"name": "lint", "status": "completed", "conclusion": "failure"}
            ]
        },
        {"check_runs": []},
        {"check_runs": [None]},
        {"check_runs": [{"name": "lint", "status": "in_progress", "conclusion": None}]},
    ],
)
def test_last_check_must_still_pass(cloud, answer):
    cloud.ready()
    path = f"GET commits/{cloud.head()}/check-runs"
    answer["total_count"] = len(answer["check_runs"])
    for run in answer["check_runs"]:
        if run:
            run["head_sha"] = cloud.head()
    cloud.add(
        hooks=[
            {
                "at": BASE,
                "run": [
                    sys.executable,
                    "-c",
                    "import json,sys; p=sys.argv[1]; s=json.load(open(p)); "
                    "s['answers']=json.loads(sys.argv[2]); json.dump(s,open(p,'w'))",
                    str(cloud.fake / "state.json"),
                    json.dumps([{"at": path, "data": answer}]),
                ],
            }
        ]
    )
    cloud.merge(code=1)
    assert not cloud.merges()


def test_rest_issue_advice(monkeypatch):
    import ship_links

    monkeypatch.setitem(ship_rest.SEEN, "refused", True)
    monkeypatch.setattr(ship_links, "CLOSE_WAITS", [])
    monkeypatch.setattr(ship_links, "issue_open", lambda *_: (True, ""))
    line = ship_links.check_closed(None, [1])[0]
    assert "gh api repos/{owner}/{repo}/issues/1" in line
    assert "gh api -X PATCH repos/{owner}/{repo}/issues/1 -f state=closed" in line


@pytest.mark.parametrize(
    "found", [{}, {"required_status_checks": {}}, {"required_pull_request_reviews": {}}]
)
def test_partial_protection_never_passes(found):
    with pytest.raises(ship_rest.Failed):
        unmet(protection=found)


def test_failed_merge_reply_cannot_confirm_a_merge_without_a_sha(monkeypatch):
    monkeypatch.setattr(ship_cloud, "gh_run", lambda *_: (1, "", "unavailable"))
    repo = SimpleNamespace(
        root=None,
        head="a" * 40,
        gh=lambda *a, **k: (0, '{"merged":true,"sha":null}', ""),
    )
    with pytest.raises(ship_cloud.Stopped):
        ship_cloud.ask(repo, 7, "merge", "", "main", "b" * 40)


def test_stale_checker_loses_the_right_to_merge(cloud, monkeypatch):
    cloud.ready()
    monkeypatch.setenv("FAKE_GH", str(cloud.fake))
    monkeypatch.setenv("PATH", cloud.env["PATH"])
    repo = SimpleNamespace(root=cloud.work, head=cloud.head())
    old = ship_cloud.MergeLock(repo, "main", 7, cloud.remote())
    old.acquire()
    monkeypatch.setattr(ship_cloud, "now", lambda: 10**11)
    new = ship_cloud.MergeLock(repo, "main", 7, cloud.remote())
    new.acquire()
    with pytest.raises(ship_rest.Failed):
        old.move("merging")
    new.move("merging")
    with pytest.raises(ship_rest.Failed):
        old.acquire()
    monkeypatch.setattr(ship_cloud, "now", lambda: 10**12)
    cloud.add(answers=[{"at": "GET pulls/7", "code": 500, "message": "offline"}])
    with pytest.raises(ship_rest.Failed):
        old.acquire()
    cloud.add(answers=[])
    old.acquire()
    with pytest.raises(ship_rest.Failed):
        new.move("idle")


@pytest.mark.parametrize(
    "found",
    [
        {"url": "https://example.test"},
        {"required_status_checks": {"checks": [], "contexts": False}},
        {"required_status_checks": None, "lock_branch": {"enabled": None}},
    ],
)
def test_partial_settings_cannot_disable_a_protection(found):
    with pytest.raises(ship_rest.Failed):
        unmet(protection=found)


def test_a_required_check_must_still_be_present_in_the_last_read(monkeypatch):
    head = "a" * 40
    answers = iter(
        [
            [
                {
                    "name": "build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "__typename": "CheckRun",
                }
            ],
            [],
        ]
    )
    monkeypatch.setattr(ship_cloud, "rollup", lambda *_: next(answers))
    monkeypatch.setattr(ship_rules, "rollup", ship_cloud.rollup)
    required = set()
    assert not unmet(rules=[checks_rule("build")], required=required)
    with pytest.raises(ship_rest.Failed):
        ship_cloud.final_checks(None, head, [], required)


def test_stale_merge_needs_proof_that_its_owner_finished(cloud, monkeypatch):
    cloud.ready()
    monkeypatch.setenv("FAKE_GH", str(cloud.fake))
    monkeypatch.setenv("PATH", cloud.env["PATH"])
    repo = SimpleNamespace(root=cloud.work, head=cloud.head())
    old = ship_cloud.MergeLock(repo, "main", 7, cloud.remote())
    old.acquire()
    old.move("merging")
    new = ship_cloud.MergeLock(repo, "main", 8, cloud.remote())
    cloud.add(answers=[{"at": "GET pulls/7", "data": {"merged": True}}])
    with pytest.raises(ship_rest.Failed):
        new.acquire()
    cloud.add(answers=[])
    repo.gh = lambda *a, timeout: ship_rest.run_gh(a, repo.root, timeout)
    ship_cloud.ask(repo, 7, "squash", "", "main", cloud.remote())
    pulls = cloud.now()["pulls"]
    made = pulls["7"]["merge_commit_sha"]
    pulls["7"]["merge_commit_sha"] = None
    cloud.add(pulls=pulls)
    with pytest.raises(ship_rest.Failed):
        new.acquire()
    pulls["7"]["merge_commit_sha"] = made
    pulls["7"]["merged_head"] = "b" * 40
    cloud.add(pulls=pulls)
    new.acquire()
    with pytest.raises(ship_rest.Failed):
        old.move("idle")


def test_cloud_report_conclusions(cloud):
    cloud.ready(
        checks=[
            ["lint", "completed", "success"],
            ["report", "completed", "skipped"],
            ["notes", "completed", "neutral"],
        ],
        rules=[checks_rule("report", "notes")],
    )
    cloud.merge()


@pytest.mark.parametrize("sha", ["head", "base", "unknown"])
def test_cloud_false_success(cloud, sha):
    cloud.ready()
    old = cloud.remote()
    value = {"head": cloud.head(), "base": old, "unknown": "a" * 40}[sha]
    cloud.add(answers=[{"at": PUT, "data": {"merged": True, "sha": value}}])
    out = cloud.merge(code=2).stdout
    assert "uncertain" in out and "Merged #" not in out
    state = cloud.now()
    assert cloud.remote() == old
    tip = state["locks"]["refs/ship-locks/main"]
    assert state["objects"][tip]["message"].startswith("ship merging ")


def test_cloud_advice(cloud, monkeypatch):
    import ship_links

    cloud.ready(pulls={})
    for result in (cloud.ship("status"), cloud.merge(code=1)):
        assert "gh pr" not in result.stdout
        assert "gh api" in result.stdout and "draft=true" in result.stdout
    monkeypatch.setitem(ship_rest.SEEN, "refused", True)
    assert "gh api" in ship_links.stuck(7, "", "error")[0]


def test_cloud_lock_wait(monkeypatch):
    monkeypatch.setattr(ship_cloud, "now", lambda: 1000)
    lock = ship_cloud.MergeLock(SimpleNamespace(root=None), "main", 7, "a" * 40)
    monkeypatch.setattr(lock, "read", lambda: lock.tip)
    data = {
        "sha": lock.tip,
        "tree": {"sha": lock.tip},
        "message": "ship checking 8 900 " + "a" * 32,
    }
    monkeypatch.setattr(lock.rest, "one", lambda _: data)
    with pytest.raises(ship_rest.Failed, match="500 seconds"):
        lock.acquire()


def test_cloud_lock_docs():
    doc = (SHIP.parents[3] / "docs-source/cloud.md").read_text()
    assert "refs/ship-locks/release%2Fx" in doc and "600" in doc


@pytest.mark.parametrize(
    "status,conclusion",
    [
        ("queued", ""),
        ("in_progress", ""),
        ("pending", ""),
        *[
            ("completed", word)
            for word in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED")
        ],
    ],
)
def test_cloud_late_check(monkeypatch, status, conclusion):
    run = {
        "__typename": "CheckRun",
        "name": "report",
        "status": status.upper(),
        "conclusion": conclusion,
    }
    monkeypatch.setattr(ship_cloud, "rollup", lambda *_: [run])
    reason = "did not pass" if conclusion else "still running"
    with pytest.raises(ship_rest.Failed, match="report.*" + reason):
        ship_cloud.final_checks(None, "head", [run], set())


def test_cloud_empty_results(cloud):
    cloud.workflow()
    cloud.git("add", ".github")
    cloud.commit("ci: expect checks")
    cloud.git("push", "origin", "HEAD")
    cloud.ready(checks=[])
    assert cloud.ship("merge", "--stay", "--timeout", "1", "--grace", "0").returncode
    assert not cloud.merges()


@pytest.mark.parametrize(
    "answer",
    [
        {"check_runs": []},
        {"check_runs": [], "total_count": 1},
        {"check_runs": [{"name": "lint", "conclusion": "success"}], "total_count": 1},
        {
            "check_runs": [
                {"name": "lint", "status": "completed", "conclusion": "success"}
            ],
            "total_count": 2,
        },
    ],
)
def test_incomplete_checks_at_both_reads(answer):
    head = "b" * 40
    for run in answer["check_runs"]:
        run["head_sha"] = head
    status = {"sha": head, "total_count": 0, "statuses": [], "state": "pending"}

    def gh(args, cwd, timeout):
        data = answer if "check-runs" in args[1] else status
        return 0, json.dumps(data), ""

    rest = ship_rest.Rest(["pr", "merge"], None, 30, gh)
    with pytest.raises(ship_rest.Failed):
        ship_rest.rollup(rest, head)
    with pytest.raises(ship_rest.Failed):
        ship_cloud.final_checks(rest, head, [], set())


@pytest.mark.parametrize("rule", [checks_rule(), pull_rule(allowed_merge_methods=[])])
def test_empty_rule_fails(rule):
    with pytest.raises(ship_rest.Failed):
        unmet([rule])


def test_reply_needs_the_merge_commit_on_the_base(monkeypatch):
    made = "c" * 40
    repo = SimpleNamespace(root=None, head="a" * 40, try_git=lambda *_: (1, "", ""))
    pr = {
        "number": 7,
        "merged": True,
        "state": "closed",
        "base": {"ref": "main"},
        "head": {"sha": repo.head},
        "merge_commit_sha": made,
    }
    monkeypatch.setattr(
        ship_cloud, "rest_of", lambda _: SimpleNamespace(one=lambda _: pr)
    )
    monkeypatch.setattr(ship_cloud, "base_now", lambda *_: "d" * 40)
    with pytest.raises(ship_cloud.Stopped, match="uncertain"):
        ship_cloud.confirmed(repo, 7, "main", "b" * 40, {"sha": made})


def test_lock_forbidden_restores_draft(cloud):
    cloud.ready(
        pulls={"7": cloud.pull(draft=True)},
        answers=[{"at": "POST git/refs", "code": 403, "message": "denied"}],
    )
    line = last_line(cloud.merge(code=1))
    assert cloud.now()["pulls"]["7"]["draft"]
    assert "may not merge" in line and "export" in line and "import" in line
    assert "again." not in line.replace("a draft again.", "")


@pytest.mark.parametrize("flags", [(), ("--allow-no-checks",)])
def test_cloud_without_ci(cloud, flags):
    cloud.ready(checks=[])
    cloud.merge(*flags)
    assert len(cloud.merges()) == 1


def test_shallow_merge_names_repair(cloud):
    cloud.ready()
    source = (cloud.tmp / "origin.git").as_uri()
    shallow = cloud.tmp / "shallow"
    cloud.git(
        "clone", "--depth=1", "--no-single-branch", "-b", BRANCH, source, str(shallow)
    )
    cloud.work = shallow
    done = cloud.merge("--dry-run", code=1)
    assert "git fetch --unshallow" in last_line(done)
    cloud.git("fetch", "--unshallow")
    assert cloud.git("merge-base", "origin/main", "HEAD")
