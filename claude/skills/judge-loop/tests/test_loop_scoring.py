"""Tests of loop.py: what a judge read, the final round, the stall rule, the
scorecard and the token numbers."""

from __future__ import annotations

import json
from fractions import Fraction

import pytest
from loop_fixtures import brief_of, item, loop, nine, one_round, result, scored

FOLDER = "docs/loops/feat-1-x/build"
FIVE = "correctness, security, operations, tests, scope"
TEN_NOT_FULL_STOP = (
    "STOP: not a score from general (overall: a 10 without a full read). Next: have "
    'that judge read the whole work, then answer again with "read": "full"; write it '
    "to {folder}/judge/in/r{n}_general.txt, loop.py save general."
)
NO_ITEM_STOP = (
    "STOP: not a score from general (overall: below 10 without an item). Next: have "
    "that judge name the item behind the score, or do the full read for a 10; write "
    "it to {folder}/judge/in/r{n}_general.txt, loop.py save general."
)
TOKENS_REFUSED = (
    "Refused: {flag} takes a whole number from 0 to 1000000000. "
    "Next: the same command with the number, or without the flag."
)


def meta(sb, n, role="general"):
    return json.loads(sb.stored(role, n=n, ext="meta").read_text())


def half(x):
    return result(9.5, improvements=[x])


# What a judge read ------------------------------------------------------------


def round_two_briefed(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1", blocking=("B1",))}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    assert sb.state()["pending"]["modes"] == {"general": "changes"}


def test_a_ten_on_a_changes_brief_needs_a_full_read(sb):
    round_two_briefed(sb)
    run = sb.save("general", result(10, read=None))
    assert (run.code, run.last) == (3, TEN_NOT_FULL_STOP.format(folder=FOLDER, n=2))
    assert meta(sb, 2)["mode"] == "changes"
    assert "read" not in meta(sb, 2)
    run = sb.save("general", result(10, read="changes"))
    assert run.code == 3
    assert run.last.startswith(
        "STOP: second miss from general (overall: a 10 without a full read)."
    )
    run = sb.save("general", result(10))
    assert run.code == 0, run
    assert (meta(sb, 2)["mode"], meta(sb, 2)["read"]) == ("changes", "full")
    assert sb.run("round").code == 0
    assert sb.state()["rounds"][1]["read"] == {"general": "full"}


def test_a_ten_on_a_full_brief_from_a_read_of_the_changes(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    run = sb.save("general", result(10, read="changes"))
    assert (run.code, run.last) == (3, TEN_NOT_FULL_STOP.format(folder=FOLDER, n=1))


def test_without_the_field_the_read_is_the_mode(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    assert (meta(sb, 1)["mode"], meta(sb, 1)["read"]) == ("full", "full")
    assert sb.state()["rounds"][0]["read"] == {"general": "full"}
    sb.change("app.py", 5, tag="r2")
    assert sb.judge({"general": nine("I1")}).code == 1
    assert (meta(sb, 2)["mode"], meta(sb, 2)["read"]) == ("changes", "changes")
    assert sb.state()["rounds"][1]["read"] == {"general": "changes"}


def test_below_ten_without_an_item_names_its_own_next(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    run = sb.save("general", result(9, improvements=[item("I1", needed_for_10=False)]))
    assert (run.code, run.last) == (3, NO_ITEM_STOP.format(folder=FOLDER, n=1))


def test_save_of_a_skipped_role(sb):
    sb.two_judges()
    sb.start_plan()
    assert sb.judge({"general": 10, "tests": nine("T1")}, "plan", "p1").code == 1
    assert (
        sb.run("settle", "--done", "tests", "T1", "--note", "fine as it is").code == 0
    )
    assert sb.run("brief").code == 0
    run = sb.save("general", 10, "plan", "p1")
    assert (run.code, run.last) == (
        2,
        "Refused: general is skipped in this round. "
        "Next: loop.py save tests, then loop.py round.",
    )


# The final round --------------------------------------------------------------


def test_a_final_round_with_a_judge_below_ten(sb):
    sb.on_base("CLAUDE.md", f"Judges: {FIVE}\nJudge rounds: 5\n")
    sb.start_build()
    tens = {"correctness": 10, "security": 10, "operations": 10, "scope": 10}
    assert sb.judge({**tens, "tests": half("T1")}).code == 1
    assert sb.state()["rounds"][0]["average"] == pytest.approx(9.9)
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    sb.change("app.py", 4, tag="r2")
    run = sb.judge({"tests": 10})
    assert (run.code, run.last) == (
        1,
        "Final round: every judge is at 10, 4 of them on earlier work. "
        "Next: loop.py brief"
        " --usage-left N --usage-reset <time>; those judges read everything once.",
    )
    assert sb.state()["final"] is True
    # The list closed in round 1: only a blocking item keeps a judge below 10.
    run = sb.judge({**tens, "correctness": result(9.5, blocking=["C1"])})
    assert run.code == 1, run
    assert run.last.startswith("Fix: 1 item (1 blocking).")
    st = sb.state()
    assert st["rounds"][2]["modes"] == {
        **dict.fromkeys(tens, "full"),
        "tests": "skipped",
    }
    # Round 2's 10 left the count as it was; 9.9 is no rise over that 10.
    assert (st["outcome"], st["streak"], st["final"]) == ("open", 1, False)


def test_status_of_a_final_round_names_the_brief(sb):
    sb.two_judges(FIVE)
    sb.start_build()
    tens = {"correctness": 10, "security": 10, "operations": 10, "scope": 10}
    kept = result(9.5, blocking=["B1"], improvements=["T1"])
    assert sb.judge({**tens, "tests": kept}).code == 1
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    sb.change("app.py", 4, tag="r2")
    optional = result(10, improvements=[item("T2", needed_for_10=False)])
    # a judge at 10 next to a blocker is a T3 case: the strongest joins
    run = sb.judge({"tests": optional, "strongest": 10})
    assert run.code == 1 and run.last.startswith("Final round:"), run
    want = (
        "loop.py brief"
        " --usage-left N --usage-reset <time>; those judges read everything once."
    )
    run = sb.run("status")
    assert run.last.endswith(f"Next: {want}"), run
    assert "Items left:" in run.lines, run
    assert json.loads(sb.run("status", "--json").out)["next"] == want
    run = sb.run("settle", "--done", "tests", "T2", "--note", "not needed", "--user-ok")
    assert run.last.endswith(f"Next: {want}"), run
    run = sb.run("brief")
    assert run.code == 0, run


def test_the_final_round_goes_on_for_items_kept_before_the_mark(sb):
    sb.two_judges(FIVE)
    sb.start_build()
    tens = {"correctness": 10, "security": 10, "operations": 10, "scope": 10}
    assert sb.judge({**tens, "tests": half("T1")}).code == 1
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    sb.change("app.py", 4, tag="r2")
    optional = result(10, improvements=[item("T2", needed_for_10=False)])
    assert sb.judge({"tests": optional}).code == 1
    st = sb.state()
    for entry in st["items"].values():
        entry.pop("needed", None)
    sb.put_state(st)
    run = sb.run("brief")
    assert run.code == 0, run


@pytest.mark.parametrize(
    "command, outcome", [("diagnosed", "stalled"), ("resume", "ask")]
)
def test_the_way_back_clears_final_and_streak(sb, command, outcome):
    one_round(sb)
    sb.set_state(outcome=outcome, streak=2, final=True)
    assert sb.run(command, "--note", "go on").code == 0
    st = sb.state()
    assert (st["outcome"], st["streak"], st["final"]) == ("open", 0, False)
    sb.change("app.py", 9)
    assert sb.judge({"general": scored(9)}).code == 1
    assert sb.state()["streak"] == 1


# The stall rule ---------------------------------------------------------------


GAINS = [
    # doubled means before and now, counts for the streak, gain
    (Fraction(94, 5), Fraction(96, 5), False, "+0.20"),
    (Fraction(94, 5), Fraction(97, 5), False, "+0.30"),
    (19, Fraction(58, 3), True, "+0.16"),
    (Fraction(57, 6), Fraction(58, 6), True, "+0.08"),
    (Fraction(58, 3), 19, True, "-0.16"),
    (20, Fraction(39, 2), True, "-0.25"),
    (20, 20, True, "+0.00"),
]


@pytest.mark.parametrize("before, now, low, text", GAINS)
def test_the_gain_between_doubled_means(before, now, low, text):
    assert loop.low_gain(now, before) is low
    assert loop.gain_text(now, before) == text


def round_of(n, scores):
    return {"n": n, "panel": "full", "scores": dict(enumerate(scores))}


def test_a_build_ignores_the_higher_mean_before_a_judge_joined():
    six = round_of(1, [10] * 6)
    seven = round_of(2, [9] * 7)
    st = {"rounds": [six]}
    assert loop.stall_base(st, seven, True) is None
    st["rounds"].append(seven)
    rising = round_of(3, [9.5] * 7)
    base = loop.stall_base(st, rising, True)
    assert base == loop.doubled_mean(seven)
    assert not loop.low_gain(loop.doubled_mean(rising), base)


def test_a_plan_still_compares_with_the_previous_round_when_a_judge_joins():
    six = round_of(1, [10] * 5 + [9.5])
    seven = round_of(2, [10] * 6 + [9.5])
    base = loop.stall_base({"rounds": [six]}, seven, False)
    assert loop.low_gain(loop.doubled_mean(seven), base)
    assert loop.gain_text(loop.doubled_mean(seven), base) == "+0.01"
    # A higher sum with a lower mean is a fall.
    ten = loop.doubled_mean(round_of(1, [10] * 6))
    assert loop.gain_text(loop.doubled_mean(seven), ten) == "-0.07"


def test_a_gain_of_two_tenths_is_exact_even_when_float_subtraction_rounds_down():
    # A float subtraction would put 9.7 - 9.5 just under 0.2.
    first = round_of(1, [9.5] * 5)
    five = round_of(2, [10, 10, 10, 9.5, 9])
    low = loop.stall_base({"rounds": [first]}, five, True)
    assert not loop.low_gain(loop.doubled_mean(five), low)
    assert loop.gain_text(loop.doubled_mean(five), low) == "+0.20"


def test_a_rise_of_a_sixth_counts_for_the_streak(sb):
    sb.two_judges("general, tests, scope")
    sb.start_build()
    assert (
        sb.judge({"general": half("G1"), "tests": half("T1"), "scope": half("S1")}).code
        == 1
    )
    sb.change("app.py", 5, tag="r2")
    run = sb.judge({"general": 10, "tests": half("T1"), "scope": half("S1")})
    assert run.code == 1, run
    assert run.lines[1].startswith("r2: average 9.7 (gain +0.16) | ")
    assert sb.state()["streak"] == 1


def test_a_rise_of_exactly_two_tenths_is_a_gain(sb):
    sb.two_judges(FIVE)
    sb.start_build()
    first = {r: half(r[0].upper() + "1") for r in FIVE.split(", ")}
    assert sb.judge({**first, "scope": nine("P1")}).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge({**first, "scope": 10})
    assert run.code == 1, run
    assert run.lines[1].startswith("r2: average 9.6 (gain +0.20) | ")
    assert sb.state()["streak"] == 0


# The scorecard ----------------------------------------------------------------


def a_round(n, scores, modes, tokens, fix=None, items=(0, 0, 0)):
    opened, closed, new = items
    rnd = {
        "n": n,
        "scores": scores,
        "average": sum(scores.values()) / len(scores),
        "modes": modes,
        "tokens": tokens,
        "items": {"open": opened, "closed": closed, "new": new},
    }
    if fix is not None:
        rnd["fix_tokens"] = fix
    return rnd


def test_scorecard_lines_alone():
    first = a_round(
        1,
        {"general": 9.5, "tests": 9.5, "scope": 9.5},
        dict.fromkeys(("general", "tests", "scope"), "full"),
        {"general": 100, "tests": 20, "scope": 3},
        items=(3, 0, 3),
    )
    later = {
        "scores": {"general": 10, "tests": 9.5, "scope": 10},
        "modes": {"general": "skipped", "tests": "changes", "scope": "changes"},
    }
    both = a_round(
        2, **later, tokens={"tests": 5, "scope": 6}, fix=900, items=(1, 2, 0)
    )
    some = a_round(2, **later, tokens={"tests": 5})
    none = a_round(2, **later, tokens={})
    both["read"] = {"tests": "changes", "scope": "full"}
    st = {"rounds": [first, both]}
    assert loop.scorecard_line(st, first) == (
        "r1: average 9.5 | general 9.5 full, tests 9.5 full, scope 9.5 full | items: 3 "
        "open, 0 closed, 3 new | judge tokens: 123 | fix tokens: not given"
    )
    assert loop.scorecard_line(st, both) == (
        "r2: average 9.8 (gain +0.33) | general 10 skipped, tests 9.5 delta, "
        "scope 10 delta, read full | items: 1 open, 2 closed, 0 new | judge "
        "tokens: 11 | "
        "fix tokens: 900"
    )
    assert loop.scorecard_line(st, some).endswith(
        "| judge tokens: 5 (1 of 2 judges) | fix tokens: not given"
    )
    assert loop.scorecard_line(st, none).endswith(
        "| judge tokens: not given | fix tokens: not given"
    )


def test_the_scorecard_shows_win_and_risk(sb):
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=["I1"], win="M", risk="L")})
    assert run.code == 1, run
    assert run.lines[0].endswith("; general 9 full win M risk L"), run
    assert "| general 9 full win M risk L |" in run.lines[1], run
    card = (sb.loopdir() / "scorecard.md").read_text()
    assert "general 9 full win M risk L" in card
    rnd = sb.state()["rounds"][0]
    assert (rnd["win"], rnd["risk"]) == ({"general": "M"}, {"general": "L"})


def test_a_skipped_judge_shows_no_win_or_risk():
    first = a_round(1, {"general": 10}, {"general": "full"}, {})
    first.update(win={"general": "H"}, risk={"general": "L"})
    second = a_round(2, {"general": 10}, {"general": "skipped"}, {})
    st = {"rounds": [first, second]}
    assert "| general 10 full win H risk L |" in loop.scorecard_line(st, first)
    assert "| general 10 skipped |" in loop.scorecard_line(st, second)


def test_a_state_from_before_win_and_risk_still_loads(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    st = sb.state()
    for rnd in st["rounds"]:
        del rnd["win"], rnd["risk"]
    st.pop("tier3", None)
    sb.put_state(st)
    run = sb.run("status")
    assert run.code == 0, run
    assert "r1: average 9.0 | general 9 full | items" in run.out


@pytest.mark.parametrize(
    "field", [{"win": {"general": "X"}}, {"risk": {"tests": "L"}}, {"win": ["H"]}]
)
def test_a_round_with_a_bad_win_or_risk_is_refused(field):
    rnd = {"n": 1, **field}
    assert not loop.round_extras_ok(rnd, ["general"])
    assert loop.round_extras_ok({"n": 1, "win": {"general": "M"}}, ["general"])


GOOD_MODEL = {"model": "opus", "why": "T2 judge"}


@pytest.mark.parametrize(
    "field",
    [
        {"models": {"general": {"model": "gpt", "why": "x"}}},
        {"models": {"general": {"model": "opus"}}},
        {"models": {"general": {"model": "opus", "why": 1}}},
        {"models": {"general": {"model": "opus", "why": "x", "extra": 1}}},
        {"models": []},
        {"models": {"tests": GOOD_MODEL}},
        {"t3": "x"},
        {"t3": [1]},
    ],
)
def test_a_round_with_a_bad_model_record_is_refused(field):
    assert not loop.round_extras_ok({"n": 1, **field}, ["general"])
    good = {"n": 1, "models": {"general": GOOD_MODEL}, "t3": []}
    assert loop.round_extras_ok(good, ["general"])


def test_the_item_counts_of_a_round(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1", "I2", blocking=("B1",))}).code == 1
    assert (
        sb.run("settle", "--done", "general", "I2", "--note", "fine as it is").code == 0
    )
    sb.change("app.py", 5, tag="r2")
    run = sb.judge({"general": nine("I3")})
    assert run.code == 1, run
    assert "| items: 1 open, 2 closed, 1 new |" in run.lines[1]
    assert sb.state()["rounds"][1]["items"] == {"open": 1, "closed": 2, "new": 1}


def test_the_token_numbers(sb):
    sb.start_build()
    # Without a token budget the largest number does not stop the loop.
    st = sb.state()
    st.pop("token_budget")
    sb.put_state(st)
    assert sb.run("brief", "--fix-tokens", "1000000000").code == 0
    assert sb.state()["pending"]["fix_tokens"] == 10**9
    assert sb.run("brief", "--fix-tokens", "0").code == 0
    assert sb.run("brief").code == 0
    assert sb.state()["pending"]["fix_tokens"] == 0
    sb.answer("general", nine("I1"))
    assert sb.run("save", "general", "--tokens", "5").code == 0
    assert meta(sb, 1)["tokens"] == 5
    assert sb.run("save", "general").code == 0
    assert meta(sb, 1)["tokens"] == 5
    sb.answer("general", nine("I1") + b"\n")
    assert sb.run("save", "general").code == 0
    assert "tokens" not in meta(sb, 1)
    assert sb.run("save", "general", "--tokens", "1000000000").code == 0
    run = sb.run("round")
    assert run.code == 1, run
    rnd = sb.state()["rounds"][0]
    assert (rnd["tokens"], rnd["fix_tokens"]) == ({"general": 10**9}, 0)
    line = (
        "r1: average 9.0 | general 9 full win H risk L | "
        "items: 1 open, 0 closed, 1 new | "
        "judge tokens: 1000000000 | fix tokens: 0"
    )
    first = "Round 1 of 4: average 9.0; general 9 full win H risk L"
    assert run.lines[:2] == [first, line]
    assert (sb.loopdir() / "scorecard.md").read_text() == line + "\n"


def test_a_token_number_alone():
    for value in ("-1", "1000000001", "many", "1e3", "", "5 "):
        with pytest.raises(loop.Exit):
            loop.whole(value, "--tokens")
    assert loop.whole("0", "--tokens") == 0
    assert loop.whole("1000000000", "--tokens") == 10**9
    assert loop.whole(None, "--tokens") is None


@pytest.mark.parametrize("value", ["-1", "1000000001", "many"])
@pytest.mark.parametrize(
    "argv, flag",
    [
        (("save", "general", "--tokens"), "--tokens"),
        (("brief", "--fix-tokens"), "--fix-tokens"),
    ],
)
def test_a_token_flag_out_of_bounds(sb, argv, flag, value):
    sb.start_build()
    run = sb.run(*argv, value)
    assert (run.code, run.last) == (2, TOKENS_REFUSED.format(flag=flag))
    assert not sb.state()["pending"]


def test_status_refuses_a_round_without_scores(sb):
    one_round(sb)
    st = sb.state()
    st["rounds"][0]["scores"] = {}
    sb.put_state(st)
    run = sb.run("status")
    assert (run.code, run.last) == (
        2,
        f"Error: {FOLDER}/state.json is not a readable loop state. "
        f"Next: move the folder {FOLDER} away, then loop.py start again.",
    )


def test_status_shows_the_scorecard_and_the_pending_round(sb):
    one_round(sb)
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    run = sb.run("status")
    assert run.code == 0, run
    assert (
        "r1: average 9.0 | general 9 full win H risk L | "
        "items: 1 open, 0 closed, 1 new | "
        "judge tokens: not given | fix tokens: not given"
    ) in run.lines
    assert "Pending round 2: general delta on opus" in run.lines


NOTHING_NEW = (
    "Refused: nothing changed since round 1 ({what}). Next: have {agent} fix the "
    "open items{commit}, or have {agent} write an answered: or owner: row to "
    "{folder}/changes.md for each item listed above ({k}), then loop.py brief."
)
HOLDS = (
    "note: [{key}] holds the round (a row reads: - r{n} [{key}] answered|owner: <text>)"
)


def held(run):
    """The lines of a refusal that list the items holding the round."""
    return [line for line in run.lines if " holds the round " in line]


NOTHING_NEW_BUILD = NOTHING_NEW.format(
    what="no new commit",
    agent="kit-builder",
    commit=" and commit",
    folder=FOLDER,
    k="1 item",
)
NOTHING_NEW_PLAN = NOTHING_NEW.format(
    what="plan.md is the same",
    agent="kit-planner",
    commit=" in plan.md",
    folder="docs/loops/p1/plan",
    k="1 item",
)


def row(sb, text, kind="build", name=None):
    (sb.loopdir(kind, name) / "changes.md").write_text(text)


def test_a_build_round_without_a_new_commit_is_refused(sb):
    one_round(sb)
    before = sb.state()
    run = sb.run("brief")
    assert (run.code, run.last) == (2, NOTHING_NEW_BUILD), run
    assert run.lines[-2:] == [HOLDS.format(key="general I1", n=1), run.last], run
    assert sb.state() == before
    assert not (sb.loopdir() / "judge" / "r2.diff").exists()
    sb.change("app.py", 4, tag="r2")
    run = sb.run("brief")
    assert run.code == 0, run


def test_a_plan_round_on_the_same_plan_is_refused(sb):
    sb.start_plan()
    assert sb.judge({"general": scored(9)}, "plan", "p1").code == 1
    run = sb.run("brief")
    assert (run.code, run.last) == (2, NOTHING_NEW_PLAN), run
    assert held(run) == [HOLDS.format(key="general I1", n=1)], run
    folder = sb.loopdir("plan", "p1")
    assert not (folder / "plan.r2.md").exists()
    (folder / "plan.md").write_text("# Plan\n\nstep two\n")
    run = sb.run("brief")
    assert run.code == 0, run


def test_a_round_after_the_base_moved_needs_no_new_commit(sb):
    one_round(sb)
    sb.git("push", "-q", "origin", "HEAD:main")
    run = sb.run("brief")
    assert run.code == 0, run
    assert any(line.startswith("base moved: ") for line in run.lines), run


@pytest.mark.parametrize("word", ["answered", "owner"])
def test_a_build_round_on_answered_items_needs_no_new_commit(sb, word):
    one_round(sb)
    row(sb, f"- r1 [general I1] {word}: the evidence\n")
    if word == "owner":
        assert sb.run("brief").code == 3
        sb.filed()
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["round"] == 2


def test_a_plan_round_on_answered_items_needs_no_new_plan(sb):
    sb.start_plan()
    assert sb.judge({"general": scored(9)}, "plan", "p1").code == 1
    row(sb, "- r1 [general I1] answered: the evidence\n", "plan", "p1")
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state("plan", "p1")["pending"]["round"] == 2


def test_an_item_without_a_row_still_refuses_the_round(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1", "I2")}).code == 1
    row(sb, "- r1 [general I1] answered: the evidence\n")
    run = sb.run("brief")
    assert (run.code, run.last) == (2, NOTHING_NEW_BUILD), run
    assert held(run) == [HOLDS.format(key="general I2", n=1)], run
    assert "changes.md" in run.last
    row(sb, "- r1 [general I1] fixed: the change\n")
    run = sb.run("brief")
    want = NOTHING_NEW.format(
        what="no new commit",
        agent="kit-builder",
        commit=" and commit",
        folder=FOLDER,
        k="2 items",
    )
    assert (run.code, run.last) == (2, want), run
    assert held(run) == [
        HOLDS.format(key="general I1", n=1),
        HOLDS.format(key="general I2", n=1),
    ], run


def test_a_row_of_an_earlier_round_does_not_release_a_later_one(sb):
    one_round(sb)
    row(sb, "- r1 [general I1] answered: the evidence\n")
    assert sb.judge({"general": scored(9)}).code == 1
    rounds = sb.state()["rounds"]
    assert len(rounds) == 2
    assert rounds[1]["commit"] == rounds[0]["commit"]
    before = sb.state()
    run = sb.run("brief")
    want = NOTHING_NEW_BUILD.replace("since round 1", "since round 2")
    assert (run.code, run.last) == (2, want), run
    assert held(run) == [HOLDS.format(key="general I1", n=2)], run
    assert sb.state() == before
    row(
        sb,
        "- r1 [general I1] answered: the evidence\n"
        "- r2 [general I1] answered: the evidence still holds\n",
    )
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["pending"]["round"] == 3


@pytest.mark.parametrize("n", [2, 9999])
def test_a_row_of_a_round_not_yet_counted_does_not_count(sb, n):
    one_round(sb)
    row(sb, f"- r{n} [general I1] answered: the evidence\n")
    run = sb.run("brief")
    assert (run.code, run.last) == (2, NOTHING_NEW_BUILD), run
    assert held(run) == [HOLDS.format(key="general I1", n=1)], run
    sb.change("app.py", 4, tag="r2")
    run = sb.run("brief")
    assert run.code == 0, run
    assert run.lines[0] == (
        "note: no changes.md row for [general I1] (a row reads: - r1 [general I1] "
        "fixed|answered|owner: <text>)"
    ), run
    _, prompt = brief_of(run, "general", 2)
    assert not [line for line in prompt if "changes.md" in line], prompt


def test_a_blocking_item_marked_not_needed_still_counts_as_needed(sb):
    sb.start_build()
    blocking = result(9, blocking=[item("B1", needed_for_10=False)])
    assert sb.judge({"general": blocking}).code == 1
    assert sb.state()["items"]["general:B1"]["needed"] is True
    run = sb.run("brief")
    assert (run.code, run.last) == (2, NOTHING_NEW_BUILD), run
    assert held(run) == [HOLDS.format(key="general B1", n=1)], run


def test_a_row_releases_only_the_item_of_its_own_role(sb):
    sb.two_judges()
    sb.start_build()
    assert sb.judge({"general": nine("I1"), "tests": nine("I1")}).code == 1
    for text in (
        "- r1 [tests I1] answered: the evidence\n",
        "- r1 [general I1] answered: the evidence\n",
    ):
        row(sb, text)
        run = sb.run("brief")
        assert (run.code, run.last) == (2, NOTHING_NEW_BUILD), run
    row(
        sb,
        "- r1 [tests I1] answered: the evidence\n"
        "- r1 [general I1] answered: the evidence\n",
    )
    run = sb.run("brief")
    assert run.code == 0, run


def test_an_item_a_ten_does_not_need_does_not_hold_the_round(sb):
    sb.two_judges()
    sb.start_build()
    optional = result(10, improvements=[item("T2", needed_for_10=False)])
    assert sb.judge({"general": nine("G1"), "tests": optional}).code == 1
    assert (
        sb.run("settle", "--done", "general", "G1", "--note", "fine as it is").code == 0
    )
    run = sb.run("brief")
    assert run.code == 0, run


def test_the_refusal_names_a_general_purpose_agent_for_the_fallback(sb):
    one_round(sb)
    run = sb.run("brief", "--agents", "fallback")
    want = NOTHING_NEW.format(
        what="no new commit",
        agent="a general-purpose agent",
        commit=" and commit",
        folder=FOLDER,
        k="1 item",
    )
    assert (run.code, run.last) == (2, want), run
