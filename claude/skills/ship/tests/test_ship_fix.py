"""ship.py and the records of a judge loop whose items say what they are about:
one that ended with an open item about correctness, security or money, or that
cannot be trusted, never reaches a merge."""

from __future__ import annotations

import copy
import json
import sys

import pytest
import ship_judged
import test_ship_judged as real_loop
from ship_fixtures import BRANCH, SHIP, Sandbox, gates, last_line, refused
from test_ship_stack import stack_state

LOOP_DIR = SHIP.parents[1] / "judge-loop"
KINDS = ("correctness", "security", "money")
ENDED = ("done", "budget", "accepted")
WAITS = "the judge loop is waiting for the user: loop.py status"


@pytest.fixture
def sb(tmp_path):
    return Sandbox(tmp_path)


def loop_module(name):
    real_loop.repo_file(LOOP_DIR / "tests" / f"{name}.py")
    old = list(sys.path)
    sys.path[:0] = [str(LOOP_DIR), str(LOOP_DIR / "tests")]
    try:
        return __import__(name)
    finally:
        sys.path[:] = old


def item(about="other", kind="improvement", **over):
    return {"kind": kind, "about": about, "open": True, "settled": {}, **over}


def new(sb, outcome="done", items=(), folder=None, prs=None, **fields):
    """A record of schema 2 of the branch; with prs one of a stack."""
    found = {f"general:I{i}": it for i, it in enumerate(items, 1)}
    heads = {str(e["pr"]): sb.head() for e in prs or []}
    rnd = {"n": 1, "commit": sb.head(), "scores": {"general": 9}, "serious": []}
    if prs:
        fields = {"stack": {"base": "main", "prs": prs}, **fields}
    path = sb.judged(
        outcome, items=found, schema=2, rounds=[{**rnd, "heads": heads}], **fields
    )
    if folder:
        target = path.parents[2] / folder / "build" / "state.json"
        target.parent.mkdir(parents=True)
        path = path.rename(target)
    exclude = sb.work / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "docs/\n")
    return path


def mine(**over):
    return {"pr": 7, "issue": 1, "branch": BRANCH, **over}


def gate_of(sb, name):
    done = sb.ship("status", "--json")
    assert "Traceback" not in done.stderr, done.stderr
    return gates(done)[name]


def unreadable(path, why):
    return (
        f"cannot read the judge loop's record {path.as_posix()} ({why}): repair it "
        "or move it away, then ship again"
    )


# ---------------------------------------------------------------- one pull request


@pytest.mark.parametrize("outcome", ENDED)
def test_a_new_record_with_only_other_items_passes(sb, outcome):
    new(sb, outcome, [] if outcome == "done" else [item()])
    assert gate_of(sb, "judged")["state"] == "pass"


@pytest.mark.parametrize("about", KINDS)
def test_a_loop_that_waits_for_the_user_over_a_nit_stops(sb, about):
    new(sb, "blocked", [item(about)])
    assert WAITS in refused(sb, "judged", 3).stdout


@pytest.mark.parametrize("outcome", ENDED)
@pytest.mark.parametrize("about", [*KINDS, "blocking"])
def test_an_ended_loop_with_an_item_nobody_accepted_is_no_record(sb, outcome, about):
    sb.passed()
    open_ = item(kind="blocking") if about == "blocking" else item(about)
    new(sb, outcome, [open_])
    assert real_loop.UNREADABLE in refused(sb, "judged", 1).stdout


def took(about="money", kind="improvement"):
    return {"general:I1": {"kind": kind, "about": about}}


@pytest.mark.parametrize(
    ("open_", "accepted", "state"),
    [
        (item("money"), took(), "pass"),
        (item(), took(), "pass"),
        (item("money"), took("security"), "fail"),
        (item("money", "blocking"), took(), "fail"),
        (item("money", "blocking"), took(kind="blocking"), "pass"),
    ],
    ids=["the same", "now other", "another thing", "now blocking", "was blocking"],
)
def test_what_the_user_accepted_holds_while_it_stays_the_same(
    sb, open_, accepted, state
):
    new(sb, "accepted", [open_], accepted_open=accepted)
    assert gate_of(sb, "judged")["state"] == state


def test_an_accepted_blocking_item_of_an_old_loop_passes_as_before(sb):
    sb.judged("accepted", items={"general:I1": item("money", "blocking")})
    assert gate_of(sb, "judged")["state"] == "pass"


# ---------------------------------------------------------------- a stack


@pytest.mark.parametrize("outcome", ENDED)
def test_an_ended_stack_with_an_item_nobody_accepted_is_no_record(sb, outcome):
    sb.passed()
    path = new(sb, outcome, [item("money", pr=7)], "other", [mine()])
    sb.judged()  # the record of the pull request itself is fine
    text = unreadable(path, "not a readable judge record")
    assert text in refused(sb, "stack", 1).stdout


def test_a_new_stack_that_ended_passes(sb):
    new(sb, "budget", [item(pr=7)], "other", [mine()])
    assert gate_of(sb, "stack")["state"] == "pass"


@pytest.mark.parametrize(
    ("items", "t3", "stop"),
    [
        ([item("money", pr=7)], {}, True),
        ([], {"round": 1, "reasons": ["a"]}, True),
        ([item("money", pr=9)], {}, False),
    ],
    ids=["an item at it", "T3 has not read", "an item above it"],
)
def test_a_new_stack_that_waits_for_the_user_stops(sb, items, t3, stop):
    prs = [mine(), {"pr": 9, "issue": 2, "branch": "feat/2-top"}]
    new(sb, "blocked", items, "other", prs, tier3=t3, branch="feat/2-top")
    done = sb.ship("status", "--json")
    gate = gates(done)["stack"]
    assert (gate["state"], json.loads(done.stdout)["stop"]) == (
        "fail" if stop else "pass",
        stop,
    )
    assert ("is waiting for the user: loop.py status" in gate["detail"]) == stop


# ---------------------------------------------------------------- bad records

BAD_STACKS = {
    "no schema": ({"schema": None}, "its schema is not a number"),
    "schema as text": ({"schema": "2"}, "its schema is not a number"),
    "schema true": ({"schema": True}, "its schema is not a number"),
    "a plan": ({"kind": "plan"}, "not the build loop of the top branch of its stack"),
    "another branch": (
        {"branch": "feat/9-else"},
        "not the build loop of the top branch of its stack",
    ),
    "no serious": (
        {"rounds": [{"n": 1, "heads": {}}]},
        "not a readable judge record",
    ),
}


@pytest.mark.parametrize("name", BAD_STACKS)
def test_a_stack_record_that_does_not_fit_holds(sb, name):
    fields, why = BAD_STACKS[name]
    path = new(sb, "budget", folder="other", prs=[mine()])
    path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))
    gate = gate_of(sb, "stack")
    assert (gate["state"], gate["detail"]) == ("fail", unreadable(path, why))


def test_a_stack_record_of_a_later_kit_names_the_installer(sb):
    path = stack_state(sb, schema=3)
    gate = gate_of(sb, "stack")
    assert (gate["state"], gate["detail"]) == (
        "fail",
        f"cannot read the judge loop's record {path.as_posix()} (written by another "
        "version of the kit): run the installer, then ship again",
    )


@pytest.mark.parametrize("schema", [1, 2])
@pytest.mark.parametrize("how", ["plain", "tracked", "linked"])
def test_a_newer_stack_record_that_may_come_from_anyone_holds(sb, schema, how):
    """#7 has its skip; a second worktree holds a newer record that names it."""
    sb.judged("skip")
    away = sb.tmp / "away"
    sb.git("worktree", "add", "-q", "-b", "feat/2-other", str(away))
    path = new(sb, "done", folder="other", prs=[mine()])
    st = {**json.loads(path.read_text()), "schema": schema}
    path.unlink()
    sb.judged("skip")
    folder = away / "docs" / "loops" / "other"
    target = sb.tmp / "planted" if how == "linked" else folder
    (target / "build").mkdir(parents=True)
    (target / "build" / "state.json").write_text(json.dumps(st))
    if how == "linked":
        folder.parent.mkdir(parents=True)
        folder.symlink_to(target, target_is_directory=True)
    if how == "tracked":
        sb.git("add", "-f", "docs/loops/other/build/state.json", cwd=away)
    why = {
        "tracked": "files under docs/loops are tracked by git there",
        "linked": "reached through a link",
    }
    gate = gate_of(sb, "stack")
    if how == "plain":
        assert gate["state"] == "pass", gate
        return
    record = folder / "build" / "state.json"
    assert (gate["state"], gate["detail"]) == ("fail", unreadable(record, why[how]))


def test_the_record_check_is_the_judge_loops(sb):
    """Each damage the judge loop refuses in the new fields is refused here."""
    bad = loop_module("loop_fixtures").BAD
    path = new(sb, "budget", [item()])
    st = json.loads(path.read_text())
    assert ship_judged.checked(copy.deepcopy(st))
    assert len(bad) >= 15
    for name, damage in bad.items():
        broken = copy.deepcopy(st)
        damage(broken)
        with pytest.raises(ship_judged.Unreadable):
            ship_judged.checked(broken)
            pytest.fail(name)
    # the shapes the judge loop checks elsewhere
    for fields in ({"later": {}}, {"later": ["x"]}, {"rounds": ["x"]}):
        with pytest.raises(ship_judged.Unreadable):
            ship_judged.checked({**copy.deepcopy(st), **fields})


def test_a_record_of_the_kit_before_is_read_as_before(sb):
    record = real_loop.repo_file(LOOP_DIR / "tests" / "old_loop.json")
    old = json.loads(record.read_text())
    path = sb.judged()
    st = json.loads(old["files"]["state.json"])
    path.write_text(json.dumps({**st, "branch": BRANCH, "name": path.parents[1].name}))
    gate = gate_of(sb, "judged")
    assert gate["detail"] == "judge loop not finished (round 1 of 3): loop.py status"


# ---------------------------------------------------------------- with the judge loop


def test_a_nit_about_money_holds_the_merge_until_the_user_accepts_it(sb):
    real_loop.repo_file(real_loop.LOOP)
    sb.change("app.py", "a\n", "a\nb\nc\n")
    real_loop.start(sb, "--panel", "single")
    real_loop.rewrite(sb, budget=1)
    nit = dict(real_loop.finding("I1", "nit", "money"), owner_kind="none")
    assert real_loop.judge_round(sb, 9, verdict="APPROVE", improvements=[nit]) == 3
    assert WAITS in refused(sb, "judged", 3).stdout
    plain = real_loop.loop(sb, "accept", "--note", "taken")
    assert plain.returncode == 3 and "--user-ok" in plain.stdout, plain
    real_loop.ok(real_loop.loop(sb, "accept", "--note", "taken", "--user-ok"))
    real_loop.ok(sb.ship("record", "--result", "pass", "--release", "no"))
    done = sb.ship("merge", "--grace", "0")
    assert done.returncode == 0, done.stdout
    assert len(sb.calls("pr merge")) == 1 and last_line(done).startswith("Merged")
