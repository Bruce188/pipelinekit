"""Tests of loop.py: the plan usage before a judge wave, the usage guard, the
wait until the reset, and the skill text about resuming a dead agent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from loop_fixtures import ends, loop, scored
from test_loop_stack import ROLE, ROOT, nine_on, start_stack, tens
from test_loop_sweep import MARK, start_swept

# These loops go on by the rules of schema 1; test_loop_serious.py has the new ones.
OLD_LOOP = True

SKILL = Path(__file__).resolve().parent.parent / "SKILL.md"
USAGE = ("--usage-left", "--usage-reset")
RESET = "2099-01-01 18:00 UTC"
AGAIN = (
    f"Next: go on with other work; after {RESET}, read the plan usage again, "
    "then loop.py brief --usage-left N --usage-reset <time>."
)
UNCHECKED = (
    "Usage: not checked; read the plan usage before each wave and add "
    "--usage-left N --usage-reset <time> to brief"
)


def usage(left, reset="2099-01-01T18:00Z"):
    return ("--usage-left", left, "--usage-reset", reset)


def judged(sb, tokens=100_000):
    """A one-judge build with round 1 judged at 9 on these tokens, its item
    answered, so the next brief starts round 2."""
    sb.start_build()
    assert sb.run("brief").code == 0
    sb.answer("general", scored(9))
    assert sb.run("save", "general", "--tokens", str(tokens)).code == 0
    assert sb.run("round").code == 1
    row = "- r1 [general I1] answered: the evidence\n"
    (sb.loopdir() / "changes.md").write_text(row)


# The amounts -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [("0", 0), ("120k", 120_000), ("2.5M", 2_500_000), ("3000000", 3_000_000)],
)
def test_the_usage_left_is_an_amount_of_weighted_tokens(text, value):
    assert loop.usage_amount(text) == value


@pytest.mark.parametrize("text", ["lots", "1.5", "-1", "", "2000M"])
def test_a_usage_left_that_is_no_amount_is_refused(text):
    with pytest.raises(loop.Exit) as err:
        loop.usage_amount(text)
    assert err.value.code == 2
    assert err.value.line.startswith("Refused: --usage-left ")


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("2099-01-01T18:00Z", RESET),
        ("2099-01-01T19:00+01:00", RESET),
        ("2099-01-01 13:00-05:00", RESET),
    ],
)
def test_the_reset_is_an_iso_time_kept_in_utc(text, shown):
    assert loop.reset_time(text) == shown


@pytest.mark.parametrize("text", ["18:00 UTC", "2099-01-01T18:00", "tomorrow"])
def test_a_reset_without_its_zone_is_refused(text):
    with pytest.raises(loop.Exit) as err:
        loop.reset_time(text)
    assert err.value.code == 2
    assert err.value.line.startswith(
        f"Refused: --usage-reset {loop.shown_value(text)} is not an ISO "
    )


def test_a_reset_in_the_past_is_refused(sb):
    judged(sb)
    run = sb.run("brief", *usage("1M", "2000-01-01T00:00Z"))
    ends(
        run,
        2,
        "Refused: --usage-reset 2000-01-01 00:00 UTC has passed.",
        "Next: read the plan usage again, then loop.py brief --usage-left N "
        "--usage-reset <time>.",
    )
    assert sb.state()["pending"] == {}


def test_the_usage_guard_keeps_a_quarter_more():
    assert loop.guarded(100_000) == 125_000
    assert loop.guarded(0) == 0
    assert loop.guarded(3) == 4


# The last comparable round -----------------------------------------------------


def full_state():
    roles = list(loop.FULL_PANEL)
    combined = list(loop.COMBINED)
    return {
        "panel": roles,
        "panel_reason": "size",
        "pending": {},
        "final": False,
        "token_budget": {"limit": 2_500_000, "input": 1_000},
        "rounds": [
            {
                "n": 1,
                "panel": "full",
                "scores": dict.fromkeys(roles, 9),
                "tokens": dict.fromkeys(roles, 100_000),
            },
            {
                "n": 2,
                "panel": "combined",
                "scores": dict.fromkeys(combined, 9),
                "tokens": dict.fromkeys(combined, 50_000),
            },
            {
                "n": 3,
                "panel": "combined",
                "scores": dict.fromkeys(combined, 9),
                "tokens": dict.fromkeys(combined, 40_000),
            },
        ],
    }


def test_the_last_round_of_the_same_panel_is_compared():
    st = full_state()
    roles, combined = list(loop.FULL_PANEL), list(loop.COMBINED)
    assert loop.comparable_round(st, "full")["n"] == 1
    assert loop.comparable_round(st, "combined")["n"] == 3
    assert loop.comparable_round(st, "single") is None
    assert loop.wave_need(st, "combined", combined) == (
        120_000,
        "round 3, the last of the combined panel",
    )
    assert loop.wave_need(st, "full", roles)[0] == 600_000
    # The judges of a wave that are left to start, not the whole panel.
    assert loop.wave_need(st, "full", roles[:2])[0] == 200_000
    assert loop.wave_need(st, "full", []) == (0, "no judge to start")


def test_a_whole_read_is_held_against_the_last_whole_read():
    st = full_state()
    roles = list(loop.FULL_PANEL)
    st["rounds"][0]["modes"] = dict.fromkeys(roles, "full")
    st["rounds"].append(
        {
            "n": 4,
            "panel": "full",
            "scores": dict.fromkeys(roles, 9),
            "tokens": dict.fromkeys(roles, 10_000),
            "modes": dict.fromkeys(roles, "changes"),
        }
    )
    assert loop.wave_need(st, "full", roles) == (
        60_000,
        "round 4, the last of the full panel",
    )
    whole = dict.fromkeys(roles, "full")
    want = (600_000, "round 1, the last whole read of the full panel")
    assert loop.wave_need(st, "full", roles, whole) == want
    st["final"] = True  # the final round reads everything once
    assert loop.wave_need(st, "full", roles, whole) == want
    # A whole read never counts below its estimate.
    st["token_budget"]["input"] = 400_000
    need, source = loop.wave_need(st, "full", roles, whole)
    assert need == loop.round_cost(roles, 400_000, True) > 600_000
    assert source == "the estimate of a whole read, above round 1"


def test_a_judge_saved_without_tokens_counts_at_its_estimate():
    st = full_state()
    st["rounds"][2]["tokens"] = {}
    each = loop.run_cost(1_000, combined=True, first=False)
    assert loop.wave_need(st, "combined", list(loop.COMBINED))[0] == 3 * each


def test_without_a_round_of_that_panel_the_estimate_is_used():
    st = full_state()
    st["rounds"] = []
    roles = list(loop.FULL_PANEL)
    need, source = loop.wave_need(st, "full", roles)
    assert need == loop.round_cost(roles, 1_000, True)
    assert source == "the estimate, no round of this panel yet"


# Before a wave -----------------------------------------------------------------


def test_a_wave_that_fits_under_the_guard_is_briefed(sb):
    judged(sb)
    run = sb.run("brief", *usage("125k"))
    assert run.code == 0, run
    assert (
        "Usage: the wave needs about 100k (round 1, the last of the single panel), "
        "125k with the usage guard; 125k left until 2099-01-01 18:00 UTC"
    ) in run.lines
    assert "waiting" not in sb.state()
    assert sb.pending() == 2


def test_a_wave_that_does_not_fit_waits_until_the_reset(sb):
    judged(sb)
    run = sb.run("brief", *usage("120k"))
    ends(
        run,
        3,
        "STOP: the plan usage left (120k) does not cover this wave (125k with the "
        f"usage guard); the loop waits until {RESET} and no judge starts.",
        AGAIN,
    )
    assert not any(line.startswith("----- brief") for line in run.lines), run
    assert not any(line.startswith("Start: ") for line in run.lines), run
    st = sb.state()
    assert st["pending"] == {}
    assert st["outcome"] == "open"
    assert st["waiting"]["until"] == RESET
    assert st["waiting"]["note"] == "the plan usage: 120k left, the wave needs 125k"
    status = sb.run("status")
    assert any(
        line.startswith("Waiting since ")
        and line.endswith(
            f" until {RESET}: the plan usage: 120k left, the wave needs 125k"
        )
        for line in status.lines
    ), status
    assert status.last.endswith(AGAIN[len("Next: ") :]), status
    data = json.loads(sb.run("status", "--json").out)
    assert data["waiting"]["until"] == RESET
    assert data["next"] == AGAIN[len("Next: ") :]


def test_a_waiting_loop_needs_the_usage_read_again(sb):
    judged(sb)
    assert sb.run("brief", *usage("10k")).code == 3
    run = sb.run("brief")
    ends(
        run,
        2,
        f"Refused: the loop waits for the plan usage to reset ({RESET}).",
        "Next: read the plan usage again, then loop.py brief --usage-left N "
        "--usage-reset <time>; or loop.py resume --note <summary> when the user "
        "says to go on.",
    )
    assert sb.state()["waiting"]["until"] == RESET
    run = sb.run("brief", *usage("1M", "2099-01-02T09:00+01:00"))
    assert run.code == 0, run
    assert "waiting" not in sb.state()


def test_resume_lifts_the_wait(sb):
    judged(sb)
    assert sb.run("brief", *usage("10k")).code == 3
    run = sb.run("resume", "--note", "the user says go on")
    ends(run, 0, "Open: the wait is lifted. Next: ")
    st = sb.state()
    assert "waiting" not in st
    assert st["notes"][-1] == {
        "round": 1,
        "action": "resume",
        "text": "the user says go on",
    }
    assert sb.run("brief").code == 0


def test_a_stopped_brief_keeps_the_agents_and_the_fix_tokens(sb):
    judged(sb)
    run = sb.run(
        "brief", "--agents", "fallback", "--fix-tokens", "30000", *usage("10k")
    )
    assert run.code == 3, run
    assert run.lines.index("Agents: fallback") < len(run.lines) - 1, run
    st = sb.state()
    assert st["agents"] == "fallback"
    assert st["notes"][-1]["action"] == "agents"
    assert st["waiting"]["fix_tokens"] == 30000
    run = sb.run("brief", *usage("1M"))
    assert run.code == 0, run
    assert sb.state()["pending"]["fix_tokens"] == 30000


def test_resume_names_the_fix_tokens_a_wait_held(sb):
    judged(sb)
    assert sb.run("brief", "--fix-tokens", "30000", *usage("10k")).code == 3
    run = sb.run("resume", "--note", "go on")
    assert run.last.startswith(
        "Open: the wait is lifted (give the next brief --fix-tokens 30000). Next: "
    ), run


def test_a_stopped_brief_of_a_kept_round_keeps_its_fix_tokens(sb):
    judged(sb)
    assert sb.run("brief").code == 0
    run = sb.run("brief", "--fix-tokens", "30000", *usage("0"))
    assert run.code == 3, run
    st = sb.state()
    assert st["pending"]["fix_tokens"] == 30000
    assert st["waiting"]["until"] == RESET


MISSING = (
    "write the answer of each missing judge to its answer file, loop.py save "
    "<role>; resume a judge that died by its agent id; "
)


def test_a_waiting_round_with_judges_missing_says_to_save_them_first(sb):
    judged(sb)
    assert sb.run("brief").code == 0
    assert sb.run("brief", *usage("0")).code == 3
    want = (
        f"{MISSING}after {RESET}, read the plan usage again, then loop.py brief "
        "--usage-left N --usage-reset <time> for the judges that never started."
    )
    run = sb.run("status")
    assert run.last.endswith(f"Next: {want}"), run
    assert json.loads(sb.run("status", "--json").out)["next"] == want
    run = sb.run("resume", "--note", "the user says go on")
    ends(
        run,
        0,
        f"Open: the wait is lifted. Next: {MISSING}loop.py brief prints the briefs "
        "of the judges that never started.",
    )


def test_a_kept_round_resumes_a_dead_judge_by_its_agent_id(sb):
    judged(sb)
    assert sb.run("brief").code == 0
    run = sb.run("brief")
    assert run.code == 0, run
    assert UNCHECKED in run.lines, run
    assert run.last.endswith(
        "Next: resume a judge that died by its agent id; start only the judges "
        "that never started, write each answer to its answer file, loop.py save "
        "<role>."
    ), run


def test_resume_of_a_wait_takes_only_a_note(sb):
    judged(sb)
    assert sb.run("brief", *usage("10k")).code == 3
    run = sb.run("resume", "--note", "x", "--rounds", "2")
    ends(run, 2, "Refused: a waiting loop takes resume with --note alone.")
    assert sb.state()["waiting"]


def test_resume_of_an_open_loop_that_does_not_wait_is_refused(sb):
    judged(sb)
    run = sb.run("resume", "--note", "x")
    ends(run, 2, "Refused: the loop is open; resume does not apply.")


@pytest.mark.parametrize("flag", USAGE)
def test_the_usage_flags_go_together(sb, flag):
    judged(sb)
    value = "1M" if flag == "--usage-left" else "18:00 UTC"
    run = sb.run("brief", flag, value)
    ends(
        run,
        2,
        "Refused: --usage-left and --usage-reset go together.",
        "Next: the same command with both, read from the plan usage.",
    )
    assert sb.state()["pending"] == {}


def test_an_empty_reset_is_refused(sb):
    judged(sb)
    run = sb.run("brief", *usage("1M", " "))
    ends(run, 2, "Refused: --usage-reset is empty.")


def test_a_brief_without_the_usage_is_not_checked(sb):
    judged(sb)
    run = sb.run("brief")
    assert run.code == 0, run
    starts = [k for k, line in enumerate(run.lines) if line.startswith("Start: ")]
    assert run.lines.index(UNCHECKED) == starts[0] - 1, run
    assert not any(line.startswith("Usage: the wave") for line in run.lines), run


def test_round_one_is_held_against_its_estimate(sb):
    sb.start_build()
    need = loop.round_cost(["general"], sb.state()["token_budget"]["input"], True)
    want = loop.guarded(need)
    run = sb.run("brief", *usage(str(want - 1)))
    assert run.code == 3, run
    assert sb.state()["pending"] == {}
    assert sb.run("brief", *usage(str(want))).code == 0


def test_a_sweep_is_checked_against_the_plan_usage(sb):
    start_swept(sb)
    run = sb.run("brief")
    assert run.lines.index(UNCHECKED) < run.lines.index(MARK), run
    run = sb.run("brief", *usage("0"))
    assert run.code == 3, run
    assert run.last.startswith("STOP: the plan usage left (0) does not cover"), run
    assert "and no sweep starts. Next: " in run.last, run
    assert MARK not in run.lines
    assert sb.state()["waiting"]["until"] == RESET
    run = sb.run("brief", *usage("1000M"))
    assert run.code == 0 and MARK in run.lines, run
    assert any(line.startswith("Usage: the wave needs") for line in run.lines)
    assert "waiting" not in sb.state()


def test_a_stack_waits_before_it_writes_its_map(sb):
    start_stack(sb)
    sb.judge(tens(**{ROLE: nine_on(21)}))
    sb.git("checkout", "-q", "feat/11-a")
    sb.write("a.py", "fixed\n")
    sb.commit("fix: a")
    sb.git("checkout", "-q", "feat/12-b")
    sb.git("merge", "-q", "--no-edit", "feat/11-a")
    stack_md = sb.root / ROOT / "stack.md"
    before = stack_md.read_text()
    run = sb.run("brief", *usage("0"))
    assert run.code == 3, run
    assert stack_md.read_text() == before
    assert "changes since round 1" not in before
    assert sb.state()["pending"] == {}
    assert sb.run("status").last.endswith(AGAIN[len("Next: ") :])
    run = sb.run("brief", *usage("1000M"))
    assert run.code == 0, run
    assert "### #21, changes since round 1" in stack_md.read_text()


# Only between waves ------------------------------------------------------------


def test_a_wave_already_started_is_not_stopped(sb):
    """A brief again with every judge saved starts no judge: nothing to stop."""
    sb.start_build()
    assert sb.run("brief").code == 0
    sb.answer("general", scored(9))
    assert sb.run("save", "general").code == 0
    run = sb.run("brief", *usage("0"))
    assert run.code == 0, run
    assert "waiting" not in sb.state()


def test_a_judge_running_when_the_loop_starts_to_wait_is_still_saved(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    # The judge runs; a brief again counts only that judge, which is missing.
    assert sb.run("brief", *usage("0")).code == 3
    assert sb.state()["waiting"]
    sb.answer("general", scored(9))
    assert sb.run("save", "general", "--tokens", "50000").code == 0
    assert sb.run("round").code == 1
    assert sb.rounds() == 1


def test_a_plain_wait_is_lifted_by_the_next_brief_as_before(sb):
    sb.start_build()
    assert sb.run("wait", "--note", "the model limit").code == 0
    assert sb.run("brief").code == 0
    assert "waiting" not in sb.state()


def test_a_damaged_until_is_a_damaged_state(sb):
    sb.start_build()
    sb.set_state(waiting={"since": "x", "note": "y", "until": 5})
    run = sb.run("status")
    assert run.code == 2 and "state.json" in run.last, run


def test_damaged_fix_tokens_in_a_wait_are_a_damaged_state(sb):
    sb.start_build()
    sb.set_state(waiting={"since": "x", "note": "y", "fix_tokens": "many"})
    run = sb.run("status")
    assert run.code == 2 and "state.json" in run.last, run


# The skill ---------------------------------------------------------------------


def flat(text):
    return " ".join(text.split())


def test_the_skill_says_how_the_usage_is_checked_before_a_wave():
    text = flat(SKILL.read_text(encoding="utf-8"))
    for words in (
        "`--usage-left N --usage-reset <time>`",
        "the usage guard",
        "the last round of the same panel",
        "waiting until the reset",
        "no judge starts",
        "only between waves",
    ):
        assert words in text, words


def test_the_skill_resumes_a_dead_agent_by_its_id():
    text = flat(SKILL.read_text(encoding="utf-8"))
    assert (
        "An agent that died on a usage limit or an auth error is resumed by its "
        "agent id (a workflow by its run id), not started again from its prompt"
    ) in text
