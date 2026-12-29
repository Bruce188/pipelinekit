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
    (folder / "input.md").write_text("revised\n" * 500)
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
        (sb.loopdir(*JOB) / "input.md").write_text(f"revision {n}\n".ljust(4000))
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


@pytest.mark.parametrize("size", [900_000, 400])
def test_job_brief_prices_revised_input_and_keeps_old_cost(sb, size):
    start_job(sb)
    assert sb.judge({"general": 9}, *JOB).code == 1
    st = sb.state(*JOB)
    # A job saved before rounds recorded their input size.
    st["rounds"][0].pop("input", None)
    sb.put_state(st, *JOB)
    (sb.loopdir(*JOB) / "input.md").write_bytes(b"x" * size)
    run = sb.run("brief")
    expected = loop.run_cost(size // 4, first=False)
    assert run.code == 0, run
    assert (
        f"the rest of this round about {loop.amount_text(expected)}"
        in sb.run("status").out
    )
    assert f"the rest of this round about {loop.amount_text(expected)}" in run.out
    cost = json.loads(sb.run("status", "--json").out)["cost"]
    assert cost["next_round"] == expected
    assert cost["spent"] == 64_000
    st = sb.state(*JOB)
    assert loop.round_used(st, st["rounds"][0]) == 64_000
    assert st["budget"] == 4


def test_job_growth_stops_before_brief_and_sets_resume_minimum(sb):
    start_job(sb, "--tokens", "200k")
    assert sb.judge({"general": 9}, *JOB).code == 1
    folder = sb.loopdir(*JOB)
    (folder / "input.md").write_bytes(b"x" * 900_000)
    run = sb.run("brief")
    assert run.code == 3 and "Start: kit-judge" not in run.out
    assert sb.state(*JOB)["outcome"] == "spent"
    assert not sb.pending(*JOB) and not (folder / "input.r2.md").exists()
    need = loop.run_cost(225_000, first=False)
    extra = 64_000 + need - 200_000
    run = sb.run("resume", "--tokens", str(extra - 1), "--note", "more")
    assert run.code == 2 and f"about {loop.amount_text(need)}" in run.out
    assert sb.run("resume", "--tokens", str(extra), "--note", "more").code == 0
    assert sb.run("brief").code == 0


@pytest.mark.parametrize("kind", ["plan", "build"])
def test_other_loops_keep_the_start_estimate(sb, kind):
    if kind == "plan":
        sb.start_plan(plan="x" * 900_000)
    else:
        sb.start_build()
    before = json.loads(sb.run("status", "--json").out)["cost"]
    assert sb.run("brief").code == 0
    assert json.loads(sb.run("status", "--json").out)["cost"] == before


def job_cost(sb):
    return json.loads(sb.run("status", "--json").out)["cost"]


def job_sizes(sb):
    st = sb.state(*JOB)
    return (
        st["token_budget"]["input"],
        st["pending"].get("input"),
        [rnd.get("input") for rnd in st["rounds"]],
    )


WAIT = ("--usage-left", "10k", "--usage-reset", "2099-01-01T18:00Z")


@pytest.mark.parametrize(
    "original,changed,price", [(900000, 4000, 660000), (4000, 900000, 64000)]
)
@pytest.mark.parametrize("flags,code", [(WAIT, 3), (WAIT[:2], 2)])
def test_unsent_brief_keeps_the_saved_judges_price(
    sb, original, changed, price, flags, code
):
    sb.write("study.md", "a" * original)
    assert sb.run(*START, "--tokens", "700k").code == 0
    sb.criteria(*JOB)
    path = sb.loopdir(*JOB) / "input.md"
    assert sb.run("brief").code == 0
    assert sb.save("general", 9, *JOB).code == 0
    before = job_sizes(sb)
    path.write_bytes(b"b" * changed)
    run = sb.run("brief", *flags)
    assert run.code == code and "Start: kit-judge" not in run.out
    path.write_bytes(b"a" * original)
    saved = job_cost(sb)["spent"]
    after = job_sizes(sb)
    run = sb.run("round")
    assert (saved, job_cost(sb)["spent"]) == (price, price)
    assert after == before == (original // 4, original // 4, [])
    assert job_sizes(sb) == (original // 4, None, [original // 4])
    if original == 900000:
        assert run.code == 3 and sb.state(*JOB)["outcome"] == "spent"
    else:
        assert run.code == 1


@pytest.mark.parametrize("size", [4000, 500000])
def test_spent_job_rechecks_the_current_input(sb, size):
    start_job(sb, "--tokens", "200k")
    assert sb.judge({"general": 9}, *JOB).code == 1
    path = sb.loopdir(*JOB) / "input.md"
    path.write_bytes(b"b" * 900000)
    assert sb.run("brief").code == 3
    path.write_bytes(b"c" * size)
    expected = loop.run_cost(size // 4, first=False)
    status = job_cost(sb)
    run = sb.run("brief")
    if size == 4000:
        assert run.code == 0 and "Start: kit-judge" in run.out
    else:
        assert run.code == 3 and "resume --tokens" in run.last
        assert f"about {loop.amount_text(expected)}" in run.last
    assert status["next_round"] == expected


@pytest.mark.parametrize("stop", ["flat", "cap", "blocker"])
def test_smaller_job_does_not_answer_another_question(sb, stop):
    start_job(sb, "--tokens", "310k" if stop == "flat" else "125k")
    path = sb.loopdir(*JOB) / "input.md"
    if stop == "flat":
        for size in (4000, 4000, 120000):
            path.write_text(str(sb.rounds(*JOB)) * size)
            run = sb.judge({"general": 9}, *JOB)
        assert sb.state(*JOB)["streak"] == 2
        assert sb.state(*JOB)["budget"] == 4
    else:
        run = sb.judge({"general": scored(9, blocking=stop == "blocker")}, *JOB)
        assert sb.state(*JOB)["budget"] == 1
    assert run.code == 3 and sb.state(*JOB)["outcome"] == "spent"
    path.write_bytes(b"x" * 400)
    run = sb.run("brief")
    assert run.code == 3 and "resume" in run.last
    assert job_cost(sb)["next_round"] == loop.run_cost(100, first=False)
    extra = () if stop == "flat" else ("--rounds", "1")
    assert sb.run("resume", "--note", "continue", *extra).code == 0


@pytest.mark.parametrize("size", [4000, 500000])
def test_budget_stop_and_resume_save_no_input_size(sb, size):
    start_job(sb, "--tokens", "200k")
    assert sb.judge({"general": 9}, *JOB).code == 1
    path = sb.loopdir(*JOB) / "input.md"
    before = job_sizes(sb)
    path.write_bytes(b"b" * 900000)
    assert sb.run("brief").code == 3
    grown = job_sizes(sb)
    path.write_bytes(b"c" * size)
    if size == 500000:
        assert sb.run("brief").code == 3
        assert job_sizes(sb) == before
    assert sb.run("resume", "--tokens", "300k", "--note", "more").code == 0
    assert job_sizes(sb) == grown == before


def test_only_the_brief_that_goes_out_records_its_input(sb):
    start_job(sb)
    path = sb.loopdir(*JOB) / "input.md"
    path.write_bytes(b"b" * 900000)
    assert sb.run("brief", *WAIT).code == 3
    assert job_sizes(sb) == (1000, None, [])
    path.write_bytes(b"c" * 8000)
    assert sb.run("brief", "--usage-left", "1M", *WAIT[2:]).code == 0
    assert job_sizes(sb) == (1000, 2000, [])
    path.write_bytes(b"d" * 4000)
    assert job_cost(sb)["next_round"] == loop.run_cost(2000)
    path.write_bytes(b"c" * 8000)
    assert sb.save("general", 9, *JOB).code == 0
    assert job_cost(sb)["spent"] == loop.run_cost(2000)
    assert sb.run("round").code == 1
    assert job_sizes(sb) == (1000, None, [2000])
    path.unlink()
    assert job_cost(sb)["next_round"] == loop.run_cost(2000, first=False)
