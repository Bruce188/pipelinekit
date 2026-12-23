"""Tests of the final round of a full-panel loop: the three combined judges by
default, the six roles with a Final round: full line."""

from __future__ import annotations

import json

import pytest
from loop_fixtures import brief_of, item, loop, result, scored

COMBINED = list(loop.COMBINED)
FULL = ", ".join(loop.FULL_PANEL)
PAIRS = ", ".join(COMBINED)
COMBINED_LINE = (
    "Final round: every combined judge is at 10. Next: loop.py brief; the "
    "combined judges read everything once."
)
FULL_LINE = (
    "Final round: every combined judge is at 10. Next: loop.py brief; the full "
    "panel reads everything once."
)
FINAL_FULL = "Final round: full\n"
ON_MAIN = "(CLAUDE.md:1 on main)"


def full(score=9):
    return {role: scored(score) for role in loop.FULL_PANEL}


def combined(score=9, x="I1", blocking=False):
    """Answers of the three combined judges, an item of the second role each;
    blocking once the list is closed, where only a blocker keeps a judge below 10."""
    if score == 10:
        return {judge: result(10) for judge in COMBINED}
    kind = "blocking" if blocking else "improvements"
    return {
        judge: result(9, **{kind: [f"{judge.split('+')[1]}:{x}"]}) for judge in COMBINED
    }


def two_rounds(sb, second=9, *flags):
    """Round 1 by the full panel at 9, round 2 by the combined judges."""
    sb.start_build("--panel", "full", *flags)
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    return sb.judge(combined(second))


def starts(run):
    return [line for line in run.lines if line.startswith("Start: ")]


def models(run):
    return [line for line in run.lines if line.startswith("Model: ")]


def block(out, role, n):
    """The lines of one judge's brief from its Start line to its marker."""
    head = out.split(f"----- brief {role} r{n} -----", 1)[0]
    return head.rsplit("Start: ", 1)[1].splitlines()


def rows(sb, n, x):
    lines = [f"- r{n} [{judge.split('+')[1]} {x}] fixed: done\n" for judge in COMBINED]
    (sb.loopdir() / "changes.md").write_text("".join(lines))


# The combined final round -----------------------------------------------------


def test_all_combined_tens_lead_to_a_combined_final_round(sb):
    run = two_rounds(sb, second=10)
    assert (run.code, run.last) == (1, COMBINED_LINE), run
    status = json.loads(sb.run("status", "--json").out)
    assert status["next"] == "loop.py brief; the combined judges read everything once."
    assert status["next_panel"] == "combined"
    run = sb.run("brief")
    assert run.code == 0, run
    pending = sb.state()["pending"]
    assert pending["panel"] == "combined"
    assert pending["modes"] == dict.fromkeys(COMBINED, "full")
    line = f"Panel of round 3: combined, final round ({PAIRS})"
    assert line in run.lines, run
    _, prompt = brief_of(run, "correctness+tests", 3)
    assert loop.READ_TOUCHED in prompt
    assert starts(run) == ["Start: kit-judge, effort high"] * 3
    assert models(run) == ["Model: opus (T2 judge)"] * 3
    for judge in COMBINED:
        assert sb.save(judge, 10).code == 0
    run = sb.run("round")
    assert run.code == 0, run
    st = sb.state()
    assert st["outcome"] == "done"
    assert [r["panel"] for r in st["rounds"]] == ["full", "combined", "combined"]
    assert [r.get("final", False) for r in st["rounds"]] == [False, False, True]
    card = (sb.loopdir() / "scorecard.md").read_text().splitlines()
    assert card[1].startswith("r2 (combined panel): "), card
    assert card[2].startswith("r3 (combined panel, final): "), card


def test_a_combined_final_round_below_ten_starts_another_combined_round(sb):
    two_rounds(sb, second=10)
    run = sb.judge(combined(9, x="I2", blocking=True))
    assert run.code == 1, run
    st = sb.state()
    assert st["final"] is False and st["streak"] == 0
    sb.change("app.py", 7, tag="r4")
    rows(sb, 3, "I2")
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["modes"] == dict.fromkeys(COMBINED, "changes")
    assert f"Panel of round 4: combined ({PAIRS})" in run.lines, run
    assert not any("final round" in line for line in run.lines if "Panel of" in line)
    for judge, data in combined(9, x="I3", blocking=True).items():
        assert sb.save(judge, data).code == 0
    run = sb.run("round")
    assert run.code == 1, run
    assert run.lines[0].startswith("Round 4 of 5: average 9.0 (round before: 9.0)")
    assert sb.state()["streak"] == 1


def test_a_combined_round_at_ten_after_a_final_below_ten_is_final_again(sb):
    two_rounds(sb, second=10)
    assert sb.judge(combined(9, x="I2", blocking=True)).code == 1
    sb.change("app.py", 7, tag="r4")
    rows(sb, 3, "I2")
    run = sb.judge(combined(10))
    assert (run.code, run.last) == (1, COMBINED_LINE), run
    assert sb.state()["final"] is True
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["modes"] == dict.fromkeys(COMBINED, "full")
    assert f"Panel of round 5: combined, final round ({PAIRS})" in run.lines, run


def test_codex_keeps_its_own_skip_rule_in_the_combined_final_round(sb):
    sb.on_base("CLAUDE.md", "Second family: codex\n")
    sb.fake_codex()
    sb.start_build("--panel", "full")
    scores = full()
    scores["codex"] = scored(9)
    assert sb.judge(scores).code == 1
    sb.change("app.py", 5, tag="r2")
    scores = combined(10)
    scores["codex"] = result(10)
    run = sb.judge(scores)
    assert run.last == COMBINED_LINE, run
    run = sb.run("brief")
    assert run.code == 0, run
    modes = dict.fromkeys(COMBINED, "full")
    modes["codex"] = "skipped"
    assert sb.state()["pending"]["modes"] == modes
    for judge in COMBINED:
        assert sb.save(judge, 10).code == 0
    run = sb.run("round")
    assert run.code == 0, run
    st = sb.state()
    assert st["outcome"] == "done"
    assert st["rounds"][-1]["skipped"] == {"codex": 2}


# Final round: full ------------------------------------------------------------


def test_a_final_round_full_line_brings_back_the_six_roles(sb):
    sb.on_base("CLAUDE.md", FINAL_FULL)
    run = sb.start_build("--panel", "full")
    assert f"switch used: Final round: full {ON_MAIN}" in run.lines, run
    assert (
        "Expected cost: 6 judge runs in round 1 and in the final round, 3 in each "
        "round between; at most 5 rounds and one final round after them, one fix "
        "pass between rounds" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 and the final round full ({FULL}); the rounds "
        f"between combined ({PAIRS})" in run.lines
    ), run
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge(combined(10))
    assert (run.code, run.last) == (1, FULL_LINE), run
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["panel"] == "full"
    assert f"Panel of round 3: full, final round ({FULL})" in run.lines, run
    for role in loop.FULL_PANEL:
        assert sb.save(role, 10).code == 0
    assert sb.run("round").code == 0
    assert sb.state()["outcome"] == "done"


def test_a_final_round_combined_line_is_the_default(sb):
    sb.on_base("CLAUDE.md", "Final round: combined\n")
    run = sb.start_build("--panel", "full")
    assert f"switch used: Final round: combined {ON_MAIN}" in run.lines, run
    assert (
        "Expected cost: 6 judge runs in round 1, 3 in each round after it, the "
        "final round included; at most 5 rounds and one final round after them, "
        "one fix pass between rounds" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 full ({FULL}); every round after it combined "
        f"({PAIRS}), the final round included" in run.lines
    ), run
    sb.change("app.py", 4, tag="r1")
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.judge(combined(10)).last == COMBINED_LINE


def test_a_final_round_line_of_another_value_is_not_used(sb):
    sb.on_base("CLAUDE.md", "Final round: six\n")
    run = sb.start_build("--panel", "full")
    assert (
        "switch line CLAUDE.md:1 on main (Final round) is not valid (full or "
        "combined): not used" in run.lines
    ), run
    assert sb.state()["switches"] == []
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.judge(combined(10)).last == COMBINED_LINE


# The start lines --------------------------------------------------------------


def test_the_start_names_the_combined_final_round(sb):
    run = sb.start_build("--panel", "full")
    assert (
        "Expected cost: 6 judge runs in round 1, 3 in each round after it, the "
        "final round included; at most 5 rounds and one final round after them, "
        "one fix pass between rounds" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 full ({FULL}); every round after it combined "
        f"({PAIRS}), the final round included" in run.lines
    ), run
    assert len([line for line in run.lines if line.startswith("Panel: ")]) == 1


def test_the_start_names_codex_in_each_panel(sb):
    sb.on_base("CLAUDE.md", "Second family: codex\n")
    sb.fake_codex()
    run = sb.start_build("--panel", "full")
    assert (
        "Expected cost: 7 judge runs in round 1, 4 in each round after it, the "
        "final round included; at most 5 rounds and one final round after them, "
        "one fix pass between rounds" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 full ({FULL}, codex); every round after it "
        f"combined ({PAIRS}, codex), the final round included" in run.lines
    ), run


def test_the_start_names_codex_in_each_panel_of_a_full_final_round(sb):
    sb.on_base("CLAUDE.md", "Final round: full\nSecond family: codex\n")
    sb.fake_codex()
    run = sb.start_build("--panel", "full")
    assert (
        "Expected cost: 7 judge runs in round 1 and in the final round, 4 in each "
        "round between; at most 5 rounds and one final round after them, one fix "
        "pass between rounds" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 and the final round full ({FULL}, codex); the "
        f"rounds between combined ({PAIRS}, codex)" in run.lines
    ), run


@pytest.mark.parametrize(
    ("value", "roles"),
    [("full", "general, tests"), ("combined", "general, tests"), ("full", FULL)],
)
def test_a_loop_that_keeps_its_judges_says_the_line_has_no_effect(sb, value, roles):
    sb.on_base("CLAUDE.md", f"Final round: {value}\nJudges: {roles}\n")
    run = sb.start_build()
    no_effect = ": no effect, this loop keeps its judges every round"
    line = f"switch used: Final round: {value} {ON_MAIN}{no_effect}"
    assert line in run.lines, run
    assert "Panel by round: the same judges every round" in run.lines, run


def test_a_loop_of_chosen_judges_keeps_them_in_its_final_round():
    switch = {"key": "Final round", "value": "full"}
    for roles, reason in ((["general", "tests"], ""), (loop.FULL_PANEL, "Judges line")):
        st = {
            "panel": list(roles),
            "panel_reason": reason,
            "rounds": [{"n": 1}],
            "final": True,
            "switches": [switch],
        }
        assert loop.next_judges(st) == list(roles)


# Tiers ------------------------------------------------------------------------


def t3_loop(sb, moved=True):
    """A full-panel loop with the T3 judge; combined and strongest tens in
    round 2; the brief of round 3."""
    sb.start_build("--panel", "full")
    scores = full(10)
    scores["tests"] = result(9, blocking=["T1"])
    assert sb.judge(scores).code == 1
    assert "strongest" in sb.state()["panel"]
    sb.change()
    scores = combined(10)
    scores["strongest"] = result(10)
    assert sb.judge(scores).last == COMBINED_LINE
    if moved:
        sb.change("app.py", 6, tag="r3")
    run = sb.run("brief")
    assert run.code == 0, run
    return run


def test_the_strongest_judge_runs_on_fable_in_the_final_round_only_through_t3(sb):
    run = t3_loop(sb)
    pending = sb.state()["pending"]
    modes = dict.fromkeys(COMBINED, "full")
    modes["strongest"] = "full"
    assert pending["modes"] == modes
    assert "Model: fable (final full read)" in block(run.out, "strongest", 3)
    assert pending["models"]["strongest"] == {
        "model": "fable",
        "why": "final full read",
    }
    for judge in COMBINED:
        assert "Model: opus (T2 judge)" in block(run.out, judge, 3)


def test_a_strongest_ten_on_the_same_work_is_skipped_in_the_final_round(sb):
    run = t3_loop(sb, moved=False)
    assert sb.state()["pending"]["modes"]["strongest"] == "skipped"
    assert not any(line.startswith("Model: fable") for line in run.lines)


def test_the_final_round_judges_of_a_loop_with_codex_and_the_t3_judge():
    st = {
        "panel": [*loop.FULL_PANEL, "codex", "strongest"],
        "rounds": [{"n": 1}],
        "final": True,
        "switches": [],
    }
    assert loop.next_judges(st) == [*COMBINED, "codex", "strongest"]


# Loops saved before the final round could be combined -------------------------


def full_final(sb):
    """A Final round: full loop at its final round, not yet briefed."""
    sb.on_base("CLAUDE.md", FINAL_FULL)
    sb.start_build("--panel", "full")
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.judge(combined(10)).last == FULL_LINE


def test_a_final_round_already_briefed_keeps_its_panel(sb):
    full_final(sb)
    assert sb.run("brief").code == 0
    st = sb.state()
    assert st["pending"]["panel"] == "full"
    st["switches"] = []
    sb.put_state(st)
    for role in loop.FULL_PANEL:
        assert sb.save(role, 10).code == 0
    assert sb.run("round").code == 0
    st = sb.state()
    assert st["outcome"] == "done" and st["rounds"][-1]["panel"] == "full"


def test_an_old_loop_without_the_line_runs_a_combined_final_round(sb):
    full_final(sb)
    st = sb.state()
    assert st["final"] and not st["pending"]
    st["switches"] = [e for e in st["switches"] if e["key"] != "Final round"]
    sb.put_state(st)
    assert sb.run("brief").code == 0
    assert sb.state()["pending"]["panel"] == "combined"


def test_a_plan_loop_reads_in_full_in_its_combined_final_round(sb):
    sb.start_plan("p1", "--panel", "full")
    assert sb.judge(full(), "plan", "p1").code == 1
    plan = sb.loopdir("plan", "p1") / "plan.md"
    plan.write_text("# Plan\n\nstep one, take 2\n")
    assert sb.judge(combined(10), "plan", "p1").last == COMBINED_LINE
    assert sb.run("brief").code == 0
    modes = sb.state("plan", "p1")["pending"]["modes"]
    assert modes == dict.fromkeys(COMBINED, "full")


def test_an_item_kept_open_by_a_ten_is_answered_in_the_combined_final(sb):
    sb.start_build("--panel", "full")
    first = full()
    first["tests"] = scored(9, blocking=True)
    assert sb.judge(first).code == 1
    sb.change("app.py", 5, tag="r2")
    answers = combined(10)
    answers["correctness+tests"] = result(
        10, improvements=[item("tests:I3", needed_for_10=False)]
    )
    assert sb.judge(answers).last == COMBINED_LINE
    assert sb.run("brief").code == 0
    kept = [item("tests:I3", needed_for_10=False)]
    data = result(10, improvements=kept, still_open=["tests:I3"])
    assert sb.save("correctness+tests", data).code == 0
    for judge in COMBINED[1:]:
        assert sb.save(judge, 10).code == 0
    run = sb.run("round")
    assert run.code == 0, run
    st = sb.state()
    assert "I3" not in st["items"]
    kept = st["items"]["tests:I3"]
    assert (kept["open"], kept["needed"], kept["last"]) == (True, False, 3)
    assert st["outcome"] == "done"
    assert st["rounds"][-1]["panel"] == "combined"
