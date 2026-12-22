"""Tests of loop.py: the second-family (codex) judge and the T3 decision."""

from __future__ import annotations

import shlex
import sys

from loop_fixtures import ends, loop, nine, result

FOLDER = "docs/loops/feat-1-x/build"
CODEX_STOP = (
    "STOP: Second family: codex is set (CLAUDE.md:1 on main) and codex is not "
    "installed; the loop never runs another model in its place or with fewer "
    "judges. Next: tell the user: install Codex, or take the line out of CLAUDE.md "
    "on main, then "
)


def between(out, role, n=1):
    """The prompt between the markers of one judge's brief."""
    return out.split(f"----- brief {role} r{n} -----\n", 1)[1].split(
        "\n----- end -----", 1
    )[0]


def block(out, role, n=1):
    """The lines of one judge's brief from its Start line to its marker."""
    head = out.split(f"----- brief {role} r{n} -----", 1)[0]
    return head.rsplit("Start: ", 1)[1].splitlines()


def codex_on(sb, extra=""):
    sb.on_base("CLAUDE.md", f"Second family: codex\n{extra}")
    sb.fake_codex()


# The second-family judge -----------------------------------------------------


def test_second_family_adds_codex_to_the_panel(sb):
    codex_on(sb)
    run = sb.start_build()
    assert any(line.startswith("Panel: general, codex (auto: ") for line in run.lines)
    cost = "Expected cost: 2 judge runs per round"
    assert any(line.startswith(cost) for line in run.lines)
    assert "switch used: Second family: codex (CLAUDE.md:1 on main)" in run.lines
    assert sb.state()["panel"] == ["general", "codex"]
    assert loop.CODEX_SENTENCE in run.lines
    # The sandbox limits writes and network, not reads.
    assert "can read any file the user can read" in loop.CODEX_SENTENCE


def test_the_codex_brief_runs_codex_on_a_prompt_file(sb):
    codex_on(sb)
    sb.start_build()
    run = sb.run("brief")
    assert run.code == 0, run
    lines = block(run.out, "codex")
    assert lines[0] == "codex"
    assert lines[1] == loop.CODEX_SENTENCE
    prompt_file = sb.loopdir() / "judge" / "in" / "r1_codex.prompt.txt"
    answer = sb.loopdir() / "judge" / "in" / "r1_codex.txt"
    run_line = (
        f"Run: codex exec --sandbox read-only --cd {shlex.quote(str(sb.root))} "
        f"--output-last-message {shlex.quote(str(answer))} - < "
        f"{shlex.quote(str(prompt_file))}"
    )
    assert lines[-1] == run_line
    assert lines[-2] == f"Answer file: {FOLDER}/judge/in/r1_codex.txt"
    prompt = between(run.out, "codex")
    assert prompt_file.read_text() == prompt + "\n"
    assert "kit-judge.md" in prompt.splitlines()[0]
    assert "Run: " not in block(run.out, "general")[-1]
    assert block(run.out, "general")[0] == "kit-judge"
    assert loop.CODEX_SENTENCE not in block(run.out, "general")


def test_codex_is_added_to_a_forced_or_listed_panel(sb):
    codex_on(sb, "Judges: tests\n")
    run = sb.start_build()
    assert "Panel: tests, codex (Judges line)" in run.lines
    sb.run("abandon", "--note", "again")
    run = sb.run("start", "build", "--panel", "single")
    assert run.code == 0, run
    assert "Panel: general, codex (--panel single)" in run.lines


def test_codex_is_added_to_a_plan_loop(sb):
    codex_on(sb)
    run = sb.start_plan()
    assert "Panel: general, codex (auto: plan)" in run.lines


def test_start_stops_when_codex_is_not_installed(sb):
    sb.on_base("CLAUDE.md", "Second family: codex\n")
    sb.change()
    run = sb.run("start", "build")
    ends(run, 3, CODEX_STOP + "the same command.")
    assert not (sb.loopdir() / "state.json").exists()


def test_brief_stops_when_codex_went_away(sb):
    codex_on(sb)
    sb.start_build()
    before = sb.state()["pending"]
    sb.codex = None
    run = sb.run("brief")
    ends(run, 3, CODEX_STOP + "loop.py abandon and loop.py start again.")
    assert sb.state()["pending"] == before
    assert not (sb.loopdir() / "judge" / "in" / "r1_codex.prompt.txt").exists()


def test_every_brief_of_the_loop_holds_the_codex_judge(sb):
    codex_on(sb)
    sb.start_build()
    assert sb.judge({"general": nine("I1"), "codex": 9}).code == 1
    sb.change()
    sb.judge({"general": 10, "codex": 10})
    assert len(sb.briefs) == 2
    for n, out in enumerate(sb.briefs, 1):
        starts = [line for line in out.splitlines() if line.startswith("Start: ")]
        assert len(starts) == 2
        assert block(out, "codex", n)[0] == "codex"


def test_second_family_of_another_model_is_not_used(sb):
    sb.on_base("CLAUDE.md", "Second family: gemini\n")
    run = sb.start_build()
    assert (
        "switch line CLAUDE.md:1 on main (Second family) is not valid: not used"
        in run.lines
    )
    assert "codex" not in sb.state()["panel"]


# The T3 decision ---------------------------------------------------------------

NO_CASE = (
    "T3: no case (no disagreement, no medium or high risk, no high-risk path, not "
    "a release PR); the loop ends without T3."
)
NO_CASE_PLAN = (
    "T3: no case (no disagreement, no medium or high risk); the loop ends without T3."
)
ESCALATED = (
    "Escalated: every judge is at 10; T3 runs in round 2 ({why}). Next: loop.py "
    "brief; the strongest judge reads the whole work."
)


def t3_line(run):
    return run.lines[-2]


def no_t3_loop(sb, kind, *flags):
    sb.two_judges()
    name = "p1" if kind == "plan" else None
    if kind == "plan":
        sb.start_plan("p1", *flags)
    else:
        sb.start_build(*flags)
    run = sb.judge({"general": nine("I1"), "tests": nine("T1")}, kind, name)
    assert run.code == 1, run
    assert t3_line(run) == "T3: no case in this round."
    if kind == "plan":
        (sb.loopdir("plan", "p1") / "plan.md").write_text("# Plan\n\nstep two\n")
    else:
        sb.change()
    run = sb.judge({"general": 10, "tests": 10}, kind, name)
    ends(run, 0, "Done")
    assert len(sb.briefs) == 2
    for out in sb.briefs:
        for word in ("kit-strong-judge", "model fable", "----- brief strongest"):
            assert word not in out
    assert "strongest" not in sb.state(kind, name)["panel"]
    return run


def test_a_loop_without_a_t3_case_never_briefs_the_strongest_model(sb):
    run = no_t3_loop(sb, "build")
    assert t3_line(run) == NO_CASE
    assert all("Start: kit-judge" in out for out in sb.briefs)


def test_a_fallback_loop_without_a_t3_case_never_briefs_the_strongest_model(sb):
    run = no_t3_loop(sb, "build", "--agents", "fallback")
    assert t3_line(run) == NO_CASE
    assert all("Start: general-purpose, model opus" in out for out in sb.briefs)


def test_a_plan_loop_without_a_t3_case_never_briefs_the_strongest_model(sb):
    run = no_t3_loop(sb, "plan")
    assert t3_line(run) == NO_CASE_PLAN


def test_a_ten_next_to_a_blocker_calls_t3(sb):
    sb.two_judges()
    sb.start_build()
    run = sb.judge({"general": 10, "tests": result(9, blocking=["T1"])})
    why = "disagreement: general approves while tests names a blocker"
    assert run.code == 1, run
    assert run.last.startswith("Fix: ")
    assert t3_line(run) == f"T3: runs in round 2: {why}."
    assert sb.state()["panel"] == ["general", "tests", "strongest"]
    assert sb.state()["tier3"] == {"round": 1, "reasons": [why]}
    sb.change()
    run = sb.run("brief")
    assert run.code == 0, run
    assert block(run.out, "strongest", 2)[0] == "kit-strong-judge"
    assert f"You are the T3 judge, called after round 1: {why}." in between(
        run.out, "strongest", 2
    )


def test_a_medium_risk_ten_escalates_to_t3(sb):
    sb.start_build()
    run = sb.judge({"general": result(10, risk="M")})
    ends(run, 1, ESCALATED.format(why="medium or high risk: general M"))
    assert t3_line(run) == "T3: runs in round 2: medium or high risk: general M."
    assert sb.state()["outcome"] == "open"
    run = sb.run("brief")
    assert run.code == 0, run
    assert "general: skipped, 10 in round 1, the work is unchanged" in run.lines
    prompt = between(run.out, "strongest", 2)
    assert "This is your first round: there is no result of yours before it." in prompt
    assert "----- brief general" not in run.out
    assert sb.save("strongest", 10).code == 0
    run = sb.run("round")
    ends(run, 0, "Done")
    assert t3_line(run) == (
        "T3: on the panel since round 1 (medium or high risk: general M)."
    )


def test_a_fallback_t3_judge_starts_on_fable_with_the_strong_judge_text(sb):
    sb.start_build("--agents", "fallback")
    run = sb.judge({"general": result(10, risk="M")})
    ends(run, 1, ESCALATED.format(why="medium or high risk: general M"))
    run = sb.run("brief")
    assert run.code == 0, run
    assert block(run.out, "strongest", 2)[0] == "general-purpose, model fable"
    first = between(run.out, "strongest", 2).splitlines()[0]
    assert first.startswith("Read `") and first.endswith(
        "kit-strong-judge.md` and follow it as your instructions."
    )


def test_a_risk_spread_is_a_disagreement(sb):
    sb.two_judges()
    sb.start_build()
    run = sb.judge({"general": result(9, risk="L"), "tests": result(9, risk="H")})
    assert t3_line(run) == (
        "T3: runs in round 2: disagreement: risk scores L and H, more than one step "
        "apart; medium or high risk: tests H."
    )


def test_t3_on_the_last_round_adds_one_round(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
    sb.start_build()
    run = sb.judge({"general": result(10, risk="H")})
    ends(run, 1, ESCALATED.format(why="medium or high risk: general H"))
    st = sb.state()
    assert st["budget"] == 2
    assert {"round": 1, "action": "t3", "text": "one more round for T3"} in st["notes"]


def test_a_high_risk_path_calls_t3(sb):
    sb.on_base("CLAUDE.md", "High risk: `App.py`, claude/hooks/\n")
    sb.start_build()
    run = sb.judge({"general": 10})
    ends(run, 1, ESCALATED.format(why="high-risk path: app.py"))


def test_a_path_outside_the_high_risk_list_is_no_case(sb):
    sb.on_base("CLAUDE.md", "High risk: docs/\n")
    sb.start_build()
    run = sb.judge({"general": 10})
    ends(run, 0, "Done")
    assert t3_line(run) == NO_CASE


def test_a_release_branch_calls_t3(sb):
    sb.git("checkout", "-q", "-b", "release/2.0")
    sb.start_build()
    run = sb.judge({"general": 10})
    ends(run, 1, ESCALATED.format(why="release PR: release/2.0 into main is a release"))


def test_a_release_branch_of_the_project_calls_t3(sb):
    sb.on_base("CLAUDE.md", "Release branches: feat/1-*\n")
    sb.start_build()
    run = sb.judge({"general": 10})
    why = "release PR: feat/1-x is a release branch of this project"
    ends(run, 1, ESCALATED.format(why=why))


def test_the_release_check_fails_closed(sb):
    sb.mp.setitem(sys.modules, "ship_gates", None)
    sb.start_build()
    run = sb.judge({"general": 10})
    why = (
        "release PR: the release check could not run (the ship skill is not "
        "installed next to judge-loop)"
    )
    ends(run, 1, ESCALATED.format(why=why))


def test_a_plan_loop_escalates_without_a_path_or_release_reason(sb):
    sb.on_base("CLAUDE.md", "High risk: *\nRelease branches: feat/*\n")
    sb.start_plan()
    run = sb.judge({"general": result(10, risk="M")}, "plan", "p1")
    ends(run, 1, ESCALATED.format(why="medium or high risk: general M"))


def test_a_blocked_loop_keeps_its_outcome_and_adds_t3(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
    sb.start_build()
    run = sb.judge({"general": result(9, blocking=["B1"], risk="M")})
    assert run.code == 3, run
    assert t3_line(run) == "T3: runs in round 2: medium or high risk: general M."
    st = sb.state()
    assert st["outcome"] == "blocked"
    assert st["panel"] == ["general", "strongest"]


def test_t3_on_a_budget_end_adds_one_round(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
    sb.start_build()
    run = sb.judge({"general": result(9, risk="M")})
    assert run.code == 1, run
    assert run.last.startswith("Fix: ")
    assert t3_line(run) == "T3: runs in round 2: medium or high risk: general M."
    st = sb.state()
    assert st["outcome"] == "open"
    assert st["budget"] == 2
    assert {"round": 1, "action": "t3", "text": "one more round for T3"} in st["notes"]
    sb.change(tag="fix")
    run = sb.judge({"general": 10, "strongest": 10})
    ends(run, 0, "Done")
    assert "----- brief strongest r2 -----" in sb.briefs[-1]


def test_a_skipped_ten_next_to_a_blocker_calls_t3(sb):
    sb.two_judges()
    sb.start_build()
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    assert sb.judge({"general": 10, "tests": nine("T1")}).code == 1
    sb.change(tag="fix")
    run = sb.judge({"tests": result(9, blocking=["T2"])})
    assert run.code == 1, run
    assert "general: skipped, 10 in round 1, nothing in its area changed" in (
        sb.briefs[-1].splitlines()
    )
    why = "disagreement: general approves while tests names a blocker"
    assert t3_line(run) == f"T3: runs in round 3: {why}."


def test_codex_at_ten_is_not_skipped_outside_the_areas_of_its_role(sb):
    codex_on(sb, "Judges: general, tests\n")
    sb.start_build()
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    assert sb.judge({"general": 10, "tests": nine("T1"), "codex": 10}).code == 1
    sb.change(tag="fix")
    run = sb.run("brief")
    assert run.code == 0, run
    modes = sb.state()["pending"]["modes"]
    assert modes == {"general": "skipped", "tests": "changes", "codex": "changes"}
