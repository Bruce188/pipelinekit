"""Tests of loop.py: the token budget of a loop, its estimate, the round cap
set from it, the stop at the budget, the question before a re-judge, and the
docs that describe them."""

from __future__ import annotations

import json

import pytest
from loop_fixtures import HERE, loop, scored

REPO = HERE.parents[3]
GENERAL = ["general"]

# The estimate -----------------------------------------------------------------


def test_weighted_tokens():
    assert loop.weighted(1000, 2000, 10_000) == 8000
    assert loop.weighted(0, 0, 0) == 0


def test_a_run_grows_with_its_input_and_its_roles():
    small = loop.run_cost(1_000)
    assert loop.run_cost(10_000) > small
    assert loop.run_cost(1_000, combined=True) > small
    assert loop.run_cost(1_000, first=False) < small


def test_only_the_surrounding_read_is_capped():
    cap = loop.MAX_SURROUNDING_TOKENS
    assert loop.run_cost(cap + 1000) - loop.run_cost(cap) == 2000


def test_the_estimate_counts_judges_and_rounds():
    one = loop.run_cost(1_000)
    later = loop.run_cost(1_000, first=False)
    assert loop.estimate(GENERAL, 1, 1_000) == one
    assert loop.estimate(GENERAL, 3, 1_000) == one + 2 * later
    two = loop.estimate(["correctness", "tests"], 3, 1_000)
    assert two == 2 * loop.estimate(GENERAL, 3, 1_000)


def test_a_full_panel_estimate_has_combined_rounds_and_a_final_round():
    full = list(loop.FULL_PANEL)
    first = 6 * loop.run_cost(1_000)
    middle = 3 * loop.run_cost(1_000, combined=True, first=False)
    assert loop.estimate(full, 1, 1_000) == first
    assert loop.estimate(full, 3, 1_000) == first + 2 * middle
    assert loop.estimate(full, 3, 1_000, full_final=True) == first + 2 * middle + first


def test_the_round_cap_fits_the_estimate_in_the_budget():
    limit = loop.estimate(GENERAL, 3, 1_000)
    assert loop.round_cap(GENERAL, 5, 1_000, limit) == 3
    assert loop.round_cap(GENERAL, 5, 1_000, limit - 1) == 2
    assert loop.round_cap(GENERAL, 2, 1_000, limit) == 2
    assert loop.round_cap(GENERAL, 5, 1_000, loop.run_cost(1_000) - 1) == 0


def test_the_default_budget_holds_five_rounds_of_a_usual_change():
    """A full panel on 20 kB of diff, and one judge on capped hunks."""
    full = list(loop.FULL_PANEL)
    assert loop.estimate(full, 5, 20_000 // 4) <= loop.DEFAULT_TOKEN_BUDGET
    assert loop.estimate(GENERAL, 5, loop.HUNKS_CAP // 4) <= loop.DEFAULT_TOKEN_BUDGET


AMOUNTS = [
    ("2.5M", 2_500_000),
    ("800k", 800_000),
    ("800K", 800_000),
    ("2.5m", 2_500_000),
    ("3000000", 3_000_000),
    ("10k", 10_000),
    ("1.25M", 1_250_000),
    ("1000M", 1_000_000_000),
    ("5", None),
    ("9999", None),
    ("0", None),
    ("lots", None),
    ("2.5G", None),
    ("-1M", None),
    ("1001M", None),
    ("2.5", None),
    ("1.2345M", None),
    ("", None),
]


@pytest.mark.parametrize("text, value", AMOUNTS)
def test_token_amounts(text, value):
    assert loop.parse_tokens(text) == value


def test_token_texts():
    assert loop.limit_text(2_500_000) == "2.5M"
    assert loop.limit_text(2_250_000) == "2.25M"
    assert loop.limit_text(3_000_000) == "3M"
    assert loop.limit_text(800_000) == "800k"
    assert loop.limit_text(12_345) == "12345"
    assert loop.amount_text(2_480_000) == "2.48M"
    assert loop.amount_text(1_234_567) == "1.23M"
    assert loop.amount_text(61_234) == "61k"
    assert loop.amount_text(999_600) == "1M"
    assert loop.amount_text(950) == "950"


# Start --------------------------------------------------------------------------


def estimate_line(run):
    return next(line for line in run.lines if line.startswith("Estimate: "))


def test_start_prints_the_estimate_and_the_budget(sb):
    run = sb.start_build()
    st = sb.state()
    tokens_in = st["token_budget"]["input"]
    assert st["token_budget"] == {"limit": 2_500_000, "input": tokens_in}
    assert tokens_in > 0
    assert "Token budget: 2.5M weighted tokens (the default)" in run.lines
    about = loop.amount_text(loop.estimate(GENERAL, 4, tokens_in))
    assert estimate_line(run).startswith(
        f"Estimate: about {about} weighted tokens (5 x output + fresh input + 0.1 x "
        "cache read) for at most 4 rounds, from "
    )
    assert estimate_line(run).endswith(" of input")
    assert not any(line.startswith("Round cap: ") for line in run.lines)
    assert run.lines[-2].startswith("Criteria: ")


def test_a_plan_loop_assumes_the_size_of_its_plan(sb):
    run = sb.start_plan()
    assert sb.state("plan", "p1")["token_budget"]["input"] == loop.PLAN_BYTES // 4
    assert estimate_line(run).endswith(" of input (a plan not written yet, assumed)")


def test_a_budget_line_caps_the_rounds(sb):
    sb.on_base("CLAUDE.md", "Judge budget: 200k\n")
    run = sb.start_build()
    st = sb.state()
    tokens_in = st["token_budget"]["input"]
    assert st["token_budget"]["limit"] == 200_000
    assert st["budget"] == loop.round_cap(GENERAL, 4, tokens_in, 200_000) == 3
    assert "Budget: 3 rounds" in run.lines
    assert (
        "Round cap: 3 rounds, cut from 4 so the estimate fits the token budget"
        in run.lines
    )
    assert (
        "Token budget: 200k weighted tokens (Judge budget: 200k, CLAUDE.md:1 on main)"
        in run.lines
    )
    assert "switch used: Judge budget: 200k (CLAUDE.md:1 on main)" in run.lines
    assert "for at most 3 rounds, from " in estimate_line(run)
    assert run.last.startswith(
        "Started: build loop feat-1-x, 1 judge, at most 3 rounds."
    )


def test_a_budget_that_holds_no_round_asks_first(sb):
    sb.on_base("CLAUDE.md", "Judge budget: 50k\n")
    sb.change()
    run = sb.run("start", "build")
    assert run.code == 3, run
    assert run.last == (
        "STOP: one round of this loop costs about 60k weighted tokens, more than the "
        "token budget of 50k (Judge budget: 50k, CLAUDE.md:1 on main). Next: ask the "
        "user whether to spend more (the skill's options for the token budget); with "
        "their yes, the same command with --tokens N, at least 100k."
    ), run
    assert not sb.loopdir().joinpath("state.json").exists()
    run = sb.run("start", "build", "--tokens", "200k")
    assert run.code == 0, run
    budget = "Token budget: 200k weighted tokens (--tokens, the user's answer)"
    assert budget in run.lines
    assert sb.state()["budget"] == 3


@pytest.mark.parametrize("value", ["lots", "20k"])
def test_tokens_that_hold_no_round_are_refused(sb, value):
    sb.change()
    run = sb.run("start", "build", "--tokens", value)
    assert run.code == 2, run
    assert run.last.startswith(f"Refused: --tokens {value} "), run
    assert "Next: the same command with --tokens N" in run.last
    assert not sb.loopdir().joinpath("state.json").exists()


# The stop at the budget -----------------------------------------------------------


def spend(sb, tokens):
    """Start a one-judge build and judge one round at 9 with these tokens."""
    sb.start_build()
    assert sb.run("brief").code == 0
    sb.answer("general", scored(9))
    assert sb.run("save", "general", "--tokens", str(tokens)).code == 0
    return sb.run("round")


def test_the_loop_stops_at_its_token_budget(sb):
    run = spend(sb, 2_480_000)
    assert run.code == 3, run
    assert sb.state()["outcome"] == "spent"
    assert run.lines[0].startswith("Round 1 of 4: average 9.0")
    assert "Cost so far: 2.48M of 2.5M weighted tokens (1 judge run)" in run.lines
    assert "Averages: round 1 9.0" in run.lines
    assert "Judges below 10: general 9" in run.lines
    assert any("I1" in line for line in run.lines[1:-1]), run
    assert run.last == (
        "STOP: the token budget is reached: 2.48M of 2.5M weighted tokens used, and "
        "the next round (about 60k) would pass it. Next: ask the user whether to "
        "spend more (the skill's options for the token budget); then loop.py resume "
        "--tokens N --note <summary>, accept or abandon."
    )
    assert sb.run("brief").code == 3
    assert sb.run("round").code == 3


def test_a_round_within_the_budget_goes_on(sb):
    run = spend(sb, 100_000)
    assert run.code == 1, run
    assert sb.state()["outcome"] == "open"


def test_the_brief_stops_at_the_budget(sb):
    """A round that left the loop open, then a smaller budget: the next brief stops."""
    spend(sb, 100_000)
    st = sb.state()
    st["token_budget"]["limit"] = 120_000
    sb.put_state(st)
    run = sb.run("brief")
    assert run.code == 3, run
    assert sb.state()["outcome"] == "spent"
    assert "Cost so far: 100k of 120k weighted tokens (1 judge run)" in run.lines
    assert "Averages: round 1 9.0" in run.lines
    assert "Judges below 10: general 9" in run.lines
    assert "[general I1] problem I1" in run.out
    assert run.last.startswith("STOP: the token budget is reached: 100k of 120k")


def test_resume_adds_tokens_to_the_budget(sb):
    spend(sb, 2_480_000)
    run = sb.run("resume", "--note", "the user adds more")
    assert run.code == 2, run
    assert run.last == (
        "Refused: the token budget is reached. Next: the same command with --tokens "
        "N, the weighted tokens the user adds."
    )
    run = sb.run("resume", "--note", "a little more", "--tokens", "10k")
    assert run.code == 2, run
    assert run.last.startswith(
        "Refused: 2.51M weighted tokens do not cover the next round: 2.48M used, the "
        "next round about 60k."
    ), run
    assert sb.state()["outcome"] == "spent"
    run = sb.run("resume", "--note", "the user adds 1M", "--tokens", "1M")
    assert run.code == 0, run
    st = sb.state()
    assert st["outcome"] == "open"
    assert st["token_budget"]["limit"] == 3_500_000
    assert (
        "Cost so far: 2.48M of 3.5M weighted tokens (1 judge run); "
        "the next round about 60k"
    ) in run.lines
    assert run.last.startswith("Open: the user's answer is recorded, 3 rounds left.")
    note = {"round": 1, "action": "resume", "text": "the user adds 1M"}
    assert st["notes"][-1] == note
    row = "- r1 [general I1] answered: the evidence\n"
    (sb.loopdir() / "changes.md").write_text(row)
    assert sb.run("brief").code == 0


def test_bad_tokens_on_a_resume_are_refused(sb):
    spend(sb, 2_480_000)
    run = sb.run("resume", "--note", "x", "--tokens", "abc")
    assert run.code == 2, run
    assert run.last.startswith("Refused: --tokens abc "), run
    assert sb.state()["outcome"] == "spent"


def test_accept_ends_a_spent_loop(sb):
    spend(sb, 2_480_000)
    run = sb.run("accept", "--note", "good enough")
    assert run.code == 0, run
    assert sb.state()["outcome"] == "accepted"


def test_a_loop_without_a_budget_is_not_stopped(sb):
    """A loop started before budgets has no token_budget field."""
    sb.start_build()
    st = sb.state()
    st.pop("token_budget")
    sb.put_state(st)
    assert sb.run("brief").code == 0
    sb.answer("general", scored(9))
    assert sb.run("save", "general", "--tokens", "900000000").code == 0
    assert sb.run("round").code == 1
    run = sb.run("status")
    assert not any(line.startswith("Cost so far: ") for line in run.lines)
    assert json.loads(sb.run("status", "--json").out)["cost"] is None


def test_a_spent_loop_needs_its_budget():
    st = {"outcome": "spent"}
    assert not loop.budget_fields_ok(st)
    st["token_budget"] = {"limit": 2_500_000, "input": 10}
    assert loop.budget_fields_ok(st)
    st["token_budget"] = {"limit": 5, "input": 10}
    assert not loop.budget_fields_ok(st)


# Status -----------------------------------------------------------------------


def test_status_shows_the_cost_against_the_budget(sb):
    sb.start_build()
    run = sb.run("status")
    first = loop.amount_text(loop.run_cost(sb.state()["token_budget"]["input"]))
    assert (
        "Cost so far: 0 of 2.5M weighted tokens (0 judge runs); "
        f"the next round about {first}"
    ) in run.lines
    assert sb.judge({"general": scored(9)}).code == 1
    run = sb.run("status")
    line = next(line for line in run.lines if line.startswith("Cost so far: "))
    assert "(1 judge run, 1 estimated); the next round about " in line
    cost = json.loads(sb.run("status", "--json").out)["cost"]
    assert cost["budget"] == 2_500_000
    assert (cost["runs"], cost["estimated"]) == (1, 1)
    assert cost["spent"] > 0
    assert cost["next_round"] > 0


def test_status_of_a_spent_loop(sb):
    spend(sb, 2_480_000)
    run = sb.run("status")
    assert "Outcome: spent, round 1 of 4" in run.lines
    assert (
        "Cost so far: 2.48M of 2.5M weighted tokens (1 judge run); "
        "the next round about 60k"
    ) in run.lines
    assert run.last.startswith("STOP: the token budget is reached")


# Re-judge ----------------------------------------------------------------------


def test_a_rejudge_asks_first(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    run = sb.run("start", "build")
    assert run.code == 3, run
    assert run.last == (
        "STOP: this build loop already has a judge result: done after 1 round, "
        f"average 10.0, 0 items left, on {short} (the checked-out commit). Next: ask "
        "the user what decision a new result would change (the skill's options for "
        "a re-judge); with their answer, the same command with --rejudge and that "
        "decision in a few words."
    )
    assert sb.state()["outcome"] == "done"
    run = sb.run("start", "build", "--rejudge", "whether to merge before the release")
    assert run.code == 0, run
    assert "Earlier loop moved to docs/loops/feat-1-x/build.1" in run.lines
    assert (
        "Re-judge: whether to merge before the release; the earlier result: done "
        f"after 1 round, average 10.0, 0 items left, on {short} (the checked-out "
        "commit)"
    ) in run.lines
    assert sb.state()["notes"] == [
        {"round": 0, "action": "rejudge", "text": "whether to merge before the release"}
    ]


def test_a_rejudge_of_changed_work_says_so(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    sb.change("app.py", 5)
    run = sb.run("start", "build")
    assert run.code == 3, run
    assert f"on {short} (the branch has changed since). Next: " in run.last


def test_a_rejudge_of_a_plan_asks_first(sb):
    sb.start_plan()
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    run = sb.run("start", "plan", "--name", "p1")
    assert run.code == 3, run
    assert run.last.startswith(
        "STOP: this plan loop already has a judge result: done after 1 round, "
        "average 10.0, 0 items left. Next: "
    )


def test_an_abandoned_loop_starts_again_without_asking(sb):
    sb.start_build()
    sb.published()
    assert sb.run("abandon", "--note", "x").code == 0
    run = sb.run("start", "build")
    assert run.code == 0, run


def test_an_empty_rejudge_is_refused(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    run = sb.run("start", "build", "--rejudge", "  ")
    assert run.code == 2, run
    assert run.last == (
        "Refused: --rejudge is empty. Next: the same command with the decision a "
        "new result would change in a few words."
    )


def test_a_rejudge_without_an_earlier_result_is_refused(sb):
    sb.change()
    run = sb.run("start", "build", "--rejudge", "x")
    assert run.code == 2, run
    assert run.last == (
        "Refused: this loop has no earlier judge result. Next: the same command "
        "without --rejudge."
    )


# Docs --------------------------------------------------------------------------


def repo_text(rel):
    return (REPO / rel).read_text(encoding="utf-8")


def test_the_skill_describes_the_budget():
    text = repo_text("claude/skills/judge-loop/SKILL.md")
    for words in (
        "start job --name",
        "--input",
        "Judge budget:",
        "2.5M weighted tokens",
        "5 x output + fresh input + 0.1 x cache read",
        "Estimate:",
        "Round cap:",
        "Cost so far:",
        "resume --tokens",
        "--rejudge",
        "`spent`",
        "re-judge",
    ):
        assert words in text, words


def test_the_docs_describe_the_budget():
    for rel in ("docs-source/skills.md", "README.md"):
        text = repo_text(rel)
        assert "`Judge budget: N`" in text, rel
        assert "weighted tokens" in text, rel
    assert "Judge budget: N" in repo_text("documentation/skills.html")
    for path in ("docs-source/skills.md", "documentation/skills.html"):
        assert "start job --name" in repo_text(path)
    assert "Judge budget" in repo_text("CHANGELOG.md")


USAGE = ("--usage-left", "2M", "--usage-reset", "2099-01-01T18:00Z")


def test_plan_budget_uses_the_written_plan(sb):
    sb.start_plan("p1", "--tokens", "150k", plan="step" * 25000)
    run = sb.run("brief")
    assert run.code == 3 and "about 160k" in run.last, run
    assert sb.run("resume", "--tokens", "200k", "--note", "continue").code == 0
    assert "Usage: the wave needs about 160k" in sb.run("brief", *USAGE).out
    assert sb.save("general", scored(9), "plan", "p1").code == 0
    assert json.loads(sb.run("status", "--json").out)["cost"]["spent"] == 160000
    assert sb.run("round").code == 1
    assert json.loads(sb.run("status", "--json").out)["cost"]["spent"] == 160000


@pytest.mark.parametrize("legacy", [False, True])
def test_growing_build_preserves_counted_cost(sb, legacy):
    sb.start_build("--tokens", "150k")
    assert sb.judge({"general": scored(9)}).code == 1
    st = sb.state()
    first = loop.spent(st)[0]
    if legacy:
        st["rounds"][0].pop("input", None)
        sb.put_state(st)
    sb.change(lines=100, tag="x" * 1000)
    run = sb.run("brief")
    assert run.code == 3 and "about 110k" in run.last, run
    assert sb.run("resume", "--tokens", "200k", "--note", "continue").code == 0
    run = sb.run("brief", *USAGE)
    assert run.code == 0 and "Usage: the wave needs about 110k" in run.out, run
    cost = json.loads(sb.run("status", "--json").out)["cost"]
    assert cost["spent"] == first
    assert cost["next_round"] == loop.run_cost(
        sb.state()["token_budget"]["input"], first=False
    )


def test_historical_large_round_keeps_original_estimate(sb):
    sb.start_build()
    assert sb.judge({"general": scored(9)}).code == 1
    st = sb.state()
    first = st["rounds"][0]
    first["input"] = 200000
    first.pop("pricing", None)
    assert loop.spent(st)[0] == 360000
    assert loop.round_used(st, first) == 360000


def test_counting_a_final_read_keeps_the_saved_estimate(sb):
    from loop_fixtures import result

    sb.start_build()
    assert sb.judge({"general": scored(9)}).code == 1
    sb.change(lines=10)
    assert sb.judge({"general": result(10, read="changes")}).code == 1
    assert sb.state()["final"]
    assert sb.run("brief").code == 0
    assert sb.save("general", 10).code == 0
    saved = json.loads(sb.run("status", "--json").out)["cost"]
    assert sb.run("round").code == 0
    assert loop.spent(sb.state())[0] == saved["spent"]
