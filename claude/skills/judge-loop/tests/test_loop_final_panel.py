"""Tests of the final round of a full-panel loop: the three combined judges by
default, where a judge whose 10 rests on less than a full read of this work
reads every touched file whole; the six roles with a Final round: full line, as
with start --full-final."""

from __future__ import annotations

import json

import pytest
from loop_fixtures import brief_of, loop, result, scored

COMBINED = list(loop.COMBINED)
FULL = ", ".join(loop.FULL_PANEL)
PAIRS = ", ".join(COMBINED)
FINAL_FULL = "Final round: full\n"
COST_TAIL = (
    "; a combined final round may follow when a 10 rests on earlier work: at most "
)
ON_MAIN = "(CLAUDE.md:1 on main)"


def full(score=9):
    return {role: scored(score) for role in loop.FULL_PANEL}


def combined(score=9, x="I1", blocking=False, **extra):
    """Answers of the three combined judges, an item of the second role each;
    blocking once the list is closed, where only a blocker keeps a judge below 10."""
    if score == 10:
        return {judge: result(10, **extra) for judge in COMBINED}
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


def rows(sb, n, x):
    lines = [f"- r{n} [{judge.split('+')[1]} {x}] fixed: done\n" for judge in COMBINED]
    (sb.loopdir() / "changes.md").write_text("".join(lines))


def to_final(sb, *flags, more=None):
    """Round 2 leaves an item per combined judge; their 10s in round 3 rest on
    the changes only (unless more says otherwise), so a combined final round
    follows. Not yet briefed; returns the round's run."""
    two_rounds(sb, 9, *flags)
    sb.change("app.py", 6, tag="r3")
    rows(sb, 2, "I1")
    answers = combined(10, read="changes")
    answers.update(more or {})
    run = sb.judge(answers)
    assert run.code == 1 and run.last.startswith("Final round: every judge"), run
    assert sb.state()["final"] is True
    return run


def starts(run):
    return [line for line in run.lines if line.startswith("Start: ")]


def models(run):
    return [line for line in run.lines if line.startswith("Model: ")]


def block(out, role, n):
    """The lines of one judge's brief from its Start line to its marker."""
    head = out.split(f"----- brief {role} r{n} -----", 1)[0]
    return head.rsplit("Start: ", 1)[1].splitlines()


# The combined final round -----------------------------------------------------


def test_combined_tens_on_a_full_read_end_the_loop_without_the_six_roles(sb):
    run = two_rounds(sb, second=10)
    assert run.code == 0 and run.last.startswith("Done: 10 from every judge"), run
    st = sb.state()
    assert [r["panel"] for r in st["rounds"]] == ["full", "combined"]
    assert st["full_final"] is False


def test_a_combined_final_round_reads_every_touched_file_whole(sb):
    # the final round is round 4: it may run past the budget
    sb.on_base("CLAUDE.md", "Judge rounds: 3\n")
    run = to_final(sb)
    assert run.last == (
        f"Final round: every judge is at 10, 3 of them on earlier work. "
        f"Next: {loop.FINAL_NEXT}"
    ), run
    status = json.loads(sb.run("status", "--json").out)
    assert status["next_panel"] == "combined"
    assert status["next"] == loop.FINAL_NEXT
    assert (status["round"], status["budget"]) == (4, 3)
    extra = "round 4 (extra, budget 3)"
    assert f"Outcome: open, {extra}" in sb.run("status").lines
    assert f"(open, {extra})" in sb.run("start", "build").last
    run = sb.run("brief")
    assert run.code == 0, run
    assert run.last.startswith(f"Open: {extra} briefed for 3 judges."), run
    pending = sb.state()["pending"]
    assert pending["panel"] == "combined"
    assert pending["modes"] == dict.fromkeys(COMBINED, "full")
    assert f"Panel of round 4: combined, final round ({PAIRS})" in run.lines, run
    _, prompt = brief_of(run, "correctness+tests", 4)
    assert loop.READ_TOUCHED in prompt
    assert starts(run) == ["Start: kit-judge, effort high"] * 3
    assert models(run) == ["Model: opus (T2 judge)"] * 3
    assert sb.save(COMBINED[0], 10).code == 0
    assert sb.run("status").last.startswith(f"Open: {extra}, 1 of 3 results saved")
    assert sb.run("brief").last.startswith(f"Open: {extra} is briefed already")
    for judge in COMBINED[1:]:
        assert sb.save(judge, 10).code == 0
    run = sb.run("round")
    assert run.code == 0, run
    assert run.lines[0].startswith("Round 4 (extra, budget 3): average 10.0"), run
    assert f"Outcome: done, {extra}" in sb.run("status").lines
    st = sb.state()
    assert st["outcome"] == "done"
    assert [r["panel"] for r in st["rounds"]] == ["full", *["combined"] * 3]
    assert [r.get("final", False) for r in st["rounds"]] == [False] * 3 + [True]
    card = (sb.loopdir() / "scorecard.md").read_text().splitlines()
    assert card[2].startswith("r3 (combined panel): "), card
    assert card[3].startswith("r4 (combined panel, final): "), card


def test_a_combined_judge_at_ten_on_a_full_read_of_this_work_is_skipped(sb):
    run = to_final(sb, more={"correctness+tests": result(10)})
    assert run.last.startswith("Final round: every judge is at 10, 2 of them "), run
    run = sb.run("brief")
    assert run.code == 0, run
    modes = dict.fromkeys(COMBINED, "full")
    modes["correctness+tests"] = "skipped"
    assert sb.state()["pending"]["modes"] == modes
    active = ", ".join(COMBINED[1:])
    assert f"Panel of round 4: combined, final round ({active})" in run.lines, run
    assert run.last.startswith("Open: round 4 of 4 briefed for 2 judges."), run
    for judge in COMBINED[1:]:
        assert sb.save(judge, 10).code == 0
    assert sb.run("round").code == 0
    assert sb.state()["outcome"] == "done"


def test_accept_after_a_blocked_extra_round(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 3\n")
    to_final(sb)
    assert sb.judge(combined(9, x="I2", blocking=True)).code == 3
    run = sb.run("accept", "--note", "take the remaining items separately")
    assert run.code == 0, run
    assert run.last.startswith(
        "Accepted: by the user in round 4 (extra, budget 3) with "
    )


def test_a_combined_final_round_below_ten_starts_another_combined_round(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 5\n")
    to_final(sb)
    assert sb.run("brief").code == 0
    for judge, data in combined(9, x="I2", blocking=True).items():
        assert sb.save(judge, data).code == 0
    assert sb.run("round").code == 1
    assert sb.state()["final"] is False
    sb.change("app.py", 7, tag="r5")
    rows(sb, 4, "I2")
    run = sb.run("brief")
    assert run.code == 0, run
    assert f"Panel of round 5: combined ({PAIRS})" in run.lines, run
    assert not any("final round" in line for line in run.lines if "Panel of" in line)


def test_codex_keeps_its_own_skip_rule_in_the_combined_final_round(sb):
    sb.on_base("CLAUDE.md", "Second family: codex\n")
    sb.fake_codex()
    sb.start_build("--panel", "full")
    assert sb.judge({**full(), "codex": scored(9)}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.judge({**combined(9), "codex": scored(9)}).code == 1
    sb.change("app.py", 6, tag="r3")
    rows(sb, 2, "I1")
    run = sb.judge({**combined(10, read="changes"), "codex": result(10)})
    assert run.last.startswith("Final round: every judge"), run
    run = sb.run("brief")
    assert run.code == 0, run
    modes = dict.fromkeys(COMBINED, "full")
    modes["codex"] = "skipped"
    assert sb.state()["pending"]["modes"] == modes
    for judge in COMBINED:
        assert sb.save(judge, 10).code == 0
    assert sb.run("round").code == 0
    assert sb.state()["outcome"] == "done"


def test_a_plan_loop_reads_in_full_in_its_combined_final_round(sb):
    sb.start_plan("p1", "--panel", "full")
    assert sb.judge(full(), "plan", "p1").code == 1
    plan = sb.loopdir("plan", "p1") / "plan.md"
    plan.write_text("# Plan\n\nstep one, take 2\n")
    assert sb.judge(combined(9), "plan", "p1").code == 1
    plan.write_text("# Plan\n\nstep one, take 3\n")
    (sb.loopdir("plan", "p1") / "changes.md").write_text(
        "".join(f"- r2 [{j.split('+')[1]} I1] fixed: done\n" for j in COMBINED)
    )
    run = sb.judge(combined(10, read="changes"), "plan", "p1")
    assert run.last.startswith("Final round: every judge"), run
    assert sb.run("brief").code == 0
    modes = sb.state("plan", "p1")["pending"]["modes"]
    assert modes == dict.fromkeys(COMBINED, "full")


# Final round: full ------------------------------------------------------------


def test_full_final_panel_omits_the_skipped_strongest_judge(sb):
    sb.start_build("--panel", "full", "--full-final")
    assert sb.judge({**full(10), "tests": result(9, blocking=["T1"])}).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge({**combined(10), "strongest": result(10)})
    assert run.last == loop.COMBINED_FINAL, run
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["modes"]["strongest"] == "skipped"
    assert f"Panel of round 3: full, final round ({FULL})" in run.lines, run
    assert len(starts(run)) == 6


def test_a_final_round_full_line_brings_back_the_six_roles(sb):
    sb.on_base("CLAUDE.md", FINAL_FULL)
    run = sb.start_build("--panel", "full")
    assert f"switch used: Final round: full {ON_MAIN}" in run.lines, run
    assert sb.state()["full_final"] is True
    assert (
        "Expected cost: 6 judge runs in round 1 and in the final round, 3 in each "
        "round between; at most 4 rounds and one final round after them, one fix "
        "pass between rounds" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 and the final round full ({FULL}); the rounds "
        f"between combined ({PAIRS})" in run.lines
    ), run
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge(combined(10))
    assert (run.code, run.last) == (1, loop.COMBINED_FINAL), run
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["panel"] == "full"
    assert f"Panel of round 3: full, final round ({FULL})" in run.lines, run
    for role in loop.FULL_PANEL:
        assert sb.save(role, 10).code == 0
    assert sb.run("round").code == 0
    st = sb.state()
    assert st["outcome"] == "done" and st["rounds"][-1]["final"] is True
    card = (sb.loopdir() / "scorecard.md").read_text().splitlines()
    assert card[2].startswith("r3 (full panel, final): "), card


def test_a_final_round_combined_line_wins_over_judge_rules_off(sb):
    sb.on_base("CLAUDE.md", "Final round: combined\nJudge rules off: all\n")
    run = sb.start_build("--panel", "full")
    assert f"switch used: Final round: combined {ON_MAIN}" in run.lines, run
    assert sb.state()["full_final"] is False
    assert (
        f"Panel by round: round 1 full ({FULL}); every round after it combined "
        f"({PAIRS}), a final round included" in run.lines
    ), run
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.judge(combined(10)).code == 0


def test_start_full_final_wins_over_a_final_round_combined_line(sb):
    sb.on_base("CLAUDE.md", "Final round: combined\n")
    run = sb.start_build("--panel", "full", "--full-final")
    assert sb.state()["full_final"] is True
    line = f"switch used: Final round: combined {ON_MAIN}: --full-final wins"
    assert line in run.lines, run
    assert (
        f"Panel by round: round 1 and the final round full ({FULL}); the rounds "
        f"between combined ({PAIRS})" in run.lines
    ), run


def test_a_final_round_line_of_another_value_is_not_used(sb):
    sb.on_base("CLAUDE.md", "Final round: six\n")
    run = sb.start_build("--panel", "full")
    assert (
        "switch line CLAUDE.md:1 on main (Final round) is not valid (full or "
        "combined): not used" in run.lines
    ), run
    st = sb.state()
    assert st["switches"] == [] and st["full_final"] is False


# The start lines --------------------------------------------------------------


def test_the_start_names_the_panel_of_each_round(sb):
    run = sb.start_build("--panel", "full")
    assert (
        "Expected cost: 6 judge runs in round 1, 3 in each round after it; at most "
        f"4 rounds, one fix pass between rounds{COST_TAIL}3 more judge runs, not in "
        "this estimate" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 full ({FULL}); every round after it combined "
        f"({PAIRS}), a final round included" in run.lines
    ), run
    assert len([line for line in run.lines if line.startswith("Panel: ")]) == 1


def test_the_start_names_codex_in_each_panel(sb):
    sb.on_base("CLAUDE.md", "Second family: codex\n")
    sb.fake_codex()
    run = sb.start_build("--panel", "full")
    assert (
        "Expected cost: 7 judge runs in round 1, 4 in each round after it; at most "
        f"4 rounds, one fix pass between rounds{COST_TAIL}4 more judge runs, not in "
        "this estimate" in run.lines
    ), run
    assert (
        f"Panel by round: round 1 full ({FULL}, codex); every round after it "
        f"combined ({PAIRS}, codex), a final round included" in run.lines
    ), run


def test_the_start_names_codex_in_each_panel_of_a_full_final_round(sb):
    sb.on_base("CLAUDE.md", "Final round: full\nSecond family: codex\n")
    sb.fake_codex()
    run = sb.start_build("--panel", "full")
    assert (
        "Expected cost: 7 judge runs in round 1 and in the final round, 4 in each "
        "round between; at most 4 rounds and one final round after them, one fix "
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
    assert f"Panel by round: the same judges every round ({roles})" in run.lines, run


def test_a_loop_of_one_judge_names_it_in_the_panel_by_round(sb):
    run = sb.start_build()
    assert "Panel by round: the same judge every round (general)" in run.lines, run


def test_a_loop_of_chosen_judges_keeps_them_in_its_final_round():
    for roles, reason in ((["general", "tests"], ""), (loop.FULL_PANEL, "Judges line")):
        st = {
            "panel": list(roles),
            "panel_reason": reason,
            "rounds": [{"n": 1}],
            "final": True,
            "full_final": True,
        }
        assert loop.next_judges(st) == list(roles)


# Tiers ------------------------------------------------------------------------


def test_the_strongest_judge_runs_on_fable_in_the_combined_final_round(sb):
    sb.start_build("--panel", "full")
    scores = full(10)
    scores["tests"] = result(9, blocking=["T1"])
    assert sb.judge(scores).code == 1
    assert "strongest" in sb.state()["panel"]
    sb.change("app.py", 5, tag="r2")
    scores = combined(9)
    scores["strongest"] = result(10)
    assert sb.judge(scores).code == 1
    sb.change("app.py", 6, tag="r3")
    rows(sb, 2, "I1")
    scores = combined(10, read="changes")
    scores["strongest"] = result(10, read="changes")
    run = sb.judge(scores)
    assert run.last.startswith("Final round: every judge"), run
    run = sb.run("brief")
    assert run.code == 0, run
    pending = sb.state()["pending"]
    assert pending["modes"] == {**dict.fromkeys(COMBINED, "full"), "strongest": "full"}
    assert "Model: fable (final full read)" in block(run.out, "strongest", 4)
    for judge in COMBINED:
        assert "Model: opus (T2 judge)" in block(run.out, judge, 4)


def test_the_final_round_judges_of_a_loop_with_codex_and_the_t3_judge():
    st = {
        "panel": [*loop.FULL_PANEL, "codex", "strongest"],
        "rounds": [{"n": 1}],
        "final": True,
        "full_final": False,
    }
    assert loop.next_judges(st) == [*COMBINED, "codex", "strongest"]


# A loop whose final round was already briefed ---------------------------------


def test_a_final_round_already_briefed_keeps_its_panel(sb):
    sb.on_base("CLAUDE.md", FINAL_FULL)
    sb.start_build("--panel", "full")
    assert sb.judge(full()).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.judge(combined(10)).last == loop.COMBINED_FINAL
    assert sb.run("brief").code == 0
    st = sb.state()
    assert st["pending"]["panel"] == "full"
    st["full_final"] = False
    sb.put_state(st)
    for role in loop.FULL_PANEL:
        assert sb.save(role, 10).code == 0
    assert sb.run("round").code == 0
    st = sb.state()
    assert st["outcome"] == "done" and st["rounds"][-1]["panel"] == "full"
