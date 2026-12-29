"""Follow the steps printed by the loop, in a real checkout with a local origin."""

import json
import re
import shutil
from contextlib import contextmanager
from functools import cache

import pytest
from loop_fixtures import BRANCH, item, loop, nine, result
from test_loop_messages import (
    ROLE,
    STACK,
    fake_gh,
    follow_repairs,
    nine_on,
    plan_done,
    pr,
    start_stack,
    tens,
)
from test_loop_sweep import sweep_file


def advice(run):
    assert "Next: " in run.last, run
    return run.last.split("Next: ")[1]


@pytest.mark.parametrize("problem", ["dirty", "criteria", "copy", "stack"])
def test_before_first_brief(sb, problem):
    if problem == "stack":
        start_stack(sb)
        top = sb.branch()
        sb.git("switch", STACK[0][2])
        sb.change("a.py", 6)
        sb.git("switch", top)
    elif problem == "copy":
        assert plan_done(sb).code == 0
        (sb.loopdir() / "plan.md").write_text("changed")
    else:
        sb.start_build()
    path = sb.loopdir() / "criteria.md"
    original = path.read_bytes()
    if problem == "dirty":
        sb.write("app.py", "edited")
    if problem == "criteria":
        path.write_text("")
    step = advice(sb.run("status"))
    assert sb.run("brief").code == 2
    follow_repairs(
        sb,
        step.replace(" --kind build --name feat-1-x", ""),
        ("build", None),
        original,
        problem,
    )


@pytest.mark.parametrize("state", ["held", "changed", "waiting", "sweep"])
def test_settle_step(sb, state):
    extra = result(10, improvements=[item("I1", needed_for_10=False)])
    if state in ("held", "changed"):
        sb.start_plan(plan="# Plan\n\n## Left out\n\n- export\n")
        assert sb.judge({"general": extra}, "plan", "p1").code == 2
        if state == "changed":
            (sb.loopdir("plan", "p1") / "plan.md").write_text("# Revised\n")
            assert sb.run("round").code == 2
            assert "loop.py brief" in advice(sb.run("status"))
    else:
        sb.sweep = state == "sweep"
        sb.start_build()
        if sb.sweep:
            assert sb.run("brief").code == 0
            sweep_file(sb, ())
            assert sb.run("sweep", "save").code == 0
        assert sb.judge({"general": nine("I1")}).code == 1
        if sb.sweep:
            sb.change("other.py", 10)
            score = result(
                10, read="changes", improvements=[item("I1", needed_for_10=False)]
            )
            assert sb.judge({"general": score}).code == 1
            assert sb.run("brief").code == 0
            assert loop.open_sweep(sb.state())
        else:
            assert sb.run("wait").code == 0
    run = sb.run("settle", "general", "I1", "--note", "checked", "--done")
    assert run.code == 0, run
    assert advice(run) == advice(sb.run("status"))
    where = ("plan", "p1") if state in ("held", "changed") else ("build", None)
    follow(sb, sb.state(*where), where, advice(run))


@pytest.mark.parametrize("state", ["missing", "moved", "wait"])
def test_close_and_wait(sb, state):
    sb.start_build()
    st = sb.state()
    if state == "wait":
        sb.git("switch", "main")
        step = advice(sb.run("wait"))
        assert step.startswith("go on with other work")
        assert step.index("check out") < step.index("loop.py brief")
    else:
        assert sb.run("brief").code == 0
        if state == "moved":
            sb.change("app.py", 4)
        step = advice(sb.run("close", "--from", "1"))
        assert sb.run("round").code in (2, 3)
        assert step == advice(sb.run("status"))
        st = sb.state()
    follow(sb, st, ("build", None), step)


def test_finish_deleted_branch(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    fake_gh(sb, prs=[dict(pr(7, "MERGED"), headRefOid=sb.head())])
    sb.git("switch", "main")
    sb.git("branch", "-D", BRANCH)
    assert sb.run("abandon", "--note", "merged", "--kind", "build").code == 2
    step = advice(sb.run("finish"))
    restore, checkout = step.rstrip(".").split(", then ")
    sb.git(*restore.split()[1:])
    sb.git("switch", checkout.split()[-1])
    assert sb.run("finish").code == 0


OUTCOMES = (
    "open",
    "stalled",
    "ask",
    "blocked",
    "spent",
    "done",
    "budget",
    "accepted",
    "abandoned",
    "skip",
)
STATES = (
    *OUTCOMES,
    "briefed",
    "counted",
    "held",
    "sweep",
    "waiting",
    "final",
    "finished",
)
CHECKOUTS = (
    "own",
    "dirty",
    "other",
    "base",
    "detached",
    "conflict",
    "deleted",
    "remote",
)
IMPOSSIBLE = {
    "plan": {"skip": "skip creates a build", "stalled": "plans ask"},
    "build": {"held": "only plans hold a counted round", "ask": "builds stall"},
    "stack": {
        "held": "only plans hold a counted round",
        "ask": "builds stall",
        "skip": "skip creates a single build",
    },
}


def pull_requests(sb):
    fake_gh(sb, prs=[pr(n, body="#100") for n in (7, 21, 22)])


def prepare(sb, kind, state):
    plan = kind == "plan"
    stack = kind == "stack"
    where = ("plan", "1-plan") if plan else ("build", None)
    sb.sweep = state == "sweep"
    if state in ("blocked", "budget"):
        sb.on_base("CLAUDE.md", "Judge rounds: 1\n")
    if state == "skip":
        sb.change()
        assert sb.run("skip", "--reason", "small", "--user-ok").code == 0
        return
    if stack:
        start_stack(sb)
    elif plan:
        sb.start_plan(
            "1-plan",
            plan="# Plan\n\n## Left out\n\n- export\n"
            if state == "held"
            else "# Plan\n",
        )
    else:
        sb.start_build()
    if state == "open":
        return
    if state in ("briefed", "sweep", "waiting"):
        assert sb.run("wait" if state == "waiting" else "brief").code == 0
        return
    if state in ("abandoned", "finished") and not plan:
        sb.git("push", "-q", "origin", *loop.loop_branches(sb.state()))
        pull_requests(sb)
    if state == "abandoned":
        assert sb.run("abandon", "--note", "stop").code == 0
        return
    role = ROLE if stack else "general"
    data = nine_on(22) if stack else nine("I1")
    if state in ("held", "done", "finished"):
        data = result(10)
    if state == "blocked":
        data = result(9, blocking=[item("B1", pr=22) if stack else "B1"])
    scores = tens(**{role: data}) if stack else {role: data}
    if state == "spent":
        assert sb.run("brief").code == 0
        for judge, score in scores.items():
            sb.answer(judge, result(10) if score == 10 else score, *where)
            assert (
                sb.run("save", judge, "--tokens", 2500000 if judge == role else 1).code
                == 0
            )
        assert sb.run("round").code == 3
    else:
        run = sb.judge(scores, *where)
        assert run.code != 2 or state == "held", run
    if state == "finished":
        assert sb.run("finish").code == 0
    if state == "accepted":
        assert sb.run("accept", "--note", "enough").code == 0
    if state in ("stalled", "ask"):
        sb.set_state(*where, outcome=state, streak=2)
    if state == "final":
        if plan:
            (sb.loopdir(*where) / "plan.md").write_text("# Improved\n")
        else:
            sb.change("other.py", 4)
        roles = loop.round_judges(sb.state(*where))
        assert (
            sb.judge({r: result(10, read="changes") for r in roles}, *where).code == 1
        )
        assert sb.state(*where)["final"]
    if state == "held":
        assert sb.state(*where)["held"]


def move(sb, checkout, branch, file):
    if checkout == "deleted":
        if branch == STACK[-1][2]:
            sb.git("push", "origin", f"{branch}:refs/pull/22/head")
        else:
            sb.git("tag", "other-tip", branch)
    if checkout == "dirty":
        sb.write(file, "edit")
    elif checkout == "detached":
        sb.git("switch", "--detach")
    elif checkout in ("other", "conflict"):
        sb.git("switch", "-c", "other")
        if checkout == "conflict":
            sb.change(file, 7)
            sb.write(file, "unsaved")
    elif checkout != "own":
        sb.git("switch", "main")
        if checkout == "remote":
            sb.git("update-ref", f"refs/remotes/origin/{branch}", branch)
        if checkout == "deleted":
            sb.git("update-ref", "-d", f"refs/remotes/origin/{branch}")
        if checkout in ("remote", "deleted"):
            sb.git("branch", "-D", branch)


@pytest.mark.parametrize("kind", ["build", "plan", "stack"])
@pytest.mark.parametrize("state", STATES)
def test_follow_next(sb, kind, state):
    if reason := IMPOSSIBLE[kind].get(state):
        pytest.skip(reason)
    prepare(sb, kind, state)
    where = (
        ("plan", "1-plan") if kind == "plan" else ("build", sb.loopdir().parent.name)
    )
    st = sb.state(*where)
    assert st["outcome"] == (
        state if state in OUTCOMES else "done" if state == "finished" else "open"
    )
    assert set(OUTCOMES) == set(loop.OUTCOMES)
    for checkout in ("own",) if kind == "plan" else CHECKOUTS:
        with checkout_copy(sb):
            file = STACK[-1][-1] if kind == "stack" else "app.py"
            move(sb, checkout, st["branch"], file)
            if st.get("finished") or st["outcome"] == "abandoned":
                pull_requests(sb)
            else:
                fake_gh(sb, prs=[])
            check_messages(sb, st, where, checkout)


@contextmanager
def checkout_copy(sb):
    """Each distinct sequence starts with the same files, refs and index."""
    original = sb.root
    sb.root = shutil.copytree(original, original.with_name(original.name + "-copy"))
    sb.mp.chdir(sb.root)
    try:
        yield
    finally:
        sb.mp.chdir(original)
        shutil.rmtree(sb.root)
        sb.root = original


def check_messages(sb, st, where, checkout):
    which = ("--kind", where[0], "--name", where[1])
    role = loop.round_judges(st)[0]
    # The five probes see the same Git checkout. Share its read-only
    # queries until we actually start following the printed instructions.
    ctx = loop.Ctx()
    ctx.git.run = cache(ctx.git.run)
    with sb.mp.context() as mp:
        mp.setattr(loop.Ctx, "__init__", lambda self: vars(self).update(vars(ctx)))
        steps = messages(sb, st, which, role)
    for step, args in steps.items():
        with checkout_copy(sb):
            fake_gh(sb, prs=[])
            (sb.bin / "gh.next").write_text("100")
            try:
                follow(sb, st, where, step)
            except AssertionError as error:
                raise AssertionError((checkout, args, step)) from error

    # A successful save changes the round. Follow its advice in place,
    # after the read-only cases and outside their Git cache.
    if st["pending"]:
        saved = sb.save(role, 10, *where, which)
        assert saved.code == (0 if checkout in ("own", "dirty") else 2), saved
        follow(sb, st, where, advice(saved))


def messages(sb, st, which, role):
    status = advice(sb.run("status", *which))
    assert json.loads(sb.run("status", "--json", *which).out)["next"] == status
    steps = {}
    for args in (("status",), ("leftovers",), ("round",), ("finish",), ("save", role)):
        if args[0] == "save" and st["pending"]:
            continue  # exercised separately after the save
        step = status if args[0] == "status" else advice(sb.run(*args, *which))
        if st["outcome"] in ("skip", "abandoned") or st.get("finished"):
            assert f"check out {st['branch']}" not in step
        steps.setdefault(step, args)
    return steps


ACTION = re.compile(
    r"git (?:stash|branch [^,]+|fetch [^;]+)|check out [^,;]+|restore [^,]+|"
    r"push (?:each|the) branch|open its pull request|fix (?:these|only its) items|"
    r"gh issue create|\bcommit\b|loop\.py (?:save [\w+-]+|save <role>|"
    r"sweep save|leftovers --file|[a-z]+)"
)


def follow(sb, st, where, step, retry=True):
    branches = list(loop.loop_branches(st))
    # Take the primary path when the message also offers a different loop
    # or recording an issue by hand.
    step = step.split(", or loop.py start")[0]
    step = re.sub(r" \(loop.py settle [^)]+\)", "", step)
    actions = ACTION.findall(step.rstrip("."))
    assert sum(a.startswith("loop.py ") for a in actions) == step.count("loop.py ")
    assert sum(a.startswith("git ") for a in actions) == step.count("git ")
    for action in actions:
        if action.startswith("git "):
            sb.git(*action.split()[1:])
        elif action == "check out a work branch":
            sb.git("switch", "-c", "feat/2-work")
        elif action == "check out its branch":
            sb.git("switch", st["branch"])
        elif action.startswith("check out "):
            sb.git("switch", action.split()[2])
            assert not sb.git("status", "--porcelain", "--untracked-files=no")
        elif action.startswith("restore "):
            if st.get("stack"):
                assert action.endswith("from pull request #22")
                sb.git("fetch", "origin", f"refs/pull/22/head:{st['branch']}")
            else:
                assert not (st["commit"] or st["pending"])
                sb.git("branch", st["branch"], "other-tip")
        elif action.startswith("fix "):
            if where[0] == "plan":
                (sb.loopdir(*where) / "plan.md").write_text("# Fixed\n")
            else:
                sb.write("fix.py", "fixed")
        elif action == "commit":
            if "build docs/loops" in step:
                sb.write("app.py", "built")
            sb.commit()
        elif action == "gh issue create":
            path = sb.loopdir(*where) / "plan.md"
            path.write_text(path.read_text().rstrip() + " (#100)\n")
        elif action.startswith("push "):
            sb.git("push", "origin", *branches)
        elif action == "open its pull request":
            pull_requests(sb)
        else:
            assert action.startswith("loop.py "), action
            args = action.split()[1:]
            command = args[0]
            if command == "save":
                roles = loop.briefed_roles(st) if args[1] == "<role>" else [args[1]]
                for role in roles:
                    saved = sb.save(role, 10, *where)
                    assert saved.code == 0, saved
                continue
            if command == "brief" and "--usage-left" in step:
                args += ["--usage-left", "10M", "--usage-reset", "2099-01-01T00:00Z"]
            if command == "sweep":
                sweep_file(sb, (), (), *where)
                args += ["--tokens", "100"]
            if command in ("diagnosed", "resume"):
                args += ["--note", "go on"]
                if "--tokens" in step:
                    args += ["--tokens", "10M"]
                if "--rounds" in step:
                    args += ["--rounds", "1"]
            if command == "start":
                if "--plan-loop" in step:
                    args += ["build", "--plan-loop", where[1]]
                else:
                    args += ["plan", "--name", "next-plan"]
            run = sb.run(*args)
            if command == "finish" and run.code == 3 and retry:
                follow(sb, st, where, advice(run), False)
            else:
                assert run.code in (0, 1), run
