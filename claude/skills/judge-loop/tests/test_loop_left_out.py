"""Work a plan or a builder leaves out needs an issue before the loop ends done."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from loop_fixtures import item, plan_stage, result

HERE = Path(__file__).resolve().parent
PLAN = """# Plan

step one

## Left out

- the export page, which the
  importer needs first
- the importer (#12)

## Risks

- none
"""


def test_a_plan_with_a_left_out_line_without_an_issue_does_not_end_done(sb):
    sb.start_plan("p1", plan=PLAN)
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 1, run
    assert "Left out without an issue: - the export page, which the" in run.out
    assert "importer (#12)" not in run.out
    assert "add (#N) to the line" in run.last
    assert sb.state("plan", "p1")["outcome"] == "open"
    plan = sb.loopdir("plan", "p1") / "plan.md"
    plan.write_text(PLAN.replace("needs first\n", "needs first (#13)\n"))
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 0, run
    assert sb.state("plan", "p1")["outcome"] == "done"


def test_indented_bullets_each_need_their_own_issue(sb):
    plan = "# Plan\n\n## Left out\n\n  - the importer (#12)\n  - the export page\n"
    sb.start_plan("p1", plan=plan)
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 1, run
    assert "Left out without an issue: - the export page" in run.out
    assert sb.state("plan", "p1")["outcome"] == "open"

    (sb.loopdir("plan", "p1") / "plan.md").write_text(plan.rstrip() + " (#13)\n")
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    assert sb.state("plan", "p1")["outcome"] == "done"


def test_a_plan_that_leaves_nothing_out_ends_done(sb):
    sb.start_plan("p1", plan="# Plan\n\nstep one\n\n## Left out\n\nNone.\n")
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    assert sb.state("plan", "p1")["outcome"] == "done"


@pytest.mark.parametrize("prefix", ["- ", ""], ids=["bullet", "bare"])
def test_a_build_with_a_followup_row_without_an_issue_does_not_end_done(sb, prefix):
    sb.start_build()
    changes = sb.loopdir() / "changes.md"
    row = f"{prefix}followup: the importer drops blank rows"
    changes.write_text(f"{row}\n")
    run = sb.judge({"general": 10})
    assert run.code == 2, run
    assert f"Follow-up without an issue: {row}" in run.out
    assert "changes.md" in run.last
    assert sb.state()["outcome"] == "open"
    changes.write_text(f"{row} (#21)\n")
    run = sb.run("round")
    assert run.code == 0, run
    assert sb.state()["outcome"] == "done"


def test_status_names_an_unbuilt_plan_across_branches(sb):
    plan_stage(sb, "p1")
    sb.git("checkout", "-q", "main")
    run = sb.run("status")
    assert run.code == 0, run
    assert "plan p1: judged, not built" in run.out
    sb.git("checkout", "-q", "-b", "feat/2-y")
    sb.start_build("--plan-loop", "p1")
    sb.git("checkout", "-q", "main")
    run = sb.run("status")
    assert run.code == 0, run
    assert "judged, not built" not in run.out


def test_status_names_an_unbuilt_plan_even_when_two_other_builds_are_open(sb):
    plan_stage(sb, "12-x")
    sb.start_build()
    sb.git("checkout", "-q", "-b", "feat/2-y", "main")
    sb.start_build()
    sb.git("checkout", "-q", "main")
    run = sb.run("status")
    assert run.code == 2, run
    assert run.last.startswith("Refused: more than one loop is open")
    assert run.out.count("plan 12-x: judged, not built") == 1

    sb.git("checkout", "-q", "-b", "feat/12-x")
    sb.start_build("--plan-loop", "12-x")
    sb.git("checkout", "-q", "main")
    run = sb.run("status")
    assert run.code == 2, run
    assert "judged, not built" not in run.out


def test_the_scope_role_and_the_builder_ask_for_filed_work():
    scope = (HERE.parent / "roles" / "scope.md").read_text()
    assert "`follow_ups`: work left out is filed" in scope
    builder = (HERE.parents[2] / "agents" / "kit-builder.md").read_text()
    assert "- followup: <what> (#N)" in builder
    assert "`changes.md`" in builder
    planner = (HERE.parents[2] / "agents" / "kit-planner.md").read_text()
    assert "`## Left out`" in planner
    skill = (HERE.parent / "SKILL.md").read_text()
    assert "Side findings: answer with followup: <what> (#N)." in skill


def test_a_row_written_another_way_is_held_too(sb):
    sb.start_build()
    (sb.loopdir() / "changes.md").write_text("  * Followup: blank rows vanish\n")
    run = sb.judge({"general": 10})
    assert run.code == 2, run
    assert "Follow-up without an issue: * Followup: blank rows vanish" in run.out


def test_a_heading_with_more_words_still_counts(sb):
    plan = (
        "# Plan\n\nstep one\n\n## Left out (later)\n\n### Notes\n\n- the export page\n"
    )
    sb.start_plan("p1", plan=plan)
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 1, run
    assert run.out.count("Left out without an issue: - the export page") == 1
    assert "### Notes" not in run.out


def test_finish_refuses_a_loop_that_ended_at_its_budget_with_an_unfiled_row(sb):
    sb.start_build()
    (sb.loopdir() / "changes.md").write_text("- followup: blank rows vanish\n")
    nit = item("I1", label="nit")
    run = sb.judge({"general": result(9, improvements=[nit])})
    assert run.code == 0, run
    assert "Follow-up without an issue: - followup: blank rows vanish" in run.out
    assert sb.state()["outcome"] == "budget"
    run = sb.run("finish")
    assert run.code == 3, run
    assert "Follow-up without an issue: - followup: blank rows vanish" in run.out
    assert "then loop.py finish" in run.last


def test_status_says_how_to_build_an_unbuilt_plan(sb):
    plan_stage(sb, "p1")
    assert "Next: loop.py start build --plan-loop p1" in sb.run("status").out


ROWS = [
    "- follow-up: blank rows vanish",
    "1. Follow up: blank rows vanish",
    "+ **followup:** blank rows vanish",
]


def test_rows_a_builder_is_likely_to_write_are_held():
    import loop_issues

    assert loop_issues.followup_lines("\n".join(ROWS)) == ROWS


def test_a_left_out_heading_at_any_level_counts():
    import loop_issues

    plan = "## Scope\n\n### Left out\n\n- the export page\n\n## Risks\n\n- slow\n"
    assert loop_issues.left_out_lines(plan) == ["- the export page"]


def test_finish_reads_the_plan_that_was_judged(sb):
    sb.start_plan("p1", plan=PLAN)
    nit = item("I1", label="nit")
    assert sb.judge({"general": result(9, improvements=[nit])}, "plan", "p1").code == 0
    (sb.loopdir("plan", "p1") / "plan.md").write_text("# Plan\n\nstep one\n")
    run = sb.run("finish", "--kind", "plan", "--name", "p1")
    assert run.code == 3, run
    assert "Left out without an issue: - the export page" in run.out


def test_a_plan_held_at_its_last_round_gets_one_more(sb):
    sb.start_plan("p1", plan=PLAN)
    path = sb.loopdir("plan", "p1") / "state.json"
    st = json.loads(path.read_text())
    st["budget"] = 1
    path.write_text(json.dumps(st))
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 1, run
    assert "Past the budget" not in run.out
    assert sb.state("plan", "p1")["budget"] == 2


def test_status_asks_to_finish_a_plan_first(sb):
    sb.start_plan("p1", plan="# Plan\n\nstep one\n\n## Left out\n\nNone.\n")
    nit = item("I1", label="nit")
    assert sb.judge({"general": result(9, improvements=[nit])}, "plan", "p1").code == 0
    out = sb.run("status", "--kind", "plan", "--name", "p1").out
    assert "Next: loop.py finish --kind plan --name p1" in out
