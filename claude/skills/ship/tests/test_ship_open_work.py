"""What a merge must not leave behind: unticked criteria, judge items without
an issue, parked findings; and the owner stops that wait in a new session."""

import json

import pytest
from ship_fixtures import gates, last_line, ref, refused

LOOP_DIR = "docs/loops/feat-1-thing/build"
REPORT = "docs/uat/feat-1-thing.md"


def gate(sb, name):
    return gates(sb.ship("status", "--json"))[name]


def criteria(sb, body, **over):
    sb.state(criteria={"1": {"body": body}}, **over)


def criteria_reads(sb):
    """The issues the criteria gate read; the tested gate reads their bodies too."""
    return [row[2] for row in sb.calls("issue view") if row[-2:] == ["--jq", ".body"]]


# ---------------------------------------------------------------- criteria


def test_an_unticked_criterion_keeps_the_issue_open(sb):
    sb.passed()
    criteria(sb, "## Acceptance\n- [x] built\n- [ ] the other thing\n- [ ] more\n")
    found = gate(sb, "criteria")
    assert found["hints"] == ["#1: - [ ] more"]
    done = refused(sb, "criteria", 1)
    assert last_line(done) == (
        'Not merged: criteria: #1 has an unticked criterion: "the other thing" '
        "(and 1 more): tick it once it is built, or write the number of an "
        "open follow-up issue (#M) on the line."
    )


def test_an_unticked_command_is_named_and_blocks_the_merge(sb):
    sb.passed()
    criteria(sb, "- [ ] `ship.py status`\n")
    found = gate(sb, "criteria")
    done = refused(sb, "criteria", 1)
    assert found["state"] == "fail"
    assert "ship.py status" in found["detail"] and "ship.py status" in last_line(done)


@pytest.mark.parametrize(
    "body",
    [
        "- [x] built\n- [X] also built\n",
        "- [x] built\n- [ ] the other thing: moved to #12\n",
        "- [ ] `ship.py status` moved to #12\n",
        "- [ ] ~~~ fences render correctly #12\n",
        "```\n- [ ] an example in code\n```\n<!-- - [ ] a comment -->\n",
        "",
    ],
)
def test_ticked_or_filed_criteria_pass(sb, body):
    sb.passed()
    criteria(sb, body, issues={"1": "CLOSED", "12": "OPEN"})
    assert gate(sb, "criteria")["state"] == "pass"
    done = sb.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert sb.calls("pr merge")


@pytest.mark.parametrize(
    ("issues", "why"),
    [
        ({"12": "CLOSED"}, "#12 is closed"),
        ({"12": "MERGED"}, "#12 is merged"),
        ({}, "#12 is not found"),
    ],
)
def test_a_follow_up_must_be_open(sb, issues, why):
    criteria(sb, "- [ ] x (see #12)\n", issues={"1": "CLOSED", **issues})
    found = gate(sb, "criteria")
    assert found["state"] == "fail", found
    assert found["detail"].startswith(
        f'#1 has an unticked criterion: "x (see #12)": {why}'
    )
    assert "an open follow-up issue (#M)" in found["detail"]


def test_a_follow_up_is_looked_up_once(sb):
    """An open pull request holds the work as an open issue does."""
    criteria(sb, "- [ ] x #12\n- [ ] y #12\n", issues={"1": "CLOSED", "12": "OPEN"})
    assert gate(sb, "criteria")["state"] == "pass"
    assert [r for r in sb.calls("issue view") if r[2] == "12"] == [
        ["issue", "view", "12", "--json", "state"]
    ]


def test_a_follow_up_that_cannot_be_read_fails_the_gate(sb):
    criteria(sb, "- [ ] x #12\n", issue_error="HTTP 502")
    found = gate(sb, "criteria")
    assert found["state"] == "fail"
    assert found["detail"] == "cannot tell whether follow-up #12 is open: HTTP 502"


def test_a_repository_gh_cannot_resolve_is_no_missing_follow_up(sb):
    said = "GraphQL: Could not resolve to a Repository with the name 'o/r'."
    criteria(sb, "- [ ] x #12\n", issue_error=said)
    found = gate(sb, "criteria")
    assert found["state"] == "fail"
    assert "cannot tell whether follow-up #12 is open: " in found["detail"], found
    assert "not found" not in found["detail"]


def test_the_criteria_come_from_the_issue_body_alone(sb):
    """As the tested gate reads them: a comment's checklist is not a criterion."""
    criteria(sb, "- [x] built\n")
    assert gate(sb, "criteria")["state"] == "pass"
    reads = [row for row in sb.calls("issue view") if row[2] == "1"]
    assert reads and not any("comments" in ",".join(row) for row in reads)


def test_seven_unticked_lines_give_four_hints(sb):
    criteria(sb, "".join(f"- [ ] step {n}\n" for n in range(7)))
    found = gate(sb, "criteria")
    assert '"step 0" (and 6 more)' in found["detail"]
    assert found["hints"] == [f"#1: - [ ] step {n}" for n in range(1, 5)]


def test_an_unreadable_pull_request_body_fails_the_gate(sb):
    sb.state(links_error="HTTP 502")
    found = gate(sb, "criteria")
    assert found["state"] == "fail"
    assert found["detail"].startswith("cannot read the body of #7")


@pytest.mark.parametrize(
    ("branch", "body"),
    [
        ("feat/thing", "A change."),
        ("feat/1-thing", "A change."),
        ("feat/1-thing", "Closes #1"),
    ],
)
def test_a_pull_request_that_closes_no_issue_is_not_merged(sb, branch, body):
    sb.passed()
    sb.state(pr=sb.pr(headRefName=branch, body=body, closingIssuesReferences=[]))
    found = gate(sb, "criteria")
    done = sb.ship("merge", "--stay")
    assert found["state"] == "fail", found
    assert "no issue" in found["detail"] and "Closes #N" in found["detail"]
    assert "Part of #N" not in found["detail"]
    assert done.returncode == 1 and "FAIL  criteria " in done.stdout
    assert not sb.calls("pr merge") and not sb.calls("pr ready")


@pytest.mark.parametrize("body", ["Part of #1", "Refs #1"])
def test_part_of_an_issue_into_the_default_branch_asks_for_its_own_issue(sb, body):
    """Closes #1 would close the issue that still holds the unbuilt work."""
    sb.passed()
    sb.state(pr=sb.pr(body=body, closingIssuesReferences=[]))
    found = gate(sb, "criteria")
    assert found["state"] == "fail", found
    assert found["detail"].startswith("the pull request does part of #1")
    assert "open an issue for this part" in found["detail"]
    assert "keep #1 open with `Part of #1`" in found["detail"]
    assert "Closes #N" not in found["detail"]
    assert refused(sb, "criteria", 1).returncode == 1


def test_a_follow_up_must_not_be_an_issue_this_merge_closes(sb):
    sb.state(
        pr=sb.pr(body="Closes #1\nCloses #2", closingIssuesReferences=[ref(1), ref(2)]),
        criteria={"1": {"body": "- [ ] x #2\n"}, "2": {"body": "- [x] y\n"}},
        issues={"1": "OPEN", "2": "OPEN"},
    )
    found = gate(sb, "criteria")
    assert found["state"] == "fail" and '"x #2"' in found["detail"]


def test_an_issue_github_closes_has_its_criteria_read(sb):
    sb.state(
        pr=sb.pr(
            headRefName="feat/thing",
            body="A change.",
            closingIssuesReferences=[{"number": 1}],
        ),
        criteria={"1": {"body": "- [ ] still to do\n"}},
    )
    found = gate(sb, "criteria")
    assert found["state"] == "fail" and '"still to do"' in found["detail"]


@pytest.mark.parametrize(
    "body",
    [
        "- [x] top\n    - [ ] nested\n",
        "> - [ ] quoted\n",
        "- [ ] same as #1\n",
        "- [ ] see #7\n",
        "- [ ] run `ship.py status #12`\n",
    ],
)
def test_nested_quoted_and_self_named_criteria_count(sb, body):
    criteria(sb, body)
    assert gate(sb, "criteria")["state"] == "fail"


def test_part_of_an_issue_leaves_its_criteria_open(sb):
    sb.state(
        pr=sb.pr(body="Part of #1\nCloses #2", closingIssuesReferences=[{"number": 2}]),
        criteria={"1": {"body": "- [ ] later"}},
    )
    found = gate(sb, "criteria")
    assert found["state"] == "pass" and "#2" in found["detail"]
    assert criteria_reads(sb) == ["2"]


@pytest.mark.parametrize(
    "body",
    [
        "- [x] export \\` quoted\n- [ ] download CSV\n- [x] the \\` key\n",
        "- [x] the ` key\n- [ ] download CSV\n- [x] then ` again\n",
    ],
)
def test_a_stray_backtick_does_not_hide_a_criterion(sb, body):
    sb.passed()
    criteria(sb, body)
    found = gate(sb, "criteria")
    assert found["state"] == "fail" and '"download CSV"' in found["detail"]
    assert refused(sb, "criteria", 1).returncode == 1
    assert not sb.calls("pr merge")


@pytest.mark.parametrize(
    ("body", "state", "read"),
    [
        ("Part of #1", "pass", []),
        ("Part of #1\nCloses #2", "fail", ["2"]),
        ("A change.", "fail", ["1"]),
    ],
)
def test_into_another_branch_the_branch_and_body_issues_count(sb, body, state, read):
    sb.state(
        pr=sb.pr(baseRefName="release/1", body=body, closingIssuesReferences=[]),
        criteria={str(n): {"body": "- [ ] later"} for n in (1, 2)},
    )
    found = gate(sb, "criteria")
    assert found["state"] == state, found
    assert criteria_reads(sb) == read
    if not read:
        assert found["detail"].startswith("part of #1")


def test_an_unreadable_issue_fails_the_gate(sb):
    sb.state(criteria_error="HTTP 502")
    found = gate(sb, "criteria")
    assert found["state"] == "fail"
    assert found["detail"].startswith("cannot read the criteria of #1: ")


# ---------------------------------------------------------------- judge items


def item(kind="should"):
    return {"open": True, "kind": kind, "settled": {}}


def notes(sb, name, text):
    path = sb.work / LOOP_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_a_finished_loop_with_an_item_without_an_issue_is_not_merged(sb):
    sb.passed()
    sb.judged(items={"general:G2": item()})
    done = refused(sb, "judged", 1)
    assert f"the judge loop {LOOP_DIR} ended with 1 item that has no issue " in (
        last_line(done)
    )
    assert "[general G2]" in last_line(done)
    notes(sb, "leftovers/all.md", "- [ ] general G2: filed as #31\n")
    assert gate(sb, "judged")["state"] == "pass"


def test_an_owner_row_needs_an_issue(sb):
    sb.judged()
    notes(sb, "changes.md", "- r1 [security S1] owner: the user picks the cipher\n")
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "[security S1]" in found["detail"]
    notes(sb, "changes.md", "- r1 [security S1] owner: the user picks it, #40\n")
    assert gate(sb, "judged")["state"] == "pass"


def test_only_changes_md_decides_an_owner_row(sb):
    """The judge loop reads owner rows from changes.md alone."""
    sb.judged()
    notes(sb, "leftovers/all.md", "- r1 [security S1] owner: the user picks\n")
    assert gate(sb, "judged")["state"] == "pass"
    notes(sb, "changes.md", "- r1 [security S1] owner: the user picks\n")
    notes(sb, "leftovers/all.md", "- r2 [security S1] fixed: picked\n")
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "[security S1]" in found["detail"]


def test_a_decision_for_later_needs_an_issue_line(sb):
    sb.judged()
    notes(
        sb, "questions.md", "# Questions\nQ1: Dark mode?\nA: later\nLater: dark mode\n"
    )
    found = gate(sb, "judged")
    assert found["state"] == "fail", found
    assert 'decision for later: question 1 ("Q1: Dark mode?")' in found["detail"]
    assert "`Issue: #N` line under it in questions.md" in found["detail"]
    notes(
        sb,
        "questions.md",
        "Q1: Dark mode?\nA: later\nLater: dark mode\nIssue: #44\nQ2: Font?\nA: Inter\n",
    )
    assert gate(sb, "judged")["state"] == "pass"


def test_an_issue_for_another_item_does_not_count(sb):
    sb.judged(items={"general:G2": item(), "general:G20": item()})
    notes(sb, "leftovers/all.md", "- [ ] general G20 #31\n")
    found = gate(sb, "judged")
    assert found["state"] == "fail"
    assert "[general G2])" in found["detail"]


@pytest.mark.parametrize(
    "row",
    [
        "- r1 [security S1] owner: scope of #1 unclear\n",
        "- r1 [security S1] owner: asked on #7\n",
    ],
)
def test_the_branch_issue_or_the_pull_request_does_not_file_a_row(sb, row):
    """#1 is the branch's issue, #7 the pull request: neither is a follow-up."""
    sb.state(pr=sb.pr(isDraft=False, mergeStateStatus="CLEAN"))
    sb.judged()
    notes(sb, "changes.md", row)
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "[security S1]" in found["detail"]
    notes(sb, "changes.md", row.rstrip() + ", filed as #40\n")
    assert gate(sb, "judged")["state"] == "pass"


def test_an_issue_the_loop_recorded_counts(sb):
    """`leftovers --file` and `settle --issue N` keep the number in the record."""
    sb.judged(items={"general:G2": {**item(), "issue": 31}})
    assert gate(sb, "judged")["state"] == "pass"


def test_an_owner_row_settled_done_needs_no_issue(sb):
    closed = {"open": False, "kind": "should", "settled": {"raised_again": 0}}
    row = "- r1 [security S1] owner: the user picks the cipher\n"
    sb.judged(items={"security:S1": closed})
    notes(sb, "changes.md", row)
    assert gate(sb, "judged")["state"] == "fail"
    done = {**closed, "settled": {"raised_again": 0, "done": True}}
    sb.judged(items={"security:S1": done})
    assert gate(sb, "judged")["state"] == "pass"


def test_a_later_item_needs_an_issue_until_done(sb):
    later = {"role": "general", "id": "L1", "done": False, "decided": False}
    sb.judged(later=[later])
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "[general L1]" in found["detail"]
    sb.judged(later=[{**later, "issue": 32}])
    assert gate(sb, "judged")["state"] == "pass"
    sb.judged(later=[{**later, "done": True}])
    assert gate(sb, "judged")["state"] == "pass"


def test_a_followup_row_needs_its_issue(sb):
    sb.judged()
    notes(sb, "changes.md", "- followup: retry the upload\n")
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "followup row: " in found["detail"]
    notes(sb, "changes.md", "- followup: retry the upload (#41)\n")
    assert gate(sb, "judged")["state"] == "pass"


# ---------------------------------------------------------------- parked findings


def report(sb, text):
    path = sb.work / REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


PARKED = "# Report\n\n## F3 (note)\nThe footer is grey.\n\n## Summary\nfine\n"


@pytest.mark.parametrize(
    "found",
    [
        PARKED,
        "- F3: severity note. The footer is grey.\n",
        "- F3: out of scope\n",
        "1. [ ] **F3:** out of scope\n",
        "| id | severity | what |\n|----|----|----|\n| F3 | note | grey footer |\n",
        "**F3:** note - the footer is grey\n",
        "F3: note - the footer is grey\n",
        "F3: Note: the footer is grey\n",
        "F3: note\nThe footer is grey.\n",
        "F3: note.",
        "F3: **note** the footer is grey\n",
        "### F3 grey footer\n#### Severity\nnote\n",
        PARKED + "F3 (note): the body of #409 lists the wrong file\n",
        PARKED + "F1 fixed, F2 fixed; F3 still open\n",
        PARKED + "F3: not yet fixed\n",
        "F3 [note]: the fixed-width font is grey\n",
        "F3 (out of scope): came in with #210\n",
        "**F3 grey footer**\n#### Severity\nnote\n",
        PARKED + "F3: fixed in a later pull request\n",
        PARKED + "F3: fixed at 200% zoom the menu overlaps\n",
        "## F3 (note)\n\n## Retest checklist\n1. [ ] F3: fixed?",
        PARKED + "- [ ] F3: filed as #12\n",
        "## F3\n- [ ] # comment is preserved\n\nSeverity: note",
        "## F3\n- [ ] # F4 is a literal title\n\nSeverity: note",
        "| F3 | Slow export | `note` |\n",
        "| F3 | Slow export | **note** |\n",
        "- F3 (`note`): slow export\n",
    ],
)
def test_a_parked_finding_blocks_the_pass(sb, found):
    sb.judged()
    report(sb, found)
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1
    assert (
        f"ship: not recorded: F3 in {REPORT} is a note or out of scope" in done.stderr
    )
    assert not (sb.work / REPORT).with_suffix(".json").exists()


def test_note_at_the_start_of_a_title_is_not_a_severity(sb):
    sb.judged()
    report(
        sb,
        "F3: Note editor loses text\nSeverity: blocker\n"
        "- **F4:** Note-taking fails on save\n",
    )
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr


def test_a_severity_after_a_comma_belongs_to_the_next_finding(sb):
    sb.judged()
    report(sb, "- F1 (blocker), F2 (note)\n")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1
    assert f"ship: not recorded: F2 in {REPORT} is a note" in done.stderr
    assert "F1 in" not in done.stderr


@pytest.mark.parametrize(
    ("note", "resolution"),
    [
        ("- [ ] F3 (note)", "F3: fixed"),
        ("- [ ] F3 (note)", "F3: filed as #12"),
        ("- [ ] F3 (note)", "- [x] F3: fixed"),
        ("- `F3` (note): footer", "F3: fixed"),
        ("- `F3` (note): footer", "F3: filed as #12"),
        ("- `F3` (note): footer", "- [x] `F3`: fixed"),
    ],
)
def test_a_listed_note_blocks_recording_until_resolved(sb, note, resolution):
    sb.judged()
    report(sb, note + "\n")
    record = (sb.work / REPORT).with_suffix(".json")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1 and "F3" in done.stderr
    assert not record.exists()
    sb.state(issues={"12": "OPEN"})
    report(sb, f"{note}\n{resolution}\n")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr
    assert json.loads(record.read_text())["rounds"][-1]["result"] == "pass"


@pytest.mark.parametrize(
    "line",
    ["F3: fixed", "F3: filed as #12", "- **F3:** fixed in 1a2b3c4", "f3: Fixed."],
)
def test_a_fixed_or_filed_finding_lets_the_pass_through(sb, line):
    sb.state(issues={"12": "OPEN"})
    sb.judged()
    report(sb, PARKED + line + "\n")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    ("line", "state", "why"),
    [
        ("F3: filed as #12", {}, "not found"),
        ("F3: filed as #12", {"issues": {"12": "CLOSED"}}, "closed"),
        ("F3: filed as #12", {"issue_error": "HTTP 502"}, "HTTP 502"),
        ("F3: fixed in #12", {}, "not found"),
        ("- [x] `F3`: fixed by #12", {"issue_error": "HTTP 502"}, "HTTP 502"),
        ("F3: fixed in #12", {"issues": {"12": {}}}, "unreadable"),
    ],
)
def test_a_fix_must_name_an_existing_issue_or_pull_request(sb, line, state, why):
    sb.state(**state)
    sb.judged()
    report(sb, PARKED + line + "\n")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1
    assert "F3" in done.stderr and "#12" in done.stderr and why in done.stderr
    assert not (sb.work / REPORT).with_suffix(".json").exists()


@pytest.mark.parametrize("state", ["OPEN", "CLOSED", "MERGED"])
def test_a_fix_checks_each_number_once_regardless_of_state(sb, state):
    sb.state(issues={"12": state})
    sb.judged()
    report(sb, PARKED + "F4: out of scope\nF3: fixed in #12\nF4: fixed by #12.\n")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr
    assert [r for r in sb.calls("issue view") if r[2] == "12"] == [
        ["issue", "view", "12", "--json", "state"]
    ]


def test_a_finding_ends_at_the_next_heading_of_its_group(sb):
    sb.judged()
    report(
        sb,
        "## Findings\n### Must fix\n- F1: the menu\nF1: fixed in abc1234\n"
        "| F2 | blocker | the footer |\nF2: fixed\n"
        "### Out of scope\n- F3: the header\nF3: filed as #12\n",
    )
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr


def test_a_finding_not_fixed_stays_parked(sb):
    sb.judged()
    report(sb, PARKED + "F3: not fixed yet\n")
    assert sb.ship("record", "--result", "pass", "--release", "no").returncode == 1


# ---------------------------------------------------------------- owner stops


@pytest.mark.parametrize("outcome", ["blocked", "ask", "spent"])
def test_a_judge_stop_leaves_the_findings_for_the_owner(sb, outcome):
    sb.passed()
    sb.judged(
        outcome=outcome,
        items={
            "general:B1": item("blocking"),
            "general:B2": {**item(), "open": False},
            "general:B3": {**item(), "settled": {"raised_again": 0}},
            "general:B4": {**item(), "settled": {"raised_again": 2}},
        },
    )
    assert sb.ship("status").returncode == 3
    assert sb.ship("merge", "--dry-run").returncode == 3
    assert not sb.calls("pr edit") and not sb.calls("issue create")
    refused(sb, "judged", 3)
    assert ["pr", "edit", "7", "--add-label", "needs-owner"] in sb.all_calls()
    [created] = sb.calls("issue create")
    assert created[created.index("--assignee") + 1] == "@me"
    body = created[created.index("--body") + 1]
    assert "B1" in body and "B4" in body and "B2" not in body and "B3" not in body
    assert LOOP_DIR in body and REPORT not in body
    assert "/judge-loop" in body and "acceptance test" not in body
    assert "Waiting for the owner: #7 feat/1-thing" in sb.ship("status").stdout


def test_a_judge_stop_without_open_items_says_why_it_stopped(sb):
    sb.passed()
    sb.judged(outcome="blocked")
    refused(sb, "judged", 3)
    [created] = sb.calls("issue create")
    body = created[created.index("--body") + 1]
    assert "No finding is named." in body and "none named" not in body
    assert "A blocking item was still open after its last round." in body


def test_an_owner_decides_stop_goes_to_the_owner(sb):
    sb.passed()
    owner = [{"key": "Owner decides", "value": ["money"], "where": "CLAUDE.md:1"}]
    money = {**item("improvement"), "owner_kind": "money"}
    sb.judged(outcome="budget", switches=owner, items={"general:I1": money})
    refused(sb, "judged", 3)
    assert ["pr", "edit", "7", "--add-label", "needs-owner"] in sb.all_calls()
    [created] = sb.calls("issue create")
    body = created[created.index("--body") + 1]
    assert "Stuck findings: [general I1] (money)." in body


def test_a_running_loop_is_named_first_when_the_merge_is_refused(sb):
    sb.judged(outcome="open")
    done = refused(sb, "judged", 1)
    assert last_line(done).startswith(f"Not merged: judged: judge loop {LOOP_DIR} ")
    assert "Also not holding: " in last_line(done) and "tested" in last_line(done)


def test_a_judge_stop_does_not_label_someone_elses_pull_request(sb):
    sb.passed()
    sb.judged(outcome="blocked", items={"general:B1": item("blocking")})
    sb.state(pr=sb.pr(author={"login": "someone"}))
    refused(sb, "own", 3)
    assert not sb.calls("pr edit") and not sb.calls("issue create")


def test_the_owner_can_distinguish_the_same_id_from_different_judges(sb):
    sb.passed()
    keys = ["correctness:B1", "tests:B1", "user-experience:B1234567890123456789"]
    sb.judged(outcome="blocked", items={key: item("blocking") for key in keys})
    refused(sb, "judged", 3)
    [created] = sb.calls("issue create")
    body = created[created.index("--body") + 1]
    for key in keys:
        assert key in body

    sb.state(
        owner_issues=[{"number": 8, "title": "Pull request #7 waits for the owner"}]
    )
    sb.judged(outcome="blocked", items={"tests:B1": item("blocking")})
    # The open owner issue holds the review gate, which comes first.
    refused(sb, "review", 3)
    [said] = sb.calls("issue comment")
    assert "Stuck findings: tests:B1." in said[-1]


def test_a_stop_labels_the_pull_request_and_opens_an_owner_issue(sb):
    for n in range(2):
        assert sb.ship("record", "--result", "fail", "--open", "F1").returncode == 0
        sb.commit(f"fix: attempt {n}")
    done = sb.ship("record", "--result", "fail", "--open", "F1")
    assert done.returncode == 3
    assert last_line(done).startswith("STOP: ")
    assert ["pr", "edit", "7", "--add-label", "needs-owner"] in sb.all_calls()
    [created] = sb.calls("issue create")
    assert "--assignee" in created and created[created.index("--assignee") + 1] == "@me"
    body = created[created.index("--body") + 1]
    assert "Stuck findings: F1." in body
    assert "Opened https://github.com/o/r/issues/99 for the owner." in done.stdout


def test_an_open_owner_issue_is_not_opened_twice(sb):
    sb.state(
        owner_issues=[{"number": 8, "title": "Pull request #7 waits for the owner"}]
    )
    done = sb.ship("park", "--reason", "pick the colour", "--open", "F2")
    assert done.returncode == 3
    assert sb.calls("issue create") == []
    assert "Issue #8 already asks the owner; added this stop to it." in done.stdout
    [said] = sb.calls("issue comment")
    assert said[:3] == ["issue", "comment", "8"]
    assert "pick the colour" in said[-1] and "F2" in said[-1]
    assert last_line(done) == "STOP: pick the colour. Ask the user."


def test_no_owner_issue_is_opened_when_the_list_fails(sb):
    sb.state(owner_list_error="HTTP 503")
    done = sb.ship("park", "--reason", "pick the colour", "--open", "F2")
    assert done.returncode == 3
    assert sb.calls("issue create") == []
    assert "Could not look for an open issue for the owner: HTTP 503" in done.stdout


@pytest.mark.parametrize(
    ("pr", "why"),
    [
        ({"author": {"login": "someone"}}, "opened by someone, not by me"),
        ({"isCrossRepository": True}, "it comes from a fork"),
    ],
)
def test_park_writes_nothing_for_someone_elses_pull_request(sb, pr, why):
    sb.state(pr=sb.pr(**pr))
    done = sb.ship("park", "--reason", "pick the colour", "--open", "F2")
    assert done.returncode == 3
    assert not sb.calls("pr edit") and not sb.calls("issue create")
    assert not sb.calls("label create") and not sb.calls("issue comment")
    assert (
        f"#7 not labelled needs-owner and no owner issue opened: {why}. Nothing "
        "was filed: tell the user."
    ) in done.stdout
    assert last_line(done) == "STOP: pick the colour. Ask the user."


def test_park_names_the_findings_it_holds(sb):
    done = sb.ship("park", "--reason", "pick the colour", "--open", "F2")
    assert done.returncode == 3
    [created] = sb.calls("issue create")
    body = created[created.index("--body") + 1]
    assert "pick the colour" in body and "Stuck findings: F2." in body


def test_status_lists_the_pull_requests_that_wait(sb):
    sb.state(waiting=[{"number": 5, "headRefName": "feat/5-colour"}])
    done = sb.ship("status")
    assert "Waiting for the owner: #5 feat/5-colour" in done.stdout
    assert json.loads(sb.ship("status", "--json").stdout)["waiting"] == [5]


def test_status_is_quiet_when_nothing_waits(sb):
    assert "Waiting for the owner" not in sb.ship("status").stdout


@pytest.mark.parametrize("name", ["1-plan", "feat-1-thing"])
def test_plan_followups(sb, name):
    build = sb.judged(plan_loop={"name": name} if name == "1-plan" else {})
    folder = sb.work / "docs" / "loops" / name / "plan"
    folder.mkdir(parents=True)
    state = json.loads(build.read_text())
    state.update(kind="plan", name=name, items={"general:G2": item()})
    path = folder / "state.json"
    path.write_text(json.dumps(state))
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "[general G2]" in found["detail"]
    assert f"loop.py leftovers --kind plan --name {name} --file" in found["detail"]
    (folder / "changes.md").write_text("- general G2 #31\n")
    assert gate(sb, "judged")["state"] == "pass"
    for damaged in ("{", json.dumps({**state, "later": 1})):
        path.write_text(damaged)
        found = gate(sb, "judged")
        assert found["state"] == "fail" and "/plan" in found["detail"]


@pytest.mark.parametrize("reason", ["still open", "HTTP 502", "unreadable"])
def test_new_issue_during_watch_blocks_merge(sb, reason):
    sb.passed()
    state = sb.fake / "state.json"
    changed = json.loads(state.read_text())
    changed["links"] = {
        "body": "Closes #1\nCloses #2",
        "closingIssuesReferences": [ref(1), ref(2)],
    }
    changed["criteria"] = {"2": {"body": "- [ ] still open"}}
    if reason == "HTTP 502":
        changed["links_error"] = reason
    elif reason == "unreadable":
        changed["links"]["closingIssuesReferences"] = 1
    edited = sb.fake / "edited.json"
    edited.write_text(json.dumps(changed))
    sb.state(on_ready_view={"0": ["cp", str(edited), str(state)]})
    done = sb.ship("merge", "--stay", "--settle", "0")
    assert done.returncode == 1 and reason in done.stdout
    assert not sb.calls("pr merge")


def test_disabled_issues_hold_merge(sb):
    sb.passed()
    sb.state(owner_list_error="the repository has disabled issues")
    done = refused(sb, "review", 1)
    assert "enable Issues" in done.stdout


def test_missing_record_names_prepare(sb):
    assert "ship.py prepare" in gate(sb, "tested")["detail"]


def test_release_patterns_in_hints(sb):
    sb.on_main("CLAUDE.md", "Release files: Deploy/., ops/*.yml, infra/**/*.yml\n")
    hints = gate(sb, "release")["hints"]
    assert "Release files: Deploy/. matches no tracked file" in hints
    assert any("ops/*.yml" in h and "**" in h and "nested" in h for h in hints)
    assert not any("infra" in h and "nested" in h for h in hints)


def test_filing_a_note_on_an_issue_this_merge_closes_is_not_a_follow_up(sb):
    sb.state(issues={"1": "OPEN"})
    report(sb, PARKED + "F3: filed as #1\n")
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1 and "#1" in done.stderr


def test_a_number_with_leading_zeroes_is_still_the_same_issue(sb):
    criteria(sb, "- [ ] deferred #01", issues={"01": "OPEN"})
    assert gate(sb, "criteria")["state"] == "fail"


def test_plan_self_reference_is_not_a_follow_up(sb):
    path = sb.judged()
    state = json.loads(path.read_text())
    state.update(kind="plan", items={"general:G2": {**item(), "issue": 1}})
    folder = path.parent.parent / "plan"
    folder.mkdir()
    (folder / "state.json").write_text(json.dumps(state))
    found = gate(sb, "judged")
    assert found["state"] == "fail" and "[general G2]" in found["detail"]


def test_criteria_can_change_without_a_pull_request_edit(sb):
    sb.passed()
    state = sb.fake / "state.json"
    changed = json.loads(state.read_text())
    changed["bodies"] = {"1": "- [x] it works\n- [x] new requirement"}
    edited = sb.fake / "edited.json"
    edited.write_text(json.dumps(changed))
    sb.state(on_ready_view={"0": ["cp", str(edited), str(state)]})
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1 and "new requirement" in last_line(done)
    assert not sb.calls("pr merge")
