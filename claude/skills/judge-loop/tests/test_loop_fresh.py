"""Refusals reach a fresh judge through the brief, including its recorded ids."""

import random
import re
import shutil
from collections import Counter
from functools import cache

import pytest
from loop_fixtures import brief_of, item, loop, result


def start(sb, previous=False):
    sb.start_build()
    if previous:
        assert sb.judge({"general": result(7, ["B1"])}).code == 1
        sb.change("app.py", 5, tag="next")
    assert sb.run("brief").code == 0


def refuse(sb, role="general", name="B2"):
    run = sb.save(role, result(10, [name]))
    assert run.code == 3, run
    return run


def listed(run, role, n, name):
    lines = brief_of(run, role, n)[1]
    assert sum(line.startswith(f"- [{name}] ") for line in lines) == 1
    assert lines.count(f"  problem: problem {name}") == 1


@pytest.mark.parametrize("previous", [False, True])
@pytest.mark.parametrize("path", ["gone", "second", "reprint", "third", "changed"])
def test_fresh_brief(sb, previous, path):
    start(sb, previous)
    if path in ("second", "third"):
        assert sb.save("general", b"").code == 3
    else:
        refuse(sb)
    if path == "gone":
        run = sb.run("brief", "--fresh", "general")
    elif path == "changed":
        sb.change("app.py", 8, tag="changed")
        run = sb.run("brief")
    else:
        if path == "third":
            assert sb.save("general", b"").code == 3
        run = refuse(sb)
        if path != "second":
            run = sb.run("brief")
    listed(run, "general", 1 + previous, "B2")
    if previous:
        listed(run, "general", 2, "B1")
    assert "general:B2" in sb.state()["pending"]["named"]["general"]
    answer = result(9, [item("B2", problem="new wording")], read="full")
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert loop.serious_open(st) == ["general:B2"]
    assert st["items"]["general:B2"]["problem"] == "new wording"


def test_two_refused_wordings_survive_reprints_and_round(sb):
    start(sb, previous=True)
    words = ["first wording", "second wording"]
    for word in words:
        run = sb.save("general", result(10, [item("B1", problem=word)]))
        assert run.code == 3
    fresh = sb.state()
    for attempt in range(3):
        if attempt:
            run = sb.run("brief")
        listed(run, "general", 2, "B1")
        lines = brief_of(run, "general", 2)[1]
        for word in words:
            assert lines.count(f"  problem: {word}") == 1
        assert sb.state() == fresh
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert sb.state()["items"] == fresh["items"]


def test_combined(sb):
    sb.start_build("--panel", "full")
    assert sb.judge(dict.fromkeys(loop.FULL_PANEL, result(7, ["B1"]))).code == 1
    sb.change("app.py", 5, tag="next")
    assert sb.run("brief").code == 0
    judge = "correctness+tests"
    refuse(sb, judge, "tests:B2")
    listed(sb.run("brief", "--fresh", judge), judge, 2, "tests:B2")
    for role in loop.COMBINED:
        data = (
            result(
                9,
                [item("tests:B2", problem="changed")],
                read="full",
                still_open=["tests:B2"],
            )
            if role == judge
            else result()
        )
        assert sb.save(role, data).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["tests:B2"]


def test_only_fresh_judge_gets_names(sb):
    sb.two_judges()
    start(sb)
    retry = refuse(sb)
    refuse(sb, "tests")
    refuse(sb, "tests")
    again = sb.run("brief")
    marker = "----- retry general r1 -----"

    def text(run):
        return run.out.split(marker)[1].split("----- end -----")[0]

    assert text(retry) == text(again)
    listed(again, "tests", 1, "B2")
    assert sb.state()["pending"]["named"] == {"general": [], "tests": ["tests:B2"]}
    assert sb.save("general", 10).code == sb.save("tests", 10).code == 0
    assert sb.run("round").code == 1
    assert sorted(loop.serious_open(sb.state())) == ["general:B2", "tests:B2"]


def settle(sb, name):
    run = sb.run("settle", "general", name, "--done", "--user-ok", "--note", "checked")
    assert run.code == 0, run


@pytest.mark.parametrize("again", [False, True])
def test_repeat_and_ten(sb, again):
    sb.start_build()
    assert sb.judge({"general": result(6, ["B1", "B3", "B4"])}).code == 1
    settle(sb, "B3")
    sb.change("app.py", 5, tag="next")
    assert sb.judge({"general": result(7, ["B1"], read="full")}).code == 1
    sb.change("app.py", 7, tag="last")
    assert sb.run("brief").code == 0
    before = sb.state()
    assert not before["items"]["general:B4"]["open"]
    names = ["B2"] + (["B3"] if again else [])
    assert sb.save("general", result(10, names)).code == 3
    listed(sb.run("brief", "--fresh", "general"), "general", 3, "B2")
    fresh = sb.state()
    for key in ("rounds", "outcome"):
        assert fresh[key] == before[key]
    for key, row in before["items"].items():
        if again and key == "general:B3":
            assert fresh["items"][key]["settled"]["raised_again"] == 3
        else:
            assert fresh["items"][key] == row
    assert (sb.loopdir() / "settled.md").read_text() == loop.settled_text(fresh)
    for _ in range(2):
        listed(sb.run("brief"), "general", 3, "B2")
        assert sb.state() == fresh
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert st["outcome"] != "done" and len(st["rounds"]) == 3
    assert sorted(loop.serious_open(st)) == ["general:" + name for name in names]
    for name in names:
        key = "general:" + name
        assert st["items"][key] == fresh["items"][key]


@pytest.mark.parametrize("changed", [True, False])
def test_refused_fresh_is_atomic(sb, monkeypatch, changed):
    start(sb)
    refuse(sb)
    meta = sb.stored("general", ext="meta")
    before = meta.read_bytes(), sb.state()
    if changed:
        sb.change("app.py", 5, tag="new")
    else:
        monkeypatch.setattr(
            loop.loop_state,
            "MAX_STATE",
            (sb.loopdir() / "state.json").stat().st_size + 64,
        )
    run = sb.run("brief", "--fresh", "general")
    assert run.code == 2 and "----- brief" not in run.out
    assert (meta.read_bytes(), sb.state()) == before


PLAN = ("plan", "p1")
PATHS = ("gone", "second", "third", "changed", "reprint")
SAME = "same judge rewords its own new B2"
REUSE = "part read reuses closed B2 for B1 from a joint refusal"


def judge(run, n):
    """Only the prompt tells this judge which id to use for a known problem."""
    shown = {}
    for line in brief_of(run, "general", n)[1]:
        if line.startswith("- ["):
            name = line.split("]")[0][3:]
        if match := re.match(r"  problem: fault (\d+) ", line):
            shown[int(match[1])] = name

    def report(problem, wording):
        name = shown.get(problem, f"B{problem}")
        return item(name, problem=f"fault {problem} {wording}")

    return report


def play(sb, seed, counts):
    rng = random.Random(seed)
    folder = sb.loopdir(*PLAN)
    expected = set()
    failures = []
    rounds = rng.choice([3, 4])
    joint = rng.choice([True, False])
    for n in range(1, rounds + 1):
        (folder / "plan.md").write_text(f"# Plan\n\nrevision {n}\n")
        run = sb.run("brief")
        assert run.code == 0, (seed, n, run)
        report = judge(run, n)
        new = n + 1 if joint else n
        held = {new}
        if joint and n == 1:
            held.add(1)
        data = result(10, [report(p, "initial") for p in sorted(held)])
        assert sb.save("general", data, *PLAN).code == 3
        wording = rng.choice(["initial", f"reworded {n}"])
        path = (
            rng.choice(PATHS + ("same",)) if wording != "initial" else rng.choice(PATHS)
        )
        same_retry = path == "same"
        if same_retry:
            # Switch a proposed same-judge rewording to a fresh judge.
            path = "gone"
        counts[path] += 1
        if path == "gone":
            run = sb.run("brief", "--fresh", "general")
        elif path == "changed":
            (folder / "plan.md").write_text(f"# Plan\n\nrevised again {n}\n")
            run = sb.run("brief")
        else:
            run = sb.save("general", b"", *PLAN)
            assert run.code == 3
            if path == "third":
                assert sb.save("general", b"", *PLAN).code == 3
            if path != "second":
                run = sb.run("brief")
        if rng.randrange(3) == 0:
            counts["repeat"] += 1
            run = sb.run("brief")
        report = judge(run, n)
        read = rng.choice(["part", "full"])
        raised = {new}
        if joint and n <= 2:
            raised.add(1)
            read = "full"
        elif expected and rng.randrange(2):
            raised.add(rng.choice(sorted(expected)))
        reuse = (
            joint
            and n == 3
            and 1 in expected
            and 2 not in expected
            and read == "part"
            and rng.choice(["B1", "B2"]) == "B2"
        )
        if reuse:
            # Reject the old collision candidate, keeping B1's listed id instead.
            raised.add(1)
        if n == rounds and rng.randrange(3) == 0:
            counts["ten"] += 1
            raised.clear()
            read = "full"
            answer = result()
        else:
            # A final 10 would have made neither report.
            counts[SAME] += int(same_retry)
            counts[REUSE] += int(reuse)
            counts[wording.split()[0]] += 1
            answer = result(
                5 + n, [report(p, wording) for p in sorted(raised)], read=read
            )
        counts[read] += 1
        saved = sb.save("general", answer, *PLAN)
        assert saved.code == 0, (seed, n, saved)
        run = sb.run("round")
        st = sb.state(*PLAN)
        assert len(st["rounds"]) == n, (seed, n, run)
        if read == "full":
            expected.clear()
        expected.update(held | raised)
        live = [row for row in st["items"].values() if loop.effective_open(row)]
        actual = Counter()
        for row in live:
            problems = {int(t["problem"].split()[1]) for t in loop.item_texts(row)}
            assert len(problems) == 1, (seed, n, row)
            actual.update(problems)
        if actual != Counter(expected) or (live and st["outcome"] == "done"):
            failures.append((seed, n, actual, sorted(expected)))
        if (
            n < rounds
            and not (joint and n == 1)
            and len(expected) > 1
            and rng.randrange(3) == 0
        ):
            counts["settle"] += 1
            p = rng.choice(sorted(expected))
            for key, row in st["items"].items():
                if loop.effective_open(row) and row["problem"].startswith(
                    f"fault {p} "
                ):
                    settle(sb, key.split(":")[1])
            expected.remove(p)
    return failures


def test_random_fresh_briefs(sb, monkeypatch):
    # Reuse the unchanged checkout and parser across commands in this plan loop.
    import loop_commands
    import loop_rounds

    sb.start_plan()
    ctx = loop.Ctx()
    monkeypatch.setattr(ctx.git, "run", cache(ctx.git.run))
    parser = loop_commands.parser()
    monkeypatch.setattr(loop_commands, "parser", lambda: parser)
    for module in (loop_commands, loop_rounds):
        monkeypatch.setattr(module, "Ctx", lambda: ctx)
    folder = sb.loopdir(*PLAN)
    initial = sb.tmp / "initial"
    shutil.copytree(folder, initial)
    counts = Counter()
    failed = []
    for seed in range(300):
        shutil.rmtree(folder)
        shutil.copytree(initial, folder)
        errors = play(sb, seed, counts)
        if errors:
            failed.append(errors[0])
    print(f"{len(failed)}/300 failing loops, {counts}")
    for path in (
        *PATHS,
        "repeat",
        "settle",
        "part",
        "full",
        "ten",
        "reworded",
        SAME,
        REUSE,
    ):
        assert counts[path], path
    assert not failed, (len(failed), failed[:3])
