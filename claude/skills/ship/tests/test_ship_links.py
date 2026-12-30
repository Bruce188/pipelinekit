"""The linked gate and the follow-up of a merge for the issues a pull request closes."""

import json
import os
import tempfile
from types import SimpleNamespace

import pytest
import ship_links
from ship_fixtures import BRANCH, gates, last_line, ref, refused, ship

TEAM = "feat/2-base"  # a working branch other than the default one, main


def release(number=12, login="me", body="Release notes", cross=False, into="main"):
    return {
        "number": number,
        "author": {"login": login},
        "body": body,
        "isCrossRepository": cross,
        "baseRefName": into,
    }


def onto(sb, base, pr):
    """The pull request's fields, with its base pushed as a copy of main."""
    if not base:
        return pr or {}
    sb.git("push", "-q", "origin", f"main:{base}")
    return {"baseRefName": base, **(pr or {})}


def passed(sb, base=None):
    """A judge record and a passed test record against `base`."""
    if not base:
        return sb.passed()
    sb.judged(base=base, base_ref=f"refs/remotes/origin/{base}")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr


def linked(sb, pr=None, base=None, **state):
    """The linked gate of `ship.py status`: (state, detail)."""
    sb.state(pr=sb.pr(**onto(sb, base, pr)), **state)
    done = sb.ship("status", "--json", "--exit-zero")
    assert done.returncode == 0, done.stdout + done.stderr
    found = gates(done)["linked"]
    return found["state"], found["detail"]


def merged(sb, pr=None, base=None, **state):
    """Merge #7 and return what ship printed, one line each."""
    over = {"isDraft": False, "mergeStateStatus": "CLEAN", **onto(sb, base, pr)}
    sb.state(pr=sb.pr(**over), **state)
    passed(sb, base)
    done = sb.ship("merge", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    into = over.get("baseRefName", "main")
    assert last_line(done) == f"Merged #7 into {into} (squash) at {sb.head()[:7]}."
    assert [row[2] for row in sb.calls("pr merge")] == ["7"]
    assert sb.calls("pr ready") == [] and sb.calls("pr review") == []
    assert list((sb.tmp / "tmpdir").glob("ship-body-*")) == []
    lines = done.stdout.strip().splitlines()
    # The merge is said at once, before the follow-up; the outcome comes last.
    first = next(i for i, x in enumerate(lines) if x.startswith("Merged #7 "))
    assert lines[first].endswith("; checking its issues...")
    assert lines.count(lines[-1]) == 1 and "Traceback" not in done.stderr
    return lines


def states(sb):
    """The `gh issue view N --json state` calls: whether an issue was closed."""
    return [row for row in sb.calls("issue view") if row[-1] == "state"]


def fake_repo(answer=(0, "{}", ""), default="main", user="me"):
    info = {"nameWithOwner": "o/r", "defaultBranchRef": {"name": default}}
    return SimpleNamespace(
        info=lambda: info, user=lambda: user, gh=lambda *args, **more: answer
    )


# ---------------------------------------------------------------- reading the body


def test_named_tells_closing_listed_and_misspelt_issues_apart():
    found = ship_links.named(
        "Fixes #3 and #4\nCloses: #5\nResolves #6, #7 & #8\nClosing #9\n"
        "Refs #10, see issue #11, part of #12\n<!-- Closes #13 -->\nfixs #14"
    )
    assert found == {
        3: ("closes", "Fixes"),
        4: ("only", "Fixes", 3),
        5: ("closes", "Closes"),
        6: ("closes", "Resolves"),
        7: ("only", "Resolves", 6),
        8: ("only", "Resolves", 6),
        9: ("word", "Closing #9"),
        14: ("word", "fixs #14"),
    }
    assert ship_links.closed_by("Closes #1, #2\nfixed #3") == {1, 3}


def test_the_issue_of_the_branch_comes_first():
    assert ship_links.wanted("feat/260-issue-links", "Closes #4")[0] == [260, 4]
    assert ship_links.wanted("fix/12", "Closes #12")[0] == [12]
    for head in ("release/2.0", "feat/v2-thing", "260-thing", "main"):
        assert ship_links.wanted(head, "")[0] == []


# ------------------------------------------------------------ into the default branch


def test_linked_passes_when_github_lists_the_issue(sb):
    assert linked(sb) == ("pass", "closes #1 on the merge into main")


def test_linked_passes_for_one_keyword_per_issue(sb):
    pr = {
        "body": "Closes #1\nCloses #2\nFixes: #3",
        "closingIssuesReferences": [ref(1), ref(2), ref(3)],
    }
    assert linked(sb, pr) == ("pass", "closes #1, #2 and #3 on the merge into main")


def test_linked_fails_without_a_keyword(sb):
    pr = {"body": "Adds the thing.", "closingIssuesReferences": []}
    assert linked(sb, pr) == (
        "fail",
        "#1 is not linked: the branch names it, the body has no `Closes #1` line "
        "(or `Part of #1` when this pull request does only part of it)",
    )


def test_linked_fails_on_a_misspelt_keyword(sb):
    pr = {"body": "Closing #1", "closingIssuesReferences": []}
    assert linked(sb, pr) == (
        "fail",
        "#1 is not linked: `Closing #1` is not a closing keyword; write `Closes #1`, "
        "or reword the sentence if #1 is only mentioned",
    )


def test_linked_fails_when_one_keyword_lists_several_issues(sb):
    pr = {"body": "Closes #1, #2", "closingIssuesReferences": [ref(1)]}
    assert linked(sb, pr) == (
        "fail",
        "#2 is not linked: it follows `Closes #1`, which closes only #1; "
        "give #2 a `Closes #2` line of its own",
    )


def test_linked_names_every_issue_that_is_not_linked(sb):
    pr = {"body": "Fixes #1 and #2\nClosing #3", "closingIssuesReferences": [ref(1)]}
    assert linked(sb, pr) == (
        "fail",
        "#2 is not linked: it follows `Fixes #1`, which closes only #1; give #2 a "
        "`Closes #2` line of its own; #3 is not linked: `Closing #3` is not a "
        "closing keyword; write `Closes #3`, or reword the sentence if #3 is only "
        "mentioned",
    )


def test_linked_fails_when_github_does_not_list_a_named_issue(sb):
    want = (
        "fail",
        "#1 is not linked: the body says `Closes #1`, but GitHub does not list #1 "
        "among the issues it closes; check that it is an issue of this repository",
    )
    assert linked(sb, {"closingIssuesReferences": []}) == want
    assert linked(sb, {"closingIssuesReferences": [ref(1, "x/y")]}) == want


def test_linked_ignores_issues_in_html_comments(sb):
    pr = {"body": "<!-- Closes #9 -->\nCloses #1"}
    assert linked(sb, pr) == ("pass", "closes #1 on the merge into main")


def test_linked_passes_when_no_issue_is_named(sb):
    pr = {
        "headRefName": "chore/tidy",
        "body": "Tidies up.",
        "closingIssuesReferences": [],
    }
    assert linked(sb, pr) == (
        "pass",
        "no issue named: the branch name has no issue number "
        "(<type>/<issue#>-<slug>) and the body no `Closes #N` line",
    )


def test_linked_fails_with_the_reason_when_gh_cannot_answer(sb):
    assert linked(sb, links_error="HTTP 502: Bad Gateway") == (
        "fail",
        "cannot read the issues #7 closes: HTTP 502: Bad Gateway",
    )
    asked = [row for row in sb.calls("pr view") if "7" in row]
    assert asked
    assert all(r == ["pr", "view", "7", "--json", "body,closingIssuesReferences"]
               for r in asked)  # fmt: skip


def test_linked_fails_on_an_unreadable_answer():
    found = ship_links.linked_gate(fake_repo((0, "[]", "")), {"number": 7})
    assert (
        found["detail"]
        == "cannot read the issues #7 closes: unreadable answer from gh pr view"
    )


def test_merge_refuses_an_issue_that_is_not_linked(sb):
    sb.state(pr=sb.pr(body="Closes #2", closingIssuesReferences=[ref(2)]))
    sb.passed()
    done = refused(sb, "linked", 1)
    assert last_line(done) == (
        "Not merged: linked: #1 is not linked: the branch names it, the body has no "
        "`Closes #1` line (or `Part of #1` when this pull request does only part of "
        "it)."
    )


# ---------------------------------------------------------------- into another branch


def test_linked_names_the_release_pull_request_that_closes_the_issue(sb):
    assert linked(sb, base=TEAM, release_prs=[release()]) == (
        "pass",
        "GitHub does not close #1 on a merge into feat/2-base; the release pull "
        "request #12 (feat/2-base -> main) will: ship adds the `Closes` lines to it "
        "after the merge",
    )
    asked = [row for row in sb.calls("pr list") if "--head" in row][-1]
    assert "--base" not in asked
    assert asked[asked.index("--head") + 1] == TEAM
    assert asked[asked.index("--state") + 1] == "open"


def test_linked_says_when_someone_else_opened_the_release_pull_request(sb):
    found = linked(sb, base=TEAM, release_prs=[release(login="them\x1b[2J")])
    assert found == (
        "pass",
        "GitHub does not close #1 on a merge into feat/2-base; the release pull "
        "request #12 (feat/2-base -> main) will: it was opened by them [2J, so ship "
        "prints the "
        "`Closes` lines to add after the merge",
    )


def test_linked_says_when_the_release_pull_request_already_closes_the_issue(sb):
    found = linked(sb, base=TEAM, release_prs=[release(body="Closes #1")])
    assert found == (
        "pass",
        "GitHub does not close #1 on a merge into feat/2-base; the release pull "
        "request #12 (feat/2-base -> main) already closes #1",
    )


def test_linked_says_what_to_do_when_no_release_pull_request_is_open(sb):
    other_repo = release(number=3, cross=True)
    for prs in ([], [other_repo]):
        assert linked(sb, base=TEAM, release_prs=prs) == (
            "pass",
            "GitHub does not close #1 on a merge into feat/2-base; no pull request "
            "from feat/2-base is open: give the one you open one `Closes #N` line "
            "per issue",
        )


def test_linked_takes_the_oldest_open_release_pull_request(sb):
    found = linked(sb, base=TEAM, release_prs=[release(20), release(12, "them")])
    assert found == (
        "pass",
        "GitHub does not close #1 on a merge into feat/2-base; the release pull "
        "request #12 (feat/2-base -> main) will: it was opened by them, so ship "
        "prints the `Closes` lines to add after the merge",
    )


def test_merge_refuses_when_github_cannot_list_release_pull_requests(sb):
    sb.state(pr=sb.pr(**onto(sb, TEAM, {})), release_error="HTTP 502")
    passed(sb, TEAM)
    done = refused(sb, "linked", 1)
    assert last_line(done) == (
        "Not merged: linked: GitHub does not close #1 on a merge into feat/2-base, and "
        "cannot find the pull request from feat/2-base: HTTP 502."
    )


# ---------------------------------------------------------------- after the merge


def test_merge_into_the_default_branch_checks_the_issue_closed(sb):
    out = merged(sb)
    assert out[-2] == "Closed: #1."
    assert states(sb) == [["issue", "view", "1", "--json", "state"]]


def test_merge_waits_a_moment_for_github_to_close_the_issue(sb):
    out = merged(sb, issues={"1": ["OPEN", "CLOSED"]})
    assert out[-2] == "Closed: #1."
    assert len(states(sb)) == 2


def test_merge_says_which_issues_are_still_open(sb):
    pr = {"body": "Closes #1\nCloses #2", "closingIssuesReferences": [ref(1), ref(2)]}
    out = merged(sb, pr, issues={"1": "CLOSED", "2": "OPEN"})
    assert out[-3:-1] == [
        "Closed: #1.",
        "#2 was not closed within 0.05 s of the merge; check again with gh issue "
        "view 2, and close it with gh issue close 2 if GitHub does not.",
    ]
    assert [row[2] for row in states(sb)] == ["1"] + ["2"] * 5


def test_merge_says_which_issues_it_could_not_read(sb):
    out = merged(sb, issues={})
    assert out[-2] == (
        "Could not read #1: GraphQL: Could not resolve to an issue or pull request "
        "with the number of 1."
    )


def test_merge_into_another_branch_adds_the_lines_to_the_release_pull_request(sb):
    body = "Release notes \u2014 caf\u00e9\n"
    out = merged(sb, base=TEAM, release_prs=[release(body=body)])
    assert (
        out[-2]
        == "Added to the release pull request #12 (feat/2-base -> main): Closes #1."
    )
    assert sb.edits() == [{"number": "12", "body": f"{body.rstrip()}\n\nCloses #1\n"}]
    edit = sb.calls("pr edit")[0]
    assert edit[:4] == ["pr", "edit", "12", "--body-file"]
    assert edit[4].startswith(str(sb.tmp / "tmpdir" / "ship-body-"))
    assert ["pr", "view", "12", "--json", "body"] in sb.all_calls()


def test_merge_adds_only_the_lines_the_release_pull_request_lacks(sb):
    pr = {"body": "Closes #1\nCloses #2"}
    out = merged(sb, pr, base=TEAM, release_prs=[release(body="Closes #1")])
    assert (
        out[-2]
        == "Added to the release pull request #12 (feat/2-base -> main): Closes #2."
    )
    assert sb.edits() == [{"number": "12", "body": "Closes #1\n\nCloses #2\n"}]


def test_merge_adds_one_line_per_issue_to_an_empty_body(sb):
    pr = {"body": "Closes #1, #2"}
    merged(sb, pr, base=TEAM, release_prs=[release(body="")])
    assert sb.edits() == [{"number": "12", "body": "Closes #1\nCloses #2\n"}]


def test_merge_leaves_a_release_pull_request_that_already_closes_the_issue(sb):
    out = merged(sb, base=TEAM, release_prs=[release(body="Fixes #1")])
    assert (
        out[-2]
        == "The release pull request #12 (feat/2-base -> main) already closes #1."
    )
    assert sb.calls("pr edit") == []


def test_merge_prints_the_lines_when_someone_else_opened_the_release(sb):
    out = merged(sb, base=TEAM, release_prs=[release(login="them")])
    assert out[-3:-1] == [
        "The release pull request #12 (feat/2-base -> main) was opened by them: add "
        "these lines to its body:",
        "  Closes #1",
    ]
    assert sb.calls("pr edit") == []


def test_merge_prints_the_lines_when_no_release_pull_request_is_open(sb):
    out = merged(sb, base=TEAM)
    assert out[-3:-1] == [
        "GitHub does not close #1 on a merge into feat/2-base, and no pull request "
        "from feat/2-base is open. When you open the pull request from feat/2-base, "
        "put these lines in its body:",
        "  Closes #1",
    ]


def test_merge_prints_the_lines_when_the_edit_fails(sb):
    out = merged(sb, base=TEAM, release_prs=[release()], edit_error="HTTP 403")
    assert out[-3:-1] == [
        "Could not edit the release pull request #12 (feat/2-base -> main): HTTP 403. "
        "Add these lines to its body:",
        "  Closes #1",
    ]


STUCK = (
    "Could not follow up the issues of #7: {}. Check them with gh pr view 7 --json "
    "body,closingIssuesReferences; a merge into a branch other than the default "
    "one needs this line in the pull request from its base branch:"
)


def test_after_merge_never_raises():
    pr = {"number": 7, "baseRefName": "main", "headRefName": BRANCH}
    assert ship.after_merge(fake_repo((1, "", "HTTP 502")), pr) == [
        STUCK.format("cannot read the issues it closes: HTTP 502"),
        "  Closes #1",
    ]

    def broken():
        raise ship.ToolError("gh repo view: HTTP 401")

    repo = SimpleNamespace(info=broken)
    assert ship.after_merge(repo, pr) == [
        STUCK.format("gh repo view: HTTP 401"),
        "  Closes #1",
    ]

    def wrong():
        raise KeyError("login")

    repo = SimpleNamespace(info=wrong)
    assert ship.after_merge(repo, {**pr, "headRefName": "chore/tidy"}) == [
        "Could not follow up the issues of #7: KeyError: 'login'. Check them with gh "
        "pr view 7 --json body,closingIssuesReferences; a merge into a branch other "
        "than the default one needs one `Closes #N` line per issue in the pull "
        "request from its base branch."
    ]


def test_after_merge_says_when_it_cannot_find_the_release_pull_request():
    answers = iter([(0, json.dumps({"body": "Closes #1"}), ""), (1, "", "HTTP 502")])
    repo = fake_repo()
    repo.gh = lambda *args, **more: next(answers)
    pr = {"number": 7, "baseRefName": TEAM, "headRefName": BRANCH}
    assert ship.after_merge(repo, pr) == [
        "Could not find the pull request from feat/2-base: HTTP 502. Put these lines "
        "in the body of the pull request from feat/2-base:",
        "  Closes #1",
    ]


# ------------------------------------------------------------------ keywords in code

QUOTED = (
    "Closes #1\n\nOne line per issue: `Closes #5, #6` closes only #5.\n"
    "```\nFixes #7\n```\n"
)


def test_named_skips_keywords_quoted_in_code():
    for body in (
        "Say `Closes #1, #2` once per issue",
        "``Fixes #3 ` here``",
        "```\nFixes #3\n```",
        "  ~~~~ md\nCloses #4\n~~~\nResolves #5\n~~~~",
        "```sh\nCloses #6\n",
        "<!-- Closes #7",
    ):
        assert ship_links.named(body) == {}, body
        assert ship_links.closed_by(body) == set(), body
    for body in (
        "```\nx\n```\nCloses #8 and `y`",
        "`<!--` stays\nCloses #8",
        "a ` tick\n\nCloses #8 then `x`",
        "```\r\nFixes #3\r\n```\r\nCloses #8\r\n",
    ):
        assert ship_links.named(body) == {8: ("closes", "Closes")}, body


def test_linked_ignores_keywords_quoted_in_code(sb):
    pr = {"body": QUOTED, "closingIssuesReferences": [ref(1)]}
    assert linked(sb, pr) == ("pass", "closes #1 on the merge into main")


def test_merge_carries_no_keyword_quoted_in_code(sb):
    merged(sb, {"body": QUOTED}, base=TEAM, release_prs=[release(body="")])
    assert sb.edits() == [{"number": "12", "body": "Closes #1\n"}]


# ------------------------------------------------- a misspelt keyword, another base

MISSPELT = (
    "#4 is not linked: `Fixing #4` is not a closing keyword; write `Closes #4`, or "
    "reword the sentence if #4 is only mentioned"
)


def test_linked_fails_on_a_misspelt_keyword_into_another_branch(sb):
    pr = {"body": "Closes #1\nFixing #4 later"}
    assert linked(sb, pr, base=TEAM, release_prs=[release()]) == ("fail", MISSPELT)


def test_merge_refuses_a_misspelt_keyword_into_another_branch(sb):
    pr = onto(sb, TEAM, {"body": "Closes #1\nFixing #4 later"})
    sb.state(pr=sb.pr(**pr), release_prs=[release()])
    passed(sb, TEAM)
    done = refused(sb, "linked", 1)
    assert last_line(done) == f"Not merged: linked: {MISSPELT}."
    assert sb.edits() == []


# ------------------------------------------------------------- part of the issue

PART = "part of #1: this merge does not close it"


def test_the_body_can_say_it_does_part_of_the_branch_issue():
    assert ship_links.wanted("feat/1-x", "Part of #1") == ([], {}, 1)
    assert ship_links.wanted("feat/1-x", "Refs: #1\nCloses #1")[::2] == ([1], None)
    assert ship_links.wanted("feat/1-x", "Part of #2")[::2] == ([1], None)
    assert ship_links.wanted("feat/1-x", "`Part of #1`")[::2] == ([1], None)


def test_linked_passes_for_part_of_the_branch_issue(sb):
    for body in ("Part of #1", "Refs #1", "refs: #1\n`Closes #1`"):
        pr = {"body": body, "closingIssuesReferences": []}
        assert linked(sb, pr) == ("pass", PART), body


def test_linked_names_the_issues_closed_beside_the_part_done(sb):
    pr = {"body": "Part of #1\nCloses #2", "closingIssuesReferences": [ref(2)]}
    assert linked(sb, pr) == ("pass", f"closes #2 on the merge into main; {PART}")
    pr = {"body": "Part of #1", "closingIssuesReferences": [ref(1)]}
    assert linked(sb, pr) == ("pass", "closes #1 on the merge into main")


def test_linked_into_another_branch_for_part_of_the_issue(sb):
    assert linked(sb, {"body": "Part of #1"}, base=TEAM) == ("pass", PART)
    pr = {"body": "Part of #1\nCloses #2"}
    assert linked(sb, pr, base=TEAM, release_prs=[release(body="Closes #2")]) == (
        "pass",
        "GitHub does not close #2 on a merge into feat/2-base; the release pull "
        f"request #12 (feat/2-base -> main) already closes #2; {PART}",
    )


def test_merge_carries_no_line_for_part_of_the_issue(sb):
    out = merged(sb, {"body": "Part of #1"}, base=TEAM, release_prs=[release()])
    assert sb.calls("pr edit") == [] and states(sb) == []
    assert not [line for line in out if "Closes" in line]


# ---------------------------------------------------------------- error paths


def test_linked_fails_when_github_names_no_default_branch():
    repo = fake_repo()
    repo.info = lambda: {"nameWithOwner": "o/r"}
    found = ship_links.linked_gate(repo, {"number": 7, "baseRefName": "main"})
    assert (found["state"], found["detail"]) == (
        "fail",
        "gh repo view did not name the default branch",
    )


def test_linked_fails_on_an_unreadable_list_of_release_pull_requests():
    answers = iter([(0, json.dumps({"body": "Closes #1"}), ""), (0, "{}", "")])
    repo = fake_repo()
    repo.gh = lambda *args, **more: next(answers)
    found = ship_links.linked_gate(repo, {"number": 7, "baseRefName": TEAM})
    assert (found["state"], found["detail"]) == (
        "fail",
        "GitHub does not close #1 on a merge into feat/2-base, and cannot find the "
        "pull request from feat/2-base: unreadable answer from gh pr list",
    )


def test_linked_cleans_the_name_of_the_default_branch():
    body = {"body": "Closes #1", "closingIssuesReferences": [ref(1)]}
    repo = fake_repo((0, json.dumps(body), ""), default="main\x9b2J")
    found = ship_links.linked_gate(repo, {"number": 7, "baseRefName": "main\x9b2J"})
    assert found["detail"] == "closes #1 on the merge into main 2J"


def test_check_closed_says_when_an_answer_is_unreadable(monkeypatch):
    monkeypatch.setattr(ship_links.time, "sleep", lambda wait: None)
    for said in ("[]", "{}", '{"state": 3}', "nope"):
        assert ship_links.check_closed(fake_repo((0, said, "")), [1]) == [
            "Could not read #1: unreadable answer from gh issue view."
        ], said


def test_merge_says_when_gh_cannot_read_the_issue(sb):
    out = merged(sb, issue_error="HTTP 502")
    assert out[-2] == "Could not read #1: HTTP 502."


def test_check_closed_reads_an_open_issue_again_with_longer_pauses(monkeypatch):
    monkeypatch.setenv("SHIP_POLL_SECONDS", "15")
    slept = []
    monkeypatch.setattr(ship_links.time, "sleep", slept.append)
    states = ["OPEN", "OPEN", "OPEN", "CLOSED"]

    def gh(*args, **more):
        return (
            0,
            json.dumps({"state": states.pop(0) if len(states) > 1 else states[0]}),
            "",
        )

    repo = fake_repo()
    repo.gh = gh
    assert ship_links.check_closed(repo, [1]) == ["Closed: #1."]
    assert slept == [1, 2, 4]
    slept.clear()
    repo.gh = lambda *args, **more: (0, '{"state": "OPEN"}', "")
    assert ship_links.check_closed(repo, [1]) == [
        "#1 was not closed within 15 s of the merge; check again with gh issue view "
        "1, and close it with gh issue close 1 if GitHub does not."
    ]
    assert slept == [1, 2, 4, 8]


def answering(*answers):
    """A repository whose gh calls get `answers` in turn."""
    left = iter(answers)
    repo = fake_repo()
    repo.gh = lambda *args, **more: next(left)
    return repo


MALFORMED = [
    3,
    {"number": "12", "baseRefName": "main"},
    {"number": 12, "baseRefName": 3},
    {"number": True, "baseRefName": "main"},
]


def listing(entries):
    return answering((0, json.dumps(entries), ""))


def test_release_pr_passes_over_malformed_entries():
    assert ship_links.release_pr(listing(MALFORMED), TEAM, "main") == (None, "")
    for bad in MALFORMED:
        found = ship_links.release_pr(listing([bad, release()]), TEAM, "main")
        assert found == (release(), ""), bad


def no_room(*args, **more):
    raise OSError(28, "No space left on device")


def full(fd, *args, **more):
    os.close(fd)
    raise OSError(28, "No space left on device")


def test_merge_prints_the_lines_when_it_cannot_write_the_new_body(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    pr = {"number": 7, "baseRefName": TEAM}
    for where, broken in ((tempfile, no_room), (os, full)):
        repo = answering(
            (0, json.dumps({"body": "Closes #1"}), ""), (0, json.dumps([release()]), "")
        )
        name = "mkstemp" if where is tempfile else "fdopen"
        with monkeypatch.context() as patch:
            patch.setattr(where, name, broken)
            out = ship.after_merge(repo, pr)
        assert out == [
            "Could not edit the release pull request #12 (feat/2-base -> main): cannot "
            "write the new body: [Errno 28] No space left on device. Add these lines "
            "to its body:",
            "  Closes #1",
        ], name
        assert list(tmp_path.iterdir()) == []


# ------------------------------------------------------- keywords and their look-alikes


@pytest.mark.parametrize(
    "word", ["Closing", "fixs", "Resolving", "closs", "fixd", "resloves", "Fixing"]
)
def test_a_misspelt_keyword_is_flagged(word):
    assert ship_links.named(f"{word} #4") == {4: ("word", f"{word} #4")}


@pytest.mark.parametrize(
    "word",
    ["fixture", "fixup", "closure", "resolution", "files", "clone", "mixed", "loses"],
)
def test_a_word_that_only_starts_like_a_keyword_is_not(word):
    assert ship_links.named(f"{word} #4") == {}


# ---------------------------------------------------------------- odd answers from gh


def test_merge_refuses_an_unreadable_body(sb):
    odd = [{"number": 4, "repository": {"owner": "x"}}]
    pr = {"body": 5, "closingIssuesReferences": odd}
    sb.on_main("CLAUDE.md", "Acceptance test: off\n")  # the branch names no issue
    sb.state(
        pr=sb.pr(isDraft=False, mergeStateStatus="CLEAN", headRefName="chore/odd"),
        links=pr,
        issues={"4": "CLOSED"},
    )
    sb.passed()
    done = refused(sb, "linked", 1)
    assert "cannot read the pull request body" in last_line(done)
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize(
    ("item", "want"),
    [
        ("x", []),
        ({"repository": {"name": "r", "owner": {"login": "o"}}}, []),
        ({"number": "7"}, []),
        ({"number": 4}, [4]),
        ({"number": 4, "repository": "o/r"}, [4]),
        ({"number": 4, "repository": {"owner": "x"}}, [4]),
        ({"number": 5, "repository": {"name": "R", "owner": {"login": "O"}}}, [5]),
        ({"number": 6, "repository": {"name": "r", "owner": {"login": "other"}}}, []),
    ],
)
def test_github_closes_reads_only_what_it_can(item, want):
    assert ship_links.github_closes({"closingIssuesReferences": [item]}, "o/r") == want


# ---------------------------------------------------------------- a stacked branch

STACKED = {"headRefName": "feat/5-b", "body": "Closes #5"}


def not_a_release(text):
    assert "release pull request" not in text and "will:" not in text


def test_linked_names_the_next_pull_request_of_a_stack(sb):
    up = [release(14, into="release/1")]
    found = linked(sb, STACKED, base="feat/4-a", release_prs=up)
    assert found == (
        "pass",
        "GitHub does not close #5 on a merge into feat/4-a; the next pull request "
        "#14 (feat/4-a -> release/1) carries the `Closes` lines on: ship adds them "
        "to it after the merge",
    )
    not_a_release(found[1])


def test_linked_in_a_stack_when_someone_else_opened_the_next(sb):
    up = [release(14, login="them", into="release/1")]
    found = linked(sb, STACKED, base="feat/4-a", release_prs=up)
    assert found[1] == (
        "GitHub does not close #5 on a merge into feat/4-a; the next pull request "
        "#14 (feat/4-a -> release/1) carries the `Closes` lines on: it was opened "
        "by them, so ship prints them to add after the merge"
    )
    not_a_release(found[1])


def test_linked_in_a_stack_when_the_next_already_carries_the_issue(sb):
    up = [release(14, body="Closes #5", into="release/1")]
    found = linked(sb, STACKED, base="feat/4-a", release_prs=up)
    assert found[1] == (
        "GitHub does not close #5 on a merge into feat/4-a; the next pull request "
        "#14 (feat/4-a -> release/1) already carries #5"
    )
    not_a_release(found[1])


def test_linked_prefers_the_pull_request_into_the_default_branch(sb):
    up = [release(14, into="release/1"), release(20)]
    found = linked(sb, STACKED, base="feat/4-a", release_prs=up)
    assert found[1] == (
        "GitHub does not close #5 on a merge into feat/4-a; the release pull request "
        "#20 (feat/4-a -> main) will: ship adds the `Closes` lines to it after the "
        "merge"
    )


def test_merge_carries_the_lines_to_the_next_pull_request_of_a_stack(sb):
    up = [release(14, into="release/1")]
    out = merged(sb, STACKED, base="feat/4-a", release_prs=up)
    assert sb.edits() == [{"number": "14", "body": "Release notes\n\nCloses #5\n"}]
    assert out[-2] == (
        "Added to the next pull request #14 (feat/4-a -> release/1): Closes #5."
    )
    not_a_release("\n".join(out))


def test_merge_in_a_stack_leaves_a_next_that_already_carries_the_issue(sb):
    up = [release(14, body="Closes #5", into="release/1")]
    out = merged(sb, STACKED, base="feat/4-a", release_prs=up)
    assert out[-2] == (
        "The next pull request #14 (feat/4-a -> release/1) already carries #5."
    )
    assert sb.calls("pr edit") == []
    not_a_release("\n".join(out))


def test_a_stack_with_no_next_pull_request_names_no_release(sb):
    found = linked(sb, STACKED, base="feat/4-a", release_prs=[])
    out = merged(sb, STACKED, base="feat/4-a", release_prs=[])
    for text in (found[1], "\n".join(out)):
        assert "(feat/4-a -> main)" not in text
        not_a_release(text)
    assert "no pull request from feat/4-a is open" in found[1]
    assert out[-3:-1] == [
        "GitHub does not close #5 on a merge into feat/4-a, and no pull request "
        "from feat/4-a is open. When you open the pull request from feat/4-a, "
        "put these lines in its body:",
        "  Closes #5",
    ]


# ---------------------------------------------------------------- a deleted account


@pytest.mark.parametrize("author", [{"login": ""}, None])
def test_linked_when_the_release_author_is_gone(sb, author):
    up = [{**release(), "author": author}]
    assert linked(sb, base=TEAM, release_prs=up) == (
        "pass",
        "GitHub does not close #1 on a merge into feat/2-base; the release pull "
        "request #12 (feat/2-base -> main) will: it was opened by someone else, so "
        "ship prints the `Closes` lines to add after the merge",
    )


@pytest.mark.parametrize("author", [{"login": ""}, None])
def test_merge_when_the_release_author_is_gone(sb, author):
    out = merged(sb, base=TEAM, release_prs=[{**release(), "author": author}])
    assert out[-3:-1] == [
        "The release pull request #12 (feat/2-base -> main) was opened by someone "
        "else: add these lines to its body:",
        "  Closes #1",
    ]
    assert sb.calls("pr edit") == []


# ---------------------------------------------------------------- a lost edit


def test_merge_says_when_the_edit_is_gone_on_reading_back(sb):
    out = merged(sb, base=TEAM, release_prs=[release()], reread="Release notes")
    assert out[-3:-1] == [
        "Added lines to the release pull request #12 (feat/2-base -> main), but they "
        "are not in it now. Check its body with gh pr view 12, and add any of these "
        "that are missing:",
        "  Closes #1",
    ]


# ---------------------------------------------------------------- reading again


def test_check_closed_reads_an_unreadable_issue_again(monkeypatch):
    monkeypatch.setattr(ship_links.time, "sleep", lambda wait: None)
    repo = answering((1, "", "HTTP 502"), (0, '{"state": "CLOSED"}', ""))
    assert ship_links.check_closed(repo, [4]) == ["Closed: #4."]


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        ((1, "", "HTTP 502"), "HTTP 502"),
        ((0, "not json", ""), "unreadable answer from gh pr view"),
        ((0, '{"body": null}', ""), "unreadable answer from gh pr view"),
        ((0, "[]", ""), "unreadable answer from gh pr view"),
        ((0, "null", ""), "unreadable answer from gh pr view"),
    ],
    ids=[
        "read_back_fails",
        "read_back_not_json",
        "read_back_null_body",
        "read_back_list",
        "read_back_null",
    ],
)
def test_carry_says_when_it_cannot_read_back(monkeypatch, reply, why):
    monkeypatch.setattr(ship_links, "edit_body", lambda repo, number, body: "")
    listed = (0, json.dumps([release()]), "")
    repo = answering(listed, reply)
    assert ship_links.carry(repo, TEAM, "main", [1]) == [
        "Added lines to the release pull request #12 (feat/2-base -> main), but "
        f"cannot read it back: {why}. Check its body with gh pr view 12, and add "
        "any of these that are missing:",
        "  Closes #1",
    ]


@pytest.mark.parametrize(
    "line",
    [
        "Closes <https://github.com/o/r/issues/4>",
        "Closes [#4](https://github.com/o/r/issues/4)",
        "**Closes:** #4",
        "**Closes** #4",
        "Closes **#4**",
        "Closes https://github.com/o/r/pull/4",
    ],
)
def test_linked_shows_the_plain_repair(sb, line):
    pr = {
        "body": "Summary\n\n" + line,
        "headRefName": "fix/4-work",
        "closingIssuesReferences": [],
    }
    state, why = linked(sb, pr)
    assert state == "fail" and "line 3" in why and line in why
    assert "Closes #4" in why
    if "/pull/" in line:
        assert "not an issue" in why
    pr.update(body="Summary\n\nCloses #4", closingIssuesReferences=[ref(4)])
    assert linked(sb, pr)[0] == "pass"


def test_linked_explains_an_unclosed_comment(sb):
    state, why = linked(sb, {"body": "<!-- note\n\nCloses #1"})
    assert state == "fail" and "close the open HTML comment" in why
    assert linked(sb, {"body": "<!-- note -->\n\nCloses #1"})[0] == "pass"


def test_release_comment_stops_the_merge_before_any_edit(sb):
    body = "- <!-- note"
    sb.state(pr=sb.pr(**onto(sb, TEAM, {})), release_prs=[release(body=body)])
    passed(sb, TEAM)
    assert "close the open HTML comment" in last_line(refused(sb, "linked", 1))
    assert sb.edits() == []
    merged(sb, base=TEAM, release_prs=[release(body=body + " -->")])
    assert sb.edits() == [{"number": "12", "body": body + " -->\n\nCloses #1\n"}]


def test_a_plain_issue_url_is_not_an_error_when_github_closes_it(sb):
    pr = {"body": "Closes https://github.com/o/r/issues/1"}
    assert linked(sb, pr)[0] == "pass"


def test_an_indented_example_does_not_invalidate_a_declaration(sb):
    body = "    **Closes** #4\n\nCloses #1"
    assert linked(sb, {"body": body})[0] == "pass"
