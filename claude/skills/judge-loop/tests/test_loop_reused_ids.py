"""A reused judge id must not hide an unreviewed problem."""

import pytest
from loop_fixtures import item, loop, result
from test_loop_merge import next_brief

SQL = item("B1", problem="sql injection", evidence="log.py:4", fix="bind " * 90)
TOKEN = item("B1", problem="token in log", evidence="log.py:4")


@pytest.mark.parametrize("refused", [False, True])
def test_part_preserves_counted_problem(sb, refused):
    sb.start_build()
    assert sb.judge({"general": result(8, [SQL])}).code == 1
    next_brief(sb, 2)
    if refused:
        assert sb.save("general", result(10, [TOKEN])).code == 3
    assert sb.save("general", result(9, [TOKEN], read="part")).code == 0
    run = sb.run("round")
    assert run.code == 1
    assert "judge/r1_general.json" in run.out
    prompt = next_brief(sb, 3)
    for problem in (SQL["problem"], TOKEN["problem"]):
        assert run.out.count(problem) == prompt.count(problem) == 1
    assert sb.save("general", result(9.5, [SQL], read="part")).code == 0
    assert sb.run("round").code == 1
    prompt = next_brief(sb, 4)
    for problem in (SQL["problem"], TOKEN["problem"]):
        assert prompt.count(problem) == 1
    assert sb.save("general", result()).code == 0
    assert sb.run("round").code == 0


@pytest.mark.parametrize(
    "place,problem,count",
    [
        ("plan.md step 1", "missing rollback", 1),
        ("plan.md step 2", "missing rollback", 2),
        ("step 1", "cannot undo migration", 2),
    ],
)
def test_retry_of_new_id(sb, place, problem, count):
    sb.start_build()
    assert sb.run("brief").code == 0
    old = item("B2", problem="missing rollback", evidence="step 1")
    assert sb.save("general", result(10, [old])).code == 3
    new = dict(old, evidence=place, problem=problem)
    assert sb.save("general", result(9, [new])).code == 0
    run = sb.run("round")
    assert run.code == 1
    assert len(loop.serious_open(sb.state())) == count
    assert old["problem"] in run.out and problem in run.out


def test_part_reuses_closed_id_for_open_problem(sb):
    sb.start_build()
    other = dict(TOKEN, id="B2")
    assert sb.judge({"general": result(8, [SQL, other])}).code == 1
    next_brief(sb, 2)
    assert sb.save("general", result(9, [SQL], read="full")).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["general:B1"]
    next_brief(sb, 3)
    answer = result(9.5, [dict(SQL, id="B2")], read="part")
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["general:B2"]
    assert next_brief(sb, 4).count(SQL["problem"]) == 1


def test_moving_problem_to_settled_id_leaves_old_text_settled(sb):
    sb.start_build()
    other = item("B2", problem="missing rollback", evidence="plan.md step 1")
    assert sb.judge({"general": result(8, [SQL, other])}).code == 1
    next_brief(sb, 2)
    assert sb.save("general", result(9, [TOKEN], read="part")).code == 0
    assert sb.run("round").code == 1
    assert (
        sb.run("settle", "general", "B1", "--done", "--note", "ok", "--user-ok").code
        == 0
    )
    next_brief(sb, 3)
    answer = result(9.5, [dict(other, id="B1")], read="part")
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == 1
    prompt = next_brief(sb, 4)
    assert other["problem"] in prompt
    assert SQL["problem"] not in prompt and TOKEN["problem"] not in prompt


def test_part_keeps_steps_in_different_documents(sb):
    sb.start_build()
    first = dict(SQL, evidence="plan.md step 1")
    assert sb.judge({"general": result(8, [first])}).code == 1
    next_brief(sb, 2)
    second = dict(first, evidence="deploy.md step 1")
    assert sb.save("general", result(9, [second], read="part")).code == 0
    assert sb.run("round").code == 1
    assert len(loop.serious_open(sb.state())) == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_part_lists_split_problems_once(sb, reverse):
    sb.start_build()
    assert sb.judge({"general": result(8, [SQL])}).code == 1
    next_brief(sb, 2)
    assert sb.save("general", result(9, [TOKEN], read="part")).code == 0
    assert sb.run("round").code == 1
    next_brief(sb, 3)
    entries = [TOKEN, dict(SQL, id="B2")]
    if reverse:
        entries.reverse()
    assert sb.save("general", result(9.5, entries, read="part")).code == 0
    run = sb.run("round")
    assert run.code == 1
    prompt = next_brief(sb, 4)
    for problem in (SQL["problem"], TOKEN["problem"]):
        assert run.out.count(problem) == prompt.count(problem) == 1
