"""Work a plan or a builder leaves out needs an issue before the loop ends done."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from loop_fixtures import item, loop, plan_stage, result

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
    assert run.code == 2, run
    assert "Left out without an issue: - the export page, which the" in run.out
    assert "importer (#12)" not in run.out
    assert run.last == (
        "Refused: 1 line of docs/loops/p1/plan/plan.md has no issue, so the loop "
        "cannot end done. Next: open an issue for each (gh issue create "
        "or GitHub Issues) and add "
        "(#N) to the end of its line, changing nothing else; then loop.py round."
    )
    st = sb.state("plan", "p1")
    assert st["outcome"] == "open" and not st.get("final")
    plan = sb.loopdir("plan", "p1") / "plan.md"
    run = sb.run("round", "--kind", "plan", "--name", "p1")
    assert run.code == 2, run
    assert "Left out without an issue: - the export page" in run.out
    run = sb.run("brief", "--kind", "plan", "--name", "p1")
    assert run.code == 2, run
    assert "waits only for issue numbers (1 line without one)" in run.last
    assert "Left out without an issue: - the export page, which the" in run.out
    plan.write_text(PLAN.replace("needs first\n", "needs first (#13)\n"))
    run = sb.run("brief", "--kind", "plan", "--name", "p1")
    assert run.code == 2, run
    assert "no new wave is needed. Next: loop.py round." in run.last
    run = sb.run("round", "--kind", "plan", "--name", "p1")
    assert run.code == 0, run
    st = sb.state("plan", "p1")
    assert st["outcome"] == "done" and "held" not in st
    assert len(st["rounds"]) == 1


def test_a_held_plan_changed_beyond_issue_numbers_is_judged_again(sb):
    sb.start_plan("p1", plan=PLAN)
    assert sb.judge({"general": 10}, "plan", "p1").code == 2
    plan = sb.loopdir("plan", "p1") / "plan.md"
    plan.write_text(PLAN.replace("needs first\n", "needs first, later (#13)\n"))
    run = sb.run("round", "--kind", "plan", "--name", "p1")
    assert run.code == 2, run
    assert "changed beyond issue numbers" in run.last
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    assert len(sb.state("plan", "p1")["rounds"]) == 2


def test_indented_bullets_each_need_their_own_issue(sb):
    plan = "# Plan\n\n## Left out\n\n  - the importer (#12)\n  - the export page\n"
    sb.start_plan("p1", plan=plan)
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 2, run
    assert "Left out without an issue: - the export page" in run.out
    assert sb.state("plan", "p1")["outcome"] == "open"

    (sb.loopdir("plan", "p1") / "plan.md").write_text(plan.rstrip() + " (#13)\n")
    assert sb.run("round", "--kind", "plan", "--name", "p1").code == 0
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
    assert run.last == (
        "Refused: 1 row of docs/loops/feat-1-x/build/changes.md has no issue, so "
        "the loop cannot end done. Next: open an issue for each (gh issue create "
        "or GitHub Issues) "
        "and add (#N) to the end of its row, changing nothing else; then loop.py round."
    )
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
    row = "Side findings: a row - followup: <what> (#N) in "
    finish = next(line for line in skill.splitlines() if "loop.py finish` |" in line)
    assert "left-out" in finish and "followup:" in finish and "exit 3" in finish
    assert skill.count(row) == 2
    assert f"{row}docs/loops/<branch>/build/changes.md" in skill
    assert f"{row}<loop>/changes.md" in skill
    assert "copy the builder's followup: rows into <loop>/changes.md" in skill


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
    assert run.code == 2, run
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
    assert "1 follow-up row" in run.last and "GitHub Issues" in run.last
    assert "then loop.py finish" in run.last


def test_status_says_how_to_build_an_unbuilt_plan(sb):
    plan_stage(sb, "p1")
    out = sb.run("status").out
    assert "Next: check out a work branch, have " in out
    assert "build docs/loops/p1/plan/plan.r1.md and commit, then loop.py start " in out
    assert "loop.py abandon --kind plan --name p1 --note <why>." in out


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
    assert run.code == 2, run
    assert "Past the budget" not in run.out
    assert sb.state("plan", "p1")["budget"] == 2


def test_status_asks_to_finish_a_plan_first(sb):
    sb.start_plan("p1", plan="# Plan\n\nstep one\n\n## Left out\n\nNone.\n")
    nit = item("I1", label="nit")
    assert sb.judge({"general": result(9, improvements=[nit])}, "plan", "p1").code == 0
    out = sb.run("status", "--kind", "plan", "--name", "p1").out
    assert out.index("Stopped early (") < out.index("plan p1: judged, not built")
    assert "Next: loop.py finish --kind plan --name p1" in out


def test_two_unfiled_rows_are_counted(sb):
    sb.start_build()
    rows = "- followup: one\n- followup: two\n"
    (sb.loopdir() / "changes.md").write_text(rows)
    run = sb.judge({"general": 10})
    assert run.code == 2, run
    assert run.last.startswith("Refused: 2 rows of docs/loops/feat-1-x/build/")
    assert " have no issue" in run.last


def test_two_unfiled_left_out_lines_are_counted(sb):
    sb.start_plan("p1", plan="# Plan\n\n## Left out\n\n- one\n- two\n")
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 2, run
    assert run.last.startswith("Refused: 2 lines of docs/loops/p1/plan/plan.md have")


def test_the_parsers_read_only_real_entries():
    import loop_issues

    assert loop_issues.followup_lines(
        "- r1 [scope I1] fixed: added a follow-up: note\n"
        "- r2 followup: x\n"
        "- r2 [scope I1] followup: y\n"
    ) == ["- r2 followup: x", "- r2 [scope I1] followup: y"]
    plan = "## Left out\n\n- x (#0)\n- y #12\n"
    assert loop_issues.left_out_lines(plan) == ["- x (#0)", "- y #12"]
    empties = ("Nothing is left out.", "- none", "None for this change.", "- Nothing.")
    for empty in empties:
        assert loop_issues.left_out_lines(f"## Left out\n\n{empty}\n") == []
    for real in ("- None of the admin pages", "- Nothing for the CLI flags yet"):
        assert loop_issues.left_out_lines(f"## Left out\n\n{real}\n") == [real]
    assert loop_issues.left_out_lines("## Left out\n\n- real\n- none\n") == [
        "- real",
        "- none",
    ]
    fenced = "## Left out\n\n```\n# not a heading\n- not an entry\n```\n- real\n"
    assert loop_issues.left_out_lines(fenced) == ["- real"]


def test_filed_left_out_numbers_reach_the_report_and_the_build(sb):
    from test_loop_issues import fake_gh

    fake_gh(sb)
    plan = PLAN.replace("needs first\n", "needs first (#13)\n")
    sb.start_plan("p1", plan=plan)
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    run = sb.run("finish", "--kind", "plan", "--name", "p1")
    assert run.code == 0, run
    assert "#13 left-out work (plan.md line 7): - the export page" in run.out
    assert sb.state("plan", "p1")["finished"]["issues"] == [13, 12]
    sb.git("checkout", "-q", "-b", "feat/2-y")
    sb.start_build("--plan-loop", "p1")
    assert sb.state("build", "feat-2-y")["plan_loop"]["issues"] == [13, 12]


def test_leftovers_file_adds_the_number_to_a_followup_row(sb):
    from test_loop_issues import fake_gh

    sb.start_build()
    changes = sb.loopdir() / "changes.md"
    changes.write_text("- followup: blank rows vanish\n")
    nit = item("I1", label="nit")
    assert sb.judge({"general": result(9, improvements=[nit])}).code == 0
    fake_gh(sb)
    run = sb.run("leftovers", "--file")
    assert run.code == 0, run
    assert "- followup: blank rows vanish (#" in changes.read_text()
    assert "Follow-up of #1: followup row (changes.md line 1)" in str(
        (sb.bin / "gh.log").read_text()
    )


def test_a_report_is_stale_once_an_unfiled_row_is_added(sb):
    from test_loop_issues import pushed_with_pr, report_hook

    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    pushed_with_pr(sb)
    assert sb.run("finish").code == 0
    report = sb.loopdir() / "stop-report.md"
    assert report_hook(sb, report, content="done").returncode == 0
    (sb.loopdir() / "changes.md").write_text("- followup: blank rows vanish\n")
    assert report_hook(sb, report, content="done").returncode == 2


@pytest.mark.parametrize("end", ["abandoned build", "accepted plan"])
def test_status_names_a_plan_whose_only_build_was_abandoned_or_that_was_accepted(
    sb, end
):
    if end == "abandoned build":
        plan_stage(sb, "p1")
        sb.git("checkout", "-q", "-b", "feat/2-y")
        sb.start_build("--plan-loop", "p1")
        sb.published()
        assert sb.run("abandon", "--note", "wrong way").code == 0
    else:
        sb.start_plan("p1")
        sb.judge({"general": result(9, improvements=[item("I1")])}, "plan", "p1")
        run = sb.run("accept", "--kind", "plan", "--name", "p1", "--note", "ok")
        assert run.code == 0, run
    sb.git("checkout", "-q", "main")
    assert "plan p1: judged, not built" in sb.run("status").out


def test_status_json_lists_unbuilt_plans_and_a_finished_plan_can_be_dropped(sb):
    plan_stage(sb, "p1")
    sb.git("checkout", "-q", "main")
    run = sb.run("status", "--json")
    assert json.loads(run.out.splitlines()[-1])["unbuilt_plans"] == ["p1"]
    run = sb.run("abandon", "--kind", "plan", "--name", "p1", "--note", "not needed")
    assert run.code == 0, run
    assert sb.state("plan", "p1")["outcome"] == "abandoned"
    assert "judged, not built" not in sb.run("status").out


def test_status_names_the_unfiled_lines_of_a_held_plan(sb):
    sb.start_plan("p1", plan=PLAN)
    sb.judge({"general": 10}, "plan", "p1")
    run = sb.run("status", "--kind", "plan", "--name", "p1")
    assert "Left out without an issue: - the export page" in run.out
    run = sb.run("status", "--kind", "plan", "--name", "p1", "--json")
    data = json.loads(run.out.splitlines()[-1])
    assert data["unfiled"] == ["- the export page, which the"]


def test_gh_is_pointed_at_the_remote_repository():
    import loop_issues

    for url in (
        "https://github.com/o/r.git",
        "git@github.com:o/r.git",
        "ssh://git@github.com/o/r",
        "https://github.com/o/r/",
    ):
        assert loop_issues.repo_of(url) == "o/r", url
    assert loop_issues.repo_of("/srv/git/r.git") == ""
    assert loop_issues.repo_of("https://github.com/o") is None


@pytest.mark.parametrize("flags", [("--file",), ("--file", "--one")])
def test_no_issue_is_opened_when_its_number_cannot_be_recorded(sb, flags):
    from test_loop_issues import creates, fake_gh

    loop = ("--kind", "plan", "--name", "1-x")
    sb.start_plan("1-x", plan=PLAN)
    sb.judge({"general": result(9, improvements=[item("I1")])}, "plan", "1-x")
    assert sb.run("accept", *loop, "--note", "ok").code == 0
    plan = sb.loopdir("plan", "1-x") / "plan.md"
    plan.write_text(PLAN.replace("step one", "step two"))
    fake_gh(sb)
    run = sb.run("leftovers", *loop, *flags)
    assert run.code == 3 and "so no issue is opened" in run.last, run
    assert creates(sb) == []
    plan.write_text(PLAN)
    run = sb.run("leftovers", *loop, *flags)
    assert run.code == 0, run
    assert "- the export page, which the (#10" in plan.read_text()


@pytest.mark.parametrize("gap", ["open item", "left-out line"])
def test_an_unbuilt_plan_is_dropped_only_once_its_work_has_an_issue(sb, gap):
    from test_loop_issues import fake_gh

    loop = ("--kind", "plan", "--name", "1-x")
    if gap == "open item":
        sb.start_plan("1-x")
        found = "No issue yet: open item [general I1]"
    else:
        sb.start_plan("1-x", plan=PLAN)
        found = "No issue yet: left-out work (plan.md line 7): - the export page"
    sb.judge({"general": result(9, improvements=[item("I1")])}, "plan", "1-x")
    assert sb.run("accept", *loop, "--note", "ok").code == 0
    sb.git("checkout", "-q", "main")
    run = sb.run("abandon", *loop, "--note", "not needed")
    assert run.code == 3, run
    assert found in run.out
    assert run.last.startswith("STOP: ") and "leftovers --file" in run.last
    assert sb.state("plan", "1-x")["outcome"] == "accepted"
    assert "plan 1-x: judged, not built" in sb.run("status").out
    fake_gh(sb)
    assert sb.run("leftovers", *loop, "--file").code == 0
    run = sb.run("abandon", *loop, "--note", "not needed")
    assert run.code == 0, run
    assert sb.state("plan", "1-x")["outcome"] == "abandoned"
    assert "judged, not built" not in sb.run("status").out


@pytest.mark.parametrize("end", ["budget", "accept"])
def test_a_plan_ended_with_an_unfiled_line_finishes_once_it_has_its_number(sb, end):
    from test_loop_issues import fake_gh

    loop = ("--kind", "plan", "--name", "p1")
    sb.start_plan("p1", plan=PLAN)
    if end == "budget":
        path = sb.loopdir("plan", "p1") / "state.json"
        st = json.loads(path.read_text())
        st["budget"] = 1
        path.write_text(json.dumps(st))
    sb.judge({"general": result(9, improvements=[item("I1")])}, "plan", "p1")
    if end == "accept":
        assert sb.run("accept", *loop, "--note", "ok").code == 0
    assert sb.state("plan", "p1")["outcome"] == {"budget": "budget"}.get(
        end, "accepted"
    )
    settle = ("settle", "general", "I1", *loop, "--issue", "5", "--note", "x")
    assert sb.run(*settle).code == 0
    fake_gh(sb)
    run = sb.run("finish", *loop)
    assert run.code == 3, run
    assert run.last == (
        "STOP: 1 left-out line has no issue. Next: loop.py leftovers --file opens "
        "one for each and adds (#N) to its line; or open each by hand (gh issue "
        "create or GitHub Issues) and add (#N) to the end of its line in "
        "docs/loops/p1/plan/plan.md, changing "
        "nothing else; then loop.py finish."
    )
    plan = sb.loopdir("plan", "p1") / "plan.md"
    plan.write_text(PLAN.replace("needs first\n", "needs first (#13)\n"))
    run = sb.run("finish", *loop)
    assert run.code == 0, run
    sb.git("checkout", "-q", "-b", "feat/2-y")
    sb.start_build("--plan-loop", "p1")
    assert sb.state("build", "feat-2-y")["plan_loop"]["issues"] == [5, 13, 12]


@pytest.mark.parametrize(
    ("url", "repo"),
    [("https://github.com/o/r.git", "o/r"), ("https://github.com/o", None)],
)
def test_gh_issue_calls_name_the_remote_repository(sb, url, repo):
    from test_loop_issues import creates, fake_gh, gh_calls

    sb.start_build()
    (sb.loopdir() / "changes.md").write_text("- followup: blank rows vanish\n")
    nit = item("I1", label="nit")
    assert sb.judge({"general": result(9, improvements=[nit])}).code == 0
    sb.git("remote", "set-url", "origin", url)
    fake_gh(sb)
    run = sb.run("leftovers", "--file")
    if repo is None:
        assert run.code == 3 and "cannot read OWNER/REPO" in run.last, run
        assert gh_calls(sb) == []
        return
    assert run.code == 0, run
    assert creates(sb), gh_calls(sb)
    calls = [c for c in gh_calls(sb) if c[0] in ("issue", "pr")]
    assert calls and all(c[-2:] == ["--repo", repo] for c in calls), calls


def test_an_issue_title_shows_no_local_path(sb):
    from test_loop_issues import creates, fake_gh

    sb.start_build()
    row = f"- followup: tool missing at {sb.root}/bin/x"
    (sb.loopdir() / "changes.md").write_text(row + "\n")
    nit = item("I1", label="nit")
    assert sb.judge({"general": result(9, improvements=[nit])}).code == 0
    fake_gh(sb)
    assert sb.run("leftovers", "--file").code == 0
    titles = [c[c.index("--title") + 1] for c in creates(sb)]
    title = next(t for t in titles if "followup row" in t)
    assert "tool missing at <repo>/bin/x" in title
    assert str(sb.tmp)[:10] not in title


def test_status_reads_each_loop_state_once(sb):
    plan_stage(sb, "p1")
    seen, real = [], loop.loop_state.lenient

    def counting(lp):
        seen.append((lp.kind, lp.name))
        return real(lp)

    sb.mp.setattr(loop.loop_state, "lenient", counting)
    run = sb.run("status", "--kind", "plan", "--name", "p1")
    assert "plan p1: judged, not built" in run.out
    assert seen and len(seen) == len(set(seen)), seen


def test_left_out_heading_and_trailing_marks(sb):
    from test_loop_issues import fake_gh

    plan = "# Plan\n\n## Left out: export (#8) needs a retry\n- import (#11) (#12)\n"
    sb.start_plan("p1", plan=plan)
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 2 and "Left out without an issue: export" in run.out
    path = sb.loopdir("plan", "p1") / "plan.md"
    path.write_text(plan.replace("retry", "retry (#13, #14)"))
    which = ("--kind", "plan", "--name", "p1")
    assert sb.run("round", *which).code == 0
    sb.fake_gh('{"number": 99}')
    run = sb.run("finish", *which)
    assert run.code == 3 and "issue #13" in run.out
    fake_gh(sb)
    assert sb.run("finish", *which).code == 0
    assert sb.state("plan", "p1")["finished"]["issues"] == [13, 14, 11, 12]


def test_empty_entries_and_builder_examples():
    import loop_issues

    for empty in ("none", "N/A", "Nothing left out."):
        assert not loop_issues.left_out_lines(f"## Left out\n- {empty}")
        assert not loop_issues.followup_rows(f"- followup: {empty}")
    row = "- [ ] followups: compare (#12) again"
    assert loop_issues.followup_lines(
        f"~~~\nfollowup: example\n~~~\n{row}\nfollowups: real (#13, #14)"
    ) == [row]


def test_large_hold_keeps_every_entry_in_json(sb):
    plan = "# Plan\n## Left out\n" + "".join(f"- task {n}\n" for n in range(1001))
    sb.start_plan("p1", plan=plan)
    run = sb.judge({"general": 10}, "plan", "p1")
    assert run.code == 2 and run.out.count("Left out without an issue:") == 20
    assert "- task 19\n" in run.out and "981 more" in run.out
    assert len(json.loads(sb.run("status", "--json").out)["unfiled"]) == 1001
    run = sb.run("leftovers")
    assert run.out.count("No issue yet:") == 20 and "981 more" in run.out


def test_a_held_plan_needs_the_original_judged_copy(sb):
    sb.start_plan("p1", plan=PLAN)
    assert sb.judge({"general": 10}, "plan", "p1").code == 2
    folder = sb.loopdir("plan", "p1")
    (folder / "plan.md").write_text("# Changed")
    (folder / "plan.r1.md").unlink()
    run = sb.run("round", "--kind", "plan", "--name", "p1")
    assert run.code == 2 and "plan.r1.md" in run.last
    assert sb.state("plan", "p1")["outcome"] == "open"


@pytest.mark.parametrize("file", ["plan.md", "plan.r1.md"])
def test_a_number_retry_requires_readable_plans(sb, file):
    sb.start_plan("p1", plan=PLAN)
    assert sb.judge({"general": 10}, "plan", "p1").code == 2
    path = sb.loopdir("plan", "p1") / file
    path.write_bytes(b"\xff")
    run = sb.run("round", "--kind", "plan", "--name", "p1")
    assert run.code == 2 and file in run.last


def test_bad_row_encoding_cannot_hide_work(sb):
    sb.start_build()
    (sb.loopdir() / "changes.md").write_bytes(b"\xfffollowup: check")
    run = sb.run("brief")
    assert run.code == 2 and "changes.md" in run.last and "UTF-8" in run.last


def test_unverified_work_cannot_be_abandoned(sb):
    sb.start_plan("p1", plan="# Plan\n## Left out: later (#32)\n")
    sb.fake_gh("{}", code=0)
    run = sb.run("abandon", "--note", "cancelled")
    assert run.code == 3 and "issue #32" in run.out


def test_work_numbers_are_taken_as_they_are_without_a_github_remote(sb):
    sb.start_plan("p1", plan="# Plan\n## Left out: later (#32).\n")
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    sb.git("remote", "remove", "origin")
    assert sb.run("finish", "--kind", "plan", "--name", "p1").code == 0


def test_only_trailing_issue_marks_can_change_on_retry():
    import loop_issues

    assert loop_issues.marks_only("export\r\n", "export (#12, #13)\r\n")
    assert loop_issues.marks_only("export.", "export (#12).")
    assert not loop_issues.marks_only("a  \nb", "a\nb (#12)")
    assert not loop_issues.marks_only("  - page", "- page (#12)")
