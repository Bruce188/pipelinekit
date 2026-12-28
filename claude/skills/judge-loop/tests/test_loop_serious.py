"""Tests of what an item is about: an item about correctness, security or money
holds a loop open whatever its label, a round that leaves none ends the loop, and
one still open after the last round waits for the user."""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

import pytest
from loop_fixtures import (
    BAD,
    FULL,
    Run,
    Sandbox,
    brief_of,
    ends,
    item,
    loop,
    result,
    without_about,
)

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[2]
WORDS = "about correctness, security or money"
PLAN = ("plan", "p1")
KINDS = ("correctness", "security", "money")
ABOUT_THEM = "Next: ask the user (the skill's options for blocked); then loop.py "
LEFT = (
    f"STOP: 1 item that is blocking or {WORDS} is left after the last round. "
    f"{ABOUT_THEM}"
)
NOTE = '--note "..."'
TAKE_NOTE = f"accept --user-ok {NOTE} or abandon {NOTE}"
WAYS = f"resume --rounds N {NOTE}, {TAKE_NOTE}."
SPEND_MORE = (
    "Next: ask the user whether to spend more (the skill's options for the token "
    "budget); then loop.py resume --tokens N, "
)
EARLY = "Stopped early (no-serious): round {n} left no open item that is blocking or "


def on(about, x="I1", **extra):
    return item(x, about=about, **extra)


def nine(*items, blocking=(), **extra):
    return result(9, blocking=blocking, improvements=items, **extra)


def play(sb, *answers, start=True):
    """One round of a build with the general judge per answer; the last Run."""
    if start:
        sb.start_build()
    run = None
    for data in answers:
        n = sb.rounds() + 1
        if n > 1:
            sb.change("app.py", 3 + n, tag=f"r{n}")
        run = sb.judge({"general": data})
    return run


def play_plan(sb, *answers):
    sb.start_plan()
    run = None
    for i, data in enumerate(answers):
        (sb.loopdir(*PLAN) / "plan.md").write_text(f"# Plan\n\nstep {i}\n")
        run = sb.judge({"general": data}, *PLAN)
    return run


def cap(sb, budget):
    sb.start_build()
    sb.set_state(budget=budget)


def closing(sb):
    return [sb.run(name).last for name in ("round", "brief", "status")]


# What an item is about --------------------------------------------------------


@pytest.mark.parametrize("about", loop.ABOUTS)
def test_an_item_keeps_what_it_is_about(sb, about):
    play(sb, nine(on(about)))
    assert sb.state()["items"]["general:I1"]["about"] == about
    assert sb.state()["schema"] == 2


@pytest.mark.parametrize("field", ["blocking", "improvements", "later"])
@pytest.mark.parametrize("value", [None, "speed", 3])
def test_an_item_without_a_known_about_is_no_score(sb, field, value):
    if field == "later":
        play(sb, nine(on("money", "M1")))
        sb.set_state(closed=1)
        sb.change("app.py", 6, tag="r2")
    else:
        sb.start_build()
    assert sb.run("brief").code == 0
    data = {"improvements": [item("I2")], field: [item("I1", about=value)]}
    run = sb.save("general", result(9, **data))
    why = "missing" if value is None else "not correctness, security, money or other"
    assert run.code == 3 and f"({field}[1].about: {why})" in run.last, run
    assert "general:I1" not in sb.state()["items"]


def test_a_stored_kind_outlives_a_later_other(sb):
    play(sb, nine(on("correctness")))
    sb.change("app.py", 6, tag="r2")
    sb.set_state(closed=1)
    assert sb.run("brief").code == 0
    again = item("I1", needed_for_10=False)
    run = sb.save("general", result(10, improvements=[again]))
    assert run.code == 3 and f"(item I1: {loop.TEN_WITH_SERIOUS})" in run.last, run
    run = sb.save("general", nine(item("I2"), later=[item("I1")]))
    assert run.code == 3 and f"I1: an item {WORDS} is no later item)" in run.last, run
    assert sb.save("general", nine(again)).code == 0
    assert sb.run("round").code == 1
    assert sb.state()["items"]["general:I1"]["about"] == "correctness"


def test_a_money_item_marked_as_not_needed_keeps_the_nine(sb):
    unneeded = on("money", needed_for_10=False)
    run = play(sb, nine(unneeded))
    assert run.code == 1 and sb.state()["rounds"][0]["scores"] == {"general": 9}
    sb.change("app.py", 6, tag="r2")
    sb.set_state(closed=1)
    assert sb.run("brief").code == 0
    run = sb.save("general", result(10, improvements=[unneeded]))
    assert run.code == 3 and loop.TEN_WITH_SERIOUS in run.last, run
    assert sb.save("general", nine(unneeded, later=[item("I7")])).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert st["rounds"][1]["scores"] == {"general": 9}
    assert st["items"]["general:I1"]["needed"] is True
    assert [entry["about"] for entry in st["later"]] == ["other"]


@pytest.mark.parametrize("old", [False, True])
def test_a_serious_item_raised_late_brings_a_judge_at_ten_back(sb, old):
    sb.old_loop = old
    sb.two_judges()
    sb.start_build()
    first = nine(on("money", "I1"))
    assert sb.judge({"general": 10, "tests": first}).code == 1
    sb.set_state(closed=1)
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    sb.change("app.py", 5, tag="r2")
    late = nine(on("money", "I1"), on("money", "M1"))
    run = sb.run("brief")
    assert (loop.LATER_SCHEMA_ABOUT in run.out) is not old, run
    # I1 of round 1 brings general back here too
    assert (sb.state()["pending"]["modes"]["general"] == "skipped") is old
    if not old:
        assert sb.save("general", 10).code == 0
    assert sb.save("tests", late).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    # an old loop moves the late improvement to the follow-ups, and the judge
    # at 10 stays away
    assert ("tests:M1" in st["items"]) is not old
    assert [entry["id"] for entry in st.get("later", [])] == (["M1"] if old else [])
    sb.change("app.py", 7, tag="r3")
    assert sb.run("brief").code == 0
    mode = sb.state()["pending"]["modes"]["general"]
    assert (mode == "skipped") is old


def test_the_brief_of_an_old_loop_asks_for_no_about(sb):
    sb.old_loop = True
    sb.start_build()
    run = sb.run("brief")
    _, prompt = brief_of(run, "general", 1)
    assert '"about"' not in "\n".join(prompt)
    assert sb.save("general", result(9, improvements=["I1"])).code == 0
    assert (
        "about" not in json.loads(sb.stored("general").read_text())["improvements"][0]
    )
    assert sb.run("round").code == 1
    assert "about" not in sb.state()["items"]["general:I1"]


def test_the_brief_explains_the_four_values(sb):
    sb.start_build()
    _, prompt = brief_of(sb.run("brief"), "general", 1)
    assert loop.ABOUT_RULE in prompt
    assert "data loss and concurrency" in loop.ABOUT_RULE
    for about in loop.ABOUTS:
        assert f'"{about}"' in loop.ABOUT_RULE


@pytest.mark.parametrize("schema, code", [(1, 0), (2, 0), (3, 2)])
def test_the_schemas_this_kit_reads(sb, schema, code):
    sb.start_build()
    assert sb.state()["schema"] == 2
    sb.set_state(schema=schema)
    run = sb.run("status")
    assert run.code == code, run
    assert ("written by another version of the kit" in run.out) is (code == 2)


@pytest.mark.parametrize("name", BAD)
def test_a_bad_new_field_is_a_damaged_state(sb, name):
    play(sb, nine(on("money")))
    assert sb.run("status").code == 0
    st = sb.state()
    BAD[name](st)
    sb.put_state(st)
    run = sb.run("status")
    assert run.code == 2 and "Traceback" not in run.out + run.err, run
    assert "another version" not in run.out, run


def test_a_nit_about_correctness_shows_and_is_counted(sb):
    run = play(sb, nine(on("correctness", label="nit")))
    assert "[general I1, correctness]" in run.out, run
    assert run.last.startswith("Fix: 1 item (1 serious, none blocking)."), run
    status = sb.run("status")
    assert "Open items: 1 (1 serious, none blocking); settled: 0" in status.out
    data = json.loads(sb.run("status", "--json").out)
    assert (data["waits_for_user"], data["open"]) == ([], ["general:I1"])


def test_the_count_says_how_many_serious_items_block(sb):
    blocker = item("B1", about="correctness")
    run = play(sb, nine(on("correctness"), item("I2"), blocking=[blocker]))
    words = "3 {}(2 serious, 1 of them blocking)"
    assert run.last.startswith(f"Fix: {words.format('items ')}."), run
    assert f"Open items: {words.format('')};" in sb.run("status").out


def test_only_a_loop_that_waits_says_that_items_wait(sb):
    play(sb, nine(on("money")), nine(on("money")))
    run = sb.run("close", "--from", "1")
    assert "1 item stays open (1 serious, none blocking), " in run.last, run
    st = sb.state()
    for outcome in ("open", "stalled", "abandoned"):
        words = loop.open_words({**st, "outcome": outcome}, 0)
        assert words == "1 serious, none blocking"
        settled = {**st, "outcome": outcome, "items": {}}
        assert loop.open_words(settled, 0) == "none serious"
    waits = "0 blocking, 1 waits for the user"
    for outcome in ("ask", "blocked", "spent"):
        assert loop.open_words({**st, "outcome": outcome}, 0) == waits


def test_an_old_loop_prints_the_old_counts(sb):
    sb.old_loop = True
    run = play(sb, nine(on("correctness")))
    assert "[general I1]" in run.out, run
    assert run.last.startswith("Fix: 1 item (0 blocking). Next: "), run
    assert "Open items: 1 (0 blocking); settled: 0" in sb.run("status").out


def test_close_leaves_serious_items_in_the_list(sb):
    play(sb, nine(on("money", "M1"), item("I1")), nine(on("money", "M1"), item("I2")))
    run = sb.run("close", "--from", "1")
    assert run.code == 0, run
    st = sb.state()
    assert loop.serious_open(st) == ["general:M1"]
    assert [entry["id"] for entry in st["later"]] == ["I2"]


# Where a round leads ----------------------------------------------------------


def test_a_round_that_leaves_nothing_serious_ends_the_loop(sb):
    run = play(sb, nine(item("I1")))
    assert run.code == 0, run
    assert EARLY.format(n=1) + WORDS in run.out
    assert run.last.startswith("Stopped early by no-serious after"), run
    assert "every judge is at 10" not in run.out
    st = sb.state()
    assert (st["outcome"], st["stop"]["rule"]) == ("budget", "no-serious")
    assert "problem I1" in sb.run("leftovers").out


@pytest.mark.parametrize("about", KINDS)
def test_a_serious_item_keeps_the_loop_going(sb, about):
    run = play(sb, nine(on(about)))
    assert run.code == 1 and run.last.startswith("Fix: 1 item"), run
    st = sb.state()
    assert (st["outcome"], st.get("closed")) == ("open", None)
    assert st["rounds"][0]["serious"] == ["general:I1"]


@pytest.mark.parametrize("about", KINDS)
@pytest.mark.parametrize("kind", ["build", "plan"])
def test_a_serious_nit_after_the_last_round_waits_for_the_user(sb, about, kind):
    if kind == "plan":
        sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
        run = play_plan(sb, nine(on(about, label="nit")))
    else:
        cap(sb, 1)
        run = play(sb, nine(on(about, label="nit")), start=False)
    assert (run.code, run.last) == (3, LEFT + WAYS), run
    which = ("--kind", "plan", "--name", "p1") if kind == "plan" else ()
    for name in ("round", "brief", "status"):
        again = sb.run(name, *which)
        assert (again.code, again.last) == (0 if name == "status" else 3, LEFT + WAYS)
    data = json.loads(sb.run("status", "--json", *which).out)
    assert (data["outcome"], data["waits_for_user"]) == ("blocked", ["general:I1"])
    assert sb.run("resume", "--note", "go on", "--rounds", "1", *which).code == 0


def test_only_other_items_after_the_last_round_are_follow_ups(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: no-serious\n")
    cap(sb, 2)
    run = play(sb, nine(item("I1")), start=False)
    assert run.code == 1, run  # the rule is off, so the loop goes on
    run = play(sb, nine(item("I1")), start=False)
    assert run.code == 0 and sb.state()["outcome"] == "budget", run
    assert "Stopped early" not in run.out
    assert "problem I1" in sb.run("leftovers").out


@pytest.mark.parametrize("kind", ["build", "plan"])
def test_a_flat_round_without_a_serious_item_ends_as_budget(sb, kind):
    answers = [nine(on("money"))] * 2 + [nine(item("I2"))]
    run = play(sb, *answers) if kind == "build" else play_plan(sb, *answers)
    st = sb.state() if kind == "build" else sb.state(*PLAN)
    assert run.code == 0 and st["outcome"] == "budget", run


@pytest.mark.parametrize("kind, outcome", [("build", "stalled"), ("plan", "ask")])
def test_flat_rounds_with_a_serious_item_stop_as_before(sb, kind, outcome):
    answers = [nine(on("money"))] * 3
    run = play(sb, *answers) if kind == "build" else play_plan(sb, *answers)
    st = sb.state() if kind == "build" else sb.state(*PLAN)
    assert run.code == 3 and st["outcome"] == outcome, run


TAKE_IT = "accept --user-ok or abandon"


@pytest.mark.parametrize("about", ["money", "other"])
def test_a_stalled_plan_names_the_accept_that_works(sb, about):
    sb.on_base("CLAUDE.md", "Judge rules off: all\n")
    run = play_plan(sb, *[nine(on(about))] * 3)
    assert run.code == 3 and sb.state(*PLAN)["outcome"] == "ask", run
    which = ("--kind", "plan", "--name", "p1")
    lines = [run.last]
    lines += [sb.run(name, *which).last for name in ("round", "brief", "status")]
    lines.append(json.loads(sb.run("status", "--json", *which).out)["next"])
    lines.append(sb.run("diagnosed", "--note", "x", *which).last)
    ways = TAKE_IT if about == "money" else "accept or abandon"
    for line in lines:
        assert line.rstrip(".").endswith(ways), line
    flags = ("--user-ok",) if about == "money" else ()
    assert sb.run("accept", "--note", "x", *flags, *which).code == 0


def test_a_used_token_budget_names_the_accept_that_works(sb):
    play(sb, nine(on("money")))
    st = sb.state()
    st["token_budget"]["limit"] = 100_000
    sb.put_state(st)
    sb.change("app.py", 9, tag="r2")
    first = sb.run("brief")  # the brief that stops the loop
    assert first.code == 3 and sb.state()["outcome"] == "spent", first
    for line in [first.last, *closing(sb)]:
        assert line.endswith(f"resume --tokens N, {TAKE_IT}."), line


def test_a_round_that_uses_up_the_tokens_names_the_accept_that_works(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    assert sb.save("general", nine(on("money"))).code == 0
    st = sb.state()
    st["token_budget"]["limit"] = 100_000
    sb.put_state(st)
    run = sb.run("round")
    assert run.code == 3 and run.last.endswith(f"--tokens N, {TAKE_IT}."), run


def test_a_refused_start_or_skip_names_the_accept_that_works(sb):
    play(sb, nine(on("money")))
    run = sb.run("start", "build")
    assert run.code == 2 and run.last.endswith(f"loop.py {TAKE_IT} ends it."), run
    run = sb.run("skip", "--reason", "x")
    assert run.code == 2 and run.last.endswith(f"or loop.py {TAKE_IT}."), run


def test_all_nits_and_two_dry_leave_a_loop_with_a_serious_item_open(sb):
    nit = on("money", label="nit")
    play(sb, nine(nit), nine(nit))
    assert sb.state()["outcome"] == "open"


# A stop before the brief, and the blocked line --------------------------------


def grown(sb, *flags):
    sb.on_base("CLAUDE.md", "Judge growth: 20\n")
    play(sb, nine(on("money")), nine(on("money")))
    sb.change("app.py", 60, tag="grown")
    return sb.run("brief")


STOPPED = (
    "STOP: stopped early by growth after round 2; the fixes since are not judged. "
    f"{ABOUT_THEM}resume {NOTE} to go on with the rounds left, {TAKE_NOTE}."
)


def test_growth_with_a_serious_item_names_the_rule_and_the_rounds_left(sb):
    run = grown(sb)
    assert (run.code, run.last) == (3, STOPPED), run
    assert closing(sb) == [STOPPED] * 3
    run = sb.run("resume", "--note", "judge it")
    assert run.code == 0, run
    assert "fix_ok" not in sb.state()
    run = sb.run("brief")
    assert run.code == 0 and "round 3 of 4 briefed" in run.last, run


def test_a_stop_the_loop_went_past_is_not_the_reason_later(sb):
    grown(sb)
    assert sb.run("resume", "--note", "judge it").code == 0
    assert sb.judge({"general": result(8, improvements=[on("money")])}).code == 1
    sb.set_state(streak=0)
    run = play(sb, nine(on("money")), start=False)
    assert (run.code, run.last) == (3, LEFT + WAYS), run
    assert sb.rounds() == 4 and "growth" not in "".join(closing(sb))


def needs_a_yes(sb, reason):
    """`accept` of a waiting loop without a serious item asks for the user's yes."""
    before = sb.state()
    run = sb.run("accept", "--note", "as it is")
    assert (run.code, run.last) == (
        3,
        f"STOP: ask the user before accepting the work: {reason}. Next: with their "
        "yes, the same command with --user-ok.",
    )
    assert sb.state() == before
    assert sb.run("accept", "--note", "as it is", "--user-ok").code == 0


def test_growth_without_a_serious_item_needs_the_users_yes(sb):
    sb.on_base("CLAUDE.md", "Judge growth: 20\nJudge rules off: no-serious\n")
    play(sb, nine(item("I1")))
    sb.change("app.py", 60, tag="grown")
    run = sb.run("brief")
    assert run.code == 3 and sb.state()["outcome"] == "blocked", run
    assert run.last == STOPPED.replace("round 2", "round 1")
    needs_a_yes(
        sb, "stopped early by growth after round 1; the fixes since are not judged"
    )


def test_growth_after_a_round_only_t3_kept_open_is_still_measured(sb):
    sb.on_base("CLAUDE.md", "Judge growth: 20\n")
    run = play(sb, nine(item("I1"), risk="H"))
    assert (sb.state()["outcome"], sb.state().get("stop")) == ("open", None), run
    sb.change("app.py", 60, tag="grown")
    run = sb.run("brief")
    assert run.code == 3 and sb.state()["stop"]["rule"] == "growth", run
    assert "T3 has a case and has not read" in run.last, run


def test_docs_only_with_a_serious_item_waits_for_the_user(sb):
    play(sb, nine(on("security", label="nit")))
    sb.write("README.md", "# words\n")
    sb.commit("docs: words")
    run = sb.run("brief")
    assert run.code == 3 and sb.state()["outcome"] == "blocked", run
    assert run.last.startswith("STOP: stopped early by docs-only after round 1;"), run


def test_docs_only_waits_for_the_round_t3_was_called_for(sb):
    run = play(sb, nine(on("security"), risk="H"))
    assert "T3: runs in round 2: " in run.out, run
    sb.write("README.md", "# words\n")
    sb.commit("docs: words")
    run = sb.run("brief")
    assert run.code == 0 and "strongest" in sb.state()["pending"]["modes"], run


def test_every_item_settled_names_accept_first(sb):
    cap(sb, 1)
    play(sb, nine(on("money")), start=False)
    settle = ("settle", "general", "I1", "--note", "as it is", "--done")
    run = sb.run(*settle)
    assert run.code == 3 and "--user-ok" in run.last, run
    assert loop.serious_open(sb.state()) == ["general:I1"]
    run = sb.run(*settle, "--user-ok")
    ways = f"accept --user-ok {NOTE}, resume --rounds N {NOTE} or abandon {NOTE}."
    assert run.code == 0 and run.last.endswith(f"Next: loop.py {ways}"), run
    last = f"STOP: every item is settled. {ABOUT_THEM}{ways}"
    assert closing(sb) == [last] * 3
    run = sb.run("resume", "--note", "go on")
    assert run.code == 2 and "--rounds N" in run.last, run
    needs_a_yes(sb, "every item is settled")


def test_a_settled_loop_names_the_other_items_still_open(sb):
    cap(sb, 1)
    play(sb, nine(on("money"), item("I2")), start=False)
    settle = ("settle", "general", "--note", "as it is", "--done", "--user-ok")
    assert sb.run(*settle, "I1").code == 0
    ways = f"accept --user-ok {NOTE}, resume --rounds N {NOTE} or abandon {NOTE}."
    last = (
        "STOP: every blocking, correctness, security and money item is settled; 1 "
        f"other item is left. {ABOUT_THEM}{ways}"
    )
    assert closing(sb) == [last] * 3
    assert sb.run(*settle, "I2").code == 0
    assert closing(sb) == [f"STOP: every item is settled. {ABOUT_THEM}{ways}"] * 3


def test_settling_one_of_two_serious_items_names_accept(sb):
    cap(sb, 1)
    play(sb, nine(on("money"), on("security", "I2")), start=False)
    run = sb.run("settle", "general", "I1", "--note", "as it is", "--done", "--user-ok")
    assert run.code == 0 and run.last.endswith(
        "Next: settle what else the decision closes, then loop.py accept --note "
        "--user-ok, or resume --note --rounds N for more rounds."
    ), run


def test_settling_another_item_needs_no_yes(sb):
    play(sb, nine(on("money"), item("I2")))
    run = sb.run("settle", "general", "I2", "--note", "as it is", "--done")
    assert run.code == 0, run


def test_a_refusal_in_a_blocked_loop_says_who_acts(sb):
    cap(sb, 1)
    play(sb, nine(on("money")), start=False)
    run = sb.run("diagnosed", "--note", "x")
    assert run.code == 2 and run.last.startswith(
        "Refused: the loop is waiting for the user; diagnosed does not apply. Next: "
    ), run


# The final read of the full panel ---------------------------------------------


def full(*items):
    data = {role: result(10) for role in loop.FULL_PANEL}
    if items:
        data["correctness"] = nine(*items)
    return data


def pairs(*items):
    data = {judge: result(10, read="full") for judge in loop.COMBINED}
    if items:
        data["correctness+tests"] = nine(*items)
    return data


def full_loop(sb, *extra, rounds=4):
    lines = [f"Judge rounds: {rounds}", "Final round: full", *extra]
    sb.on_base("CLAUDE.md", "\n".join(lines) + "\n")
    return sb.start_build("--panel", "full")


def in_pair(about, x="I1"):
    return item(f"correctness:{x}", about=about)


@pytest.mark.parametrize("last, outcome", [("other", "done"), ("money", "open")])
def test_a_full_final_read_follows_a_round_with_nothing_serious(sb, last, outcome):
    full_loop(sb)
    assert sb.judge(full(on("money"))).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge(pairs(in_pair("other", "I2")))
    assert run.code == 1, run
    assert run.last.startswith(f"Final round: no open item is blocking or {WORDS};")
    assert "[correctness" in run.out and "Stopped early" not in run.out
    assert "Items to fix:" in run.lines and "Items left:" not in run.lines
    assert "have kit-builder fix" in sb.run("status").last
    sb.change("app.py", 6, tag="r3")
    run = sb.judge(full(on(last, "I9")))
    st = sb.state()
    assert st["rounds"][2]["panel"] == "full" and st["rounds"][2]["final"] is True
    assert (st["outcome"], st["budget"]) == (outcome, 4), run


def test_settle_and_status_agree_before_the_final_read(sb):
    full_loop(sb)
    assert sb.judge(full(on("money"))).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge(pairs(in_pair("other", "I2"), in_pair("other", "I3")))
    assert run.last.startswith("Final round: "), run
    for x, words in (("I2", "have kit-builder fix"), ("I3", loop.FULL_PANEL_NEXT)):
        run = sb.run("settle", "correctness", x, "--note", "as it is", "--done")
        assert run.code == 0 and words in run.last, run
        after_it = run.last.partition(" Next: ")[2]
        assert sb.run("status").last.endswith(f" Next: {after_it}")


def test_a_full_panel_in_round_1_needs_no_second_read(sb):
    full_loop(sb)
    run = sb.judge(full(on("other")))
    assert run.code == 0 and sb.state()["outcome"] == "budget", run


def test_a_full_final_read_never_passes_the_budget(sb):
    full_loop(sb, rounds=2)
    assert sb.judge(full(on("money"))).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge(pairs())
    assert run.code == 0 and run.last.startswith("Done: 10 from every judge"), run
    assert sb.state()["budget"] == 2


def test_tens_on_earlier_work_in_the_last_round_end_the_loop(sb):
    sb.two_judges()
    sb.start_build()
    sb.set_state(budget=2)
    assert sb.judge({"general": 10, "tests": nine(on("money", "T1"))}).code == 1
    sb.change("app.py", 4, tag="r2")
    run = sb.judge({"general": 10, "tests": 10})
    ends(run, 0, "Done: 10 from every judge in 2 rounds.")
    assert sb.state()["budget"] == 2


@pytest.mark.parametrize("off", [True, False])
def test_tens_on_earlier_work_are_read_again_only_with_the_early_stop_off(sb, off):
    rules = "Judge rules off: no-serious\n" if off else ""
    sb.on_base("CLAUDE.md", f"Judges: general, tests\n{rules}")
    sb.start_build()
    assert sb.judge({"general": 10, "tests": nine(on("money", "T1"))}).code == 1
    (sb.loopdir() / "map.md").write_text("code | app.py | tests\n")
    sb.change("app.py", 4, tag="r2")
    run = sb.judge({"general": 10, "tests": 10})
    assert sb.state()["rounds"][1]["modes"]["general"] == "skipped"
    st = sb.state()
    if off:
        assert (run.code, run.last) == (1, loop.FINAL_TENS.format(k=1)), run
        assert (st["outcome"], st["final"]) == ("open", True)
    else:
        ends(run, 0, "Done: 10 from every judge in 2 rounds.")
        assert (st["outcome"], st["budget"]) == ("done", 4)


def test_the_full_final_read_waits_for_tens_when_the_early_stop_is_off(sb):
    full_loop(sb, "Judge rules off: no-serious")
    assert sb.judge(full(on("money"))).code == 1
    sb.change("app.py", 5, tag="r2")
    run = sb.judge(pairs(in_pair("other", "I2")))
    assert run.code == 1 and run.last.startswith("Fix: 1 item"), run
    assert sb.state()["final"] is False
    sb.change("app.py", 6, tag="r3")
    run = sb.judge(pairs())
    assert (run.code, run.last) == (1, loop.COMBINED_FINAL), run
    assert sb.state()["final"] is True


def test_a_loop_the_user_reopened_does_not_end_by_that_rule_again(sb):
    assert play(sb, nine(item("I1"))).code == 0
    assert sb.run("resume", "--note", "go on").code == 0
    run = play(sb, nine(item("I1")), start=False)
    assert run.code == 1 and run.last.startswith("Fix: 1 item (none serious)."), run
    st = sb.state()
    assert (st["outcome"], st["passed_stops"]) == ("open", ["no-serious"])


def test_a_round_works_out_the_scope_once(sb, monkeypatch):
    play(sb, nine(on("money")))
    sb.change("app.py", 6, tag="r2")
    assert sb.run("brief").code == 0
    assert sb.save("general", nine(on("money"))).code == 0
    stops, asked = sys.modules["loop_stops"], []
    real = stops.loop_scope
    monkeypatch.setattr(stops, "loop_scope", lambda *a: asked.append(a) or real(*a))
    assert sb.run("round").code == 1
    assert len(asked) == 1


# At most one extra round ------------------------------------------------------


MONEY = item("B1", about="money")
MORE_MONEY = (
    "One more round: a blocking item about money is left after round 4; round 5 is "
    "the last one."
)
MORE_T3 = (
    "One more round: T3 was first called in the last round; round {n} is the last one."
)


def to_last(sb, *flags, budget=4):
    """A build with `budget` rounds, all but the last one played."""
    sb.start_build(*flags)
    st = sb.set_state(budget=budget)
    play(sb, result(3, improvements=[on("security", "S0")]), start=False)
    for n in range(2, budget):
        play(sb, result(2 + n, improvements=[on("security", f"S{n}")]), start=False)
    assert sb.rounds() == budget - 1, st
    return sb


def after(sb, *answers):
    run = play(sb, *answers, start=False)
    st = sb.state()
    return run, (st["outcome"], st["budget"], st.get("extra"))


EXTRA_MONEY = {"round": 4, "why": "money"}
EXTRA_T3 = {"round": 4, "why": "t3"}
UNREAD = "T3 has a case and no round is left"
T3_WAITS = "T3 has a case and has not read"
T3_LEFT = (
    f"STOP: {UNREAD}. {ABOUT_THEM}resume --rounds 1 {NOTE} to let it read, {TAKE_NOTE}."
)


def test_a_money_blocker_after_round_4_adds_one_round(sb):
    to_last(sb)
    run, got = after(sb, nine(blocking=[MONEY]))
    assert run.code == 1 and MORE_MONEY in run.lines, run
    assert got == ("open", 5, EXTRA_MONEY)
    note = {"action": "money", "text": "one more round for a blocking money item"}
    assert {"round": 4, **note} in sb.state()["notes"]
    assert note["text"] in sb.run("status").out
    assert json.loads(sb.run("status", "--json").out)["extra"] == EXTRA_MONEY
    run, got = after(sb, nine(item("I5")))
    assert run.code == 0 and got == ("budget", 5, EXTRA_MONEY), run


def test_money_and_the_first_t3_case_share_the_extra_round(sb):
    to_last(sb)
    run, got = after(sb, nine(blocking=[MONEY], risk="H"))
    assert got == ("open", 5, EXTRA_MONEY)
    assert MORE_MONEY in run.lines and "T3: runs in round 5: " in run.out, run
    sb.change("app.py", 9, tag="r5")
    run = sb.judge({"general": nine(blocking=[MONEY]), "strongest": 10})
    assert (run.code, run.last) == (3, LEFT + WAYS), run
    assert sb.state()["budget"] == 5


def test_a_serious_item_beside_an_unread_t3_case_names_both(sb):
    to_last(sb)
    after(sb, nine(blocking=[MONEY]))
    run, got = after(sb, nine(on("money", "I5"), risk="H"))
    assert got == ("blocked", 5, EXTRA_MONEY)
    last = LEFT.replace("last round.", f"last round; {UNREAD}.") + WAYS
    assert (run.code, run.last) == (3, last), run
    assert closing(sb) == [last] * 3
    run = sb.run("settle", "general", "I5", "--note", "x", "--done", "--user-ok")
    ways = f"Next: loop.py resume --rounds 1 {NOTE} to let it read, {TAKE_NOTE}."
    assert run.code == 0 and run.last.endswith(ways), run


@pytest.mark.parametrize("fifth", [result(10, risk="H"), nine(item("I5"), risk="H")])
def test_a_t3_case_after_the_extra_round_waits_for_the_user(sb, fifth):
    to_last(sb)
    after(sb, nine(blocking=[MONEY]))
    run, got = after(sb, fifth)
    assert got == ("blocked", 5, EXTRA_MONEY)
    assert (run.code, run.last) == (3, T3_LEFT), run
    assert "T3: has a case and no round is left: " in run.out
    assert "every judge is at 10" not in run.out
    assert closing(sb) == [T3_LEFT] * 3
    assert json.loads(sb.run("status", "--json").out)["t3_left"] is True
    st = sb.state()
    needs_a_yes(sb, UNREAD)
    assert json.loads(sb.run("status", "--json").out)["t3_left"] is False
    sb.put_state(st)
    assert sb.run("resume", "--rounds", "1", "--note", "let it read").code == 0
    assert json.loads(sb.run("status", "--json").out)["t3_left"] is False
    sb.change("app.py", 9, tag="r6")
    assert "strongest" in sb.run("brief").out


@pytest.mark.parametrize(
    "fourth",
    [result(10, risk="H"), nine(item("I5"), risk="H"), nine(on("security"), risk="H")],
)
@pytest.mark.parametrize("fifth", [MONEY, on("security", "S5")])
def test_a_first_t3_case_in_round_4_adds_the_only_extra_round(sb, fourth, fifth):
    to_last(sb)
    run, got = after(sb, fourth)
    assert got == ("open", 5, EXTRA_T3)
    assert run.code == 1 and MORE_T3.format(n=5) in run.lines, run
    sb.change("app.py", 9, tag="r5")
    field = "blocking" if fifth is MONEY else "improvements"
    run = sb.judge({"general": 10, "strongest": result(9, **{field: [fifth]})})
    assert (run.code, run.last) == (3, LEFT + WAYS), run
    assert (sb.state()["budget"], sb.state()["extra"]) == (5, EXTRA_T3)
    assert sb.run("resume", "--rounds", "1", "--note", "x").code == 0
    assert (sb.state()["budget"], sb.state()["extra"]) == (6, EXTRA_T3)


@pytest.mark.parametrize("held", [(), (on("money"),)])
def test_a_t3_case_beside_a_stop_rule_reads_in_the_next_round(sb, held):
    run = play(sb, nine(*(held or [item("I1")]), risk="H"))
    assert run.code == 1 and "every judge is at 10" not in run.out, run
    st = sb.state()
    assert (st["outcome"], st["budget"], st.get("extra")) == ("open", 4, None)
    sb.change("app.py", 9, tag="r2")
    out = sb.run("brief").out
    assert "brief strongest r2" in out
    if not held:  # the list is closed, and no final round is promised
        assert loop.CLOSED_CHANGES_CAP in out and loop.CLOSED_CHANGES not in out


@pytest.mark.parametrize(
    "answer",
    [
        nine(blocking=[item("B1", about="other")]),
        nine(blocking=[item("B1", about="security")]),
        nine(on("money")),
    ],
)
def test_no_other_item_adds_a_round(sb, answer):
    to_last(sb)
    run, got = after(sb, answer)
    assert got == ("blocked", 4, None)
    assert (run.code, run.last) == (3, LEFT + WAYS), run


def test_a_project_with_two_rounds_gets_no_round_for_money(sb):
    to_last(sb, budget=2)
    _, got = after(sb, nine(blocking=[MONEY]))
    assert got == ("blocked", 2, None)


def test_round_4_adds_one_round_for_money_after_a_resume_too(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 2\n")
    play(sb, *[nine(on("security"))] * 2)
    assert sb.run("resume", "--rounds", "2", "--note", "go on").code == 0
    run, got = after(sb, nine(on("security")), nine(blocking=[MONEY]))
    assert run.code == 1 and MORE_MONEY in run.lines, run
    assert got == ("open", 5, EXTRA_MONEY)


def test_the_token_budget_ends_an_extra_round(sb):
    to_last(sb)
    st = sb.state()
    st["token_budget"]["limit"] = 250_000
    sb.put_state(st)
    run, got = after(sb, nine(blocking=[MONEY]))
    assert got == ("spent", 5, EXTRA_MONEY)
    assert run.code == 3 and run.last.endswith(f"resume --tokens N, {TAKE_IT}."), run


def test_an_extra_round_for_t3_past_the_tokens_says_t3_has_not_read(sb):
    to_last(sb)
    st = sb.state()
    st["token_budget"]["limit"] = 250_000
    sb.put_state(st)
    run, got = after(sb, nine(item("I5"), risk="H"))
    assert got == ("spent", 5, EXTRA_T3)
    for line in [run.last, *closing(sb)]:
        assert f"would pass it; {T3_WAITS}. Next: " in line, line
        assert line.endswith(f"resume --tokens N, {TAKE_IT}."), line
    assert json.loads(sb.run("status", "--json").out)["t3_left"] is True
    needs_a_yes(sb, f"the token budget is reached; {T3_WAITS}")


def test_a_loop_judged_to_10_goes_on_past_round_5(sb):
    sb.on_base("CLAUDE.md", "Judge to 10: `app.py`\n")
    to_last(sb)
    for n in (5, 6):
        run, got = after(sb, result(n + 2, blocking=[MONEY]))
        assert got == ("open", n, None), run
    assert "One more round" not in run.out


def test_a_build_that_touches_a_path_judged_to_10_in_its_last_round_goes_on(sb):
    sb.on_base("CLAUDE.md", "Judge to 10: `secret.py`\n")
    to_last(sb, budget=2)
    sb.write("secret.py", "x = 1\n")
    sb.commit("feat: secret")
    run, got = after(sb, nine(item("I1")))
    assert got == ("open", 3, None), run
    assert "Stopped early" not in run.out


HELD = "# Plan\n\nstep one\n\n## Left out\n\n- the export page\n"


@pytest.mark.parametrize("budget, code", [(1, 3), (2, 0)])
def test_a_plan_held_for_its_numbers_and_changed(sb, budget, code):
    sb.on_base("CLAUDE.md", f"Judge rounds: {budget}\n")
    sb.start_plan(plan=HELD)
    run = sb.judge({"general": 10}, *PLAN)
    assert run.code == 1 and sb.state(*PLAN)["budget"] == budget, run
    assert f"Outcome: open, round 1 of {budget}" in sb.run("status").out
    (sb.loopdir(*PLAN) / "plan.md").write_text(HELD + "- and the import page\n")
    run = sb.run("brief")
    assert run.code == code, run
    if code:
        last = (
            "STOP: plan.md changed since round 1 and no round is left. "
            f"{ABOUT_THEM}resume --rounds 1 {NOTE} to judge the change, {TAKE_NOTE}."
        )
        assert [run.last, *closing(sb)] == [last] * 4
        assert sb.run("resume", "--rounds", "1", "--note", "judge it").code == 0
        assert sb.run("brief").code == 0
    assert sb.state(*PLAN)["pending"]["round"] == 2


# accept -----------------------------------------------------------------------


def test_accept_with_a_serious_item_needs_the_users_yes(sb):
    play(sb, nine(on("money", label="nit"), item("I2")))
    before = sb.state()
    run = sb.run("accept", "--note", "ship it")
    assert run.code == 3 and "--user-ok" in run.last, run
    assert "[general I1, money]" in run.out and "I2" not in run.out
    assert sb.state() == before
    run = sb.run("accept", "--note", "ship it", "--user-ok")
    assert run.code == 0, run
    assert "2 items left (0 blocking). Next:" in run.last, run
    st = sb.state()
    took = {"general:I1": {"kind": "improvement", "about": "money"}}
    assert (st["outcome"], st["accepted_open"]) == ("accepted", took)
    for command in ("status", "leftovers"):
        assert "[general I1, money, accepted]" in sb.run(command).out


def test_accept_with_a_blocking_item_needs_the_users_yes(sb):
    play(sb, nine(blocking=[item("B1")]))
    assert sb.run("accept", "--note", "x").code == 3
    assert sb.run("accept", "--note", "x", "--user-ok").code == 0


def test_accept_before_t3_has_read_needs_the_users_yes(sb):
    run = play(sb, result(10, risk="H"))
    assert run.code == 1 and sb.state()["outcome"] == "open", run
    needs_a_yes(sb, T3_WAITS)


def test_accept_of_a_loop_out_of_tokens_needs_the_users_yes(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: no-serious\n")
    play(sb, nine(item("I1")))
    st = sb.state()
    st["token_budget"]["limit"] = 100_000
    sb.put_state(st)
    sb.change("app.py", 9, tag="r2")
    run = sb.run("brief")
    assert run.last.endswith(f"would pass it. {SPEND_MORE}{TAKE_IT}."), run
    assert json.loads(sb.run("status", "--json").out)["t3_left"] is False
    needs_a_yes(sb, "the token budget is reached")


def test_accept_after_t3_has_read_needs_no_yes(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: no-serious\n")
    play(sb, nine(item("I1"), risk="H"))
    sb.change("app.py", 9, tag="r2")
    run = sb.judge({"general": nine(item("I2")), "strongest": 10})
    assert run.code == 1 and sb.state()["outcome"] == "open", run
    assert sb.run("accept", "--note", "x").code == 0


@pytest.mark.parametrize("risk", ["L", "H"])
def test_an_old_loop_accepts_without_the_users_yes(sb, risk):
    sb.old_loop = True
    play(sb, nine(blocking=[item("B1")], risk=risk))
    assert sb.run("accept", "--note", "x").code == 0
    assert "accepted_open" not in sb.state()


@pytest.mark.parametrize(
    "again, waits",
    [
        ({"improvements": [on("money")]}, False),
        ({"improvements": [item("I1")]}, False),
        ({"improvements": [on("security")]}, True),
        ({"blocking": [on("money")]}, True),
    ],
)
def test_how_long_an_acceptance_holds(sb, again, waits):
    play(sb, nine(on("money")))
    took = {"general:I1": {"kind": "improvement", "about": "money"}}
    sb.set_state(accepted_open=took)
    run = play(sb, result(9, **again), start=False)
    st = sb.state()
    assert (loop.serious_open(st) == ["general:I1"]) is waits, run
    assert st["rounds"][-1]["serious"] == ["general:I1"]
    assert (st["outcome"] == "open") is waits


def test_a_closed_item_takes_its_acceptance_along(sb):
    play(sb, nine(on("money")))
    took = {"general:I1": {"kind": "improvement", "about": "money"}}
    sb.set_state(accepted_open=took)
    play(sb, nine(on("security", "S1")), start=False)
    assert sb.state()["accepted_open"] == {}
    play(sb, nine(on("money")), start=False)
    assert loop.serious_open(sb.state()) == ["general:I1"]


# A loop the kit before this field wrote ---------------------------------------


def test_a_loop_an_older_kit_briefed_goes_on_as_before(tmp_path, monkeypatch, capsys):
    """old_loop.json: a round of two judges, briefed and with one answer saved, and
    what that kit printed from there on."""
    for who in ("AUTHOR", "COMMITTER"):  # the commits of the record
        monkeypatch.setenv(f"GIT_{who}_DATE", "2026-01-01T00:00:00Z")
    sb = Sandbox(tmp_path, monkeypatch, capsys)
    old = json.loads((HERE / "old_loop.json").read_text())

    def said(lines):
        text = "\n".join(lines) + "\n"
        return text.replace("{root}", str(sb.root)).replace("{kit}", str(HERE.parent))

    sb.on_base("CLAUDE.md", "Judges: correctness, tests\n")
    sb.git("merge", "-q", "--ff-only", "main")
    sb.change("app.py", 5)
    for rel, text in old["files"].items():
        sb.write(f"docs/loops/feat-1-x/build/{rel}", text)
    assert sb.state()["pending"]["commit"] == sb.head()
    first = Run(0, said(old["briefs"][0]))
    assert brief_of(sb.run("brief"), "tests", 1) == brief_of(first, "tests", 1)
    sb.answer("tests", without_about(result(10)))
    assert sb.run("save", "tests").code == 0
    run = sb.run("round")
    assert (run.code, run.out) == (1, said(old["round"]))
    sb.change("app.py", 7)
    assert sb.run("brief").out == said(old["briefs"][1])
    run = sb.run("accept", "--note", "enough")
    assert (run.code, run.out) == (0, said(old["accept"]))
    assert sb.state()["schema"] == 1


# What start says --------------------------------------------------------------


ONE_MORE = "; one more round may follow ("
T3_ONLY = (
    "the strongest judge (T3) first called in the last round), not in this estimate"
)


def cost(run):
    return next(line for line in run.lines if line.startswith("Expected cost: "))


def test_start_names_the_two_reasons_for_one_more_round(sb):
    tail = f"{ONE_MORE}a blocking money item, or {T3_ONLY}"
    assert cost(sb.start_build()).endswith(tail)
    assert cost(sb.start_plan()).endswith(tail)


@pytest.mark.parametrize("flag", [(), ("--full-final",)])
@pytest.mark.parametrize(
    "final", ["", "Final round: full\n", "Judge rules off: combined-final\n"]
)
def test_two_rounds_have_no_full_final_read(sb, final, flag):
    sb.on_base("CLAUDE.md", f"Judge rounds: 2\n{final}")
    run = sb.start_build("--panel", "full", *flag)
    assert cost(run) == (
        "Expected cost: 6 judge runs in round 1, 3 in each round after it; at most 2 "
        f"rounds, one fix pass between rounds{ONE_MORE}{T3_ONLY}"
    )
    assert run.out.count("a full final round needs at least 3 rounds") == bool(
        final or flag
    )
    line = next(x for x in run.lines if x.startswith("Panel by round: "))
    assert line.startswith(f"Panel by round: round 1 full ({FULL}); every round")


def test_a_full_final_read_is_the_last_of_the_rounds(sb):
    run = full_loop(sb)
    text = "6 judge runs in round 1 and in the final round, 3 in each round between; "
    assert text + "at most 4 rounds, one fix pass" in cost(run), run
    assert "and the final round, from" not in run.out
    rounds = loop.plan_rounds(loop.FULL_PANEL, 4, "last")
    assert [len(judges) for judges, _ in rounds] == [6, 3, 3, 6]
    assert [len(j) for j, _ in loop.plan_rounds(loop.FULL_PANEL, 2, "last")] == [6, 3]


def test_a_loop_judged_to_10_still_counts_its_final_round(sb):
    run = full_loop(sb, "Judge to 10: `app.py`")
    assert "at most 4 rounds and one final round after them" in cost(run), run
    assert "for at most 4 rounds and the final round, from" in run.out
    assert ONE_MORE not in run.out


# The texts --------------------------------------------------------------------

REPO = HERE.parents[3]
REASONS = (  # for a fifth round
    r"blocking (money item|item about money) (left|is open) after round 4",
    r"(strongest judge|T3) (is )?(first called|called for the first time) in the last "
    r"round",
)
POINTS = (
    r"\bfour\b",
    "no blocking item and no item about correctness, security or money",
    "one extra round",
    "never both",
    "waits for the user",
    *REASONS,
)
TEXTS = (
    "claude/CLAUDE.md.template",
    "claude/skills/judge-loop/references/last-round.md",
    "docs-source/components.md",
)


def text_of(rel):
    if not (REPO / "claude" / "CLAUDE.md.template").is_file():
        pytest.skip("not running from the repository")
    return " ".join((REPO / rel).read_text(encoding="utf-8").split())


@pytest.mark.parametrize("rel", TEXTS)
def test_the_texts_name_the_four_rounds_and_how_they_end(rel):
    text = text_of(rel)
    for words in POINTS:
        assert re.search(words, text), words


def test_the_skill_names_the_two_reasons_for_a_fifth_round():
    text = text_of("claude/skills/judge-loop/SKILL.md")
    for words in ("is four rounds", *REASONS, r"`references/last-round\.md`"):
        assert re.search(words, text), words


def test_each_case_of_a_blocked_loop_has_at_most_four_options():
    text = text_of("claude/skills/judge-loop/references/last-round.md")
    assert "**Go on** (only after an early stop, with rounds left)" in text
    assert "**More rounds** (only when no round is left)" in text


def test_the_texts_name_what_an_item_is_about():
    for rel in ("docs-source/components.md", "claude/skills/judge-loop/SKILL.md"):
        assert "`about`" in text_of(rel), rel
    for path in sorted((HERE.parent / "roles").glob("*.md")):
        if path.stem in loop.ALL_ROLES:
            text = " ".join(path.read_text(encoding="utf-8").split())
            assert 'When the brief asks for `"about"`' in text, path.name


def test_no_text_still_names_the_old_rounds():
    text_of(TEXTS[0])
    docs = [REPO / "README.md", REPO / "CLAUDE.md", REPO / TEXTS[0]]
    for folder in ("docs-source", "claude/skills", "claude/agents"):
        docs += sorted((REPO / folder).rglob("*.md"))
    old = ("three rounds by default", "3 rounds, or 5", "at most three judge rounds")
    for path in docs:
        if path.name == "upgrading.md":
            continue
        text = " ".join(path.read_text(encoding="utf-8").split())
        for words in old:
            assert words not in text, f"{path}: {words}"


@pytest.mark.parametrize("off", ["", "no-serious", "no-serious, all-nits"])
def test_a_partial_read_gets_a_full_brief_before_an_early_stop(sb, off):
    if off:
        sb.on_base("CLAUDE.md", f"Judge rules off: {off}\n")
    nit = item("I1", label="nit")
    answers = [nine(nit)] if "all-nits" in off else []
    run = play(sb, *answers, nine(nit, read="part", unread="app.py"))
    assert (run.code, sb.state()["outcome"]) == (1, "open"), run
    sb.write("README.md", "# words\n")
    sb.commit("docs: words")
    assert sb.run("brief").code == 0
    assert sb.state()["pending"]["modes"]["general"] == "full"


@pytest.mark.parametrize("budget, code, outcome", [(4, 1, "open"), (2, 3, "blocked")])
def test_a_partial_read_cannot_close_a_serious_item(sb, budget, code, outcome):
    cap(sb, budget)
    run = play(
        sb,
        nine(on("security"), item("I2")),
        nine(item("I3"), read="part", unread="app.py"),
        start=False,
    )
    st = sb.state()
    assert (run.code, st["outcome"]) == (code, outcome), run
    assert loop.serious_open(st) == ["general:I1"]
    assert not st["items"]["general:I2"]["open"]
    assert "Stopped early" not in run.out


def test_a_partial_read_in_an_old_loop_still_closes_omitted_items(sb):
    sb.old_loop = True
    run = play(
        sb,
        nine(blocking=[item("B1")]),
        nine(item("I1", label="nit"), read="part", unread="app.py"),
    )
    assert run.code == 0 and not sb.state()["items"]["general:B1"]["open"], run


@pytest.mark.parametrize("decision", ["open", "settled", "accepted"])
def test_skipping_abandoned_docs_needs_a_yes_only_for_open_serious_items(sb, decision):
    sb.start_build(rel="guide.md")
    sb.set_state(budget=1)
    assert sb.judge({"general": nine(on("security"))}).code == 3
    if decision == "accepted":
        sb.set_state(
            accepted_open={"general:I1": {"kind": "improvement", "about": "security"}}
        )
    elif decision == "settled":
        args = ("settle", "general", "I1", "--done", "--note", "ok", "--user-ok")
        assert sb.run(*args).code == 0
    sb.filed()
    sb.published("#99")
    assert sb.run("abandon", "--note", "stop").code == 0
    before = sb.state()
    run = sb.run("skip", "--reason", "docs")
    if decision == "open":
        assert run.code == 3 and "--user-ok" in run.last, run
        assert "[general I1, security]" in run.out
        assert sb.state() == before
        run = sb.run("skip", "--reason", "docs", "--user-ok")
    assert run.code == 0 and sb.state()["outcome"] == "skip", run


def test_accept_names_all_reasons_to_ask(sb):
    to_last(sb)
    st = sb.state()
    st["token_budget"]["limit"] = 250_000
    sb.put_state(st)
    after(sb, nine(on("money"), risk="H"))
    assert sb.state()["outcome"] == "spent"
    run = sb.run("accept", "--note", "ok")
    assert run.code == 3 and f"1 item that is blocking or {WORDS}" in run.last
    assert f"the token budget is reached; {T3_WAITS}" in run.last


def test_a_blocked_loop_names_the_owner_before_the_next_step(sb):
    sb.on_base("CLAUDE.md", "Owner decides: money\n")
    cap(sb, 1)
    play(sb, nine(on("money", owner_kind="money")), start=False)
    owner = (
        "Waits for the owner: [general I1] (money), a kind the Owner decides: "
        "line names; the pull request stays open. Next:"
    )
    assert sb.run("status").last == LEFT.replace("Next:", owner) + WAYS


@pytest.mark.parametrize("choice", [0, 1, 2])
def test_the_commands_offered_after_the_last_round_work(sb, choice):
    cap(sb, 1)
    run = play(sb, nine(on("money"), on("security", "I2")), start=False)
    words = f"2 items that are blocking or {WORDS}"
    assert f"{words} are left" in run.last
    assert words in sb.run("accept", "--note", "ok").last
    sb.filed()
    sb.published("#99")
    ways = run.last.split("then loop.py ")[1].rstrip(".")
    command = re.split(", | or ", ways)[choice]
    args = shlex.split(command.replace(" N ", " 1 ").replace("...", "go ahead"))
    assert sb.run(*args).code == 0


def test_blocking_counts_and_close_agree_on_number(sb):
    run = play(sb, nine(blocking=[item("B1")]))
    assert "(1 serious item, blocking)" in run.last
    play(sb, nine(on("money"), blocking=[item("B1")]), start=False)
    assert (
        "2 items stay open (2 serious, 1 of them blocking)"
        in sb.run("close", "--from", "1").last
    )


def test_a_money_blocker_omitted_by_a_partial_read_waits_at_the_limit(sb):
    run = play(
        sb,
        result(6, blocking=[MONEY]),
        result(7, blocking=[MONEY]),
        result(8, blocking=[MONEY]),
        nine(item("I2"), read="part", unread="app.py"),
    )
    assert run.code == 3 and sb.state()["outcome"] == "blocked", run
    assert "extra" not in sb.state()
