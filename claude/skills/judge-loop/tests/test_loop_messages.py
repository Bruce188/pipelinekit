"""Tests of what loop.py says: the owner's items, a wait, a refusal to end, a
moved branch, copied files, an early stop, a dry round and followups.md."""

from __future__ import annotations

import json

import pytest
from loop_fixtures import BRANCH, HERE, item, nine, result
from test_loop_issues import fake_gh, later_entry, pr, pushed_with_pr
from test_loop_owner import LINE, nit, stopped
from test_loop_stack import (
    CRITERIA,
    ROLE,
    STACK,
    build_stack,
    nine_on,
    start_stack,
    tens,
)

REL = "docs/loops/feat-1-x/build"
WAITS = "Waits for the owner: [general I1] (money): problem I1"


def nits(*ids):
    return result(9, improvements=[nit(x) for x in ids])


# The owner's items ------------------------------------------------------------


def test_a_finish_that_stops_names_the_owners_item_and_its_kind(sb):
    stopped(sb, "money")
    pushed_with_pr(sb)
    run = sb.run("finish")
    assert run.code == 3, run
    assert "No issue yet: open item [general I1]" in run.lines
    assert WAITS in run.lines, run
    assert (
        "Next: ask the owner (the question tool) before anything is filed" in run.last
    )


def test_accept_names_the_owners_item_and_its_kind(sb):
    sb.on_base("CLAUDE.md", LINE)
    sb.start_build()
    data = result(8, improvements=[item("I1", owner_kind="money"), nit("I2", "none")])
    assert sb.judge({"general": data}).code == 1
    run = sb.run("accept", "--note", "good enough")
    assert run.code == 0, run
    assert WAITS in run.lines, run
    assert not any("[general I2] (" in line for line in run.lines)
    assert "The pull request stays open" not in run.out


# A wait for the plan usage ----------------------------------------------------


def test_status_says_the_loop_waits_on_the_usage_guard(sb):
    sb.start_build()
    flags = ("--usage-left", "10", "--usage-reset", "2099-01-01T00:00Z")
    assert sb.run("brief", *flags).code == 3
    run = sb.run("status")
    assert run.code == 0, run
    assert run.last.startswith(
        "Open: round 1 of 4 waits on the usage guard until 2099-01-01 00:00 UTC; "
        "no judge starts before (0 of 1 results saved). Next: go on with other work"
    ), run
    assert "missing" not in run.last


# The two refusals to end a loop as done ---------------------------------------


def test_work_without_an_issue_is_refused_the_same_way_in_both_loops(sb):
    sb.start_plan("p1", plan="# Plan\n\n## Left out\n\n- the export\n")
    which = ("--kind", "plan", "--name", "p1")
    plan = sb.judge({"general": 10}, "plan", "p1", which)
    sb.start_build()
    (sb.loopdir() / "changes.md").write_text("- followup: the import\n")
    build = sb.judge({"general": 10}, which=("--kind", "build"))
    form = (
        "Refused: 1 line of {file} has no issue, so the loop cannot end done. "
        "Next: open an issue for each (gh issue create) and add (#N) to its line, "
        "changing nothing else; then loop.py round"
    )
    assert (plan.code, build.code) == (2, 2), (plan, build)
    assert plan.last.startswith(form.format(file="docs/loops/p1/plan/plan.md")), plan
    assert build.last.startswith(form.format(file=f"{REL}/changes.md")), build


# A branch that moved after the brief ------------------------------------------


def test_save_warns_and_round_names_a_branch_that_moved(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    old, new = sb.head(), sb.change("app.py", 4, tag="later")
    run = sb.save("general", nine("I1"))
    assert run.code == 0, run
    moved = f"moved since round 1 was briefed: {BRANCH} {old[:7]} -> {new[:7]}"
    assert moved in run.lines, run
    assert (
        f"Warning: {BRANCH} moved after the judges were briefed, so loop.py round "
        "refuses this round until loop.py brief and the judges ran again."
    ) in run.lines, run
    assert run.last.startswith("Saved: general scored 9 ")
    run = sb.run("round")
    assert run.code == 2 and moved in run.lines, run
    assert run.last == (
        f"Refused: {BRANCH} moved after the judges were briefed. "
        "Next: loop.py brief, then judge again."
    )


@pytest.mark.parametrize("stack", [False, True])
def test_follow_save_commands_after_a_commit(sb, stack):
    if stack:
        start_stack(sb)
    else:
        sb.start_build()
    role = ROLE if stack else "general"
    assert sb.run("brief").code == 0
    sb.change("app.py", 4, tag="later")
    run = sb.save(role, 10)
    assert run.code == 0, run

    def follow(saved):
        steps = saved.last.split("Next: ")[1].rstrip(".").split(", then ")
        for step in steps:
            script, *args = step.split()
            assert script == "loop.py"
            if args[0] == "save":
                sb.answer(args[1], result(10))
            run = sb.run(*args)
            assert run.code == 0, run
        return steps

    assert follow(run) == ["loop.py brief"]
    assert follow(sb.save(role, 10))[-1] == "loop.py round"
    assert sb.rounds() == 1


def test_save_does_not_warn_when_nothing_moved(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    run = sb.save("general", nine("I1"))
    assert "Warning" not in run.out and "moved" not in run.out


# Every problem of a branch ----------------------------------------------------


def test_save_and_finish_refer_to_the_current_unicode_branch(sb):
    sb.git("checkout", "-qb", "fix/é-ß/x")
    sb.start_build()
    assert sb.run("brief").code == 0
    sb.change("app.py", 4, tag="later")
    run = sb.save("general", 10)
    assert run.code == 0, run
    assert "Warning: this branch moved" in run.out
    assert "another branch" not in run.out
    assert sb.judge({"general": 10}).code == 0
    fake_gh(sb, prs=[])
    run = sb.run("finish")
    assert run.code == 3, run
    assert "this branch: not pushed" in run.lines
    assert "this branch: no pull request" in run.lines


def test_finish_lists_an_unfiled_row_and_both_branch_problems(sb):
    sb.start_build()
    (sb.loopdir() / "changes.md").write_text("- followup: the export\n")
    assert sb.judge({"general": nits("I1")}).code == 0
    fake_gh(sb, prs=[])
    run = sb.run("finish")
    assert run.code == 3, run
    assert "Follow-up without an issue: - followup: the export" in run.lines
    assert f"branch {BRANCH}: not pushed" in run.lines
    assert f"branch {BRANCH}: no pull request" in run.lines
    assert "loop.py leftovers --file" in run.last
    assert "push each branch" in run.last


def test_finish_names_the_commits_not_pushed_and_the_missing_pull_request(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    fake_gh(sb, prs=[])
    run = sb.run("finish")
    assert run.code == 3, run
    assert f"branch {BRANCH}: not pushed" in run.lines
    assert f"branch {BRANCH}: no pull request" in run.lines
    sb.git("push", "-q", "-u", "origin", BRANCH)
    sb.change("app.py", 4)
    run = sb.run("finish")
    assert f"branch {BRANCH}: 1 commit not pushed" in run.lines, run
    assert f"branch {BRANCH}: no pull request" in run.lines, run


# The files a build copies from its plan ---------------------------------------


def plan_done(sb, *flags):
    sb.start_plan("p1")
    which = ("--kind", "plan", "--name", "p1")
    if flags:
        assert sb.judge({"general": nits("I1")}, "plan", "p1", which).code == 0
        note = ("--note", "not needed", "--done")
        assert sb.run("settle", "general", "I1", *note, *which).code == 0
        folder = sb.loopdir("plan", "p1")
        (folder / "questions.md").write_text("Q: which?\nA: this\n")
    else:
        assert sb.judge({"general": 10}, "plan", "p1", which).code == 0
    assert sb.run("finish", *which).code == 0
    sb.change()
    return sb.run("start", "build", "--plan-loop", "p1")


def test_start_lists_every_file_it_copies_from_the_plan(sb):
    run = plan_done(sb, "all")
    assert run.code == 0, run
    line = next(x for x in run.lines if "copied from plan loop p1" in x)
    names = "plan.md, criteria.md, questions.md, plan-settled.md and settled.md"
    assert line.startswith(f"{names} copied from plan loop p1; "), line
    for name in names.replace(" and ", ", ").split(", "):
        assert (sb.loopdir() / name).is_file(), name


def test_start_lists_only_the_files_the_plan_has(sb):
    run = plan_done(sb)
    assert run.code == 0, run
    assert any(
        line.startswith(
            "plan.md, criteria.md, plan-settled.md and settled.md copied from plan "
            "loop p1; "
        )
        for line in run.lines
    ), run
    assert not (sb.loopdir() / "questions.md").exists()


# An early stop ----------------------------------------------------------------


def test_status_and_the_report_name_the_rule_that_stopped_the_loop(sb):
    sb.start_build()
    assert sb.judge({"general": nits("I1")}).code == 0
    assert "Outcome: stopped early by all-nits, round 1 of 4" in sb.run("status").lines
    assert json.loads(sb.run("status", "--json").out)["outcome"] == "budget"
    assert sb.run("settle", "general", "I1", "--note", "x", "--issue", "9").code == 0
    pushed_with_pr(sb, "#9")
    run = sb.run("finish")
    assert run.code == 0, run
    report = (sb.loopdir() / "stop-report.md").read_text()
    assert "Outcome: stopped early by all-nits after 1 round." in report
    assert "budget" not in report


def test_a_loop_at_its_budget_still_says_budget(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 0
    assert "Outcome: budget, round 1 of 1" in sb.run("status").lines


# A dry round ------------------------------------------------------------------


def test_round_and_status_mark_a_dry_round(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: all-nits\n")
    sb.start_build()
    run = sb.judge({"general": nits("I1")})
    assert run.code == 1, run
    dry = "Labels r1: 0 blocker, 0 should, 1 nit (dry round); cost: "
    assert any(line.startswith(dry) for line in run.lines), run
    assert any(line.startswith(dry) for line in sb.run("status").lines)


def test_a_round_with_a_real_catch_is_not_dry(sb):
    sb.start_build()
    run = sb.judge({"general": nine("I1")})
    assert "Labels r1: 0 blocker, 1 should, 0 nit; " in run.out
    assert "dry" not in run.out


# followups.md after filing ----------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--one",)])
def test_followups_md_shows_the_numbers_after_filing(sb, flags):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.set_state(closed=1, later=[later_entry(), later_entry(item_id="L2")])
    fake_gh(sb)
    run = sb.run("leftovers", "--file", *flags)
    assert run.code == 0, run
    text = (sb.loopdir() / "followups.md").read_text()
    second = 100 if flags else 101
    assert "- [x] `general L1` (round 1): #100" in text
    assert f"- [x] `general L2` (round 1): #{second}" in text
    assert "open each" not in text and "each has its issue" in text


def test_followups_md_shows_the_number_settle_records(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.set_state(closed=1, later=[later_entry(), later_entry(item_id="L2")])
    run = sb.run("settle", "general", "L1", "--note", "x", "--issue", "7")
    assert run.code == 0, run
    text = (sb.loopdir() / "followups.md").read_text()
    assert "- [x] `general L1` (round 1): #7" in text
    assert "- [ ] `general L2` (round 1)\n" in text
    assert "open each one without a number as an issue" in text
    run = sb.run("settle", "general", "L2", "--note", "x", "--done")
    text = (sb.loopdir() / "followups.md").read_text()
    assert "- [x] `general L2` (round 1): done" in text


# Docs -------------------------------------------------------------------------


def test_the_docs_agree_with_the_split_and_the_branch_checks():
    skill = (HERE.parent / "SKILL.md").read_text()
    assert "Past 240 kB outside the final round" not in skill
    assert "Past 240 kB, unless it is a final full read, " in skill
    text = (HERE.parent / "references" / "follow-ups.md").read_text()
    flat = " ".join(text.split())
    assert "A local path as remote counts as GitHub" in flat
    assert "Refused" in flat and "exits 1. Open the issues" not in flat


def test_a_build_with_one_round_splits_the_test_hunks(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
    sb.write("big.py", "".join(f"code_{i} = {i}  # {'x' * 60}\n" for i in range(2500)))
    sb.write(
        "tests/test_big.py",
        "".join(f"check_{i} = {i}  # {'x' * 60}\n" for i in range(2500)),
    )
    sb.start_build()
    assert sb.run("brief").code == 0
    assert (sb.loopdir() / "hunks-with-tests.patch").is_file()


def test_a_remote_at_a_local_path_still_needs_a_pull_request(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.git("push", "-q", "-u", "origin", BRANCH)
    fake_gh(sb, prs=[])
    run = sb.run("finish")
    assert run.code == 3 and f"branch {BRANCH}: no pull request" in run.lines, run
    fake_gh(sb, prs=[pr(4)])
    assert sb.run("finish").code == 0


def test_hidden_checkout_status(sb):
    sb.git("checkout", "-qb", "fix/é-ß/x")
    sb.start_build()
    name = sb.loopdir().parent.name
    assert "Branch: this branch, base main" in sb.run("status").lines
    sb.git("checkout", "-qb", "fix/ø")
    run = sb.run("status", "--kind", "build", "--name", name)
    assert "Branch: another branch, base main" in run.lines


def test_hidden_checkout_finish(sb):
    sb.git("checkout", "-qb", "fix/é-ß/x")
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    name = sb.loopdir().parent.name
    sb.git("checkout", "-qb", "fix/ø")
    run = sb.run("finish", "--kind", "build", "--name", name)
    assert run.code == 2
    assert "another branch, this branch is checked out" in run.last
    assert (
        "check out the branch named in the branch field of "
        f"docs/loops/{name}/build/state.json" in run.last
    )
    assert "é" not in run.out and "ø" not in run.out


@pytest.mark.parametrize("pushed", [True, False])
@pytest.mark.parametrize("command", ["finish", "abandon"])
def test_branch_steps_when_gh_fails(sb, command, pushed):
    sb.start_build()
    if command == "finish":
        assert sb.judge({"general": 10}).code == 0
    if pushed:
        sb.git("push", "-q", "-u", "origin", BRANCH)
    fake_gh(sb, fail=True)
    run = sb.run(command, *([] if command == "finish" else ["--note", "stop"]))
    assert run.code == 3 and "cannot check its pull request" in run.out
    assert ("push each branch" in run.last) == (not pushed), run.last
    assert "open its pull request" not in run.last
    assert run.last.count("fix gh (gh auth status)") == 1


@pytest.mark.parametrize("budget", [1, 4])
def test_owner_comes_before_every_filing_offer(sb, budget):
    sb.on_base("CLAUDE.md", LINE)
    sb.start_build()
    sb.set_state(budget=budget)
    money = item("I1", label="should", owner_kind="money")
    counted = sb.judge({"general": result(8, improvements=[money])})
    if budget == 1:
        assert sb.state()["outcome"] == "budget"
        offers = [
            sb.run("leftovers"),
            sb.run("leftovers", "--dir"),
            counted,
            sb.run("status"),
            sb.run("finish"),
        ]
        (sb.loopdir() / "changes.md").write_text("- followup: the export\n")
        offers.append(sb.run("finish"))
        sb.filed(number=42)
        pushed_with_pr(sb, body="Follow-up #42")
        unfiled = sb.run("finish")
        assert "followup: row has no issue" in unfiled.last, unfiled
        offers.append(unfiled)
    else:
        offers = [sb.run("abandon", "--note", "stop")]
    offers.append(sb.run("leftovers", "--one"))
    for run in offers:
        assert "loop.py leftovers --file" in run.last, run
        assert "ask the owner" in run.last.split("loop.py leftovers --file")[0], (
            run.last
        )


def pending_cases():
    for kind in ("build", "from-plan", "plan", "stack", "three"):
        states = ["clean", "moved", "reset answered", "reset owner"]
        if kind in ("stack", "three"):
            states.append("lower")
            if kind == "three":
                states.append("middle")
            yield kind, "missing"
            yield kind, "unknown"
            yield kind, "section"
        if kind == "from-plan":
            yield kind, "copy"
        yield kind, "empty"
        for state in states:
            yield kind, state
            yield kind, f"{state} dirty"


def pending_setup(sb, kind, state):
    plan = kind == "plan"
    stack = kind in ("stack", "three")
    where = ("plan", "p1") if plan else ("build", None)
    if stack:
        prs = STACK
        if kind == "three":
            prs = (*STACK, (23, 13, "feat/13-c", "c.py"))
        assert sb.run("start", "build", "--stack", build_stack(sb, prs)).code == 0
        sb.criteria(text=CRITERIA + "## #13\n- c works\n")
        file = prs[-1][-1]
    else:
        sb.two_judges()
        file = "app.py"
        if plan:
            sb.start_plan()
            file = "README.md"
        elif kind == "from-plan":
            sb.start_plan()
            assert sb.judge({"general": 10, "tests": 10}, "plan", "p1").code == 0
            assert sb.run("finish").code == 0
            sb.start_build("--plan-loop", "p1")
        else:
            sb.start_build()
    folder = sb.loopdir(*where)
    path = folder / "plan.md"
    criteria = folder / "criteria.md"
    original = criteria.read_bytes()
    if "reset" in state:
        old = path.read_bytes() if plan else sb.head()
        scores = (
            tens(**{ROLE: nine_on(21)})
            if stack
            else {"general": nine("I1"), "tests": 10}
        )
        judged = sb.judge(scores, *where)
        assert judged.code == 1, judged
        if plan:
            path.write_text("# Revised plan\n")
        else:
            sb.change(file, 4)
    brief = sb.run("brief")
    assert brief.code == 0, brief
    if "reset" in state:
        if plan:
            path.write_bytes(old)
        else:
            sb.git("reset", "--hard", old)
    if "moved" in state or state in ("empty", "section"):
        if plan:
            path.write_text("# Changed plan\n")
        else:
            sb.change(file, 5)
    if state.startswith(("lower", "middle")):
        top = sb.branch()
        _, _, branch, lower_file = STACK[int(state.startswith("middle"))]
        sb.git("switch", branch)
        sb.change(lower_file, 6)
        sb.git("switch", top)
    if "dirty" in state:
        sb.write(file, "edited\n")
    if state in ("missing", "unknown"):
        ref = "feat/11-a" if state == "missing" else "feat/11-a:refs/pull/21/head"
        sb.git("push", "origin", ref)
        sb.git("branch", "-D", "feat/11-a")
    if state in ("empty", "section"):
        criteria.write_text("" if state == "empty" else "## #11")
    if state == "copy":
        path.write_text("changed")
    return where, original


def follow_repairs(sb, step, where, original, state):
    folder = sb.loopdir(*where)
    if "changes.md" in step:
        role = ROLE if sb.state(*where).get("stack") else "general"
        row = "owner" if "owner" in state else "answered"
        (folder / "changes.md").write_text(f"- r1 [{role} I1] {row}: checked\n")
        if row == "owner":
            assert step.index("ask the user") < step.index("loop.py settle")
            args = step.split("loop.py settle ")[1].split(" or with")[0]
            args = (
                args.replace("<role>", role)
                .replace("<id>", "I1")
                .replace("<answer>", "accepted")
            )
            settled = sb.run("settle", *args.split())
            assert settled.code == 0, settled
        step = step.rsplit(", then ", 1)[1]
    for part in step.rstrip(".").split(", then "):
        if part == "commit":
            sb.commit()
        elif part.startswith("git switch "):
            sb.git(*part.split()[1:])
        elif "ship_stack.py update " in part:
            sb.update_stack(part.split("ship_stack.py update ")[1].split()[0])
        elif "from pull request" in part:
            branch, number = part.split()[1], part.split()[-1].strip("#")
            sb.git("fetch", "origin", f"refs/pull/{number}/head:{branch}")
        elif part.startswith("restore "):
            target, source = part.removeprefix("restore ").split(" from ")
            (sb.root / target).write_bytes((sb.root / source).read_bytes())
        elif "criteria.md" in part:
            (folder / "criteria.md").write_bytes(original)
        else:
            assert part.startswith(("loop.py brief", "loop.py status")), part
            followed = sb.run(*part.split()[1:])
            assert followed.code == 0, followed


@pytest.mark.parametrize("saved", ["none", "some", "all"])
@pytest.mark.parametrize("kind,state", tuple(pending_cases()))
def test_follow_pending_steps(sb, kind, state, saved):
    where, original = pending_setup(sb, kind, state)
    roles = json.loads(sb.run("status", "--json").out)["missing"]
    count = {"none": 0, "some": 1, "all": len(roles)}[saved]
    for role in roles[:count]:
        run = sb.save(role, 10, *where)
        assert run.code == 0, run
    status = sb.run("status")
    data = json.loads(sb.run("status", "--json").out)
    step = data["next"]
    assert status.last.split("Next: ")[1] == step
    assert len(data["saved"]) == count
    if state.startswith("clean") and ("dirty" not in state or kind == "plan"):
        # A partial round offers one missing save. The save names the rest.
        if data["missing"]:
            refusal = sb.run("round")
            assert refusal.code == 3, refusal
            assert "loop.py save" in step and "loop.py save" in refusal.last
            if "loop.py brief" in step:
                args = step.split("loop.py brief")[1].split(" prints")[0]
                assert sb.run("brief", *args.split()).code == 0
            role = data["missing"][0]
            assert role in refusal.last
            sb.answer(role, result(), *where)
            args = refusal.last.split("loop.py save ")[1].split(role)[0]
            run = sb.run("save", *args.split(), role)
        else:
            assert step == run.last.split("Next: ")[1]
        assert run.code == 0, run
        for part in run.last.split("Next: ")[1].rstrip(".").split(", then "):
            args = part.split()[1:]
            if args[0] == "save":
                sb.answer(args[-1], result(), *where)
            followed = sb.run(*args)
            assert followed.code == 0, followed
        assert args[0] == "round"
        return
    refusal = sb.run("round")
    assert refusal.code == 2, refusal
    if not count:
        run = sb.save(roles[0], 10, *where)
    assert run.code == 0 and "Warning:" in run.out and data["warnings"], run
    # Equal instructions need a single execution against this checkout.
    assert step == run.last.split("Next: ")[1]
    assert step.rstrip(".") == refusal.last.split("Next: ")[1].rstrip(".").removesuffix(
        ", then judge again"
    )
    if state != "moved" and not (kind == "plan" and state == "moved dirty"):
        brief = sb.run("brief")
        assert brief.code == 2, brief
        assert brief.last.split("Next: ")[1] == step
    if state == "unknown":
        assert step.endswith("loop.py status.")
    follow_repairs(sb, step, where, original, state)


def test_unreadable_plan_does_not_block_status_or_save(sb):
    sb.start_plan()
    assert sb.run("brief").code == 0
    plan = sb.loopdir("plan", "p1") / "plan.r1.md"
    plan.unlink()
    plan.mkdir()
    assert sb.run("status").code == 0
    assert sb.save("general", 10, "plan", "p1").code == 0
    assert sb.run("round").code == 2


def test_hidden_branch_elsewhere_in_abandon(sb):
    sb.git("checkout", "-qb", "fix/é-ß/x")
    sb.start_build()
    name = sb.loopdir().parent.name
    sb.git("checkout", "-qb", "fix/ø")
    run = sb.run("abandon", "--kind", "build", "--name", name, "--note", "stop")
    assert run.code == 3, run
    assert "another branch: not pushed" in run.lines


def test_pending_on_other_hidden_checkout(sb):
    sb.git("checkout", "-qb", "fix/é-ß/x")
    sb.start_build()
    name = sb.loopdir().parent.name
    assert sb.run("brief").code == 0
    sb.git("checkout", "-qb", "fix/ø")
    sb.change("app.py", 5)
    run = sb.run("status", "--kind", "build", "--name", name)
    assert "this branch moved" not in run.out
    assert f"docs/loops/{name}/build/state.json" in run.last


def test_hidden_release_branch_stays_hidden(sb):
    branch = "release/é-ß/x"
    sb.git("checkout", "-qb", branch)
    run = sb.start_build()
    assert branch not in run.out
    assert branch not in sb.run("brief").out


def test_gh_error_text_cannot_supply_a_branch_step(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.git("push", "-q", "-u", "origin", BRANCH)
    sb.fake_gh(code=1, err="server is missing follow-ups data")
    run = sb.run("finish")
    assert run.code == 3
    assert run.last.endswith("Next: fix gh (gh auth status); then loop.py finish.")


@pytest.mark.parametrize(
    "checkout", ["work", "base", "detached", "dirty", "empty", "open"]
)
def test_follow_checkout_steps(sb, checkout):
    sb.start_build()
    assert sb.run("brief").code == 0
    which = ("--kind", "build", "--name", sb.loopdir().parent.name)
    if checkout == "base":
        sb.git("switch", "main")
    elif checkout == "detached":
        sb.git("switch", "--detach")
    else:
        sb.git("switch", "-c", "feat/2-y", "main" if checkout == "empty" else "HEAD")
        if checkout == "dirty":
            sb.write("app.py", "other work")
        if checkout == "open":
            sb.start_build(lines=4)
    status = sb.run("status", *which)
    step = json.loads(sb.run("status", "--json", *which).out)["next"]
    assert status.last.endswith(step)
    back, command = step.rstrip(".").rsplit(", then ", 1)
    for args in (("save", "general"), ("round",), ("brief",)):
        run = sb.run(*args, *which)
        assert run.code == 2
        advice = run.last.split("Next: ")[1].rstrip(".")
        assert advice.split(", or ")[0] == back
        assert ("loop.py start build here" in advice) == (checkout == "work"), advice
    if checkout == "work":
        assert sb.run("start", "build").code == 0
    if checkout == "dirty":
        assert back.startswith("git stash, then ")
        sb.git("stash")
    sb.git("switch", back.split()[-1])
    assert not sb.git("status", "--porcelain", "--untracked-files=no")
    assert sb.run(*command.split()[1:]).code == 0


def test_skipped_save_lists_items_after_reset(sb):
    sb.two_judges()
    sb.start_build()
    old = sb.head()
    folder = sb.loopdir()
    (folder / "map.md").write_text("code | app.py | tests\n")
    assert sb.judge({"general": 10, "tests": nine("T1")}).code == 1
    sb.change("app.py", 4)
    assert sb.run("brief").code == 0
    sb.git("reset", "--hard", old)
    run = sb.save("general", 10)
    assert run.code == 2 and "skipped" in run.last
    assert "for each item listed above" in run.last
    assert "[tests T1] holds the round" in run.out
    (folder / "changes.md").write_text("- r1 [tests T1] answered: checked\n")
    assert sb.run("brief").code == 0


def test_finish_after_fetching_missing_merged_head(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    sb.git("push", "origin", BRANCH)
    remote = f"--git-dir={sb.origin}"
    tree = sb.git("rev-parse", "HEAD^{tree}")
    head = sb.git(remote, "commit-tree", tree, "-p", sb.head(), "-m", "later")
    sb.git(remote, "update-ref", "refs/pull/7/head", head)
    sb.git("push", "origin", "--delete", BRANCH)
    assert not sb.git("rev-parse", "--verify", "-q", f"{head}^{{commit}}", check=False)
    fake_gh(sb, prs=[dict(pr(7, "MERGED"), headRefOid=head)])
    stopped = sb.run("finish")
    assert stopped.code == 3, stopped
    step = stopped.last.split("Next: ")[1]
    assert "git fetch origin refs/pull/7/head" in step, step
    fetch, retry = step.rstrip(".").split("; then ")
    sb.git(*fetch.split("git ")[1].split())
    assert sb.run(*retry.split()[1:]).code == 0
