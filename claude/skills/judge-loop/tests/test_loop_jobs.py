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
    assert "Cost so far: 252k of 252k" in run.out
    assert "correctness 9" in run.out and "[tests I1]" in run.out
    assert "revised" in (folder / "judge/r2_tests.delta.diff").read_text()
    assert sb.run("brief").code == 3
    assert sb.run("resume", "--tokens", "200k", "--note", "more").code == 2
    assert (
        sb.run("resume", "--tokens", "200k", "--rounds", "1", "--note", "more").code
        == 0
    )
    assert "Cost so far: 252k of 452k" in sb.run("status").out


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
    assert "Cost so far: 188k of 188k" in run.out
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


def test_a_large_job_fits_fewer_rounds_in_the_same_budget(sb):
    sb.write("study.md", "x" * 1_000_000)
    run = sb.run(*START, "--tokens", "990k")
    assert run.code == 0, run
    assert (
        "Round cap: 1 round, cut from 4 so the estimate fits the token budget"
        in run.lines
    )
    assert sb.state(*JOB)["budget"] == 1


def test_a_job_refuses_binary_input(sb):
    sb.write("study.md", "first\x00last")
    run = sb.run(*START)
    assert run.code == 2 and run.last.startswith("Refused: a job needs")
    assert not sb.loopdir(*JOB).exists()


def test_a_job_accepts_accented_text(sb):
    sb.write("study.md", "Résumé")
    assert sb.run(*START).code == 0
    assert (sb.loopdir(*JOB) / "input.md").read_text() == "Résumé"


@pytest.mark.parametrize("replace,number", [(False, True), (True, True), (True, False)])
def test_job_followup_requires_a_number_and_the_judged_input(sb, replace, number):
    start_job(sb)
    folder = sb.loopdir(*JOB)
    changes = folder / "changes.md"
    row = "- followup: check the totals"
    changes.write_text(row + "\n")
    assert sb.run("brief").code == 0
    assert sb.save("general", 10, *JOB).code == 0

    def files():
        return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    before = files()
    run = sb.run("round")
    assert run.code == 2, run
    assert "changes.md" in run.last and "plan.md" not in run.out
    assert files() == before
    assert sb.rounds(*JOB) == 0
    if number:
        changes.write_text(row + " (#42)\n")
    if replace:
        (folder / "input.md").write_text("new totals")
        run = sb.run("round")
        assert run.code == 2 and "loop.py brief" in run.last
        run = sb.run("brief")
        assert run.code == 0 and "Start: kit-judge" in run.out
        assert (folder / "input.r1.md").read_text() == "new totals"
    else:
        run = sb.run("round")
        assert run.code == 0 and "Done: 10 from every judge" in run.last
        assert sb.rounds(*JOB) == 1
