"""A named judging job runs on its own input, with the same budget as a loop."""

import json

import pytest
from loop_fixtures import loop, scored

JOB = ("job", "study")
START = ("start", "job", "--name", "study", "--input", "study.md")
WHICH = ("--kind", "job", "--name", "study")


def start_job(sb, *flags):
    sb.write("study.md", "data" * 1000)
    run = sb.run(*START, *flags)
    assert run.code == 0, run
    sb.criteria(*JOB)
    return run


def test_a_job_measures_its_input_before_any_judge_runs(sb):
    sb.sweep = True
    run = start_job(sb)
    assert "Token budget: 2.5M weighted tokens (the default)" in run.lines
    assert (
        "Estimate: about 250k weighted tokens (5 x output + fresh input + 0.1 x "
        "cache read) for at most 4 rounds, from 4 kB of input" in run.lines
    )
    assert sb.state(*JOB)["token_budget"] == {"input": 1000, "limit": 2_500_000}
    assert "Start:" not in run.out
    run = sb.run("brief")
    assert run.code == 0, run
    assert "Start: kit-judge" in run.lines
    assert "docs/loops/study/job/input.r1.md" in run.out
    assert "hunks.patch" not in run.out
    assert (sb.loopdir(*JOB) / "input.r1.md").read_text() == "data" * 1000


def test_a_job_fits_the_project_panel_and_rounds_to_the_project_budget(sb):
    sb.on_base(
        "CLAUDE.md", "Judges: correctness, tests\nJudge budget: 252k\nJudge rounds: 5\n"
    )
    run = start_job(sb)
    assert (
        "Round cap: 2 rounds, cut from 5 so the estimate fits the token budget"
        in run.lines
    )
    assert "Estimate: about 252k weighted tokens" in run.out
    assert sb.state(*JOB)["budget"] == 2
    run = sb.judge({"correctness": 9, "tests": 9}, *JOB)
    assert run.code == 1, run
    assert "commit" not in run.last
    status = json.loads(sb.run("status", "--json", *WHICH).out)
    assert status["cost"] == {
        "budget": 252_000,
        "spent": 128_000,
        "runs": 2,
        "estimated": 2,
        "next_round": 124_000,
    }
    folder = sb.loopdir(*JOB)
    (folder / "input.md").write_text("revised\n")
    run = sb.judge({"correctness": 9, "tests": 9}, *JOB)
    assert run.code == 3, run
    assert "whether to spend more" in run.last
    assert "Cost so far: 248k of 252k" in run.out
    assert "correctness 9" in run.out and "[tests I1]" in run.out
    assert "revised" in (folder / "judge/r2_tests.delta.diff").read_text()
    assert sb.run("brief").code == 3
    assert sb.run("resume", "--tokens", "200k", "--note", "more").code == 2
    assert (
        sb.run("resume", "--tokens", "200k", "--rounds", "1", "--note", "more").code
        == 0
    )
    assert "Cost so far: 248k of 452k" in sb.run("status").out


def test_a_job_stops_before_an_unaffordable_first_round(sb):
    sb.on_base("CLAUDE.md", "Judge budget: 63k\n")
    sb.write("study.md", "data" * 1000)
    run = sb.run(*START)
    assert run.code == 3, run
    assert "64k weighted tokens" in run.last and "whether to spend more" in run.last
    assert not sb.loopdir(*JOB).exists()
    assert sb.run(*START, "--tokens", "128k").code == 0


def test_a_job_counts_all_six_judges_when_the_project_keeps_them(sb):
    sb.on_base("CLAUDE.md", f"Judges: {', '.join(loop.FULL_PANEL)}\nJudge budget: 1M\n")
    run = start_job(sb)
    assert sb.state(*JOB)["budget"] == 2
    assert "Estimate: about 756k weighted tokens" in run.out


def test_a_flat_score_does_not_hide_the_budget_question(sb):
    sb.on_base("CLAUDE.md", "Judge budget: 188k\n")
    start_job(sb)
    for n in range(3):
        (sb.loopdir(*JOB) / "input.md").write_text(f"revision {n}\n")
        run = sb.judge({"general": 9}, *JOB)
    assert run.code == 3, run
    assert "Cost so far: 180k of 188k" in run.out
    assert "whether to spend more" in run.last and "--rounds" in run.last
    assert "general 9" in run.out and "[general I1]" in run.out


def test_status_counts_a_saved_judge_once_even_before_round(sb):
    sb.two_judges()
    start_job(sb)
    assert sb.run("brief").code == 0
    sb.answer("general", scored(9), *JOB)
    assert sb.run("save", "general", "--tokens", "70000").code == 0
    assert (
        "Cost so far: 70k of 2.5M weighted tokens (1 judge run)" in sb.run("status").out
    )
    assert sb.save("tests", 9, *JOB).code == 0
    cost = json.loads(sb.run("status", "--json").out)["cost"]
    assert (cost["spent"], cost["runs"], cost["estimated"]) == (134_000, 2, 1)
    assert cost["next_round"] == 0
    assert sb.run("round").code == 1
    assert json.loads(sb.run("status", "--json").out)["cost"] == {
        **cost,
        "next_round": 124_000,
    }


def test_a_job_stops_on_reported_cost_and_asks_before_a_rejudge(sb):
    start_job(sb)
    assert sb.run("brief").code == 0
    sb.answer("general", scored(8, blocking=True), *JOB)
    assert sb.run("save", "general", "--tokens", "2480000").code == 0
    run = sb.run("round")
    assert run.code == 3, run
    assert "whether to spend more" in run.last
    assert "Cost so far: 2.48M of 2.5M" in run.out
    assert "general 8" in run.out and "[general B1]" in run.out
    assert "Cost so far: 2.48M of 2.5M" in sb.run("status").out
    assert sb.run("accept", "--note", "enough").code == 0
    run = sb.run(*START)
    assert run.code == 3, run
    assert "accepted by the user after 1 round, average 8.0, 2 items left" in run.last
    assert "what decision a new result would change" in run.last
    assert sb.state(*JOB)["outcome"] == "accepted"
    assert sb.run(*START, "--rejudge", "whether to repeat the study").code == 0
    assert sb.state(*JOB)["notes"][0]["text"] == "whether to repeat the study"
    assert sb.state("job.1", "study")["outcome"] == "accepted"


def test_a_job_is_independent_of_a_build_on_the_same_branch(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    build = sb.state()
    start_job(sb)
    assert "Loop: job study " in sb.run("status").out
    run = sb.judge({"general": 10}, *JOB)
    assert run.code == 0, run
    assert "push" not in run.last and "acceptance test" not in run.last
    status = json.loads(sb.run("status", "--json", *WHICH).out)
    assert status["kind"] == "job" and status["outcome"] == "done"
    assert status["cost"]["spent"] == loop.run_cost(1000)
    assert status["unbuilt_plans"] == []
    assert sb.run("finish", *WHICH).code == 0
    assert sb.state() == build
    assert sb.run(*START).code == 3


@pytest.mark.parametrize("path", ["missing", "empty", "link", "../outside", "/outside"])
def test_a_job_needs_a_plain_input_in_the_repository(sb, path):
    sb.write("empty", "")
    sb.write("study.md", "review")
    (sb.root / "link").symlink_to("study.md")
    run = sb.run(*START[:-1], path)
    assert run.code == 2 and run.last.startswith("Refused: a job needs")
    assert not sb.loopdir(*JOB).exists()


def test_job_arguments_do_not_change_plan_or_build_starts(sb):
    assert sb.run("start", "job", "--name", "study").code == 2
    assert sb.run("start", "job", "--input", "study.md").code == 2
    assert sb.run(*START, "--plan-loop", "p1").code == 2
    assert sb.run("start", "plan", "--name", "p1", "--input", "study.md").code == 2


def test_job_usage_counts_growth_since_the_last_read(sb):
    start_job(sb)
    assert sb.judge({"general": scored(9)}, *JOB).code == 1
    (sb.loopdir(*JOB) / "input.md").write_text("data" * 50000)
    run = sb.run("brief", "--usage-left", "150k", "--usage-reset", "2099-01-01T18:00Z")
    assert run.code == 3 and "Usage: the wave needs about 160k" in run.out, run


def test_first_budget_stop_offers_a_complete_resume_and_no_accept(sb):
    start_job(sb, "--tokens", "150k")
    (sb.loopdir(*JOB) / "input.md").write_text("data" * 100000)
    run = sb.run("brief")
    assert run.code == 3, run
    after = run.last.split("Next: ")[1]
    assert "accept" not in after and "abandon" in after
    assert "loop.py resume --tokens N --note <summary>" in after
    command = after.split("loop.py ", 1)[1].split(" or ", 1)[0]
    command = command.replace(" N ", " 500k ").replace("<summary>", "continue")
    assert sb.run(*command.split()).code == 0


@pytest.mark.parametrize("restore", [True, False])
def test_changed_job_with_a_saved_answer_and_a_usage_wait(sb, restore):
    sb.two_judges()
    start_job(sb, "--tokens", "200k")
    path = sb.loopdir(*JOB) / "input.md"
    assert sb.run("brief").code == 0
    assert sb.save("general", 9, *JOB).code == 0
    flags = ("--usage-reset", "2099-01-01T18:00Z", "--usage-left")
    assert sb.run("brief", *flags, "0").code == 3
    path.write_text("data" * 100000)
    run = sb.run("brief", *flags, "2M")
    assert run.code == 3 and "token budget" in run.last, run
    assert "64k of 200k" in run.last
    if restore:
        path.write_text("data" * 1000)
        copy = path.with_name("input.r1.md")
        copy.write_text("changed")
        for command in ("status", "brief"):
            refused = sb.run(command)
            assert refused.code == 2 and "briefed input" in refused.last
        copy.write_bytes(path.read_bytes())
        assert loop.BRIEF_WAVE in sb.run("status").last
        assert sb.run("brief").code == 2
        run = sb.run("brief", *flags, "2M")
        assert run.code == 0 and "1 of 2 results kept" in run.out, run
    else:
        resume = sb.run("resume", "--tokens", "1M", "--note", "continue")
        assert resume.code == 0 and "about 820k" in resume.out, resume
        before = json.loads(sb.run("status", "--json").out)["cost"]
        assert before["next_round"] == 820000
        run = sb.run("brief", *flags, "2M")
        assert run.code == 0 and "wave needs about 820k" in run.out, run
        assert json.loads(sb.run("status", "--json").out)["cost"] == before


def test_accept_keeps_unfinished_round_cost(sb):
    sb.two_judges()
    start_job(sb)
    assert sb.judge({"general": 9, "tests": 9}, *JOB).code == 1
    (sb.loopdir(*JOB) / "input.md").write_text("revised")
    assert sb.run("brief").code == 0
    assert sb.save("general", 9, *JOB, which=("--tokens", "70000")).code == 0
    assert sb.save("tests", 9, *JOB).code == 0
    before = json.loads(sb.run("status", "--json").out)["cost"]
    assert before["runs"] == 4 and before["estimated"] == 3
    assert sb.run("accept", "--note", "enough").code == 0
    assert json.loads(sb.run("status", "--json").out)["cost"] == {
        **before,
        "next_round": None,
    }


def test_resume_prices_the_current_job_and_requires_readable_input(sb):
    start_job(sb, "--tokens", "100k")
    path = sb.loopdir(*JOB) / "input.md"
    path.write_text("data" * 20000)
    assert sb.run("brief").code == 3
    path.write_text("")
    resume = ("resume", "--tokens", "500k", "--note", "continue")
    refused = sb.run(*resume)
    assert refused.code == 2 and "input.md is missing or empty" in refused.last
    path.write_text("data" * 50000)
    assert "about 260k" in sb.run(*resume).out
    assert "about 260k" in sb.run("status").out
    run = sb.run("brief", "--usage-left", "1M", "--usage-reset", "2099-01-01T18:00Z")
    assert "wave needs about 260k" in run.out


def test_unfiled_job_followup_does_not_hold_a_plan(sb):
    start_job(sb)
    assert sb.run("brief").code == 0
    assert sb.save("general", 10, *JOB).code == 0
    changes = sb.loopdir(*JOB) / "changes.md"
    changes.write_text("- followup: blank rows vanish\n")
    refused = sb.run("round")
    assert refused.code == 2 and "changes.md" in refused.last
    changes.write_text("- followup: blank rows vanish (#4)\n")
    assert sb.run("round").code == 0


def test_rebrief_checks_cost_of_saved_answers(sb):
    sb.two_judges()
    start_job(sb, "--tokens", "150k")
    assert sb.run("brief").code == 0
    assert sb.save("general", 9, *JOB, which=("--tokens", "100000")).code == 0
    stopped = sb.run("brief")
    assert stopped.code == 3 and "100k of 150k" in stopped.last
    assert "resume --tokens" in sb.run("status", "--json").out
    assert sb.run("resume", "--tokens", "100k", "--note", "continue").code == 0
    assert "1 of 2 results kept" in sb.run("brief").out


def test_job_does_not_apply_build_owner_rules(sb):
    sb.on_base("CLAUDE.md", "Owner decides: money\n")
    start_job(sb)
    assert "owner_kind" not in sb.run("brief").out
    assert sb.save("general", scored(9), *JOB).code == 0


def test_job_refuses_non_text_input(sb):
    sb.write("study.md", "a\x00b")
    assert sb.run(*START).code == 2


def test_job_prices_input_beyond_surrounding_context(sb):
    sb.write("study.md", "more" * 250000)
    run = sb.run(*START, "--tokens", "400k")
    assert run.code == 2 and "does not cover one round" in run.last


def test_revised_job_must_still_be_text(sb):
    start_job(sb)
    (sb.loopdir(*JOB) / "input.md").write_bytes(b"\xff")
    assert sb.run("brief").code == 2
