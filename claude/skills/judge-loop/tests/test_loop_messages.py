"""Tests of what loop.py says: the owner's items, a wait, a refusal to end, a
moved branch, copied files, an early stop, a dry round and followups.md."""

from __future__ import annotations

import json

import pytest
from loop_fixtures import BRANCH, HERE, item, nine, result
from test_loop_issues import fake_gh, later_entry, pr, pushed_with_pr
from test_loop_owner import LINE, nit, stopped
from test_loop_stack import CRITERIA, ROLE, STACK, build_stack, start_stack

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


@pytest.mark.parametrize("saved", ["some", "all"])
@pytest.mark.parametrize(
    ("kind", "state", "first"),
    [
        ("build", "clean", ""),
        ("build", "dirty", "commit"),
        ("build", "moved", "loop.py brief"),
        ("build", "dirty and moved", "commit"),
        ("build", "reset owner", "fix the open items"),
        ("build", "reset", "fix the open items"),
        ("plan", "clean", ""),
        ("plan", "moved", "loop.py brief"),
        ("plan", "reset", "fix the open items"),
        ("three", "lower", "ship_stack.py update"),
        ("three", "middle", "ship_stack.py update"),
        ("stack", "missing", "git switch feat/11-a"),
        ("stack", "clean", ""),
        ("stack", "moved", "loop.py brief"),
        ("stack", "lower", "ship_stack.py update feat/12-b"),
        ("stack", "lower dirty", "commit"),
    ],
)
def test_follow_pending_steps(sb, kind, state, first, saved):
    plan = kind == "plan"
    where = ("plan", "p1") if plan else ("build", None)
    if kind == "three":
        stack = build_stack(sb, (*STACK, (23, 13, "feat/13-c", "c.py")))
        assert sb.run("start", "build", "--stack", stack).code == 0
        sb.criteria(text=CRITERIA + "## #13\n- c works\n")
    elif kind == "stack":
        start_stack(sb)
    else:
        sb.two_judges()
        if plan:
            sb.start_plan()
        else:
            sb.start_build()
    folder = sb.loopdir(*where)
    path = folder / "plan.md"
    if "reset" in state:
        old = path.read_text() if plan else sb.head()
        assert sb.judge({"general": nine("I1"), "tests": 10}, *where).code == 1
        if plan:
            path.write_text("# Revised plan\n")
        else:
            sb.change("app.py", 4)
    assert sb.run("brief").code == 0
    if "reset" in state:
        if plan:
            path.write_text(old)
        else:
            sb.git("reset", "--hard", old)
    if "moved" in state:
        if plan:
            path.write_text("# Changed plan\n")
        else:
            sb.change("app.py", 5)
    if "dirty" in state and "lower" not in state:
        sb.write("app.py", "edited\n")
    if "lower" in state or state == "middle":
        top = sb.branch()
        _, _, branch, file = STACK[int(state == "middle")]
        sb.git("checkout", "-q", branch)
        sb.change(file, 6)
        sb.git("checkout", "-q", top)
        if "dirty" in state:
            sb.write("b.py", "edited\n")

    if state == "missing":
        sb.git("push", "origin", "feat/11-a")
        sb.git("branch", "-D", "feat/11-a")

    before = json.loads(sb.run("status", "--json").out)
    roles = before["missing"]
    assert roles and not before["saved"]
    if not first:
        no_answers = sb.run("round")
        assert no_answers.code == 3
        assert f"loop.py save {roles[0]}" in no_answers.last
    for role in roles[:1] if saved == "some" else roles:
        run = sb.save(role, 10, *where)
        assert run.code == 0, run
    status = sb.run("status")
    data = json.loads(sb.run("status", "--json").out)
    assert data["next"] == status.last.split("Next: ")[1]
    step = run.last.split("Next: ")[1]
    if first:
        refusal = sb.run("round")
        assert refusal.code == 2, refusal
        for advice in (
            before["next"],
            data["next"],
            step,
            refusal.last.split("Next: ")[1],
        ):
            assert first in advice, advice
            assert "loop.py brief" in advice
            if first != "loop.py brief":
                assert "then loop.py brief" in advice
        assert "Warning:" in run.out and "Warning:" in status.out
        assert data["warnings"]
        if state == "missing":
            for switch in step.split(", then ")[:-1]:
                sb.git(*switch.split()[1:])
        if state == "lower dirty":
            for message in (step, data["next"], refusal.last, sb.run("brief").last):
                assert message.index("commit") < message.index("ship_stack.py update")
        if first == "commit":
            sb.commit()
        if "lower" in state or state == "middle":
            sb.update_stack(step.split("ship_stack.py update ")[1].split()[0])
        elif "reset" in state:
            assert "changes.md" in step
            row = "owner" if "owner" in state else "answered"
            (folder / "changes.md").write_text(f"- r1 [general I1] {row}: checked\n")
            if row == "owner" and "loop.py settle" in step:
                assert "ask the user" in step
                assert (
                    sb.run(
                        "settle",
                        "general",
                        "I1",
                        "--done",
                        "--user-ok",
                        "--note",
                        "accepted",
                    ).code
                    == 0
                )
    else:
        assert "loop.py save" in before["next"]
        assert ("loop.py save" if data["missing"] else "loop.py round") in data["next"]
    command = (
        step.split("loop.py ")[-1 if first else 1].split(",")[0].rstrip(".").split()
    )
    if command[0] == "save":
        sb.answer(command[1], result(10), *where)
    followed = sb.run(*command)
    assert followed.code == 0, followed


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
    back, command = step.rstrip(".").split(", then ")
    for args in (("save", "general"), ("round",), ("brief",)):
        run = sb.run(*args, *which)
        assert run.code == 2
        advice = run.last.split("Next: ")[1].rstrip(".")
        assert advice.split(", or ")[0] == back
        assert ("loop.py start build here" in advice) == (checkout == "work"), advice
    if checkout == "work":
        assert sb.run("start", "build").code == 0
    sb.git("switch", back.split()[-1])
    assert sb.run(*command.split()[1:]).code == 0
