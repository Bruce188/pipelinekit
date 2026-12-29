"""The acceptance check of ship.py: a pass covers the issue's criteria, and the
tested gate names every criterion no passing round covered."""

import json
from pathlib import Path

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


def test_record_stores_tree(sb):
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["tree"] == sb.git("rev-parse", "HEAD^{tree}")


def test_same_tree_keeps_acceptance_but_needs_ci_on_head(sb):
    sb.workflow()
    assert record_pass(sb).returncode == 0
    old = sb.head()
    sb.commit("chore: empty")
    sb.git("push", "-q")
    sb.state(
        runs={
            BRANCH: [{"headSha": old, "conclusion": "success", "status": "completed"}]
        }
    )
    found = gates(sb.ship("status", "--json", "--exit-zero"))
    assert found["tested"]["state"] == "pass"
    assert "commit differs" in found["tested"]["detail"]
    assert "same content" in found["tested"]["detail"]
    assert found["green"]["state"] == "fail"
    assert sb.head()[:7] in found["green"]["detail"]
    sb.state(bodies={"1": "- [ ] new item"})
    assert acceptance_gate(sb)["state"] == "fail"


def test_tree_changes_need_a_new_pass(sb):
    path = sb.work / "tool"
    (sb.work / "dep").mkdir()
    link = sb.work / "link"
    link.symlink_to("tool")
    sb.git("add", "link")
    path.write_text("before")
    sb.git("add", "tool")
    sb.git("update-index", "--add", "--cacheinfo", "160000", sb.head(), "dep")
    sb.commit("feat: tool and dependency")
    sb.git("push", "-q")
    sb.state()
    assert record_pass(sb).returncode == 0
    original = sb.head()
    for change in ("file", "mode", "submodule", "attributes", "rename", "symlink"):
        if change == "file":
            path.write_text("after")
            sb.git("add", "tool")
        elif change == "attributes":
            (sb.work / ".gitattributes").write_text("tool -text\n")
            sb.git("add", ".gitattributes")
        elif change == "mode":
            sb.git("update-index", "--chmod=+x", "tool")
        elif change == "rename":
            sb.git("mv", "tool", "renamed")
        elif change == "symlink":
            link.unlink()
            link.symlink_to("other")
            sb.git("add", "link")
        else:
            sb.git("update-index", "--cacheinfo", "160000", original, "dep")
        sb.commit("fix: change " + change)
        sb.git("push", "-q")
        sb.state()
        assert acceptance_gate(sb)["state"] == "fail", change
        sb.git("restore", "--source", original, "--staged", "--worktree", ".")
        sb.commit("revert: restore tested tree")
        sb.git("push", "-q")
        sb.state()
        assert acceptance_gate(sb)["state"] == "pass", change


def test_unreadable_tree_refuses_a_pass(sb):
    assert record_pass(sb).returncode == 0
    path = sb.work / "docs/uat/feat-1-thing.json"
    data = json.loads(path.read_text())
    data["rounds"][-1]["tree"] = "broken"
    path.write_text(json.dumps(data))
    assert acceptance_gate(sb)["state"] == "fail"


def test_tree_must_belong_to_tested_commit(sb):
    assert record_pass(sb).returncode == 0
    (sb.work / "new").write_text("changed")
    sb.git("add", "new")
    sb.commit("fix: changed")
    sb.git("push", "-q")
    sb.state()
    path = sb.work / "docs/uat/feat-1-thing.json"
    data = json.loads(path.read_text())
    data["rounds"][-1]["tree"] = sb.git("rev-parse", "HEAD^{tree}")
    path.write_text(json.dumps(data))
    assert acceptance_gate(sb)["state"] == "fail"


def test_same_content_message_only_for_accepted_different_commit(sb):
    sb.passed()
    old = sb.head()[:7]

    def check_output(expected, detail):
        for args in (("status",), ("merge", "--dry-run")):
            out = sb.ship(*args).stdout
            assert detail in out, out
            lines = [line for line in out.splitlines() if "same content" in line]
            if expected:
                assert len(lines) == 1, out
                head = sb.head()[:7]
                assert f"passed on {old}, commit differs from head {head}" in lines[0]
            else:
                assert not lines, out

    check_output(False, f"passed on {old}")
    sb.commit("chore: empty")
    sb.git("push", "-q")
    sb.state()
    check_output(True, f"passed on {old}")
    sb.state(bodies={"1": "- [ ] new item"})
    check_output(False, "no passing acceptance result for: #1 new item")


def test_same_content_keeps_latest_failure_and_open_ids(sb):
    sb.passed()
    assert sb.ship("record", "--result", "fail", "--open", "F1").returncode == 0
    sb.commit("chore: empty")
    sb.git("push", "-q")
    sb.state()
    found = acceptance_gate(sb)
    assert found["state"] == "fail"
    assert "still open: F1" in found["detail"]
    assert "same content" not in found["detail"]


@pytest.mark.parametrize("change", ["covers", "checklist", "closing"])
def test_same_tree_rechecks_acceptance_scope(sb, change):
    if change == "covers":
        part(sb, "Covers: one")
    assert record_pass(sb).returncode == 0
    sb.commit("chore: empty")
    sb.git("push", "-q")
    if change == "covers":
        part(sb, "Covers: one")
    else:
        sb.state()
    reused = acceptance_gate(sb)
    assert reused["state"] == "pass"
    assert "same content" in reused["detail"]

    if change == "covers":
        part(sb, "Covers: one\nCovers: two")
        missing = "#1 two"
    elif change == "checklist":
        sb.state(bodies={"1": "- [ ] it works\n- [ ] two"})
        missing = "#1 two"
    else:
        sb.state(pr=sb.pr(closingIssuesReferences=[ref(1), ref(2)]))
        missing = "#2 it works"
    result = acceptance_gate(sb)
    assert result["state"] == "fail"
    assert missing in result["detail"]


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
        "<pre>\nCovers: one\n</pre>",
        "-     Covers: one",
        "> text\nCovers: one",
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
    part(sb, f"Covers: {text}", f"- [ ] {text}\n- [ ] another")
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


@pytest.mark.parametrize("commit", ["1" * 40, "invalid", "tree"])
def test_unverifiable_commit_explains_recovery(sb, commit):
    sb.passed()
    path = sb.work / "docs/uat/feat-1-thing.json"
    data = json.loads(path.read_text())
    entry = data["rounds"][-1]
    entry["commit"] = entry["tree"] if commit == "tree" else commit
    path.write_text(json.dumps(data))
    detail = refused(sb, "tested", 1).stdout
    assert "test again" in detail and "ship.py record" in detail


def test_new_head_during_wait_names_local_commit(sb):
    sb.passed()
    sb.commit("chore: empty")
    sb.git("push", "-q")
    sb.state(after_ready_sequence=[{}, {}, {}, {}, {"headRefOid": "1" * 40}])
    done = sb.ship("merge", "--settle", "20")
    assert done.returncode == 1 and not sb.calls("pr merge")
    assert f"local HEAD {sb.head()[:7]}" in last_line(done)
    assert "content" in last_line(done)


def test_revert_restores_pass_and_hook_agrees(sb, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "hooks"))
    import openwork

    sb.passed()
    (sb.work / "edit").write_text("change")
    sb.git("add", "edit")
    sb.commit("fix: change")
    sb.git("revert", "--no-edit", "HEAD")
    sb.git("push", "-q")
    sb.state()
    assert acceptance_gate(sb)["state"] == "pass"
    assert openwork.failed_ships(sb.work) == 0
    merge = sb.ship("merge", "--dry-run")
    assert merge.returncode == 0
    assert f"--match-head-commit {sb.head()}" in merge.stdout
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["tree"] == rounds(sb)[0]["tree"]


def test_changed_base_merge_needs_new_pass(sb):
    sb.passed()
    sb.on_main("base-file", "changed")
    assert acceptance_gate(sb)["state"] == "fail"
    refused(sb, "tested", 1)


def test_fresh_clone_can_recover_a_missing_tested_commit(sb):
    sb.commit("chore: local empty commit")
    assert record_pass(sb).returncode == 0
    source = sb.work
    clone = sb.tmp / "clone"
    sb.git("clone", "-q", "-b", BRANCH, str(sb.tmp / "origin.git"), str(clone))
    sb.work = clone
    sb.state()
    record = Path("docs/uat/feat-1-thing.json")
    (clone / record).parent.mkdir(parents=True)
    (clone / record).write_bytes((source / record).read_bytes())
    result = acceptance_gate(sb)
    assert result["state"] == "fail"
    assert "fetch the missing history" in result["detail"]
    sb.git("fetch", str(source), BRANCH)
    assert acceptance_gate(sb)["state"] == "pass"


@pytest.mark.parametrize(
    "line",
    ["**Covers:** one", "- **Covers:** one", "**Covers: one**", "**Covers**: one"],
)
def test_bold_covers(sb, line):
    part(sb, line)
    assert record_pass(sb).returncode == 0


def test_pruned_commit_cannot_authenticate_a_record(sb):
    sb.commit("test: temporary")
    sb.passed()
    tested = sb.head()
    sb.git("reset", "--soft", "HEAD^")
    sb.git("reflog", "expire", "--expire=now", "--all")
    sb.git("gc", "--prune=now")
    sb.state()
    assert rounds(sb)[-1]["tree"] == sb.git("rev-parse", "HEAD^{tree}")
    assert f"cannot read the tree of {tested[:7]}" in acceptance_gate(sb)["detail"]
    skill = (Path(__file__).parents[1] / "SKILL.md").read_text()
    assert "fetch the missing history" in skill
    assert "hand-edited" in skill


@pytest.mark.parametrize(
    "prefix",
    [
        "- ```\ncode\n\n  ",
        "1. ~~~\n   ",
        "1. ~~~\n\n   ",
        "- > text\n  ",
        "- > text\n",
        "1. > text\n",
        "> q\n2. ",
        "see <pre> here\n",
        "> # h\n",
        "> ```\n> ```\n",
        ">\n",
        "> q\n***\n",
        "<pre>\n\n",
        "<!--\n\n",
        "<div>\n",
        "    ",
    ],
)
def test_misplaced_covers(sb, prefix):
    part(sb, "Covers: two\n\n" + prefix + "Covers: one")
    done = record_pass(sb)
    assert done.returncode
    assert "Covers: one" in done.stderr and "blank line" in done.stderr


def test_covers_after_inline_pre(sb):
    part(sb, "Mention <pre> here.\n\n- **Covers:** one")
    result = record_pass(sb)
    assert result.returncode == 1 and "line 1 (ambiguous HTML)" in result.stderr


@pytest.mark.parametrize(
    "hidden",
    [
        "```\n    ```\n\nCovers: one",
        "<!--\n--> <!--\n\nCovers: one",
        "<![CDATA[\n\nCovers: one",
        "<?xml\n\nCovers: one",
        "<pre>Covers: one</pre>",
        "- ~~~~\n  ~~~\n\n  Covers: one",
    ],
)
def test_hidden_coverage_blocks(sb, hidden):
    part(sb, "Covers: two\n\n" + hidden)
    done = record_pass(sb)
    assert done.returncode and "Covers: one" in done.stderr


def test_escaped_criterion_after_list_fence(sb):
    text = r"one \*two\*"
    part(sb, "- ~~~\n  example\n  ~~~\n\n- Covers: " + text, "- [ ] " + text)
    assert record_pass(sb).returncode == 0


@pytest.mark.parametrize("marker,fence", [("-", "```"), ("1.", "~~~")])
def test_part_after_list_fence(sb, marker, fence):
    indent = " " * (len(marker) + 1)
    example = f"{marker} {fence}\n{indent}Part of #3\n\n{indent}{fence}"
    body = f"{example}\n\nPart of #1\nCovers: one"
    sb.state(
        pr=sb.pr(body=body, closingIssuesReferences=[]),
        bodies={"1": "- [ ] one\n- [ ] later"},
    )
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 one"]


@pytest.mark.parametrize("leaf", ["# Note", "---"])
@pytest.mark.parametrize(
    ("opener", "reason"),
    [
        ("    ", "indented code"),
        ("  ~~~\n\n", "code fence"),
        ("  <!--\n\n", "HTML comment"),
    ],
)
def test_closed_quote_leaf_ends_item(sb, leaf, opener, reason):
    part(sb, f"- > {leaf}\ntext\n\n{opener}Covers: one")
    done = record_pass(sb)
    assert done.returncode == 1 and reason in done.stderr
    assert acceptance_gate(sb)["state"] == "fail"


def test_list_fence_ends_before_partial(sb):
    sb.state(
        bodies={"1": "- [ ] one\n- [ ] two\n- [ ] three"},
        pr=sb.pr(
            body="- ```sh\n\nPart of #1\n\nCovers: one", closingIssuesReferences=[]
        ),
    )
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 one"]


def test_attribute_cannot_narrow_acceptance(sb):
    sb.state(
        pr=sb.pr(
            body='text <a title="Part of #1">x</a>\n\nCovers: one',
            closingIssuesReferences=[],
        ),
        bodies={"1": "- [ ] one\n- [ ] two\n- [ ] three"},
    )
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 one", "#1 two", "#1 three"]
    assert acceptance_gate(sb)["state"] == "pass"
