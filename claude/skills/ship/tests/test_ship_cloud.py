"""`ship.py merge` in a cloud session, where GitHub answers over REST only."""

import pytest
import ship_rest
from ship_fixtures import BRANCH, last_line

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
        import json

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
