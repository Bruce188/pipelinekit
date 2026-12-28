"""Tests of loop.py: the second-family (codex) judge and the T3 decision."""

from __future__ import annotations

import json
import shlex
import sys
from types import SimpleNamespace

import pytest
from loop_fixtures import ends, item, loop, nine, result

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
    assert lines[1] == "Model: codex (second model family)"
    assert lines[2] == loop.CODEX_SENTENCE
    assert sb.state()["pending"]["models"]["codex"] == {
        "model": "codex",
        "why": "second model family",
    }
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
    assert sb.save("general", nine("I1")).code == 0
    assert sb.save("codex", 9).code == 0
    assert sb.run("round").code == 1
    assert (
        "r1 judged by: general on opus (T2 judge); codex on codex (second model family)"
    ) in sb.run("status").lines


def test_codex_is_added_to_a_forced_or_listed_panel(sb):
    codex_on(sb, "Judges: tests\n")
    run = sb.start_build()
    assert "Panel: tests, codex (Judges line)" in run.lines
    sb.published()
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


@pytest.mark.parametrize(
    "approval",
    [10, result(9, improvements=[item("I1", label="nit")], verdict="APPROVE")],
    ids=["ten", "nine-with-nit"],
)
def test_approval_next_to_a_blocker_calls_t3(sb, approval):
    sb.two_judges()
    sb.start_build()
    run = sb.judge({"general": approval, "tests": result(9, blocking=["T1"])})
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
    strong = between(run.out, "strongest", 2)
    assert f"You are the T3 judge, called after round 1: {why}." in strong
    assert loop.STRONG_SCOPE in strong
    assert loop.CHEAP_SCOPE not in strong
    assert "re-checks the fixes" not in strong
    assert loop.CHEAP_SCOPE in between(run.out, "tests", 2)
    assert loop.STRONG_SCOPE not in between(run.out, "tests", 2)
    for text in (loop.STRONG_SCOPE, loop.CHEAP_SCOPE, "re-checks the fixes"):
        assert text not in sb.briefs[0]
    assert "cheaper model" not in loop.STRONG_SCOPE
    for words in (
        "only correctness, security, data-loss and money items",
        "Test gaps and polish",
        "do not raise them and do not mark down for them",
    ):
        assert words in strong, words
    assert "test gaps and polish are yours to raise" in between(run.out, "tests", 2)


@pytest.mark.parametrize("skipped", [False, True])
def test_changes_at_ten_next_to_a_blocker_does_not_call_t3(sb, skipped):
    sb.two_judges()
    sb.start_build()
    changes = result(10, verdict="CHANGES")
    if skipped:
        (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
        assert sb.judge({"general": changes, "tests": nine("T1")}).code == 1
        sb.change(tag="fix")
    run = sb.judge({"general": changes, "tests": result(9, blocking=["T2"])})
    assert run.code == 1, run
    assert ("general: skipped" in sb.briefs[-1]) == skipped
    assert t3_line(run) == "T3: no case in this round."
    assert "strongest" not in sb.state()["panel"]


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


def test_round_checks_the_skipped_result_before_using_its_verdict(sb):
    sb.two_judges()
    sb.start_build()
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    assert sb.judge({"general": 10, "tests": nine("T1")}).code == 1
    sb.change(tag="fix")
    assert sb.run("brief").code == 0
    assert sb.save("tests", result(9, blocking=["T2"])).code == 0
    sb.stored("general", n=1).write_bytes(result(10, verdict="CHANGES"))
    run = sb.run("round")
    assert run.code == 2, run
    assert "r1_general.json is not the result that was counted" in run.last
    assert sb.rounds() == 1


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


# The model of each judge -------------------------------------------------------

M_ROUND1 = "medium or high risk: general M"
RECHECK2 = "re-checks the fixes of round 2; no T3 case in it"
OPUS2 = {"model": "opus", "why": RECHECK2}
T2 = {"model": "opus", "why": "T2 judge"}


def fix_only(sb, r2=None, claude="", rel="app.py", fix="app.py", flags=()):
    """r1 calls T3 (general at risk M), r2 is a strongest read with one item and
    every other judge at 10, then a fix commit: round 3 is not briefed yet."""
    sb.on_base("CLAUDE.md", f"Judges: general, tests\n{claude}")
    sb.start_build(*flags, rel=rel)
    # a blocker keeps the list open through round 1
    tests = nine("T1", blocking=("B1",))
    run = sb.judge({"general": result(9, risk="M"), "tests": tests})
    assert run.code == 1, run
    sb.change(rel, tag="two")
    scores = {"general": r2 or result(10), "tests": 10, "strongest": nine("S1")}
    run = sb.judge(scores)
    assert run.code == 1, run
    sb.change(fix, tag="fix")


def brief3(sb, *flags):
    run = sb.run("brief", *flags)
    assert run.code == 0, run
    return run


def test_a_fix_only_round_runs_the_strongest_judge_on_opus(sb):
    fix_only(sb)
    st = sb.state()
    assert st["rounds"][0]["t3"] == [M_ROUND1]
    assert st["rounds"][1]["t3"] == []
    run = brief3(sb)
    lines = block(run.out, "strongest", 3)
    assert lines[0] == "kit-judge"
    assert lines[1] == f"Model: opus ({RECHECK2})"
    strong = between(run.out, "strongest", 3)
    assert loop.STRONG_SCOPE in strong
    assert loop.RECHECK.format(m=2) in strong
    assert "only re-checks the fixes since your round 2" in strong
    assert loop.CHEAP_SCOPE in between(run.out, "general", 3)
    assert loop.RECHECK.format(m=2) not in between(run.out, "general", 3)
    assert sb.state()["pending"]["models"] == {
        "general": T2,
        "tests": T2,
        "strongest": OPUS2,
    }


def test_the_first_t3_read_runs_on_fable(sb):
    fix_only(sb)
    r2 = sb.briefs[1]
    assert block(r2, "strongest", 2)[:2] == [
        "kit-strong-judge",
        f"Model: fable (T3 called after round 1: {M_ROUND1})",
    ]
    assert sb.state()["rounds"][1]["models"]["strongest"] == {
        "model": "fable",
        "why": f"T3 called after round 1: {M_ROUND1}",
    }


def test_a_t3_case_in_the_last_round_keeps_fable(sb):
    fix_only(sb, r2=result(10, risk="M"))
    run = brief3(sb)
    assert block(run.out, "strongest", 3)[0] == "kit-strong-judge"
    assert "re-checks the fixes" not in between(run.out, "strongest", 3)
    assert sb.state()["pending"]["models"]["strongest"] == {
        "model": "fable",
        "why": f"T3 case in round 2: {M_ROUND1}",
    }


def test_a_high_risk_path_keeps_fable(sb):
    sb.on_base("CLAUDE.md", "High risk: `App.py`, claude/hooks/\n")
    sb.start_build()
    # a blocker keeps the list open through round 1
    assert sb.judge({"general": nine("G1", blocking=("B1",))}).code == 1
    sb.change(tag="two")
    assert sb.judge({"general": 10, "strongest": nine("S1")}).code == 1
    assert sb.state()["rounds"][1]["t3"] == ["high-risk path: app.py"]
    sb.change(tag="fix")
    run = brief3(sb)
    lines = block(run.out, "strongest", 3)
    why = "T3 case in the work: high-risk path: app.py"
    assert lines[:2] == ["kit-strong-judge", f"Model: fable ({why})"]


def test_a_high_risk_path_first_in_a_fix_round_keeps_fable(sb):
    fix_only(sb, claude="High risk: app.py\n", rel="other.py")
    assert sb.state()["rounds"][1]["t3"] == []
    run = brief3(sb)
    why = "T3 case in the work: high-risk path: app.py"
    assert block(run.out, "strongest", 3)[:2] == [
        "kit-strong-judge",
        f"Model: fable ({why})",
    ]
    assert "re-checks the fixes" not in between(run.out, "strongest", 3)
    assert sb.state()["pending"]["models"]["strongest"]["model"] == "fable"


def fail_numstat(sb):
    real = loop.loop_state.subprocess.run

    def run(cmd, *args, **kwargs):
        if cmd[:2] == ["git", "diff"] and "--numstat" in cmd:
            said = b"fatal: bad object\n"
            return loop.loop_state.subprocess.CompletedProcess(cmd, 128, b"", said)
        return real(cmd, *args, **kwargs)

    sb.mp.setattr(loop.loop_state.subprocess, "run", run)
    return real


def test_a_git_failure_at_brief_changes_nothing(sb):
    fix_only(sb, claude="High risk: app.py\n", rel="other.py")
    state = sb.loopdir() / "state.json"
    before = state.read_bytes()
    real = fail_numstat(sb)
    run = sb.run("brief")
    assert run.code == 2, run
    assert run.last.endswith("Next: fix the repository, then the same command.")
    assert state.read_bytes() == before
    assert not (sb.loopdir() / "judge" / "r3.diff").exists()
    sb.mp.setattr(loop.loop_state.subprocess, "run", real)
    assert sb.run("brief").code == 0


def test_a_git_failure_at_round_after_t3_changes_nothing(sb):
    fix_only(sb, claude="High risk: app.py\n", rel="other.py")
    brief3(sb)
    for role, score in (("general", 10), ("tests", 10), ("strongest", 10)):
        assert sb.save(role, score).code == 0
    state = sb.loopdir() / "state.json"
    before = state.read_bytes()
    real = fail_numstat(sb)
    run = sb.run("round")
    assert run.code == 2, run
    assert run.last.endswith("Next: fix the repository, then the same command.")
    assert state.read_bytes() == before
    sb.mp.setattr(loop.loop_state.subprocess, "run", real)
    assert sb.run("round").code == 0


def final_read(sb):
    """The fix-only loop to a final round with tests at 10 on earlier work."""
    fix_only(sb)
    (sb.loopdir() / "map.md").write_text("code | app.py | general\n")
    run = sb.judge({"general": 10, "strongest": 10})
    assert run.last.startswith("Final round:"), run
    sb.change(tag="more")


def test_the_final_full_read_runs_on_fable(sb):
    final_read(sb)
    run = brief3(sb)
    assert block(run.out, "strongest", 4)[:2] == [
        "kit-strong-judge",
        "Model: fable (final full read)",
    ]
    assert "re-checks the fixes" not in between(run.out, "strongest", 4)


def test_a_moved_base_runs_on_fable(sb):
    fix_only(sb)
    sb.git("merge", "-q", "--no-edit", "main")
    sb.git("push", "-q", "origin", "HEAD:main")
    run = brief3(sb)
    assert block(run.out, "strongest", 3)[:2] == [
        "kit-strong-judge",
        "Model: fable (base moved)",
    ]


def test_a_fallback_fix_only_round_starts_opus(sb):
    fix_only(sb, flags=("--agents", "fallback"))
    run = brief3(sb)
    assert block(run.out, "strongest", 3)[0] == "general-purpose, model opus"
    first = between(run.out, "strongest", 3).splitlines()[0]
    assert first.endswith("kit-judge.md` and follow it as your instructions.")


def hand(*t3s, kind="build", final=False, moved=False, tier3=None, missing=()):
    """A state whose strongest judge read in round 2 and was skipped after; t3s
    are the T3 lists of rounds 2 on."""
    rounds = [{"n": 1, "scores": {"general": 9}, "base_sha": "a", "t3": []}]
    for n, t3 in enumerate(t3s, 2):
        mode = "full" if n == 2 else "skipped"
        rnd = {"n": n, "scores": {"strongest": 9}, "base_sha": "a"}
        rnd["modes"] = {"strongest": mode}
        if n not in missing:
            rnd["t3"] = t3
        rounds.append(rnd)
    pending = {"round": len(rounds) + 1}
    if kind == "build":
        pending.update(base_sha="b" if moved else "a", commit="c")
    else:
        pending["sha256"] = "0" * 64
    st = {
        "rounds": rounds,
        "pending": pending,
        "final": final,
        "tier3": tier3 if tier3 is not None else {"round": 1, "reasons": ["x"]},
        "base_sha": "a",
    }
    return SimpleNamespace(st=st, kind=kind)


def no_work_case(sb, reasons=()):
    sb.mp.setattr(loop.loop_tiers, "work_reasons", lambda *a: list(reasons))


CASE = ["medium or high risk: tests M"]


@pytest.mark.parametrize(
    ("state", "mode", "want"),
    [
        (hand(CASE, []), "changes", ("fable", f"T3 case in round 2: {CASE[0]}")),
        (hand([], CASE), "changes", ("fable", f"T3 case in round 3: {CASE[0]}")),
        (
            hand([], []),
            "changes",
            ("opus", "re-checks the fixes since round 2; no T3 case in rounds 2 to 3"),
        ),
        (
            hand([], [], missing=(2,)),
            "changes",
            ("fable", "round 2 has no T3 record"),
        ),
        (hand([]), "full", ("fable", "T3 reads the whole work")),
        (hand([], final=True), "changes", ("fable", "final full read")),
        (hand([], final=True, moved=True), "changes", ("fable", "base moved")),
        (hand([], kind="plan"), "changes", ("opus", RECHECK2)),
    ],
)
def test_the_model_of_the_strongest_judge(sb, state, mode, want):
    no_work_case(sb)
    assert loop.judge_model(state, "strongest", mode) == want


ESC = ["high-risk path: a\x1b[2J\nb"]
ESC_SHOWN = "high-risk path: a [2J b"


def test_the_why_of_the_strongest_judge_is_cleaned(sb):
    no_work_case(sb)
    want = ("fable", f"T3 case in round 2: {ESC_SHOWN}")
    assert loop.judge_model(hand(ESC, []), "strongest", "changes") == want
    first = hand(tier3={"round": 1, "reasons": ESC})
    want = ("fable", f"T3 called after round 1: {ESC_SHOWN}")
    assert loop.judge_model(first, "strongest", "changes") == want
    no_work_case(sb, ESC)
    want = ("fable", f"T3 case in the work: {ESC_SHOWN}")
    assert loop.judge_model(hand([], []), "strongest", "changes") == want


def test_the_model_before_the_first_strongest_read():
    first = hand()
    first.st["tier3"] = {"round": 1, "reasons": [M_ROUND1]}
    want = ("fable", f"T3 called after round 1: {M_ROUND1}")
    assert loop.judge_model(first, "strongest", "changes") == want
    first.st["tier3"] = {}
    want = ("fable", "T3 reads the whole work")
    assert loop.judge_model(first, "strongest", "full") == want
    assert loop.judge_model(first, "general", "full") == ("opus", "T2 judge")
    assert loop.judge_model(first, "codex", "full") == ("codex", "second model family")


def test_the_work_being_briefed_is_a_t3_case(sb):
    no_work_case(sb, ["high-risk path: app.py"])
    want = ("fable", "T3 case in the work: high-risk path: app.py")
    assert loop.judge_model(hand([], []), "strongest", "changes") == want


def edit_pending(sb, **fields):
    st = sb.state()
    for key, value in fields.items():
        if value is None:
            st["pending"].pop(key, None)
        else:
            st["pending"][key] = value
    sb.put_state(st)


def test_a_kept_round_computes_its_models_again(sb):
    fix_only(sb)
    brief3(sb)
    models = sb.state()["pending"]["models"]
    run = brief3(sb)
    assert sb.state()["pending"]["models"] == models
    assert block(run.out, "strongest", 3)[0] == "kit-judge"
    edit_pending(sb, models=None)
    brief3(sb)
    assert sb.state()["pending"]["models"] == models
    edit_pending(sb, models={**models, "strongest": {"model": "fable", "why": "x"}})
    run = brief3(sb)
    assert block(run.out, "strongest", 3)[0] == "kit-judge"
    assert sb.state()["pending"]["models"]["strongest"] == OPUS2
    modes = sb.state()["pending"]["modes"]
    edit_pending(sb, modes={**modes, "strongest": "full"})
    run = brief3(sb)
    whole = {"model": "fable", "why": "T3 reads the whole work"}
    assert block(run.out, "strongest", 3)[:2] == [
        "kit-strong-judge",
        "Model: fable (T3 reads the whole work)",
    ]
    assert sb.state()["pending"]["models"]["strongest"] == whole


def test_a_saved_judge_keeps_the_model_it_ran_on(sb):
    fix_only(sb)
    brief3(sb)
    assert sb.save("strongest", nine("S2")).code == 0
    no_work_case(sb, ["release PR: x"])
    brief3(sb)
    assert sb.state()["pending"]["models"] == {
        "general": T2,
        "tests": T2,
        "strongest": OPUS2,
    }
    for role in ("general", "tests"):
        assert sb.save(role, 10).code == 0
    assert sb.run("round").code == 1
    want = "r3 judged by: general, tests on opus (T2 judge); strongest on opus "
    assert f"{want}({RECHECK2})" in sb.run("status").lines


def test_an_edited_mode_keeps_a_first_read_on_fable(sb):
    sb.on_base("CLAUDE.md", "Judges: general, tests\n")
    sb.start_build()
    assert sb.judge({"general": result(9, risk="M"), "tests": nine("T1")}).code == 1
    sb.change(tag="two")
    brief3(sb)
    modes = sb.state()["pending"]["modes"]
    edit_pending(sb, modes={**modes, "strongest": "changes"})
    run = sb.run("brief")
    assert run.code == 0, run
    assert block(run.out, "strongest", 2)[:2] == [
        "kit-strong-judge",
        f"Model: fable (T3 called after round 1: {M_ROUND1})",
    ]


def test_an_edited_mode_keeps_the_final_read_on_fable(sb):
    final_read(sb)
    brief3(sb)
    modes = sb.state()["pending"]["modes"]
    edit_pending(sb, modes={**modes, "strongest": "changes"})
    run = sb.run("brief")
    assert run.code == 0, run
    assert block(run.out, "strongest", 4)[:2] == [
        "kit-strong-judge",
        "Model: fable (final full read)",
    ]


def test_a_round_counted_without_models_is_not_recorded(sb):
    fix_only(sb)
    brief3(sb)
    for role, score in (("general", 10), ("tests", 10), ("strongest", nine("S2"))):
        assert sb.save(role, score).code == 0
    edit_pending(sb, models=None)
    assert sb.run("round").code == 1
    st = sb.state()
    assert "models" not in st["rounds"][2]
    assert "r3 judged by: not recorded" in sb.run("status").lines
    data = json.loads(sb.run("status", "--json").out)
    assert data["scores"][2]["models"] == {}
    st["rounds"][0]["models"] = {}
    sb.put_state(st)
    assert "r1 judged by: not recorded" in sb.run("status").lines


def test_status_names_the_model_of_each_round(sb):
    fix_only(sb)
    (sb.loopdir() / "map.md").write_text("code | app.py | general\n")
    run = brief3(sb)
    assert "tests: skipped, 10 in round 2, nothing in its area changed" in run.lines
    status = sb.run("status")
    want = "Pending round 3: general delta on opus, tests skipped, strongest "
    assert want + "delta on opus" in status.lines
    assert not any("changes on" in line for line in status.lines)
    data = json.loads(sb.run("status", "--json").out)
    assert data["pending_models"]["strongest"]["model"] == "opus"
    assert sb.save("general", 10).code == 0
    assert sb.save("strongest", nine("S2")).code == 0
    assert sb.run("round").code == 1
    scores = json.loads(sb.run("status", "--json").out)["scores"]
    assert scores[2]["models"] == {"general": T2, "strongest": OPUS2}
    assert scores[1]["models"]["strongest"]["model"] == "fable"
    lines = sb.run("status").lines
    first = f"T3 called after round 1: {M_ROUND1}"
    for line in (
        "r1 judged by: general, tests on opus (T2 judge)",
        "r2 judged by: general, tests on opus (T2 judge); strongest on fable "
        f"({first})",
        f"r3 judged by: general on opus (T2 judge); strongest on opus ({RECHECK2})",
    ):
        assert line in lines, line
    st = sb.state()
    st["rounds"][2]["models"]["strongest"]["why"] = "\x1b[2J\nfake"
    sb.put_state(st)
    lines = sb.run("status").lines
    assert "r3 judged by: general on opus (T2 judge); strongest on opus ([2J fake)" in (
        lines
    )


def test_a_plan_loop_runs_a_fix_only_round_on_opus(sb):
    sb.two_judges()
    sb.start_plan("p1")
    plan = sb.loopdir("plan", "p1") / "plan.md"
    tests = nine("T1", blocking=("B1",))  # keeps the list open through round 1
    run = sb.judge({"general": result(9, risk="M"), "tests": tests}, "plan", "p1")
    assert run.code == 1, run
    plan.write_text("# Plan\n\nstep two\n")
    scores = {"general": 10, "tests": 10, "strongest": nine("S1")}
    assert sb.judge(scores, "plan", "p1").code == 1
    plan.write_text("# Plan\n\nstep three\n")
    run = brief3(sb)
    assert sb.state("plan", "p1")["rounds"][1]["t3"] == []
    assert block(run.out, "strongest", 3)[:2] == [
        "kit-judge",
        f"Model: opus ({RECHECK2})",
    ]
    for role, score in (("general", 10), ("tests", 10), ("strongest", nine("S2"))):
        assert sb.save(role, score, "plan", "p1").code == 0
    assert sb.run("round").code == 1
    sb.set_state("plan", "p1", final=True)
    plan.write_text("# Plan\n\nstep four\n")
    run = sb.run("brief")
    assert run.code == 0, run
    assert block(run.out, "strongest", 4)[:2] == [
        "kit-strong-judge",
        "Model: fable (final full read)",
    ]
