"""Tests of the sweep: one agent on the builder's model reads the whole work for
slips before the first judge round, and again before the final round when the
fixes since round 1 changed much of it."""

from __future__ import annotations

import json
import random

import pytest
from loop_fixtures import HERE, ends, loop, result
from test_loop_stack import CRITERIA, build_stack

REPO = HERE.parents[3]
REL = "docs/loops/feat-1-x/build"
MARK = "----- brief sweep -----"
ITEMS = (
    "app.py:1 | contradiction | the docs say 3 lines, app.py has 4 | make them agree",
    "README.md:1 | stale pointer | names old.py | name app.py",
)


def sweep_brief(run):
    """The lines above the marker and the prompt of the sweep."""
    start = run.lines.index(MARK)
    end = run.lines.index("----- end -----", start)
    return run.lines[:start], run.lines[start + 1 : end]


def sweep_file(sb, items, fixed=(), kind="build", name=None):
    text = "# Sweep\n\n## Items\n\n"
    text += "".join(f"{k}. {x}\n" for k, x in enumerate(items, 1))
    if fixed:
        text += "\n## Fixed\n\n" + "".join(f"{line}\n" for line in fixed)
    (sb.loopdir(kind, name) / "sweep.md").write_text(text)


def start_swept(sb, *flags, **kw):
    sb.sweep = True
    return sb.start_build(*flags, **kw)


def steps(sb, kind="build", name=None):
    return sb.state(kind, name)["sweep"]["steps"]


def sweep_line(sb, *which):
    run = sb.run("status", *which)
    return next(line for line in run.lines if line.startswith("Sweep: "))


# Before round 1 ---------------------------------------------------------------


def test_start_waits_for_the_sweep(sb):
    run = start_swept(sb)
    assert any(line.startswith("Sweep: before round 1") for line in run.lines), run
    run = sb.run("brief")
    ends(run, 0, "Sweep: ", "then loop.py sweep save --tokens <tokens of the run>.")
    above, prompt = sweep_brief(run)
    assert "Start: kit-sweeper" in above
    assert f"Answer file: {REL}/sweep.md" in above
    assert not any(line.startswith("----- brief general") for line in run.lines)
    assert sb.pending() == 0 and sb.rounds() == 0
    text = " ".join(prompt)
    for words in (
        "roles/sweep.md",
        f"{REL}/criteria.md",
        f"{REL}/sweep/hunks.patch",
        "contradictions (between files, between the docs and the code)",
        "stale pointers",
        "a word used two ways",
        "gaps against the acceptance criteria",
        "bugs you see on the way",
        "Skip taste and style",
        "Your whole answer is the list",
        "no write tools",
        "no edit, no commit, no push",
    ):
        assert words in text, words
    assert steps(sb)[0]["state"] == "waiting"
    assert sweep_line(sb) == "Sweep: before round 1: waiting"
    again = sb.run("brief")
    assert again.code == 0 and MARK in again.lines, again


def test_the_sweep_runs_on_the_builders_model_never_the_judges(sb):
    start_swept(sb)
    sweeper = sb.agents / "kit-sweeper.md"
    assert "\nmodel: opus\n" in sweeper.read_text()
    assert "\ntools: Read, Grep, Glob\n" in sweeper.read_text()
    kept = sweeper.read_text()
    sweeper.write_text(kept.replace("model: opus", "model: fable"))
    run = sb.run("brief")
    ends(run, 2, "Refused: agents/kit-sweeper.md runs on the judge model", "run /kit.")
    sweeper.write_text(kept)
    builder = sb.agents / "kit-builder.md"
    builder.write_text("---\nname: kit-builder\nmodel: sonnet\n---\n")
    above, prompt = sweep_brief(sb.run("brief", "--agents", "fallback"))
    assert "Start: general-purpose, model sonnet" in above
    assert "kit-sweeper.md` and follow it" in prompt[0]
    builder.write_text("---\nname: kit-builder\nmodel: fable\n---\n")
    above, _ = sweep_brief(sb.run("brief", "--agents", "fallback"))
    assert "Start: general-purpose, model opus" in above
    assert not any("fable" in line for line in above)


def test_start_needs_the_sweeper_installed(sb):
    (sb.agents / "kit-sweeper.md").unlink()
    sb.change("app.py", 3)
    sb.sweep = True
    run = sb.run("start", "build")
    ends(run, 2, "Refused: agents/kit-sweeper.md is not installed.")


def test_a_saved_list_goes_to_the_fixer(sb):
    start_swept(sb)
    sb.run("brief")
    sweep_file(sb, ITEMS)
    run = sb.run("sweep", "save", "--tokens", "40000")
    ends(
        run,
        1,
        "Fix: 2 sweep items.",
        "then loop.py brief --usage-left N --usage-reset <time>.",
    )
    assert "have kit-builder fix the items of " in run.last
    assert "## Fixed" in run.last and "the commit, or why" in run.last
    assert f"  1. {ITEMS[0]}" in run.lines and f"  2. {ITEMS[1]}" in run.lines
    step = steps(sb)[0]
    assert (step["state"], step["items"], step["tokens"]) == ("saved", 2, 40000)
    assert sweep_line(sb) == "Sweep: before round 1: saved, 2 items"
    status = sb.run("status")
    assert "have kit-builder fix the items of " in status.last
    run = sb.run("brief")
    ends(run, 2, "Refused: 2 sweep items have no line under ## Fixed")
    assert "(1, 2)" in run.last
    sha = sb.change("app.py", 4)
    fixed = [f"1. Fixed: {sha[:10]} made them agree", "2. Not changed: it names app.py"]
    sweep_file(sb, ITEMS, fixed)
    run = sb.run("brief")
    assert run.code == 0, run
    assert "Sweep before round 1: fixed, 2 items" in run.lines
    assert "----- brief general r1 -----" in run.lines
    assert MARK not in run.lines
    assert steps(sb)[0]["state"] == "fixed"
    assert sweep_line(sb) == "Sweep: before round 1: fixed, 2 items"


def test_a_fix_names_a_commit_of_the_work(sb):
    start_swept(sb)
    sb.run("brief")
    sweep_file(sb, ITEMS[:1])
    assert sb.run("sweep", "save").code == 1
    sweep_file(sb, ITEMS[:1], ["1. Fixed: " + "b" * 40 + " done"])
    ends(sb.run("brief"), 2, "Refused: sweep item 1 names no commit of the work")
    sweep_file(sb, ITEMS[:1], ["1. Fixed: done, no commit named"])
    ends(sb.run("brief"), 2, "Refused: sweep item 1 names no commit of the work")
    sweep_file(sb, ITEMS[:1], ["1. Not changed:"])
    ends(sb.run("brief"), 2, "Refused: 1 sweep item has no line under ## Fixed")


def test_the_items_stay_as_saved(sb):
    start_swept(sb)
    sb.run("brief")
    sweep_file(sb, ITEMS[:1])
    assert sb.run("sweep", "save").code == 1
    sweep_file(sb, ITEMS, ["1. Not changed: a", "2. Not changed: b"])
    run = sb.run("brief")
    ends(run, 2, f"Refused: the items of {REL}/sweep.md changed since it was saved.")
    assert "loop.py sweep save" in run.last


def test_an_empty_list_goes_on_to_round_1(sb):
    start_swept(sb)
    sb.run("brief")
    sweep_file(sb, ())
    ends(
        sb.run("sweep", "save"),
        0,
        "Swept: no items in ",
        "Next: loop.py brief --usage-left N --usage-reset <time>.",
    )
    assert steps(sb)[0]["state"] == "fixed"
    run = sb.run("brief")
    assert "----- brief general r1 -----" in run.lines, run


def test_a_list_file_is_needed(sb):
    start_swept(sb)
    sb.run("brief")
    ends(sb.run("sweep", "save"), 2, f"Refused: {REL}/sweep.md is missing")
    (sb.loopdir() / "sweep.md").write_text("1. no heading\n")
    ends(sb.run("sweep", "save"), 2, f"Refused: {REL}/sweep.md has no ## Items")


def test_save_needs_a_waiting_sweep(sb):
    sb.start_build()
    sweep_file(sb, ())
    ends(sb.run("sweep", "save"), 2, "Refused: no sweep is waiting for its list.")


def test_no_sweep_skips_the_step(sb):
    run = sb.start_build()  # the sandbox starts every loop with --no-sweep
    assert "Sweep: skipped (--no-sweep)" in run.lines, run
    assert sweep_line(sb) == "Sweep: skipped (--no-sweep)"
    data = json.loads(sb.run("status", "--json").out)
    assert data["sweep"]["off"] is True
    assert data["sweep"]["steps"][0]["state"] == "skipped"
    run = sb.run("brief")
    assert "----- brief general r1 -----" in run.lines and MARK not in run.lines


def test_a_waiting_sweep_can_be_skipped(sb):
    start_swept(sb)
    run = sb.run("sweep", "skip", "--note", "the user asked")
    ends(
        run,
        0,
        "Skipped: the sweep before round 1",
        "Next: loop.py brief --usage-left N --usage-reset <time>.",
    )
    assert sweep_line(sb) == "Sweep: before round 1: skipped (the user asked)"
    assert "----- brief general r1 -----" in sb.run("brief").lines


def test_status_json_names_the_step(sb):
    start_swept(sb)
    data = json.loads(sb.run("status", "--json").out)
    assert data["sweep"]["steps"][0]["state"] == "waiting"
    assert data["sweep"]["share"] == 30
    assert "loop.py sweep save" in data["next"]


def test_the_sweep_tokens_are_shown_not_counted(sb):
    start_swept(sb)
    sb.run("brief")
    sweep_file(sb, ())
    assert sb.run("sweep", "save", "--tokens", "40000").code == 0
    st = sb.state()
    assert loop.spent(st)[0] == 0
    line = next(x for x in sb.run("status").lines if x.startswith("Cost so far"))
    assert "the sweep 40k on the builder's model, not counted" in line


# Before the final round -------------------------------------------------------


def to_final(sb, lines, other, *flags):
    """Round 1 at 9, a fix of `other` lines, round 2 at 10 on the changes."""
    start_swept(sb, *flags, lines=lines)
    assert sb.run("brief").code == 0
    sweep_file(sb, ())
    assert sb.run("sweep", "save").code == 0
    assert sb.judge({"general": result(9, improvements=["I1"])}).code == 1
    sb.change("other.py", other)
    run = sb.run("brief")
    assert "----- brief general r2 -----" in run.lines and MARK not in run.lines
    assert sb.save("general", result(10, read="changes")).code == 0
    run = sb.run("round")
    ends(run, 1, "Final round:")


def test_a_final_sweep_when_the_fixes_changed_much(sb):
    to_final(sb, 3, 10)
    run = sb.run("brief")
    ends(run, 0, "Sweep: ")
    assert MARK in run.lines and "before the final round" in run.out
    step = steps(sb)[1]
    assert (step["step"], step["state"]) == ("final", "waiting")
    assert step["changed"] > 30
    assert (sb.loopdir() / "sweep.r1.md").is_file()
    sweep_file(sb, ())
    ends(sb.run("sweep", "save"), 0, "Swept: no items")
    run = sb.run("brief")
    assert "----- brief general r3 -----" in run.lines, run
    assert sweep_line(sb) == (
        "Sweep: before round 1: fixed, 0 items; before the final round: fixed, 0 items"
    )


def test_no_final_sweep_when_the_fixes_changed_little(sb):
    to_final(sb, 40, 1)
    run = sb.run("brief")
    assert MARK not in run.lines and "----- brief general r3 -----" in run.lines
    step = steps(sb)[1]
    assert (step["step"], step["state"]) == ("final", "not needed")
    assert step["changed"] < 30
    assert any(
        line.startswith("Sweep before the final round: not needed (2% of the ")
        for line in run.lines
    ), run


def test_the_items_of_the_final_sweep_go_to_the_fixer(sb):
    to_final(sb, 3, 10)
    assert MARK in sb.run("brief").lines
    sweep_file(sb, ITEMS[:1])
    run = sb.run("sweep", "save")
    ends(run, 1, "Fix: 1 sweep item.")
    assert "have kit-builder fix the items of " in run.last
    assert sweep_line(sb).endswith("before the final round: saved, 1 item")
    run = sb.run("brief")
    ends(run, 2, "Refused: 1 sweep item has no line under ## Fixed")
    assert sb.pending() == 0
    sha = sb.change("app.py", 4)
    sweep_file(sb, ITEMS[:1], [f"1. Fixed: {sha[:10]} made them agree"])
    run = sb.run("brief")
    assert "Sweep before the final round: fixed, 1 item" in run.lines, run
    assert "----- brief general r3 -----" in run.lines and MARK not in run.lines


def test_a_merge_of_the_base_does_not_count_as_a_fix(sb):
    to_final(sb, 40, 1)
    sb.on_base("elsewhere.py", "".join(f"theirs {i}\n" for i in range(200)))
    sb.git("merge", "-q", "--no-edit", "origin/main")
    run = sb.run("brief")
    assert MARK not in run.lines, run
    assert (steps(sb)[1]["state"], steps(sb)[1]["changed"]) == ("not needed", 2)


def test_the_share_is_set_at_start(sb):
    to_final(sb, 3, 10, "--sweep-share", "90")
    run = sb.run("brief")
    assert MARK not in run.lines, run
    assert steps(sb)[1]["state"] == "not needed"
    assert sb.state()["sweep"]["share"] == 90


def test_no_sweep_means_no_final_sweep_either(sb):
    sb.start_build(lines=3)
    assert sb.judge({"general": result(9, improvements=["I1"])}).code == 1
    sb.change("other.py", 10)
    assert sb.judge({"general": result(10, read="changes")}).code == 1
    run = sb.run("brief")
    assert MARK not in run.lines and "----- brief general r3 -----" in run.lines
    assert len(steps(sb)) == 1


# Other loops ------------------------------------------------------------------


def test_a_stack_start_waits_for_the_sweep(sb):
    sb.sweep = True
    run = sb.run("start", "build", "--stack", build_stack(sb))
    assert run.code == 0, run
    sb.criteria(text=CRITERIA)
    run = sb.run("brief")
    ends(run, 0, "Sweep: ")
    _, prompt = sweep_brief(run)
    text = " ".join(prompt)
    root = "docs/loops/feat-12-b/build"
    assert f"{root}/stack.md" in text
    assert "between the pull requests of the stack" in text
    assert "against the top of the stack (feat/12-b)" in text
    assert "N. file:line | kind | pr N | problem | fix" in text
    items = ["a.py:1 | bug | pr 21 | broken | repair"]
    sweep_file(sb, items)
    run = sb.run("sweep", "save")
    ends(run, 1, "Fix: 1 sweep item.")
    assert run.last.endswith(
        "Next: one fixer per pull request, bottom first: check out its branch, "
        "have kit-builder fix only its items of "
        "docs/loops/feat-12-b/build/sweep.md (pr N), commit and record each "
        "under ## Fixed in that file (N. Fixed: <commit> <what>, or N. Not "
        "changed: <why>), then merge that branch into the next pull request "
        "up (python3 ~/.claude/skills/ship/ship_stack.py update <the branch "
        "above>; never rebase) before the next fixer starts; then loop.py brief"
        " --usage-left N --usage-reset <time>."
    ), run.last
    sweep_file(sb, items, ["1. Not changed: a.py says so"])
    run = sb.run("brief")
    assert run.code == 0, run
    assert f"----- brief {loop.FULL_PANEL[0]} r1 -----" in run.lines


def test_a_stack_start_without_the_sweep(sb):
    run = sb.run("start", "build", "--stack", build_stack(sb), "--no-sweep")
    assert run.code == 0, run
    assert "Sweep: skipped (--no-sweep)" in run.lines, run
    sb.criteria(text=CRITERIA)
    run = sb.run("brief")
    assert run.code == 0 and MARK not in run.lines, run
    assert f"----- brief {loop.FULL_PANEL[0]} r1 -----" in run.lines


def test_a_plan_loop_sweeps_the_plan(sb):
    sb.sweep = True
    sb.start_plan("p1")
    which = ("--kind", "plan", "--name", "p1")
    run = sb.run("brief", *which)
    _, prompt = sweep_brief(run)
    assert "docs/loops/p1/plan/plan.md" in " ".join(prompt)
    sweep_file(sb, ITEMS[:1], kind="plan", name="p1")
    run = sb.run("sweep", "save", *which)
    ends(run, 1, "Fix: 1 sweep item.")
    assert "have kit-planner fix the items of " in run.last
    sweep_file(sb, ITEMS[:1], ["1. Fixed: plan.md step two"], "plan", "p1")
    run = sb.run("brief", *which)
    assert "----- brief general r1 -----" in run.lines, run


def test_the_sweep_role_sits_with_the_judge_roles():
    text = (HERE.parent / "roles" / "sweep.md").read_text()
    flat = " ".join(text.split())
    for words in ("read-only", "sweep.md", "## Items", "## Fixed", "taste"):
        assert words in flat, words
    assert "sweep" not in loop.ROLES


# Docs -------------------------------------------------------------------------


def test_the_docs_describe_the_sweep():
    skill = " ".join((HERE.parent / "SKILL.md").read_text().split())
    for words in (
        "loop.py sweep save",
        "loop.py sweep skip",
        "--no-sweep",
        "on the builder's model, never the judge model",
        "30%",
    ):
        assert words in skill, words
    page = (REPO / "docs-source" / "skills.md").read_text()
    for words in (
        "No judge brief is printed until the list is saved",
        "a word used two ways",
        "`start --no-sweep`",
        "`--sweep-share`",
        "`status` shows the step",
    ):
        assert words in page, words
    log = (REPO / "CHANGELOG.md").read_text()
    assert "sweep.md" in log


@pytest.mark.parametrize("prefix", ["1)", "-"])
def test_refuse_unread_item(sb, prefix):
    start_swept(sb)
    row = f"{prefix} app.py:1 | bug"
    (sb.loopdir("build") / "sweep.md").write_text(f"## Items\n{row}\n")
    run = sb.run("sweep", "save")
    assert run.code == 2 and row in run.last, run
    assert steps(sb)[0]["state"] == "waiting"


def test_random_sweep_rows(sb):
    start_swept(sb)
    rng = random.Random(334)
    for _ in range(60):
        rows = ["1. first"]
        for i in range(2, rng.randrange(3, 10)):
            prefix = rng.choice([f"{i}.", f"{i})", "-", "*", "", f"{i}."])
            rows.append(f"{prefix} file.py:{i} | bug")
        path = sb.loopdir("build") / "sweep.md"
        path.write_text("## Items\n\n" + "\n".join(rows))
        run = sb.run("sweep", "save")
        if run.code == 2:
            assert any(row in run.last for row in rows), run
        else:
            assert run.code == 1 and steps(sb)[0]["items"] == len(rows), run
            assert all(f"  {row}" in run.lines for row in rows), run


@pytest.mark.parametrize("fixes", [75, 76])
def test_exact_sweep_boundary(sb, fixes):
    to_final(sb, 250 - fixes, fixes)
    run = sb.run("brief")
    assert (MARK in run.lines) == (fixes > 75), run


def test_shared_file_base_growth(sb):
    original = "".join(f"line {i}\n" for i in range(10, 40))
    sb.on_base("app.py", original)
    sb.git("merge", "-q", "--no-edit", "origin/main")
    to_final(sb, 40, 1)
    sb.on_base("app.py", original + "".join(f"base {i}\n" for i in range(200)))
    sb.git("merge", "-q", "--no-edit", "origin/main")
    run = sb.run("brief")
    assert MARK not in run.lines, run
    assert steps(sb)[1]["changed"] == 9


@pytest.mark.parametrize("row", [ITEMS[0], "a.py:1 | bug | pr 99 | wrong | fix"])
def test_stack_requires_member_pr(sb, row):
    sb.sweep = True
    assert sb.run("start", "build", "--stack", build_stack(sb)).code == 0
    sweep_file(sb, [row])
    run = sb.run("sweep", "save")
    assert run.code == 2 and "pr N" in run.last, run
    assert steps(sb)[0]["state"] == "waiting"


def test_saved_stack_from_before_pr_validation(sb):
    sb.sweep = True
    assert sb.run("start", "build", "--stack", build_stack(sb)).code == 0
    sb.criteria(text=CRITERIA)
    sweep_file(sb, ITEMS[:1], ["1. Not changed: already fixed"])
    state = sb.state()
    state["sweep"]["steps"][0].update(
        state="saved", items=1, sha256=loop.sha256(f"1. {ITEMS[0]}".encode())
    )
    sb.put_state(state)
    run = sb.run("brief")
    assert run.code == 0 and MARK not in run.lines, run


def test_misplaced_sweep_rows(tmp_path):
    path = tmp_path / "sweep.md"

    class Sweep:
        rel = "build"
        st = {}

        def read(self, name, limit):
            return path.read_bytes()

    rng = random.Random(33404)
    for _ in range(1000):
        sections = [[], ["## Items"], ["## Other"], ["## Fixed"]]
        for n in range(1, rng.randint(2, 9)):
            choices = [0, 2, 3] if n == 1 else range(4)
            sections[rng.choice(choices)].append(f"{n}. {rng.choice(ITEMS)}")
        lines = sum(sections, [])
        path.write_text("\n".join(lines))
        first = (sections[0] + sections[2])[0]
        with pytest.raises(loop.Exit) as error:
            loop.read_list(Sweep(), saving=True)
        assert (
            error.value.code == 2
            and f"line {lines.index(first) + 1}:" in error.value.line
        )


def test_stray_lines_anywhere():
    class Sweep:
        rel = "build"
        st = {}

        def read(self, name, limit):
            return self.data

    sweep = Sweep()
    rng = random.Random(33405)
    for i in range(1000):
        lines = [
            "# Sweep",
            "",
            "## Items",
            "1. first",
            "2. second",
            "## Fixed",
            "1. Not changed: intentional",
        ]
        stray = rng.choice(
            [
                "- app.py:3 | bug | text",
                "1) app.py:3 text",
                "## Notes",
                "## Items",
                "# extra",
                "prose",
                "   ",
                "",
                "*",
                "  3. x",
            ]
        )
        pos = rng.randrange(len(lines) + 1)
        lines.insert(pos, stray)
        sweep.data = rng.choice(["\r", "\u2028", "\f", "\n"]).join(lines).encode()
        if stray.strip():
            with pytest.raises(loop.Exit) as error:
                loop.read_list(sweep, saving=True)
            assert "line " in error.value.line, (i, lines)
        else:
            assert loop.read_list(sweep, saving=True)[0] == {1: "first", 2: "second"}


@pytest.mark.parametrize("row", ["- app.py:3 | bug | text", "1) app.py:3 text"])
@pytest.mark.parametrize("before", ["", "## Notes\n"])
def test_stray_before_items(sb, row, before):
    start_swept(sb)
    (sb.loopdir() / "sweep.md").write_text(f"{before}{row}\n## Items\n")
    run = sb.run("sweep", "save")
    assert run.code == 2 and "line 1:" in run.last
    assert steps(sb)[0]["state"] == "waiting"
