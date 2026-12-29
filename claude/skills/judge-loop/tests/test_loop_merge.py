"""Reproduce the retry failures through the commands that persist the record."""

from types import SimpleNamespace

import pytest
from loop_fixtures import brief_of, item, loop, result
from test_loop_stack import start_stack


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


@pytest.mark.parametrize(
    "scenario", ["repeat", "reword", "refused-other", "part", "move"]
)
@pytest.mark.parametrize("raise_again", [False, True])
def test_third_brief(sb, scenario, raise_again):
    old = second_brief(sb)
    other = item("B1", evidence="other.py:1", problem="another gap")
    reports = [old]
    if scenario == "reword":
        reports = [dict(old, problem=text) for text in ("one", "two")]
    elif scenario == "refused-other":
        reports.append(other)
    elif scenario == "part":
        reports = []
    for report in reports:
        assert sb.save("general", result(10, blocking=[report])).code == 3
    counted = result()
    if scenario in ("part", "move"):
        counted = result(
            9, read="part" if scenario == "part" else "full", blocking=[other]
        )
    assert sb.save("general", counted).code == 0
    assert sb.run("round").code == 1
    sb.change("app.py", 6, tag="r3")
    run = sb.run("brief")
    assert run.code == 0
    names = ["B1"]
    if scenario in ("part", "move", "refused-other"):
        names.append("B1-2")
    for name in names:
        assert run.out.count(f"- [{name}]") == 1
    key = names[-1] if scenario in ("part", "move") else "B1"
    answer = result(9.5, blocking=[dict(old, id=key)]) if raise_again else result()
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == int(raise_again)
    assert sb.state()["items"]["general:" + key]["open"] == raise_again


@pytest.mark.parametrize("legacy", [False, True])
def test_silence_requires_named_key(sb, legacy):
    second_brief(sb)
    st = sb.state()
    if legacy:
        st["pending"].pop("named", None)
    else:
        st["pending"]["named"] = {"general": []}
    sb.put_state(st)
    assert sb.save("general", result()).code == 0
    assert sb.run("round").code == int(not legacy)
    assert sb.state()["items"]["general:B1"]["open"] != legacy
    if not legacy:
        sb.change("app.py", 6, tag="r3")
        assert sb.judge({"general": result()}).code == 0
        assert sb.briefs[-1].count("- [B1]") == 1


@pytest.mark.parametrize("kind", ["combined", "stack", "plan"])
def test_open_roles_once(sb, kind):
    if kind == "plan":
        sb.start_plan()
        roles = ["general"]
        args = ("plan", "p1")
    else:
        if kind == "stack":
            start_stack(sb)
        else:
            sb.start_build("--panel", "full")
        roles = loop.FULL_PANEL
        args = ()
    fields = {"pr": 21} if kind == "stack" else {}
    first = result(9, blocking=[item("B1", **fields)])
    assert sb.judge(dict.fromkeys(roles, first), *args).code == 1
    for n in (2, 3):
        if kind == "plan":
            (sb.loopdir(*args) / "plan.md").write_text(f"# Plan\n\nstep {n}\n")
        else:
            sb.change("b.py" if kind == "stack" else "app.py", n + 4, tag=f"r{n}")
        run = sb.run("brief")
        assert run.code == 0
        for judge in loop.COMBINED if not args else roles:
            _, lines = brief_of(run, judge, n)
            entries = []
            for role in judge.split("+"):
                name = role + ":B1" if "+" in judge else "B1"
                assert sum(line.startswith(f"- [{name}]") for line in lines) == 1
                entries.append(item(name, **fields))
            answer = result(9.5, blocking=entries) if n == 2 else result()
            assert sb.save(judge, answer, *args).code == 0
        assert sb.run("round").code == int(n == 2)


def test_rebrief_keeps_named_keys_and_saved_judge(sb):
    sb.two_judges()
    sb.start_build()
    scores = {role: result(9, blocking=["B1", "B2"]) for role in ("general", "tests")}
    assert sb.judge(scores).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    assert sb.save("tests", result()).code == 0
    st = sb.state()
    named = st["pending"]["named"]
    assert named["tests"] == ["tests:B1", "tests:B2"]
    named["tests"].remove("tests:B2")
    named["general"].remove("general:B2")
    st["items"]["general:B1"]["open"] = False
    sb.put_state(st)
    assert sb.run("brief").code == 0
    assert sb.state()["pending"]["named"] == {
        "tests": ["tests:B1"],
        "general": ["general:B1", "general:B2"],
    }
    assert sb.save("general", result()).code == 0
    assert sb.run("round").code == 1
    assert sb.state()["items"]["tests:B2"]["open"]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"other": []},
        {"general": [{}]},
        {"general": ["general:X"]},
        {"general": ["general:B1"] * 2},
    ],
)
def test_bad_brief_record(sb, bad):
    second_brief(sb)
    st = sb.state()
    st["pending"]["named"] = bad
    sb.put_state(st)
    assert sb.run("brief").code == 2


@pytest.mark.parametrize("reuse", [False, True])
@pytest.mark.parametrize("accepted_before", [False, True])
def test_part_renamed(sb, reuse, accepted_before):
    old = second_brief(sb)
    accepted = {"kind": "blocking", "about": "security"}
    if accepted_before:
        sb.set_state(accepted_open={"general:B1": accepted})
    entries = [dict(old, id="B2", about="other")]
    if reuse:
        entries.insert(0, item("B1", evidence="other.py:1"))
    assert sb.save("general", result(9, blocking=entries, read="part")).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert {k for k, v in st["items"].items() if v["open"]} == {
        "general:" + v["id"] for v in entries
    }
    assert st["items"]["general:B2"]["first"] == 1
    assert st["items"]["general:B2"]["about"] == "security"
    assert st["rounds"][0]["serious"] == ["general:B2"]
    if accepted_before:
        assert st["accepted_open"] == {"general:B2": accepted}
    sb.change("app.py", 6, tag="r3")
    end = sb.judge({"general": result(9.5, blocking=entries)})
    assert end.code == int(reuse or not accepted_before)
    assert sb.state()["items"]["general:B2"]["open"]
    assert sb.briefs[-1].count("- [B2]") == 1


def blocker(name, text, place):
    return item(name, problem=text, evidence=place, about="security")


SQL = blocker("B1", "sql injection", "db.py:10")
PASSWORD = blocker("B1", "password in log", "db.py:40")
TOKEN = blocker("B2", "token in log", "log.py:4")
SESSION = dict(TOKEN, problem="session token is logged")


def settle_first(sb, role="general"):
    run = sb.run("settle", role, "B1", "--done", "--note", "ok", "--user-ok")
    assert run.code == 0, run


def next_brief(sb, n):
    sb.change("app.py", n + 4, tag=f"r{n}")
    run = sb.run("brief")
    assert run.code == 0, run
    return run.out


@pytest.mark.parametrize("case", ["omit", "repeat", "ten", "part", "settled"])
@pytest.mark.parametrize("again", [False, True])
def test_unseen_text(sb, case, again):
    sb.start_build()
    assert sb.judge({"general": result(9, blocking=[SQL])}).code == 1
    if case == "settled":
        settle_first(sb)
    next_brief(sb, 2)
    assert sb.save("general", result(10, blocking=[PASSWORD])).code == 3
    entries = [SQL] if case == "repeat" else [TOKEN]
    counted = result(9, blocking=entries, read="part" if case == "part" else "full")
    assert sb.save("general", result() if case == "ten" else counted).code == 0
    run = sb.run("round")
    assert run.code == 1 and PASSWORD["problem"] in run.out
    prompt = next_brief(sb, 3)
    assert prompt.count("- [B1]") == 1 and PASSWORD["problem"] in prompt
    answer = result(9.5, blocking=[PASSWORD]) if again else result()
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == int(again)
    assert sb.state()["items"]["general:B1"]["open"] == again


@pytest.mark.parametrize(
    "combined,fresh", [(False, False), (False, True), (True, True)]
)
def test_retry_knows_last_brief(sb, combined, fresh):
    sb.start_build(*(["--panel", "full"] if combined else []))
    judge = loop.COMBINED[0] if combined else "general"
    role = judge.split("+")[0]
    prefix = role + ":" if combined else ""
    first = (
        dict.fromkeys(loop.FULL_PANEL, result(9, blocking=[SQL])) if combined else {}
    )
    first[role] = result(9, blocking=[SQL])
    assert sb.judge(first).code == 1
    prompt = next_brief(sb, 2)
    reports = [dict(x, id=prefix + x["id"]) for x in (SQL, TOKEN)]
    assert sb.save(judge, result(10, blocking=reports)).code == 3
    if fresh:
        settle_first(sb, role)
        run = sb.run("brief", "--fresh", judge)
        assert run.code == 0 and TOKEN["problem"] in run.out, run
    assert (
        sb.save(judge, result(9, blocking=[dict(SESSION, id=prefix + "B2")])).code == 0
    )
    if combined:
        for other in loop.COMBINED[1:]:
            if f"{other}: skipped" not in prompt:
                assert sb.save(other, result()).code == 0
    assert sb.run("round").code == 1
    prompt = next_brief(sb, 3)
    assert SESSION["problem"] in prompt and TOKEN["problem"] in prompt
    assert ("B2-2" in prompt) == (not fresh)


@pytest.mark.parametrize("prior_part", [False, True])
def test_prefer_open_identity(sb, prior_part):
    sb.on_base("CLAUDE.md", "Judge rounds: 5\n")
    sb.start_build()
    old = dict(SQL, id="B2")
    assert sb.judge({"general": result(9, blocking=[old])}).code == 1
    next_brief(sb, 2)
    assert sb.save("general", result(9, blocking=[dict(SQL, id="B3")])).code == 0
    assert sb.run("round").code == 1
    assert not sb.state()["items"]["general:B2"]["open"]
    next_brief(sb, 3)
    if prior_part:
        part = result(9.5, blocking=[dict(SQL, id="B3")], read="part")
        assert sb.save("general", part).code == 0
        assert sb.run("round").code == 1
        next_brief(sb, 4)
    assert sb.save("general", result(10, blocking=[old])).code == 3
    answer = result(9.5, blocking=[PASSWORD], read="part")
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == 1
    prompt = next_brief(sb, 5 if prior_part else 4)
    assert "- [B3]" in prompt and "- [B2]" not in prompt


def test_second_text_renumbered(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, blocking=[SQL])}).code == 1
    next_brief(sb, 2)
    assert sb.save("general", result(10, blocking=[PASSWORD])).code == 3
    assert sb.save("general", result()).code == 0
    assert sb.run("round").code == 1
    assert PASSWORD["problem"] in next_brief(sb, 3)
    answer = result(9.5, blocking=[dict(PASSWORD, id="B3")], read="part")
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == 1
    prompt = next_brief(sb, 4)
    assert prompt.count(PASSWORD["problem"]) == 1 and "- [B3]" in prompt
    assert "- [B1]" not in prompt


def test_refused_text_sources_and_views(sb):
    old = second_brief(sb, fix="original " * 50)
    for problem in ("password in log", "token in log"):
        new = dict(old, problem=problem, fix="revised " * 50)
        assert sb.save("general", result(10, blocking=[new])).code == 3
    assert sb.save("general", result()).code == 0
    run = sb.run("round")
    assert run.code == 1
    status = sb.run("status").out
    for name in (
        "r1_general.json",
        "r2_general.refused1.txt",
        "r2_general.refused2.txt",
    ):
        assert name in run.out and name in status
    st = sb.state()
    entry = dict(kind="item", key="general:B1")
    issue = loop.issue_body(SimpleNamespace(st=st), entry, 0, [])
    closed = loop.open_lines(loop.own_open(st, "general"), True)
    settle_first(sb)
    settled = (sb.loopdir() / "settled.md").read_text()
    for problem in (old["problem"], "password in log", "token in log"):
        for view in (run.out, status, issue, "\n".join(closed), settled):
            assert view.count(problem) == 1
    for bad in (None, {}, [None], {"others": [{}]}, {"primary": None}):
        st["items"]["general:B1"]["held_texts"] = bad
        sb.put_state(st)
        assert sb.run("status").code == 2


def test_partial_reword_after_counted_repeat(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, blocking=[SQL])}).code == 1
    next_brief(sb, 2)
    assert sb.save("general", result(10, blocking=[PASSWORD])).code == 3
    assert sb.save("general", result(9, blocking=[PASSWORD])).code == 0
    assert sb.run("round").code == 1
    assert next_brief(sb, 3).count(PASSWORD["problem"]) == 1
    assert sb.save("general", result(9.5, blocking=[SQL], read="part")).code == 0
    assert sb.run("round").code == 1
    prompt = next_brief(sb, 4)
    assert prompt.count(PASSWORD["problem"]) == prompt.count(SQL["problem"]) == 1
