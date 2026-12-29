"""The acceptance check of ship.py: a pass covers the issue's criteria, and the
tested gate names every criterion no passing round covered."""

import json

import pytest
from ship_fixtures import BRANCH, gates, last_line, ref, refused


def record_pass(sb, *more):
    return sb.ship("record", "--result", "pass", "--release", "no", *more)


def rounds(sb, name="feat-1-thing"):
    return json.loads((sb.work / f"docs/uat/{name}.json").read_text())["rounds"]


def acceptance_gate(sb):
    return gates(sb.ship("status", "--json", "--exit-zero"))["tested"]


def other_branch(sb, name="feat/thing"):
    sb.git("checkout", "-q", "-b", name)
    sb.git("push", "-q", "-u", "origin", name)
    sb.state(pr=sb.pr(headRefName=name, body="", closingIssuesReferences=[]))


def test_record_stores_the_criteria_of_the_issue(sb):
    body = "Intro\n- [ ] a\n* [x] **b**\n```\n- [ ] hidden\n```\n"
    sb.state(bodies={"1": body})
    done = record_pass(sb)
    assert done.returncode == 0, done.stderr
    assert rounds(sb)[-1]["criteria"] == ["#1 a", "#1 **b**"]
    assert ["issue", "view", "1", "--json", "body"] in sb.all_calls()


def test_record_refuses_without_an_issue(sb):
    other_branch(sb)
    done = record_pass(sb)
    assert done.returncode == 1
    assert "not recorded: no issue to test against" in done.stderr
    assert not (sb.work / "docs" / "uat").exists()


def test_record_refuses_an_issue_without_a_checklist(sb):
    sb.state(bodies={"1": "Just words.\n"})
    done = record_pass(sb)
    assert done.returncode == 1
    assert "issue #1 has no acceptance criteria checklist" in done.stderr


def test_a_failed_round_needs_no_criteria(sb):
    sb.state(bodies={"1": "Just words.\n"})
    done = sb.ship("record", "--result", "fail", "--open", "F1")
    assert done.returncode == 0, done.stderr
    assert "criteria" not in rounds(sb)[-1]


def test_two_issues_give_the_criteria_of_both_in_order(sb):
    pr = sb.pr(body="Closes #2")
    sb.state(pr=pr, bodies={"1": "- [ ] a\n", "2": "- [ ] b\n- [ ] c\n"})
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 a", "#2 b", "#2 c"]


def test_merge_without_a_record_names_every_criterion(sb):
    sb.state(bodies={"1": "- [ ] one\n- [ ] two\n"})
    done = refused(sb, "tested", 1)
    line = last_line(done)
    assert "no test record" in line
    assert "not yet accepted: #1 one; #1 two" in line


def test_a_criterion_added_after_the_test_is_named_alone(sb):
    sb.judged()
    sb.state(bodies={"1": "- [ ] one\n"})
    assert record_pass(sb).returncode == 0
    sb.state(bodies={"1": "- [ ] one\n- [ ] two\n"})
    done = refused(sb, "tested", 1)
    assert last_line(done).startswith(
        "Not merged: tested: no passing acceptance result for: #1 two."
    )


def test_a_long_list_is_cut(sb):
    sb.state(bodies={"1": "- [ ] one\n"})
    assert record_pass(sb).returncode == 0
    new = ["x" * 200] + [f"new {i}" for i in range(6)]
    sb.state(bodies={"1": "".join(f"- [ ] {c}\n" for c in ["one", *new])})
    detail = acceptance_gate(sb)["detail"]
    assert detail.endswith("; and 2 more")
    assert "#1 " + "x" * 70 in detail and "x" * 81 not in detail
    assert "..." in detail
    assert "new 3" in detail and "new 4" not in detail


def test_a_session_test_does_not_count(sb):
    assert record_pass(sb, "--tester", "session").returncode == 0
    found = acceptance_gate(sb)
    assert found["state"] == "fail"
    assert "round 1 was a session test" in found["detail"]


def test_a_round_from_before_the_criteria_were_kept_is_refused(sb):
    path = sb.work / "docs" / "uat" / "feat-1-thing.json"
    path.parent.mkdir(parents=True)
    old = {
        "round": 1,
        "commit": sb.head(),
        "result": "pass",
        "tester": "agent",
        "open": [],
        "notes": "",
        "release": "no",
        "at": "2026-01-01T00:00:00Z",
    }
    path.write_text(json.dumps({"schema": 1, "branch": BRANCH, "rounds": [old]}))
    found = acceptance_gate(sb)
    assert found["state"] == "fail"
    assert found["detail"] == "no passing acceptance result for: #1 it works"


def test_a_pass_covering_every_criterion_holds(sb):
    assert record_pass(sb).returncode == 0
    found = acceptance_gate(sb)
    assert found["state"] == "pass", found
    assert "1 criterion" in found["detail"]


def test_an_unreadable_issue_fails_the_gate(sb):
    assert record_pass(sb).returncode == 0
    sb.state(body_error="HTTP 502")
    found = acceptance_gate(sb)
    assert found["state"] == "fail"
    assert "cannot read issue #1" in found["detail"]


def test_the_off_line_on_the_base_switches_the_check_off(sb):
    sb.on_main("CLAUDE.md", "Rules\n\nAcceptance test: off\n")
    found = acceptance_gate(sb)
    assert found["state"] == "fail"
    assert found["detail"].startswith("no test record")
    other_branch(sb)
    assert record_pass(sb, "--tester", "session").returncode == 0
    found = acceptance_gate(sb)
    assert found["state"] == "pass", found
    assert found["detail"].endswith("; off: CLAUDE.md:3 on main")


def part(sb, lines="", body="- [ ] one\n- [ ] two\n- [ ] three"):
    pr = sb.pr(body="Part of #1\n" + lines, closingIssuesReferences=[])
    sb.state(pr=pr, bodies={"1": body})


def test_part_records_only_named_items(sb):
    part(sb, "Covers: one\nCovers: three")
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 one", "#1 three"]


def test_part_counts_remaining_and_rechecks_names(sb):
    part(sb, "Covers: one")
    assert record_pass(sb).returncode == 0
    result = acceptance_gate(sb)
    assert result["state"] == "pass"
    assert "2 left for later" in result["detail"]
    part(sb, "Covers: one\nCovers: two")
    assert acceptance_gate(sb)["state"] == "fail"


def test_part_needs_names_even_after_a_pass(sb):
    assert record_pass(sb).returncode == 0
    part(sb, "```\nCovers: one\n```", "- [ ] it works")
    result = acceptance_gate(sb)
    assert result["state"] == "fail"
    assert "Covers:" in result["detail"]
    assert record_pass(sb).returncode == 1


def test_part_refuses_any_unknown_name(sb):
    part(sb, "Covers: one\nCovers: four")
    done = record_pass(sb)
    assert done.returncode == 1
    assert "four" in done.stderr


def test_closing_after_a_part_requires_the_rest(sb):
    part(sb, "Covers: one")
    assert record_pass(sb).returncode == 0
    sb.state(
        pr=sb.pr(body="Closes #1\nCovers: one"), bodies={"1": "- [ ] one\n- [ ] two"}
    )
    assert acceptance_gate(sb)["state"] == "fail"


def test_part_distinguishes_inline_code(sb):
    part(sb, "Covers: run `a`", "- [ ] run `a`\n- [ ] run `b`")
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 run `a`"]


def test_part_instructions():
    from pathlib import Path

    skill = (Path(__file__).parents[1] / "SKILL.md").read_text()
    assert any(
        "Part of #N" in line and "Covers:" in line for line in skill.splitlines()
    )


def test_part_cannot_swap_issue_numbers(sb):
    body = "- [ ] check #12\n- [ ] check #13"
    part(sb, "Covers: check #12", body)
    assert record_pass(sb).returncode == 0
    part(sb, "Covers: check #13", body)
    assert acceptance_gate(sb)["state"] == "fail"
    sb.state(bodies={"1": body})
    assert acceptance_gate(sb)["state"] == "fail"


@pytest.mark.parametrize(
    "closing", ["Closes o/r#1", "Closes https://github.com/o/r/issues/1", ""]
)
def test_closing_overrides_part(sb, closing):
    part(sb, "Covers: one")
    assert record_pass(sb).returncode == 0
    pr = sb.pr(
        body=f"Part of #1\nCovers: one\n{closing}",
        closingIssuesReferences=[] if closing else [ref(1)],
    )
    sb.state(pr=pr, bodies={"1": "- [x] one\n- [x] two"})
    assert "#1 two" in acceptance_gate(sb)["detail"]
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 one", "#1 two"]


def test_sidebar_adds_another_issue(sb):
    sb.state(pr=sb.pr(closingIssuesReferences=[ref(1), ref(2)]))
    assert record_pass(sb).returncode == 0
    assert "#2 it works" in rounds(sb)[-1]["criteria"]


@pytest.mark.parametrize("refs", [None, "bad", [{}], [{"number": 1, "repository": {}}]])
def test_unreadable_closing_list(sb, refs):
    sb.state(pr=sb.pr(closingIssuesReferences=refs))
    done = record_pass(sb)
    assert done.returncode == 1
    assert "cannot read" in done.stderr and "closing" in done.stderr


@pytest.mark.parametrize(
    ("line", "hint"), [("", "Covers:"), ("Covers: typo", "no matching criterion in #1")]
)
def test_unnumbered_part(sb, line, hint):
    other_branch(sb)
    pr = sb.pr(
        headRefName="feat/thing", body="Closes #2", closingIssuesReferences=[ref(2)]
    )
    sb.state(pr=pr)
    assert record_pass(sb).returncode == 0
    sb.state(pr=dict(pr, body=f"Closes #2\nPart of #1\n{line}"))
    assert hint in acceptance_gate(sb)["detail"]
    assert hint in record_pass(sb).stderr


@pytest.mark.parametrize("when", ["before", "on_view", "on_ready_view"])
def test_merge_rereads_closing_issues(sb, when):
    bodies = {"1": "- [x] one\n- [x] two", "2": "- [x] other"}
    pr = sb.pr(
        body="Part of #1\nCovers: one\nCloses #2", closingIssuesReferences=[ref(2)]
    )
    sb.state(pr=pr, bodies=bodies)
    sb.passed()
    sb.state(
        pr=sb.pr(body="Closes #1\nCloses #2", closingIssuesReferences=[ref(1), ref(2)]),
        bodies=bodies,
    )
    if when != "before":
        state = sb.fake / "state.json"
        later = sb.fake / "later.json"
        state.rename(later)
        hook = {"1" if when == "on_view" else "0": ["cp", str(later), str(state)]}
        sb.state(pr=pr, bodies=bodies, **{when: hook})
    done = sb.ship("merge", "--stay")
    if when == "on_view":
        assert not sb.calls("pr ready"), done.stdout
    assert not sb.calls("pr merge"), done.stdout
    assert done.returncode == 1 and "#1 two" in last_line(done), done.stdout


def test_left_counts_only_unticked_uncovered(sb):
    part(sb, "Covers: three", "- [x] one\n- [X] two\n- [ ] three\n- [ ] four")
    sb.passed()
    assert "1 left for later" in acceptance_gate(sb)["detail"]


def test_formatted_covers(sb):
    part(sb, "  - cOvErS: `one`\n  Covers: two")
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 one", "#1 two"]


def test_empty_formatted_covers(sb):
    part(sb, "Covers: one\n * COVERS: ``")
    assert record_pass(sb).returncode == 1


def test_ambiguous_follow_up(sb):
    sb.state(bodies={"1": "- [ ] check\n- [ ] check #12"})
    sb.passed()
    sb.state(bodies={"1": "- [ ] check #13\n- [ ] check #12"})
    assert "#1 check #13" in acceptance_gate(sb)["detail"]


@pytest.mark.parametrize(
    "closing",
    ["Fixes other/repo#1", "Resolved https://github.com/other/repo/issues/1", ""],
)
def test_foreign_closure_keeps_its_own_checklist(sb, closing):
    pr = sb.pr(
        body=f"Part of #1\nCovers: one\n{closing}",
        closingIssuesReferences=[] if closing else [ref(1, "other/repo")],
    )
    sb.state(pr=pr, bodies={"1": "- [ ] one\n- [ ] two"})
    assert record_pass(sb).returncode == 0
    assert [
        "issue",
        "view",
        "1",
        "--repo",
        "other/repo",
        "--json",
        "body",
    ] in sb.all_calls()
    assert set(rounds(sb)[-1]["criteria"]) == {
        "#1 one",
        "other/repo#1 one",
        "other/repo#1 two",
    }


def test_malformed_closing_list_fails_status(sb):
    sb.passed()
    sb.state(pr=sb.pr(closingIssuesReferences=42))
    assert "cannot read" in acceptance_gate(sb)["detail"]


def test_follow_up_must_be_unambiguous_in_the_record(sb):
    sb.state(bodies={"1": "- [ ] check\n- [ ] check #12"})
    sb.passed()
    sb.state(bodies={"1": "- [ ] check #13"})
    assert "#1 check #13" in acceptance_gate(sb)["detail"]


@pytest.mark.parametrize("line", ["", "Covers: nope", "Covers: one"])
def test_partial_beside_numbered_closure(sb, line):
    other_branch(sb, "feat/2-x")
    pr = sb.pr(
        headRefName="feat/2-x", body="Closes #2", closingIssuesReferences=[ref(2)]
    )
    bodies = {"1": "- [ ] one\n- [ ] later", "2": "- [x] one\n- [x] two"}
    sb.state(pr=pr, bodies=bodies)
    sb.passed()
    sb.state(pr=dict(pr, body=f"Closes #2\nPart of #1\n{line}"), bodies=bodies)
    result = acceptance_gate(sb)
    done = record_pass(sb)
    if line == "Covers: one":
        assert done.returncode == 0
        assert rounds(sb, "feat-2-x")[-1]["criteria"] == ["#2 one", "#2 two", "#1 one"]
        assert "#1 one" in result["detail"]
        assert "1 left for later" in acceptance_gate(sb)["detail"]
    else:
        assert done.returncode == 1
        merge = sb.ship("merge", "--stay")
        for message in (done.stderr, result["detail"], merge.stdout):
            assert "#1" in message and "Covers:" in message
        assert not sb.calls("pr merge")


def test_two_partial_issues_are_refused(sb):
    other_branch(sb, "feat/x")
    pr = sb.pr(
        headRefName="feat/x",
        body="Closes #2\nPart of #1\nCovers: one\nPart of #3",
        closingIssuesReferences=[ref(2)],
    )
    sb.state(pr=pr, bodies={"1": "- [ ] one"})
    for message in (record_pass(sb).stderr, acceptance_gate(sb)["detail"]):
        assert "only one" in message and "#3" in message


@pytest.mark.parametrize("mention", ["Refs", "See", "Related to"])
def test_mentions_do_not_require_checklists(sb, mention):
    other_branch(sb, "fix/typo")
    pr = sb.pr(
        headRefName="fix/typo",
        body=f"Closes #2\n{mention} #1",
        closingIssuesReferences=[ref(2)],
    )
    sb.state(pr=pr, bodies={"1": "no checklist"}, issues={"2": "CLOSED"})
    sb.passed()
    assert rounds(sb, "fix-typo")[-1]["criteria"] == ["#2 it works"]
    done = sb.ship("merge", "--stay")
    assert done.returncode == 0, done.stdout


@pytest.mark.parametrize("when", ["on_view", "on_ready_view"])
@pytest.mark.parametrize(
    ("change", "hint"),
    [
        ("untick", "unticked"),
        ("drop", "Closes #1"),
        ("add", "#1 extra"),
        ("partial", "part of #1"),
        ("close", "CLOSED"),
        ("reopen", "OPEN"),
        ("bad state", "unreadable answer"),
        ("bad links", "cannot read"),
        ("bad issue", "cannot read"),
    ],
)
def test_merge_checks_live_issues(sb, when, change, hint):
    initial = {"issue_states": {"1": "CLOSED" if change == "reopen" else "OPEN"}}
    sb.state(**initial)
    sb.passed()
    later = {
        "untick": {"criteria": {"1": {"body": "- [ ] it works"}}},
        "drop": {"pr": sb.pr(body="", closingIssuesReferences=[])},
        "add": {"bodies": {"1": "- [x] it works\n- [x] extra"}},
        "partial": {
            "pr": sb.pr(body="Part of #1\nCovers: it works", closingIssuesReferences=[])
        },
        "close": {"issue_states": {"1": "CLOSED"}},
        "reopen": {"issue_states": {"1": "OPEN"}},
        "bad state": {"issue_states": {"1": None}},
        "bad links": {"pr": sb.pr(closingIssuesReferences=None)},
        "bad issue": {"bodies": {"1": None}},
    }
    sb.state(**later[change])
    state = sb.fake / "state.json"
    replacement = sb.fake / "later.json"
    state.rename(replacement)
    hook = {"1" if when == "on_view" else "0": ["cp", str(replacement), str(state)]}
    sb.state(**initial, **{when: hook})
    done = sb.ship("merge", "--stay")
    assert not sb.calls("pr merge"), done.stdout
    if when == "on_view":
        assert not sb.calls("pr ready")
    assert done.returncode == 1 and hint in done.stdout, done.stdout


@pytest.mark.parametrize(
    "hidden",
    [
        "> Covers: one",
        "    Covers: one",
        "~~~\nCovers: one\n~~~",
        "<!-- Covers: one -->",
    ],
)
def test_only_visible_covers_count(sb, hidden):
    part(sb, hidden)
    assert "Covers:" in record_pass(sb).stderr


@pytest.mark.parametrize("text", ["**one**", "[one](target)", "one."])
def test_covers_preserves_exact_markdown(sb, text):
    part(sb, f"Covers: {text}", f"- [ ] {text}\n- [ ] one")
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == [f"#1 {text}"]


def test_a_temporary_body_change_seen_while_polling_blocks_merge(sb):
    from ship_fixtures import check

    sb.passed()
    changed = sb.pr(
        body="Part of #1\nCovers: it works",
        closingIssuesReferences=[],
        statusCheckRollup=[check("lint", "", "QUEUED")],
    )
    sb.state(pr_sequence=[sb.pr(), changed, sb.pr()])
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1 and "body changed" in done.stdout, done.stdout
    assert not sb.calls("pr merge")


def test_foreign_unticked_criterion_is_not_a_local_one(sb):
    pr = sb.pr(
        body="Closes #1\nCloses other/repo#1",
        closingIssuesReferences=[ref(1), ref(1, "other/repo")],
    )
    sb.state(pr=pr, criteria={"other/repo#1": {"body": "- [ ] later"}})
    sb.passed()
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1 and "other/repo#1" in last_line(done), done.stdout
    assert not sb.calls("pr merge")


def test_foreign_closure_beside_partial_on_release_base(sb):
    base = "release/1"
    pr = sb.pr(
        baseRefName=base,
        body="Part of #1\nCovers: it works\nCloses other/repo#1",
        closingIssuesReferences=[],
    )
    sb.state(pr=pr, criteria={"other/repo#1": {"body": "- [ ] later"}})
    result = gates(sb.ship("status", "--json", "--exit-zero"))["criteria"]
    assert result["state"] == "fail" and "other/repo#1" in result["detail"]
