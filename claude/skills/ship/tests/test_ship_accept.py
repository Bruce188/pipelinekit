"""The acceptance check of ship.py: a pass covers the issue's criteria, and the
tested gate names every criterion no passing round covered."""

import json

from ship_fixtures import BRANCH, gates, last_line, refused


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


def test_changed_inline_command_needs_acceptance(sb):
    sb.state(bodies={"1": "- [x] works\n- [x] `make check`"})
    sb.passed()
    sb.state(bodies={"1": "- [x] works\n- [x] `make test`"})
    done = refused(sb, "tested", 1)
    assert "#1 make test" in last_line(done)


def test_every_local_issue_github_closes_needs_acceptance(sb):
    sb.passed()
    sb.state(
        pr=sb.pr(closingIssuesReferences=[{"number": 1}, {"number": 2}]),
        bodies={"2": "- [x] export"},
    )
    done = refused(sb, "tested", 1)
    assert "#2 export" in last_line(done)


def test_acceptance_covers_numbered_and_quoted_checkboxes(sb):
    sb.state(bodies={"1": "- [x] first\n1. [ ] second\n> - [x] third"})
    assert record_pass(sb).returncode == 0
    assert rounds(sb)[-1]["criteria"] == ["#1 first", "#1 second", "#1 third"]
