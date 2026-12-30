"""gh reads over REST where a session has no GraphQL API, in gh's own shape."""

import json

import pytest
import ship_rest

SAID = (
    "HTTP 403: GitHub GraphQL is not available from Claude Code sessions; use the "
    "REST API (gh api repos/{owner}/{repo}/...)."
)
HEAD = "a" * 40


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setitem(ship_rest.SEEN, "refused", False)


class Gh:
    """gh with GraphQL refused; `answers`: {path without its paging: JSON}."""

    def __init__(self, answers, refuse=SAID):
        self.answers, self.refuse, self.calls = answers, refuse, []

    def __call__(self, args, cwd, timeout):
        self.calls.append(args)
        if args[0] != "api":
            return 1, "", self.refuse
        path, _, paging = args[1].partition("per_page=100&page=")
        found = self.answers.get(path.rstrip("?&"))
        if found is None:
            return 1, "", "gh: Not Found (HTTP 404)"
        if paging and isinstance(found, list):
            n = int(paging)
            found = found[(n - 1) * 100 : n * 100]
        return 0, json.dumps(found), ""

    def ask(self, *args):
        return ship_rest.call(args, None, 30, self)

    def json(self, *args):
        rc, out, err = self.ask(*args)
        assert rc == 0, err
        return json.loads(out)


def pull(number=7, **over):
    data = {
        "number": number,
        "html_url": f"https://github.com/o/r/pull/{number}",
        "title": "feat: thing",
        "body": None,
        "state": "open",
        "draft": True,
        "merged_at": None,
        "head": {"ref": "feat/1-x", "sha": HEAD, "repo": {"full_name": "o/r"}},
        "base": {"ref": "main", "repo": {"full_name": "o/r"}},
        "user": {"login": "me"},
        "labels": [{"name": "bug"}],
    }
    data.update(over)
    return data


def detail(**over):
    more = {
        "mergeable": True,
        "mergeable_state": "clean",
        "requested_reviewers": [],
        "requested_teams": [],
    }
    return pull(**{**more, **over})


R = "repos/{owner}/{repo}"


def test_another_failure_of_gh_stays_what_it_was():
    gh = Gh({}, refuse="GraphQL: Could not resolve to an issue")
    assert gh.ask("issue", "view", "1", "--json", "state")[2] == gh.refuse
    assert len(gh.calls) == 1
    assert not ship_rest.rest_only()


def test_a_command_without_a_rest_form_stays_refused():
    gh = Gh({})
    assert gh.ask("pr", "merge", "7") == (1, "", SAID)
    assert ship_rest.rest_only()


def test_after_the_first_refusal_graphql_is_not_asked_again():
    gh = Gh({f"{R}/issues/3": {"number": 3, "state": "open"}})
    for _ in range(2):
        assert gh.json("issue", "view", "3", "--json", "state") == {"state": "OPEN"}
    assert [c[0] for c in gh.calls] == ["issue", "api", "api"]


@pytest.mark.parametrize(
    ("data", "state"),
    [
        ({"state": "closed"}, "CLOSED"),
        ({"state": "open", "pull_request": {"merged_at": None}}, "OPEN"),
        ({"state": "closed", "pull_request": {"merged_at": "x"}}, "MERGED"),
    ],
)
def test_the_state_of_an_issue_or_pull_request(data, state):
    gh = Gh({f"{R}/issues/3": {"number": 3, **data}})
    assert gh.json("issue", "view", "3", "--json", "state") == {"state": state}


def test_a_missing_issue_reads_as_gh_says_it():
    rc, _, err = Gh({}).ask("issue", "view", "3", "--json", "state")
    assert rc == 1
    assert "Could not resolve to an issue or pull request" in err


def test_the_body_of_an_issue_and_its_comments():
    gh = Gh(
        {
            f"{R}/issues/3": {"number": 3, "body": "- [ ] x"},
            f"{R}/issues/3/comments": [{"body": "one"}],
        }
    )
    assert gh.ask("issue", "view", "3", "--json", "body", "--jq", ".body")[1] == (
        "- [ ] x"
    )
    assert gh.json("issue", "view", "3", "--json", "comments") == {
        "comments": [{"body": "one"}]
    }


def pr_answers(data, **over):
    number = data["number"]
    return {
        f"{R}/pulls/{number}": data,
        f"{R}/pulls/{number}/reviews": [],
        f"{R}/rules/branches/main": [],
        f"{R}/branches/main": {"protected": False},
        f"{R}/commits/{HEAD}/check-runs": {"check_runs": [], "total_count": 0},
        f"{R}/commits/{HEAD}/status": {
            "statuses": [],
            "total_count": 0,
            "sha": HEAD,
            "state": "pending",
        },
        **over,
    }


REVIEW = ("pr", "view", "7", "--json", "reviewDecision,mergeStateStatus")


def decision(data, **over):
    return Gh(pr_answers(data, **over)).json(*REVIEW)["reviewDecision"]


RULE = {"type": "pull_request", "parameters": {"required_approving_review_count": 1}}
YES = {"state": "APPROVED", "user": {"login": "you"}}
NO = {"state": "CHANGES_REQUESTED", "user": {"login": "you"}}


def test_a_review_decision_leans_towards_a_review():
    ask = {f"{R}/rules/branches/main": [RULE]}
    locked = {f"{R}/branches/main": {"protected": True}}
    wants = {"required_pull_request_reviews": {"required_approving_review_count": 1}}
    reviews = f"{R}/pulls/7/reviews"
    assert decision(detail()) == ""
    assert decision(detail(), **ask) == "REVIEW_REQUIRED"
    assert decision(detail(), **ask, **{reviews: [YES]}) == "APPROVED"
    blocked = detail(mergeable_state="blocked")
    assert decision(blocked, **ask, **{reviews: [YES]}) == "REVIEW_REQUIRED"
    assert decision(detail(), **{reviews: [YES, NO]}) == "CHANGES_REQUESTED"
    assert decision(detail(), **{reviews: [NO, YES]}) == ""
    # a protection that cannot be read may ask for one
    assert decision(detail(), **locked) == "REVIEW_REQUIRED"
    path = f"{R}/branches/main/protection"
    assert Gh(pr_answers(detail(), **locked, **{path: {}})).ask(*REVIEW)[0] != 0
    assert decision(detail(), **locked, **{path: wants}) == "REVIEW_REQUIRED"


def test_the_checks_of_a_pull_request_are_all_read():
    run = {"name": "lint", "status": "completed", "conclusion": "failure"}
    runs = [{**run, "conclusion": "success"}] * 100 + [run]
    path = f"{R}/commits/{HEAD}/check-runs"
    gh = Gh(
        pr_answers(
            detail(),
            **{
                f"{R}/commits/{HEAD}/status": {
                    "statuses": [{"state": "pending", "context": "ci"}],
                    "total_count": 1,
                    "sha": HEAD,
                    "state": "pending",
                }
            },
        )
    )
    pages = {1: runs[:100], 2: runs[100:]}
    plain = gh.__call__

    def ask(args, cwd, timeout):
        if args[0] == "api" and args[1].startswith(path):
            page = int(args[1].rpartition("=")[2])
            return (
                0,
                json.dumps(
                    {
                        "check_runs": [dict(r, head_sha=HEAD) for r in pages[page]],
                        "total_count": 101,
                    }
                ),
                "",
            )
        return plain(args, cwd, timeout)

    out = ship_rest.call(
        ["pr", "view", "7", "--json", "statusCheckRollup"], None, 30, ask
    )[1]
    found = json.loads(out)["statusCheckRollup"]
    assert len(found) == 102
    assert found[100]["conclusion"] == "FAILURE"
    assert found[101]["state"] == "PENDING"


def test_the_pull_request_of_the_branch_is_the_open_one(monkeypatch):
    monkeypatch.setattr(ship_rest, "current_branch", lambda rest: "feat/1-x")
    rows = [pull(9, state="closed", merged_at="x"), pull(7)]
    path = f"{R}/pulls?state=all&head={{owner}}%3Afeat%2F1-x"
    gh = Gh({path: rows, **pr_answers(detail())})
    found = gh.json("pr", "view", "--json", "number,state,isCrossRepository")
    assert found == {"number": 7, "state": "OPEN", "isCrossRepository": False}
    rc, _, err = Gh({path: []}).ask("pr", "view", "--json", "number")
    assert rc == 1
    assert "no pull requests found" in err


def test_a_fork_is_told_from_the_repository():
    for repo in ({"full_name": "x/r"}, None):
        data = detail(head={"ref": "feat/1-x", "sha": HEAD, "repo": repo})
        gh = Gh(pr_answers(data))
        found = gh.json("pr", "view", "7", "--json", "isCrossRepository")
        assert found == {"isCrossRepository": True}


def test_a_list_filters_by_label_author_state_and_limit():
    rows = [
        pull(1, labels=[]),
        pull(2, user={"login": "you"}),
        pull(3),
        pull(4),
        pull(5, state="closed", merged_at="x"),
    ]
    gh = Gh({f"{R}/pulls?state=open": rows[:4], "user": {"login": "me"}})
    found = gh.json(
        "pr", "list", "--state", "open", "--label", "bug", "--author", "@me",
        "--json", "number", "--limit", "1",
    )  # fmt: skip
    assert found == [{"number": 3}]
    gh = Gh({f"{R}/pulls?state=closed&base=feat%2Fx": [pull(6, state="closed")]})
    asked = ("pr", "list", "--base", "feat/x", "--state", "merged", "--json", "number")
    assert gh.json(*asked) == []


def test_half_a_list_is_a_failure(monkeypatch):
    monkeypatch.setattr(ship_rest, "MAX_PAGES", 2)
    monkeypatch.setattr(ship_rest.Rest.pages, "__defaults__", ("", 2))
    gh = Gh({f"{R}/pulls?state=open": [pull(n) for n in range(300)]})
    rc, _, err = gh.ask("pr", "list", "--state", "open", "--json", "number")
    assert rc == 1
    assert "more than 200 entries" in err


def test_a_field_or_a_search_without_a_rest_form_fails():
    gh = Gh({f"{R}/issues/3": {"number": 3}, f"{R}/issues?state=open": []})
    assert "no REST form" in gh.ask("issue", "view", "3", "--json", "milestone")[2]
    asked = ("issue", "list", "--search", "is:open x", "--json", "number")
    assert "no REST form" in gh.ask(*asked)[2]


def test_the_owner_issues_are_found_by_their_title():
    rows = [
        {"number": 1, "title": "Pull request #7 needs the owner", "state": "open"},
        {"number": 2, "title": "another", "state": "open"},
        {"number": 4, "title": "x needs the owner", "pull_request": {"url": "x"}},
    ]
    gh = Gh({f"{R}/issues?state=open&creator=me": rows, "user": {"login": "me"}})
    found = gh.json(
        "issue", "list", "--state", "open", "--author", "@me",
        "--search", '"needs the owner" in:title', "--json", "number",
    )  # fmt: skip
    assert found == [{"number": 1}]


def test_the_repository_and_what_the_account_may_do():
    data = {
        "full_name": "o/r",
        "default_branch": "main",
        "allow_squash_merge": True,
        "permissions": {"admin": False, "push": True, "pull": True},
    }
    fields = "nameWithOwner,defaultBranchRef,squashMergeAllowed,viewerPermission"
    found = Gh({"repos/o/r": data}).json("repo", "view", "o/r", "--json", fields)
    assert found == {
        "nameWithOwner": "o/r",
        "defaultBranchRef": {"name": "main"},
        "squashMergeAllowed": True,
        "viewerPermission": "WRITE",
    }


def test_an_issue_is_opened_with_its_text_from_a_file(tmp_path):
    body = tmp_path / "body.md"
    body.write_text("$(touch pwned) `x`\n")
    sent = []

    def gh(args, cwd, timeout):
        if args[0] != "api":
            return 1, "", SAID
        if args[1] == "user":
            return 0, '{"login": "me"}', ""
        with open(args[args.index("--input") + 1], encoding="utf-8") as fh:
            sent.append((args[1], json.load(fh)))
        return 0, '{"html_url": "https://github.com/o/r/issues/9"}', ""

    out = ship_rest.call(
        ["issue", "create", "--title", "t", "--body-file", str(body), "--label=a",
         "--label=b", "--assignee=@me", "--repo", "o/r"],
        None, 30, gh,
    )  # fmt: skip
    assert out == (0, "https://github.com/o/r/issues/9", "")
    assert sent == [
        (
            "repos/o/r/issues",
            {
                "title": "t",
                "body": "$(touch pwned) `x`\n",
                "labels": ["a", "b"],
                "assignees": ["me"],
            },
        )
    ]


@pytest.mark.parametrize(
    "path,data",
    [
        ("branches/main", {}),
        ("rules/branches/main", [None]),
        ("rules/branches/main", [{"type": "pull_request"}]),
        ("pulls/7/reviews", [{}]),
    ],
)
def test_incomplete_review_data_refuses(path, data):
    gh = Gh(pr_answers(detail(), **{f"{R}/{path}": data}))
    assert gh.ask(*REVIEW)[0] != 0


def test_an_approval_does_not_replace_unreadable_protection():
    gh = Gh(
        pr_answers(
            detail(),
            **{
                f"{R}/branches/main": {"protected": True},
                f"{R}/pulls/7/reviews": [YES],
            },
        )
    )
    assert gh.ask(*REVIEW)[0] != 0


def test_a_short_check_page_never_hides_a_failure():
    gh = Gh(
        pr_answers(
            detail(),
            **{
                f"{R}/commits/{HEAD}/check-runs": {"total_count": 1, "check_runs": []},
            },
        )
    )
    assert gh.ask("pr", "view", "7", "--json", "statusCheckRollup")[0] != 0


@pytest.mark.parametrize(
    ("endpoint", "answer"),
    [
        ("status", {"sha": "b" * 40, "statuses": [], "total_count": 0}),
        ("check-runs", {"check_runs": [{"head_sha": "b" * 40}], "total_count": 1}),
        ("check-runs", {"check_runs": []}),
        ("status", {"statuses": [], "total_count": 0, "sha": HEAD, "state": "failure"}),
    ],
)
def test_unverified_check_results_refuse(endpoint, answer):
    gh = Gh(pr_answers(detail(), **{f"{R}/commits/{HEAD}/{endpoint}": answer}))
    assert gh.ask("pr", "view", "7", "--json", "statusCheckRollup")[0] != 0


def test_a_red_combined_status_cannot_pass_as_green():
    status = {
        "sha": HEAD,
        "state": "failure",
        "total_count": 1,
        "statuses": [{"context": "build", "state": "success"}],
    }
    gh = Gh(pr_answers(detail(), **{f"{R}/commits/{HEAD}/status": status}))
    assert gh.ask("pr", "view", "7", "--json", "statusCheckRollup")[0] != 0


@pytest.mark.parametrize("field", ["name", "status", "conclusion"])
def test_incomplete_green_run(field):
    run = dict(name="lint", status="completed", conclusion="success", head_sha=HEAD)
    del run[field]
    answer = {"total_count": 1, "check_runs": [run]}
    gh = Gh(pr_answers(detail(), **{f"{R}/commits/{HEAD}/check-runs": answer}))
    assert gh.ask("pr", "view", "7", "--json", "statusCheckRollup")[0]


@pytest.mark.parametrize(
    "field",
    ["draft", "requested_reviewers", "requested_teams", "labels", "state", "mergeable"],
)
def test_incomplete_pr_gate(field):
    data = detail()
    del data[field]
    gh = Gh(pr_answers(data))
    fields = "isDraft,reviewRequests,labels,state,mergeable"
    assert gh.ask("pr", "view", "7", "--json", fields)[0]
