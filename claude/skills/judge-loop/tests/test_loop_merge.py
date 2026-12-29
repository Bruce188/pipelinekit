"""Reproduce the retry failures through the commands that persist the record."""

import pytest
from loop_fixtures import item, result


@pytest.mark.parametrize("early", [False, True])
@pytest.mark.parametrize("case", range(1, 7))
def test_round_merge(sb, early, case):
    sb.start_build()
    old = item("B1", evidence="app.py:1", about="security")
    other = item("B1", problem="missing check", evidence="other.py:1")
    first = result(9, blocking=[old])
    if case == 1:
        first = result(9, blocking=["X"])
    if case == 5:
        first = result(9, improvements=[old])
    assert sb.judge({"general": first}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    reports = [result(10, blocking=[old])]
    counted = result()
    if case == 1:
        counted = result(9, blocking=[dict(old, id="B2")])
    elif case in (3, 6):
        counted = result(9, blocking=[other], read="part" if case == 6 else "full")
        if case == 6:
            reports = [result(10, read="part")]
    elif case == 4:
        reports = [result(10, blocking=[dict(old, problem=p)]) for p in ("one", "two")]
    elif case == 5:
        reports.insert(0, result(10, improvements=[dict(old, problem="revised")]))
    for report in reports:
        assert sb.save("general", report).code == 3
        if early:
            assert sb.run("accept", "--note", "check").code == 3
    assert sb.save("general", counted).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    live = {k: v for k, v in st["items"].items() if v["open"]}
    key = "general:" + ("B2" if case == 1 else "B1-2" if case in (3, 6) else "B1")
    assert set(live) == ({key, "general:B1"} if case in (3, 6) else {key})
    assert live[key]["problem"] == old["problem"]
    assert live[key]["kind"] == "blocking"
    assert live[key]["about"] == "security"
    assert live[key]["last"] == (1 if case == 6 else 2)
    if case in (3, 6):
        assert live["general:B1"]["problem"] == other["problem"]
    assert st["rounds"][-1]["items"]["closed"] == int(case == 1)
    assert all(h["key"] == key for r in st["refused"] for h in r["items"])


@pytest.mark.parametrize("early", [False, True])
def test_counted_id_matches_reworded_report(sb, early):
    sb.start_build()
    old = item("B1", evidence="app.py:1", about="security")
    assert sb.judge({"general": result(9, blocking=[old])}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    revised = dict(old, problem="changed wording")
    assert sb.save("general", result(10, blocking=[revised])).code == 3
    if early:
        assert sb.run("accept", "--note", "check").code == 3
    counted = dict(revised, id="B2", evidence="app.py:4", about="other")
    assert sb.save("general", result(9, blocking=[counted])).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert list(st["items"]) == ["general:B2"]
    assert st["items"]["general:B2"]["about"] == "security"
    assert st["items"]["general:B2"]["first"] == 1
    assert st["rounds"][0]["serious"] == ["general:B2"]
    assert st["rounds"][1]["items"]["closed"] == 0
    assert st["refused"][0]["items"][0]["key"] == "general:B2"


def test_still_open_is_not_a_default(sb):
    sb.start_build()
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: Mode?\nA: default: still open, because nobody replied\n")
    run = sb.run("brief")
    assert run.code == 3 and "questions.md line 2" in run.out
    questions.write_text("Q: Mode?\nA: default: open, because anyone can join\n")
    assert sb.run("brief").code == 0


def second_brief(sb, **fields):
    sb.start_build()
    old = item("B1", evidence="app.py:1", about="security", **fields)
    assert sb.judge({"general": result(9, blocking=[old])}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    return old


def test_cut_repeat_points_to_counted_text(sb):
    old = second_brief(sb, fix="original " * 50)
    assert sb.save("general", result(10, blocking=[dict(old, fix="short")])).code == 3
    assert sb.save("general", result()).code == 0
    run = sb.run("round")
    assert run.code == 1
    assert "judge/r1_general.json" in run.out
    assert sb.state()["items"]["general:B1"]["last"] == 2
    sb.change("app.py", 6, tag="r3")
    run = sb.judge({"general": result(9, blocking=[old])})
    assert "judge/r3_general.json" in run.out
