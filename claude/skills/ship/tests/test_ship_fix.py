"""ship.py and the records of a judge loop whose items say what they are about:
one that ended with an open item about correctness, security or money, or that
cannot be trusted, never reaches a merge."""

from __future__ import annotations

import copy
import json
import sys
from types import SimpleNamespace

import pytest
import ship_judged
import ship_stack
import test_ship_judged as real_loop
from ship_fixtures import BRANCH, SHIP, Sandbox, gates, last_line, refused, ship
from test_ship_stack import stack_state

LOOP_DIR = SHIP.parents[1] / "judge-loop"
KINDS = ("correctness", "security", "money")
ENDED = ("done", "budget", "accepted")
WAITS = (
    f"the judge loop {real_loop.LOOP_DIR} is waiting for the user. An item that is "
    "blocking or about correctness, security or money is still open "
    "(loop.py status)"
)
UNREAD = "The strongest judge was called and has not read the work."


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


def unreadable(path, why, repair="repair it or move it away"):
    return (
        f"cannot read the judge loop's record {path.as_posix()} ({why}): {repair}, "
        "then ship again"
    )


# ---------------------------------------------------------------- one pull request


@pytest.mark.parametrize("outcome", ENDED)
def test_a_new_record_with_only_other_items_passes(sb, outcome):
    new(sb, outcome, [] if outcome == "done" else [item(issue=12)])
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


def test_a_budget_record_honours_a_blocker_the_user_accepted(sb):
    blocker = item("money", "blocking", issue=12)
    new(sb, "budget", [blocker], accepted_open=took(kind="blocking"))
    assert gate_of(sb, "judged")["state"] == "pass"


def test_an_accepted_money_item_shows_in_the_pass_line(sb):
    new(sb, "accepted", [item("money", issue=12)], accepted_open=took())
    gate = gate_of(sb, "judged")
    assert gate["state"] == "pass"
    assert (
        "1 item left (0 blocking, 1 about correctness, security or money)"
        in gate["detail"]
    )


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
    new(sb, "accepted", [{**open_, "issue": 12}], accepted_open=accepted)
    assert gate_of(sb, "judged")["state"] == state


def test_what_the_user_accepted_still_needs_its_issue(sb):
    sb.passed()
    new(sb, "accepted", [item("money")], accepted_open=took())
    assert "1 item that has no issue ([general I1])" in (
        refused(sb, "judged", 1).stdout
    )


def owner_issue(sb):
    """The body of the one issue opened for the owner."""
    [created] = sb.calls("issue create")
    return created[created.index("--body") + 1]


def test_the_owner_is_asked_about_the_serious_item_not_the_nit_beside_it(sb):
    sb.passed()
    new(sb, "blocked", [item(), item("money")])
    assert WAITS in refused(sb, "judged", 3).stdout
    body = owner_issue(sb)
    assert "Stuck findings: general:I2. An item that is blocking or about" in body


@pytest.mark.parametrize(
    ("outcome", "t3", "why"),
    [
        ("blocked", True, f"The owner resumes or accepts it. {UNREAD}"),
        ("blocked", False, "The owner resumes or accepts it."),
        ("spent", True, f"{ship_judged.STOP_WHY['spent']} {UNREAD}"),
        ("spent", False, ship_judged.STOP_WHY["spent"]),
    ],
)
def test_the_owner_reads_why_a_loop_with_nothing_serious_waits(sb, outcome, t3, why):
    sb.passed()
    new(sb, outcome, tier3=T3_CALLED if t3 else {})
    refused(sb, "judged", 3)
    assert f"No finding is named. {why} The judge record is" in owner_issue(sb)


def test_an_accepted_blocking_item_of_an_old_loop_passes_as_before(sb):
    sb.judged("accepted", items={"general:I1": item("money", "blocking", issue=12)})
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
        ([item("money", pr=9)], {}, True),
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


T3_CALLED = {"round": 1, "reasons": ["a"]}


@pytest.mark.parametrize(
    ("items", "t3"), [([item("money", pr=7)], {}), ([], T3_CALLED), ([], {})]
)
def test_a_new_stack_out_of_tokens_waits_for_the_user_too(sb, items, t3):
    path = new(sb, "spent", items, "other", [mine()], tier3=t3)
    done = sb.ship("status", "--json")
    where = path.parent.as_posix()
    assert gates(done)["stack"]["detail"] == (
        f"the stack loop in {where} is waiting for the user: loop.py status"
    )
    assert json.loads(done.stdout)["stop"] is True


def test_the_top_pull_request_asks_once_for_the_judged_gate(sb):
    prs = [mine(pr=6, issue=2, branch="feat/2-lower"), mine()]
    sb.passed()
    new(sb, "blocked", [item("money", pr=7)], prs=prs)
    done = refused(sb, "judged", 3)
    assert "is waiting for the user: loop.py status" in done.stdout
    body = owner_issue(sb)
    assert WAITS in body and "Stuck findings: general:I1." in body
    assert str(sb.tmp) not in body


def test_a_stack_that_waits_is_put_to_the_owner_without_a_local_path(sb):
    prs = [mine(), {"pr": 9, "issue": 2, "branch": "feat/2-top"}]
    items = [item("money", pr=7), item("money", pr=9)]
    new(sb, "blocked", items, "other", prs, branch="feat/2-top")
    sb.judged("skip")
    sb.passed()
    refused(sb, "stack", 3)
    assert ["pr", "edit", "7", "--add-label", "needs-owner"] in sb.all_calls()
    body = owner_issue(sb)
    assert "the judge loop other of its stack is waiting for the user." in body
    assert "general:I1" in body and "general:I2" not in body
    assert str(sb.tmp) not in body


@pytest.mark.parametrize(
    ("outcome", "step"), [("open", "brief"), ("stalled", "status")]
)
def test_a_stack_the_strongest_judge_has_not_read_holds(sb, outcome, step):
    path = new(sb, outcome, folder="other", prs=[mine()], tier3=T3_CALLED)
    gate = gate_of(sb, "stack")
    assert (gate["state"], gate["detail"]) == (
        "fail",
        "the strongest judge was called and has not read the stack: loop.py "
        f"{step} in {path.parent.as_posix()}",
    )
    st = json.loads(path.read_text())
    st["rounds"].append({**st["rounds"][0], "n": 2})  # it has read since
    path.write_text(json.dumps(st))
    assert gate_of(sb, "stack")["state"] == "pass"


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
        "tracked": (
            "files under docs/loops are tracked by git there",
            f"git -C {away.as_posix()} rm -r --cached ':(icase)docs/loops'",
        ),
        "linked": (
            "reached through a link",
            "replace the link with a plain folder",
        ),
    }
    gate = gate_of(sb, "stack")
    if how == "plain":
        assert gate["state"] == "pass", gate
        return
    record = folder / "build" / "state.json"
    assert (gate["state"], gate["detail"]) == ("fail", unreadable(record, *why[how]))


def test_a_git_that_cannot_say_what_is_tracked_holds_the_stack(sb):
    path = new(sb, "budget", folder="other", prs=[mine()])

    def try_git(*args):
        if "ls-files" in args:
            return 128, "", "hint: x\nfatal: detected dubious ownership"
        return ship.run(["git", *args], cwd=sb.work)

    repo = SimpleNamespace(root=sb.work, try_git=try_git)
    pr = {"number": 7}
    found = ship_stack.stack_gate(repo, pr, lambda *a, **k: (a, k))
    why = "git could not say whether it is tracked: fatal: detected dubious ownership"
    repair = f"fix git in {sb.work.as_posix()}"
    assert found == (("stack", "fail", unreadable(path, why, repair)), {})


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
    assert gate["detail"] == (
        f"judge loop {real_loop.LOOP_DIR} not finished (round 1 of 3): loop.py status"
    )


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
    pr = json.loads((sb.fake / "state.json").read_text())["pr"]
    sb.state(pr={**pr, "labels": []}, owner_issues=[])  # the owner has decided
    real_loop.ok(sb.ship("record", "--result", "pass", "--release", "no"))
    assert "1 item that has no issue" in refused(sb, "judged", 1).stdout
    real_loop.filed(sb, "- [ ] general I1: filed as #50")
    done = sb.ship("merge", "--grace", "0")
    assert done.returncode == 0, done.stdout
    assert len(sb.calls("pr merge")) == 1 and last_line(done).startswith("Merged")


@pytest.mark.parametrize("about", ["other", "money"])
def test_the_stack_gate_reads_the_record_of_a_real_stack_loop(sb, about):
    real_loop.repo_file(real_loop.LOOP)
    sb.change("app.py", "a\n", "a\nb\nc\n")
    stack = sb.tmp / "stack.json"
    stack.write_text(json.dumps({"base": "main", "prs": [mine()]}))
    real_loop.start(sb, "--stack", str(stack))
    folder = sb.work / real_loop.FOLDER
    (folder / "criteria.md").write_text("## #1\n\n- it works\n")
    real_loop.rewrite(sb, budget=1)
    left = dict(real_loop.finding("I1", "nit", about), owner_kind="none", pr=7)
    nine = dict(real_loop.ANSWERS[9], verdict="APPROVE", improvements=[left])
    real_loop.ok(real_loop.loop(sb, "brief"))
    (folder / "judge" / "in").mkdir(parents=True, exist_ok=True)
    for judge in real_loop.record(sb)["panel"]:  # a stack takes the full panel
        said = nine if judge == "correctness" else real_loop.ANSWERS[10]
        answer = folder / "judge" / "in" / f"r1_{judge}.txt"
        answer.write_text(json.dumps({**said, "dimensions": {"fit": said["overall"]}}))
        real_loop.ok(real_loop.loop(sb, "save", judge))
    code = real_loop.loop(sb, "round").returncode
    waits = about == "money"
    assert code == (3 if waits else 0)
    gate = gate_of(sb, "stack")
    assert gate["state"] == ("fail" if waits else "pass"), gate
    assert ("is waiting for the user" in gate["detail"]) is waits, gate
    assert waits or "judged in round 1 of the stack" in gate["detail"], gate


@pytest.mark.parametrize("outcome", ["open", "stalled"])
def test_a_lower_pr_held_for_the_strongest_judge_goes_to_the_owner(sb, outcome):
    prs = [mine(), {"pr": 9, "issue": 2, "branch": "feat/2-top"}]
    new(sb, outcome, [], "other", prs, tier3=T3_CALLED, branch="feat/2-top")
    sb.judged("skip")
    sb.passed()
    refused(sb, "stack", 3)
    assert ["pr", "edit", "7", "--add-label", "needs-owner"] in sb.all_calls()
    body = owner_issue(sb)
    assert UNREAD in body and str(sb.tmp) not in body
