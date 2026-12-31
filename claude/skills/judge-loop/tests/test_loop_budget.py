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


def test_the_read_of_a_run_is_capped():
    assert loop.run_cost(10 * loop.MAX_READ) == loop.run_cost(loop.MAX_READ)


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
    """A full panel on 20 kB of diff, and one judge on any diff up to 2 MB."""
    full = list(loop.FULL_PANEL)
    assert loop.estimate(full, 5, 20_000 // 4) <= loop.DEFAULT_TOKEN_BUDGET
    assert loop.estimate(GENERAL, 5, loop.MAX_DIFF // 4) <= loop.DEFAULT_TOKEN_BUDGET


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
        "--tokens N, accept or abandon."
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


@pytest.mark.parametrize("n, words", [(1, "1 new commit"), (2, "2 new commits")])
def test_new_commits_start_a_fresh_loop(sb, n, words):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    for i in range(n):
        sb.change("app.py", 4 + i)
    run = sb.run("start", "build")
    assert run.code == 0, run
    assert (
        f"Re-judge: {words} since the judged commit {short}; the earlier result: "
        f"done after 1 round, average 10.0, 0 items left, on {short} "
        "(the branch has changed since)"
    ) in run.lines


@pytest.mark.parametrize("rel", ["base.txt", "README.md"])
def test_a_clean_merge_of_the_base_still_asks(sb, rel):
    sb.write("README.md", "branch\nhello\n")
    sb.start_build(lines=0)
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    sb.on_base(rel, "hello\nbase\n")
    sb.git("merge", "-q", "--no-edit", "main")
    assert sb.git("rev-parse", "HEAD^2") == sb.git("rev-parse", "main")
    run = sb.run("start", "build")
    assert run.code == 3, run
    assert f"on {short} (only clean merges of the base since)" in run.last


@pytest.mark.parametrize(
    "resolution, n, words",
    [
        ("mixed", 1, "1 merge with changes of its own"),
        ("ours", 2, "2 merges with changes of their own"),
    ],
)
def test_resolving_a_conflict_starts_a_fresh_loop(sb, resolution, n, words):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    for i in range(n):
        sb.on_base("app.py", f"base {i}\n")
        sb.git("merge", "-q", "--no-edit", "main", check=False)
        assert sb.git("ls-files", "-u")
        if resolution == "ours":
            sb.git("checkout", "--ours", "app.py")
        else:
            sb.write("app.py", f"line 0\nbase {i}\n")
        sb.commit("fix: resolve conflict")
    run = sb.run("start", "build")
    assert run.code == 0, run
    assert f"Re-judge: {words} since the judged commit {short}; " in run.out


@pytest.mark.parametrize("base, code", [("feat/1-x", 3), ("main", 0)])
def test_only_the_loops_base_is_excluded_from_new_commits(sb, base, code):
    lower = sb.branch()
    sb.change("lower.py")
    sb.git("checkout", "-qb", "feat/2-y")
    sb.start_build("--base", base)
    assert sb.judge({"general": 10}).code == 0
    sb.on_base("more.py", "more\n", base=lower)
    sb.git("merge", "-q", "--no-edit", lower)
    run = sb.run("start", "build", "--base", base)
    assert run.code == code, run
    if base == lower:
        assert "only clean merges of the base since" in run.last
    else:
        assert "Re-judge: 1 new commit since the judged commit" in run.out


@pytest.mark.parametrize(
    "command, own_commit",
    [
        ("rev-list", False),
        ("log", False),
        ("merge-tree", False),
        ("merge-base", False),
        ("merge-base", True),
    ],
)
def test_unreadable_commits_since_the_judged_one_still_ask(
    sb, monkeypatch, command, own_commit
):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    if own_commit:
        sb.change(lines=4)
        target = sb.state()["base_ref"]
    else:
        sb.on_base("base.txt", "more\n")
        sb.git("merge", "-q", "--no-edit", "main")
        target = sb.head()
    real = loop.Git.run

    def fail(self, *args, **kwargs):
        if args[:2] == (command, "--is-ancestor") and args[-1] == target:
            # Let git exit 128 so the caller's accepted exit codes matter.
            return real(self, *args[:-1], "missing-ref", **kwargs)
        if args[0] == command and (
            "--no-merges" in args or "--merges" in args or "--write-tree" in args
        ):
            raise loop.GitFailed(command, 128, "bad option")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(loop.Git, "run", fail)
    run = sb.run("start", "build")
    assert run.code == 3, run
    assert "(the commits since could not be read)" in run.last
    assert "Re-judge:" not in run.out


def amend(sb):
    sb.git("commit", "--amend", "-qm", "fix: amended")


def test_an_amended_commit_starts_a_fresh_loop_and_keeps_the_result(sb):
    sb.start_build("--tokens", "200k")
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    rounds = sb.state()["rounds"]
    amend(sb)
    run = sb.run("start", "build")
    assert run.code == 0, run
    why = f"the judged commit {short} is no longer on this branch (rebased or amended)"
    assert (
        f"Re-judge: {why}; the earlier result: done after 1 round, average 10.0, "
        f"0 items left, on {short} (the branch has changed since)"
    ) in run.lines
    assert "Earlier loop moved to docs/loops/feat-1-x/build.1" in run.lines
    old = sb.state("build.1")
    assert old["outcome"] == "done" and old["rounds"] == rounds
    assert "Token budget: 2.5M weighted tokens (the default)" in run.lines
    assert "Budget: 4 rounds" in run.lines
    assert sb.state()["rounds"] == []
    assert sb.state()["notes"] == [{"round": 0, "action": "rejudge", "text": why}]


def test_a_judged_commit_already_on_the_base_starts_again(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    short = sb.head()[:7]
    sb.git("update-ref", "refs/remotes/origin/main", "HEAD")
    sb.change("app.py", 5)
    run = sb.run("start", "build")
    assert run.code == 0, run
    assert f"Re-judge: the judged commit {short} is already on main; " in run.out


def test_another_base_starts_again(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.git("branch", "release", "main")
    run = sb.run("start", "build", "--base", "release")
    assert run.code == 0, run
    why = "it was judged against main, this loop goes to release"
    assert f"Re-judge: {why}; the earlier result: " in run.out
    assert "(the checked-out commit)" in run.out


def test_a_result_without_a_commit_still_asks(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.set_state(commit="")
    amend(sb)
    assert sb.run("start", "build").code == 3


@pytest.mark.parametrize("outcome", ["budget", "accepted"])
def test_an_amendment_after_budget_or_acceptance_starts_again(sb, outcome):
    sb.start_build()
    if outcome == "budget":
        sb.set_state(budget=1)
    sb.judge({"general": scored(9)})
    if outcome == "accepted":
        assert sb.run("accept", "--note", "good enough").code == 0
    assert sb.state()["outcome"] == outcome
    amend(sb)
    run = sb.run("start", "build")
    assert run.code == 0, run
    assert f"the earlier result: {loop.outcome_words(outcome)} after 1 round" in run.out
    assert "(the branch has changed since)" in run.out


def test_an_explicit_rejudge_after_an_amendment_keeps_the_decision(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    amend(sb)
    decision = "whether to merge before the release"
    run = sb.run("start", "build", "--rejudge", decision)
    assert run.code == 0, run
    assert f"Re-judge: {decision}; the earlier result: done " in run.out
    assert sb.state()["notes"][0]["text"] == decision


def test_an_amendment_does_not_replace_an_open_loop(sb):
    sb.start_build()
    assert sb.judge({"general": scored(9)}).code == 1
    amend(sb)
    run = sb.run("start", "build")
    assert run.code == 2, run
    assert run.last.startswith("Refused: this loop is not finished (open, ")


@pytest.mark.parametrize(
    "original, changed",
    [
        ("# Plan\n\nstep one\n", "# Plan\r\n\r\nétape deux\r\n"),
        ("```yaml\na:\n  c: 2\n```\n", "```yaml\na:\nc: 2\n```\n"),
        ("  step one\n", "\tstep one\n"),
        ("- one\n  - two\n", "- one\n- two\n"),
        ("step one\n", "step  one\n"),
    ],
)
def test_a_changed_plan_starts_again(sb, original, changed):
    sb.start_plan(plan=original)
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    folder = sb.loopdir("plan", "p1")
    judged = (folder / "plan.r1.md").read_bytes()
    state = (folder / "state.json").read_bytes()
    changed = changed.encode()
    (folder / "plan.md").write_bytes(changed)
    run = sb.run("start", "plan", "--name", "p1")
    assert run.code == 0, run
    why = "plan.md changed since that result"
    assert f"Re-judge: {why}; the earlier result: done " in run.out
    assert "plan.md copied from docs/loops/p1/plan.1/" in run.lines
    assert run.last == (
        "Started: plan loop p1, 1 judge, at most 4 rounds. "
        "Next: write criteria.md, then loop.py brief."
    )
    old = sb.loopdir("plan.1", "p1")
    assert (old / "plan.md").read_bytes() == changed
    assert (old / "plan.r1.md").read_bytes() == judged
    assert (old / "state.json").read_bytes() == state
    assert (folder / "plan.md").read_bytes() == changed
    sb.criteria("plan", "p1")
    assert sb.run("brief").code == 0
    assert (folder / "plan.r1.md").read_bytes() == changed


def test_an_explicit_rejudge_does_not_copy_a_changed_plan(sb):
    sb.start_plan()
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    plan = sb.loopdir("plan", "p1") / "plan.md"
    plan.write_text("step two\n")
    start = ("start", "plan", "--name", "p1", "--rejudge", "whether to build")
    run = sb.run(*start)
    assert run.code == 0, run
    assert not plan.exists()
    assert "plan.md copied from" not in run.out
    earlier = "docs/loops/p1/plan.1/plan.md"
    notice = "The earlier plan.md was not copied; it is left in "
    assert notice + earlier in run.lines
    assert run.last == (
        "Started: plan loop p1, 1 judge, at most 4 rounds. Next: write criteria.md, "
        "copy plan.md from there or have kit-planner write a new one, "
        "then loop.py brief."
    )
    sb.criteria("plan", "p1")
    run = sb.run("brief")
    assert run.code == 2, run
    assert f"or copy it from {earlier}" in run.last
    plan.write_bytes((sb.loopdir("plan.1", "p1") / "plan.md").read_bytes())
    assert sb.run("brief").code == 0
    assert plan.with_name("plan.r1.md").read_text() == "step two\n"
    assert sb.save("general", 10, "plan", "p1").code == 0
    assert sb.run("round").code == 0
    run = sb.run(*start)
    assert run.code == 0, run
    assert notice + "docs/loops/p1/plan.2/plan.md" in run.lines


def test_a_rejudge_without_an_earlier_plan_gives_no_copy_path(sb):
    sb.start_plan()
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    (sb.loopdir("plan", "p1") / "plan.md").unlink()
    run = sb.run("start", "plan", "--name", "p1", "--rejudge", "whether to build")
    assert run.code == 0, run
    assert "plan.1/plan.md" not in run.out
    assert "have kit-planner write plan.md" in run.last
    sb.criteria("plan", "p1")
    run = sb.run("brief")
    assert run.code == 2, run
    assert run.last == (
        "Refused: docs/loops/p1/plan/plan.md is missing or empty. "
        "Next: have kit-planner write it, then loop.py brief."
    )


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "mark",
        "blanks",
        "trailing spaces",
        "CRLF",
        "no last newline",
        "indented mark",
        "mid-line marks",
        "end marks",
        "missing",
        "empty",
        "no copy",
        "link",
        "too large",
    ],
)
def test_a_plan_without_a_known_change_still_asks(sb, change):
    plan = "step one\n  step  two\n"
    sb.start_plan(plan=plan)
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    folder = sb.loopdir("plan", "p1")
    live = folder / "plan.md"
    if change == "mark":
        live.write_text("step one (#12)\n  step  two\n")
    elif change == "blanks":
        live.write_text("\nstep one\n   \n  step  two\n\n")
    elif change == "trailing spaces":
        live.write_text(plan.replace("\n", "  \n"))
    elif change == "CRLF":
        live.write_bytes(plan.replace("\n", "\r\n").encode())
    elif change == "no last newline":
        live.write_text(plan.rstrip("\n"))
    elif change == "indented mark":
        live.write_text("(#1) step one\n  (#2) step  two\n")
    elif change == "mid-line marks":
        live.write_text("step (#1) one\n  step  (#2) two\n")
    elif change == "end marks":
        live.write_text("step one (#1) (#2)\n  step  two\n")
    elif change == "missing":
        live.unlink()
    elif change == "empty":
        live.write_text("")
    elif change == "no copy":
        (folder / "plan.r1.md").unlink()
    elif change == "link":
        live.unlink()
        live.symlink_to("criteria.md")
    elif change == "too large":
        live.write_text("x" * (loop.MAX_TEXT_FILE + 1))
    run = sb.run("start", "plan", "--name", "p1")
    assert run.code == 3, run
    assert run.last.startswith(
        "STOP: this plan loop already has a judge result: done after 1 round, "
        "average 10.0, 0 items left. Next: "
    )


def test_an_abandoned_loop_starts_again_without_asking(sb):
    sb.start_build()
    amend(sb)
    sb.published()
    assert sb.run("abandon", "--note", "x").code == 0
    run = sb.run("start", "build")
    assert run.code == 0, run
    assert "Re-judge:" not in run.out


@pytest.mark.parametrize("changed", [False, True])
def test_an_empty_rejudge_is_refused(sb, changed):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    if changed:
        amend(sb)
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
        "commits of its own after the judged one",
        "Only unchanged work, clean merges of the base included, exits 3",
    ):
        assert words in text, words


def test_the_docs_describe_the_budget():
    for rel in ("docs-source/skills.md", "README.md"):
        text = repo_text(rel)
        assert "`Judge budget: N`" in text, rel
        assert "weighted tokens" in text, rel
    assert "Judge budget: N" in repo_text("documentation/skills.html")
    text = repo_text("docs-source/skills.md")
    assert "judges it again without asking" in text
    assert "there are new commits after the judged one" in text
    assert "Clean merges of the base alone count as unchanged" in text
    assert "a merge with a conflict resolved by hand counts as changed" in text
    assert "Judge budget" in repo_text("CHANGELOG.md")
