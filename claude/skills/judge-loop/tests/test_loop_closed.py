"""Tests of loop.py: the closed list, later items, close --from and the scope
lines of the project's CLAUDE.md."""

from __future__ import annotations

import json

from loop_fixtures import TIERS, ends, item, loop, nine, result, with_labels

REL = "docs/loops/feat-1-x/build"
SCOPE_CAP = (
    "Scope: the round budget; going past it asks the user (no Judge to 10: or "
    "Judge to the cap: line on main matches this loop)"
)


def answer(overall, blocking=(), improvements=(), later=(), read=None):
    """A judge answer with exactly these lists (result() adds an item to a 9)."""
    data = {
        "overall": overall,
        "dimensions": {"fit": overall},
        "blocking": [item(x) for x in blocking],
        "improvements": [item(x) for x in improvements],
        **TIERS,
    }
    if later:
        data["later"] = [item(x) for x in later]
    if read:
        data["read"] = read
    return json.dumps(with_labels(data)).encode()


def write_map(sb, text):
    (sb.loopdir() / "map.md").write_text(text)


def list_line(run):
    return next(line for line in run.lines if line.startswith("List: "))


def modes(sb):
    return sb.state()["pending"]["modes"]


# Closing the list -------------------------------------------------------------


def test_a_round_with_no_blocking_item_closes_the_list(sb):
    sb.start_build()
    run = sb.judge({"general": result(9, blocking=["B1"], improvements=["I1"])})
    assert run.code == 1, run
    assert not sb.state().get("closed")
    assert not any(line.startswith("List closed") for line in run.lines)
    assert list_line(sb.run("status")).startswith("List: open")
    sb.change("app.py", 4, tag="r2")
    run = sb.judge({"general": nine("I1")})
    assert run.code == 1, run
    assert loop.CLOSED_NOW.format(n=2, rel=REL) in run.lines
    assert sb.state()["closed"] == 2
    status = sb.run("status")
    assert list_line(status).startswith("List: closed in round 2"), status
    data = json.loads(sb.run("status", "--json").out)
    assert (data["closed"], data["later"]) == (2, 0)


def test_a_closed_brief_lists_the_open_items_word_for_word(sb):
    sb.two_judges()
    sb.start_build()
    long = "the parser drops the last line of a file " + "x" * 600
    one = item("T1", problem=long)
    assert sb.judge({"general": 10, "tests": result(9, improvements=[one])}).code == 1
    sb.change("app.py", 4, tag="r2")
    run = sb.run("brief")
    assert run.code == 0, run
    assert modes(sb) == {"general": "changes", "tests": "changes"}
    prompt = brief_prompt(run, "tests", 2)
    assert loop.CLOSED_HEAD.format(k=1) in prompt
    assert "- [T1] improvement" in prompt
    assert f"  problem: {long}" in prompt
    assert "  evidence: evidence T1 at app.py:1" in prompt
    assert "  fix: fix T1" in prompt and "  check: check T1" in prompt
    for line in loop.closed_asks(f"{REL}/followups.md"):
        assert line in prompt
    assert loop.LATER_SCHEMA in prompt
    assert loop.START_FROM_LAST not in prompt
    general = brief_prompt(run, "general", 2)
    assert loop.EMPTY_LIST in general
    assert "- [T1] improvement" not in general


def brief_prompt(run, role, n):
    marker = run.lines.index(f"----- brief {role} r{n} -----")
    return run.lines[marker + 1 : run.lines.index("----- end -----", marker)]


# Later items ------------------------------------------------------------------


def test_a_later_item_does_not_lower_the_score(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    sb.change("app.py", 4, tag="r2")
    assert sb.run("brief").code == 0
    data = answer(9, improvements=["I2"], later=["L1"], read="changes")
    saved = sb.save("general", data)
    ends(
        saved,
        0,
        "Saved: general scored 10 (given 9; 0 blocking, 0 improvements, 2 later)",
    )
    run = sb.run("round")
    ends(run, 1, "Final round: every judge is at 10, 1 of them on earlier work.")
    st = sb.state()
    assert st["rounds"][1]["scores"] == {"general": 10}
    assert st["rounds"][1]["given"] == {"general": 9}
    assert [(e["role"], e["id"], e["round"]) for e in st["later"]] == [
        ("general", "I2", 2),
        ("general", "L1", 2),
    ]
    assert st["items"]["general:I1"]["open"] is False
    assert "general:I2" not in st["items"]
    text = (sb.loopdir() / "followups.md").read_text()
    assert "problem I2" in text and "problem L1" in text
    assert "- [ ] `general I2` (round 2)" in text
    assert str(sb.root) not in text
    run = sb.run("brief")
    assert modes(sb) == {"general": "full"}
    assert sb.save("general", answer(10, later=["L2"], read="full")).code == 0
    run = sb.run("round")
    ends(
        run,
        0,
        "Done: 10 from every judge in 3 rounds. "
        "branch feat/1-x: not pushed. "
        "branch feat/1-x: cannot check its pull request (gh is not installed). "
        "Next: loop.py leftovers --file "
        f"(later items in {REL}/followups.md), push the branch, fix gh "
        "(gh auth status), loop.py finish, then the acceptance test.",
    )
    status = json.loads(sb.run("status", "--json").out)
    assert status["later"] == 3


def test_a_plan_at_its_budget_names_the_later_items_file(sb):
    sb.start_plan("p1")
    sb.set_state("plan", "p1", budget=2)
    assert sb.judge({"general": nine("I1")}, "plan", "p1").code == 1
    folder = sb.loopdir("plan", "p1")
    (folder / "plan.md").write_text("# Plan\n\nstep two\n")
    data = answer(9, improvements=["I1"], later=["L1"])
    run = sb.judge({"general": data}, "plan", "p1")
    ends(run, 0, "Budget used: 2 rounds")
    assert "docs/loops/p1/plan/followups.md" in run.last
    assert "loop.py leftovers --file" in run.last
    assert "problem L1" in (folder / "followups.md").read_text()


def test_a_ten_from_a_part_read_is_still_refused_in_a_closed_round(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    sb.change("app.py", 4, tag="r2")
    assert sb.run("brief").code == 0
    run = sb.save("general", answer(10, read="part"))
    assert run.code == 3, run
    assert "overall" in run.last


# Blocking items reopen --------------------------------------------------------


def test_a_new_blocking_item_reopens_a_judge(sb):
    sb.two_judges()
    sb.start_build()
    write_map(sb, "code | app.py | tests\n")
    assert sb.judge({"general": 10, "tests": nine("T1")}).code == 1
    sb.change("app.py", 4, tag="r2")
    run = sb.judge({"tests": result(9, blocking=["B1"], improvements=["T1"])})
    ends(run, 1, "Fix: 2 items (1 blocking).")
    st = sb.state()
    assert st["rounds"][1]["modes"] == {"general": "skipped", "tests": "changes"}
    assert st["items"]["tests:B1"]["kind"] == "blocking"
    assert st["items"]["tests:B1"]["open"] is True
    sb.change("app.py", 5, tag="r3")
    run = sb.run("brief")
    assert run.code == 0, run
    # general's kept 10 next to tests' blocker is a T3 case: the strongest joins
    assert modes(sb) == {"general": "changes", "tests": "changes", "strongest": "full"}
    assert loop.EMPTY_LIST in brief_prompt(run, "general", 3)
    assert "- [B1] blocking" in brief_prompt(run, "tests", 3)
    assert sb.save("general", answer(10, read="changes")).code == 0
    assert sb.save("tests", answer(10, read="changes")).code == 0
    assert sb.save("strongest", answer(10, read="full")).code == 0
    run = sb.run("round")
    ends(run, 1, "Final round: every judge is at 10, 2 of them on earlier work.")
    st = sb.state()
    assert st["rounds"][2]["scores"] == {"general": 10, "tests": 10, "strongest": 10}
    assert st["items"]["tests:B1"]["open"] is False


def test_an_empty_list_keeps_its_ten(sb):
    sb.two_judges()
    sb.start_build()
    sb.set_state(budget=2)
    write_map(sb, "code | app.py | tests\n")
    assert sb.judge({"general": 10, "tests": nine("T1")}).code == 1
    sb.change("app.py", 4, tag="r2")
    run = sb.judge({"tests": 10})
    ends(run, 1, "Final round: every judge is at 10, 1 of them on earlier work.")
    st = sb.state()
    assert st["rounds"][1]["modes"] == {"general": "skipped", "tests": "changes"}
    assert st["rounds"][1]["scores"] == {"general": 10, "tests": 10}
    assert sb.run("brief").code == 0
    assert modes(sb) == {"general": "full", "tests": "skipped"}
    assert sb.save("general", 10).code == 0
    ends(sb.run("round"), 0, "Done: 10 from every judge in 3 rounds.")


# close --from -----------------------------------------------------------------


def test_close_from_a_round_of_a_running_loop(sb):
    sb.start_build()
    first = result(9, blocking=["B1"], improvements=["I1"])
    assert sb.judge({"general": first}).code == 1
    sb.change("app.py", 4, tag="r2")
    second = result(9, blocking=["B1"], improvements=["I1", "I2"])
    assert sb.judge({"general": second}).code == 1
    assert not sb.state().get("closed")
    run = sb.run("close", "--from", "1")
    ends(
        run,
        0,
        "Closed: the list of round 1; 2 items stay open (1 blocking), 1 moved to "
        f"{REL}/followups.md.",
    )
    st = sb.state()
    assert st["closed"] == 1
    assert st["items"]["general:I1"]["open"] is True
    assert st["items"]["general:I2"]["open"] is False
    assert [(e["id"], e["round"]) for e in st["later"]] == [("I2", 2)]
    assert "problem I2" in (sb.loopdir() / "followups.md").read_text()
    assert list_line(sb.run("status")).startswith("List: closed in round 1")
    again = sb.run("close", "--from", "2")
    ends(again, 2, "Refused: the list is closed since round 1.")
    sb.change("app.py", 5, tag="r3")
    run = sb.run("brief")
    assert loop.CLOSED_HEAD.format(k=1) in brief_prompt(run, "general", 3)


def test_close_from_is_refused_without_a_counted_round_or_with_a_briefed_one(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, blocking=["B1"])}).code == 1
    for value in ("0", "2", "x"):
        run = sb.run("close", "--from", value)
        ends(run, 2, "Refused: --from takes a counted round, 1 to 1.")
    sb.change("app.py", 4, tag="r2")
    assert sb.run("brief").code == 0
    ends(sb.run("close", "--from", "1"), 2, "Refused: round 2 is briefed.")


# Scope lines ------------------------------------------------------------------


def test_without_scope_lines_a_loop_follows_the_round_budget(sb):
    sb.on_base("CLAUDE.md", "Judges: general\n")
    sb.write("CLAUDE.md", "Judges: general\nJudge to 10: `app.py`\n")
    run = sb.start_build()
    assert SCOPE_CAP in run.lines
    assert sb.state()["scope"]["to"] == "cap"
    sb.set_state(budget=1)
    ends(sb.judge({"general": nine("I1")}), 0, "Budget used: 1 round")


def test_a_judge_to_10_line_runs_past_the_budget(sb):
    sb.on_base(
        "CLAUDE.md",
        "# Project\n\nJudge to 10: the hooks (`app.py`, `hooks/`)\n"
        "Judge to the cap: docs, README\n",
    )
    run = sb.start_build()
    assert (
        "Scope: judged to 10, past the round budget (CLAUDE.md:3 on main: app.py "
        "matches app.py)"
    ) in run.lines
    assert sb.state()["scope"]["to"] == "ten"
    sb.set_state(budget=1)
    run = sb.judge({"general": nine("I1")})
    assert loop.PAST_BUDGET.format(n=2) in run.lines
    ends(run, 1, "Fix: 1 item (0 blocking).")
    st = sb.state()
    assert (st["budget"], st["outcome"]) == (2, "open")


def test_a_judge_to_the_cap_line(sb):
    sb.on_base("CLAUDE.md", "Judge to 10: `hooks/`\nJudge to the cap: `app.py`, docs\n")
    run = sb.start_build()
    assert (
        "Scope: the round budget; going past it asks the user (CLAUDE.md:2 on main: "
        "app.py matches app.py)"
    ) in run.lines


def test_a_loop_never_takes_another_loops_to_10(sb):
    sb.on_base("CLAUDE.md", "Judge to 10: plans\n")
    run = sb.start_plan("p1")
    assert (
        "Scope: judged to 10, past the round budget (CLAUDE.md:1 on main: plans "
        "matches this plan loop)"
    ) in run.lines
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    assert sb.run("finish", "--kind", "plan", "--name", "p1").code == 0
    sb.change("app.py", 3)
    run = sb.run("start", "build", "--plan-loop", "p1")
    assert run.code == 0, run
    assert SCOPE_CAP in run.lines
    assert sb.state()["scope"]["to"] == "cap"


def test_scope_lines_in_code_are_not_read():
    text = (
        "```\nJudge to 10: `a.py`\n```\n"
        "    Judge to 10: `b.py`\n"
        "- Judge to the cap: `c.py`, docs\n"
        "judge to 10: d/\n"
    )
    assert loop.scope_lines(text) == [
        ("cap", "`c.py`, docs", 5),
        ("ten", "d/", 6),
    ]
    assert loop.scope_terms("the hooks (`a.py`, `b/`), docs, README and tests.") == [
        "a.py",
        "b/",
        "docs",
        "README",
        "tests",
    ]


def test_escaped_wsl_and_other_absolute_paths_are_not_published():
    share = repr(r"\\wsl.localhost\Linux\home\u\repo\app.py")
    places = [("/home/u/repo", "<repo>"), ("/home/u", "~")]
    assert loop.hide_local(share, places) == "'<repo>/app.py'"
    text = (
        r"/tmp/private/a /home/other/code /var/run/private "
        r"C:\Users\other\x \\server\private\x "
        r"at:/tmp/private/a file://server/private/x '/tmp/a folder/private/x'"
    )
    masked = loop.hide_local(text, places)
    assert "private" not in masked and "other" not in masked and "server" not in masked
    safe = "src/api/app.py:2 https://example.org/a/b ../lib/x.py"
    assert loop.hide_local(safe, places) == safe
