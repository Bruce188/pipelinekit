"""Tests of loop.py: the kinds of item a project's owner decides (Owner decides:)."""

from __future__ import annotations

import pytest
from loop_fixtures import brief_of, item, loop, result
from test_loop_issues import pushed_with_pr

# These loops go on by the rules of schema 1; test_loop_serious.py has the new ones.
OLD_LOOP = True

LINE = "Owner decides: money\n"
KINDS_RULE = (
    "This project's owner decides items of these kinds: money. Give each item "
    '"owner_kind": the kind it touches, or "none".'
)


def nit(x, kind=None):
    extra = {"label": "nit"}
    if kind is not None:
        extra["owner_kind"] = kind
    return item(x, **extra)


def refused(data, reason):
    with pytest.raises(loop.NoScore) as err:
        loop.check_result(data, "general", {"I1"}, kinds=("money",))
    assert err.value.reason == reason
    assert err.value.reason.split(": ", 1)[1] in loop.WHY_PHRASES


# The line ---------------------------------------------------------------------


def test_the_line_names_kinds_and_drops_the_rest():
    found = loop.parse_switches("Owner decides: Money, security, bad kind!, none\n")
    assert found == [("Owner decides", ["money", "security"], 1, ["bad kind!", "none"])]
    assert loop.owner_kinds([{"key": "Owner decides", "value": ["money"]}]) == ["money"]
    assert loop.owner_kinds([]) == []


# The judges tag each item -----------------------------------------------------


def test_with_kinds_each_item_needs_an_owner_kind():
    refused(result(9, improvements=[nit("I1")]), "improvements[1].owner_kind: missing")
    refused(
        result(9, improvements=[nit("I1", "food")]),
        "improvements[1].owner_kind: not none or a kind of the Owner decides: line",
    )
    refused(
        result(8, blocking=[item("B1", owner_kind=3)]),
        "blocking[1].owner_kind: not none or a kind of the Owner decides: line",
    )
    data = result(9, improvements=[nit("I1", "money"), nit("I2", "none")])
    out = loop.check_result(data, "general", {"I1"}, kinds=("money",))
    assert [e.get("owner_kind") for e in out["improvements"]] == ["money", None]


def test_without_kinds_the_tag_is_not_needed():
    out = loop.check_result(result(9, improvements=[nit("I1")]), "general", {"I1"})
    assert "owner_kind" not in out["improvements"][0]


def test_the_brief_names_the_kinds(sb):
    sb.on_base("CLAUDE.md", LINE)
    sb.start_build()
    run = sb.run("brief")
    assert run.code == 0, run
    _, prompt = brief_of(run, "general", 1)
    assert KINDS_RULE in prompt


def test_without_the_line_the_brief_names_no_kind(sb):
    sb.start_build()
    run = sb.run("brief")
    _, prompt = brief_of(run, "general", 1)
    assert not [line for line in prompt if "owner_kind" in line]


# The stop report ----------------------------------------------------------------


def stopped(sb, kind, line=LINE):
    """Round 1 raises one nit of the given owner kind, which stops the loop."""
    if line:
        sb.on_base("CLAUDE.md", line)
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=[nit("I1", kind)])})
    assert run.code == 0, run
    return run


WAITS = (
    "Waits for the owner: [general I1] (money), a kind the Owner decides: line "
    "names; the pull request stays open. Next: ask the owner (the question tool) "
    "before anything is filed and record the answer with loop.py settle <role> "
    "<id> --note <why> and --done (fixed) or --issue N (an issue opened for it, in "
    "private if it must not be public), then loop.py leftovers --file, push the "
    "branch, open its pull request, loop.py finish, then the acceptance test."
)


def test_an_open_item_of_a_named_kind_waits_for_the_owner(sb):
    run = stopped(sb, "money")
    assert run.last.startswith("Stopped early by all-nits after round 1: "), run
    assert WAITS in run.last
    assert sb.state()["items"]["general:I1"]["owner_kind"] == "money"
    assert sb.run("status").last == run.last


def test_no_open_item_of_a_named_kind_merges(sb):
    run = stopped(sb, "none")
    assert "No open item waits for the owner (Owner decides: money)" in run.last
    assert "Waits for the owner" not in run.last
    assert "owner_kind" not in sb.state()["items"]["general:I1"]


def test_without_the_line_nothing_waits(sb):
    run = stopped(sb, None, line="")
    assert "owner" not in run.last.lower()


def test_finish_names_and_records_what_waits(sb):
    stopped(sb, "money")
    pushed_with_pr(sb, "Follow-up #100")
    assert sb.run("leftovers", "--file").code == 0
    run = sb.run("finish")
    assert run.code == 0, run
    assert "Waits for the owner: [general I1] (money): problem I1" in run.lines, run
    assert "1 item named above waits for the owner" in run.last
    assert run.last.count("Next:") == 1
    assert "loop.py settle <role> <id> --note <why>" in run.last
    assert sb.state()["finished"]["waits"] == ["general:I1"]


def test_a_settled_item_no_longer_waits(sb):
    stopped(sb, "money")
    run = sb.run("settle", "general", "I1", "--issue", "5", "--note", "owner: later")
    assert run.code == 0, run
    assert "Waits for the owner" not in sb.run("status").last


@pytest.mark.parametrize("settled", [{"decided": True}, {"done": True}])
def test_a_later_item_of_a_named_kind_waits_until_settled(settled):
    st = {
        "switches": [{"key": "Owner decides", "value": ["money"]}],
        "items": {},
        "panel": ["general"],
        "rounds": [{"n": 1}],
    }
    loop.add_later(
        st, "general", [{"id": "L1", "problem": "p", "owner_kind": "money"}], 2
    )
    assert st["later"][0]["owner_kind"] == "money"
    assert [key for key, _ in loop.owner_waits(st)] == ["general:L1"]
    st["later"][0].update(settled)
    assert loop.owner_waits(st) == []


def test_repeating_a_later_item_keeps_one_copy_and_its_owner_kind():
    st = {}
    entry = item("L1")
    loop.add_later(st, "correctness+tests", [dict(entry, id="tests:L1")], 2)
    loop.add_later(st, "tests", [dict(entry, owner_kind="money")], 3)
    loop.add_later(st, "tests", [entry], 4)
    assert len(st["later"]) == 1
    assert st["later"][0]["owner_kind"] == "money"


def test_a_new_problem_is_kept_when_a_later_round_reuses_an_id():
    st = {}
    loop.add_later(st, "general", [item("L1", problem="first")], 2)
    loop.add_later(st, "general", [item("L1", problem="second")], 3)
    assert [entry["problem"] for entry in st["later"]] == ["first", "second"]


def test_a_later_none_does_not_clear_the_kind(sb):
    sb.on_base("CLAUDE.md", LINE)
    sb.start_build()
    should = item("I1", label="should", owner_kind="money")
    assert sb.judge({"general": result(9, improvements=[should])}).code == 1
    (sb.loopdir() / "changes.md").write_text("- r1 [general I1] fixed: tried\n")
    sb.change("app.py", 4, tag="r1")
    sb.judge({"general": result(9, improvements=[nit("I1", "none")])})
    assert sb.state()["items"]["general:I1"]["owner_kind"] == "money"


def test_a_plan_loop_holds_nothing_for_the_owner(sb):
    sb.on_base("CLAUDE.md", LINE)
    sb.start_plan()
    run = sb.judge(
        {"general": result(9, improvements=[nit("I1", "money")])},
        kind="plan",
        name="p1",
    )
    assert run.last.startswith("Stopped early"), run
    assert "owner" not in run.last, run


def test_a_blocked_loop_still_names_what_waits_for_the_owner(sb):
    sb.on_base("CLAUDE.md", LINE)
    sb.start_build()
    sb.set_state(budget=1)
    blocker = item("B1", label="blocker", owner_kind="none")
    run = sb.judge(
        {"general": result(8, blocking=[blocker], improvements=[nit("I1", "money")])}
    )
    assert sb.state()["outcome"] == "blocked", run
    assert run.last.startswith("STOP: blocking items left after the last round.")
    assert "Waits for the owner: [general I1] (money)" in run.last, run
    assert run.last.count("Next:") == 1
    assert sb.run("status").last == run.last


def test_a_new_problem_under_a_reused_later_id_gets_its_own_id(sb):
    st = {}
    loop.add_later(st, "general", [item("L1", problem="first")], 2)
    loop.add_later(st, "general", [item("L1", problem="second", owner_kind="money")], 3)
    loop.add_later(st, "general", [item("L1", problem="second")], 4)
    assert [(e["id"], e["problem"]) for e in st["later"]] == [
        ("L1", "first"),
        ("L1-2", "second"),
    ]
    assert st["later"][1]["owner_kind"] == "money"
