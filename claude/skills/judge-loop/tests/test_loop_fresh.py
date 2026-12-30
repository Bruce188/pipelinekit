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


@pytest.fixture
def reset_plan(sb, monkeypatch):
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

    def reset():
        shutil.rmtree(folder)
        shutil.copytree(initial, folder)

    return reset


def test_random_fresh_briefs(sb, reset_plan):
    counts = Counter()
    failed = []
    for seed in range(300):
        reset_plan()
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


MISSING = "the login handler"
PLACE = "log.py:4"


@pytest.mark.parametrize("places", [(MISSING, PLACE), (PLACE, MISSING)])
@pytest.mark.parametrize("score", [9, 10])
def test_retry_place(sb, places, score):
    start(sb)
    for evidence in places:
        run = sb.save("general", result(10, [item("B2", evidence=evidence)]))
        assert run.code == 3
    listed(run, "general", 1, "B2")
    assert loop.serious_open(sb.state()) == ["general:B2"]
    assert sb.state()["items"]["general:B2"]["evidence"] == PLACE
    answer = (
        result(9, [item("B2", evidence=PLACE)], read="full") if score == 9 else result()
    )
    assert sb.save("general", answer).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert loop.serious_open(st) == ["general:B2"]
    assert st["items"]["general:B2"]["evidence"] == PLACE


@pytest.mark.parametrize("closed", [False, True])
def test_retry_place_conflict(sb, closed):
    sb.start_build()
    if closed:
        assert sb.judge({"general": result(7, ["B2", "B1"])}).code == 1
        sb.change("app.py", 4, tag="close")
        assert sb.judge({"general": result(8, ["B1"], read="full")}).code == 1
        sb.change("app.py", 7, tag="reuse")
    assert sb.run("brief").code == 0
    for evidence in (MISSING, "a.py:4", "b.py:4"):
        data = result(10, [item("B2", evidence=evidence)])
        assert sb.save("general", data).code == 3
    assert sb.run("brief").code == 0
    st = sb.state()
    assert sorted(
        st["items"][k]["evidence"] for k in loop.serious_open(st) if "B2" in k
    ) == ["a.py:4", "b.py:4"]


@pytest.mark.parametrize("changes", [1, 2])
def test_changed_wording(sb, changes):
    start(sb)
    refuse(sb)
    listed(sb.run("brief", "--fresh", "general"), "general", 1, "B2")
    data = result(10, [item("B2", problem="new wording")])
    assert sb.save("general", data).code == 3
    for i in range(changes):
        sb.change("app.py", 6 + i, tag=f"change{i}")
        run = sb.run("brief")
        listed(run, "general", 1, "B2")
        assert "  problem: new wording" in brief_of(run, "general", 1)[1]
        assert loop.serious_open(sb.state()) == ["general:B2"]
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert loop.serious_open(st) == ["general:B2"]
    assert {t["problem"] for t in loop.item_texts(st["items"]["general:B2"])} == {
        "problem B2",
        "new wording",
    }


def test_changed_seeds(sb, reset_plan):
    failures = Counter()
    failed = []
    for seed in range(300):
        reset_plan()
        rng = random.Random(seed)
        names = [f"B{i}" for i in range(1, rng.randint(2, 5))]
        assert sb.run("brief").code == 0
        for _ in range(2):
            reports = [
                item(name, evidence=MISSING if rng.random() < 0.4 else f"{name}.py:4")
                for name in names
            ]
            assert sb.save("general", result(10, reports), *PLAN).code == 3
        expected = {f"problem {name}" for name in names}
        if rng.randrange(2):
            expected.update(f"reworded {name}" for name in names)
            reports = [
                item(name, problem=f"reworded {name}", evidence=f"{name}.py:4")
                for name in names
            ]
            assert sb.save("general", result(10, reports), *PLAN).code == 3
        for revision in range(rng.randint(1, 2)):
            (sb.loopdir(*PLAN) / "plan.md").write_text(f"# Changed {revision}\n")
            assert sb.run("brief").code == 0
        assert sb.save("general", 10, *PLAN).code == 0
        run = sb.run("round")
        st = sb.state(*PLAN)
        actual = Counter()
        texts = set()
        for key in loop.serious_open(st):
            words = {t["problem"] for t in loop.item_texts(st["items"][key])}
            texts.update(words)
            ids = {word.split()[-1] for word in words}
            assert len(ids) == 1, (seed, key, words)
            actual.update(ids)
        lost = bool(expected - texts)
        double = bool(actual - Counter(names))
        done = st["outcome"] == "done"
        failures.update(lost=int(lost), double=int(double), done=int(done))
        if lost or double or done or run.code != 1:
            failed.append(seed)
    print(f"{len(failed)}/300 failing loops, {failures}")
    assert not failed, failed[:3]


def test_retry_place_other_text(sb):
    start(sb, previous=True)
    for evidence in (MISSING, "app.py:4", "b.py:4"):
        data = result(10, [item("B1", problem="alternate", evidence=evidence)])
        assert sb.save("general", data).code == 3
    assert sb.run("brief").code == 0
    st = sb.state()
    assert sorted(
        t["evidence"]
        for key in loop.serious_open(st)
        for t in loop.item_texts(st["items"][key])
        if t["problem"] == "alternate"
    ) == ["app.py:4", "b.py:4"]


PAIRS = [
    ("criterion 1", "criterion 2"),
    ("criteria 1 and 2", "criteria 1 and 3"),
    ("plan.md ## Database", "plan.md ## Deploy"),
    ("plan.md ## 3.2 Limits", "plan.md ## 3.3 Limits"),
    ("a.md ## Usage", "b.md ## Usage"),
    ("step 1", "step 2"),
    ("step 1", "step 10"),
    ("\u00a7 3", "\u00a7 4"),
    ('section "Data model"', 'section "Data flow"'),
    ('the "Data model" section', 'the "User model" section'),
    ("the Tests section", "the Deploy section"),
    ("the Unit Tests section", "the Load Tests section"),
    ("a.py:1", "a.py:300"),
    ("a.py:1", "b.py:1"),
    ("criterion 1", "a.py:1"),
]
SAME_PLACES = [
    ("Criterion  1", "criterion 1"),
    ("plan.md ## Data  Model.", "plan.md ## data model"),
    ("plan.md ## Database: no backup", "plan.md ## Database"),
    ("plan.md ## Database\nno backup", "plan.md ## Database"),
    ('section "Database"', "the Database section"),
    ("section 3", "\u00a7 3"),
    ("./a.py:12", "see a.py#L12"),
]
WORDS = "input is not checked"


def at(name, place, words=WORDS):
    return item(name, problem=words, evidence=place, about="security")


def open_places(st):
    return sorted(st["items"][key]["evidence"] for key in loop.serious_open(st))


def both_listed(sb, places, n):
    st = sb.state()
    assert open_places(st) == sorted(places)
    sb.change("app.py", 20 + n, tag=f"listed{n}")
    lines = brief_of(sb.run("brief"), "general", n)[1]
    assert lines.count(f"  problem: {WORDS}") == len(places)


@pytest.mark.parametrize("path", ["counted", "refused", "reopened"])
@pytest.mark.parametrize("places", PAIRS)
def test_equal_words_at_two_places(sb, places, path):
    one, two = places
    sb.start_build()
    n = 2
    if path == "refused":
        assert sb.run("brief").code == 0
        assert sb.save("general", result(10, [at("P1", one)])).code == 3
        n = 1
    else:
        assert sb.judge({"general": result(7, [at("P1", one)])}).code == 1
        sb.change("app.py", 5, tag="next")
    if path == "reopened":
        other = result(7, [item("X1", problem="other")], read="full")
        assert sb.judge({"general": other}).code == 1
        assert loop.serious_open(sb.state()) == ["general:X1"]
        sb.change("app.py", 7, tag="again")
        assert sb.run("brief").code == 0
        assert sb.save("general", result(10, [at("P2", two)])).code == 3
        assert sb.run("brief", "--fresh", "general").code == 0
        held = [k for k in loop.serious_open(sb.state()) if k != "general:X1"]
        assert [sb.state()["items"][k]["evidence"] for k in held] == [two]
        return
    if path == "counted":
        assert sb.run("brief").code == 0
    read = "full" if path == "refused" else "part"
    assert sb.save("general", result(8, [at("P2", two)], read=read)).code == 0
    assert sb.run("round").code == 1
    both_listed(sb, places, n + 1)


@pytest.mark.parametrize("places", SAME_PLACES)
def test_equal_words_at_one_place(sb, places):
    sb.start_build()
    one, two = places
    assert sb.judge({"general": result(7, [at("P1", one)])}).code == 1
    sb.change("app.py", 5, tag="next")
    assert sb.judge({"general": result(8, [at("P2", two)], read="part")}).code == 1
    assert loop.serious_open(sb.state()) == ["general:P2"]
    both_listed(sb, [two], 3)


def test_same_line_is_preferred(sb):
    sb.start_build()
    first = [at("P1", "a.py:1"), at("P2", "a.py:300")]
    assert sb.judge({"general": result(7, first)}).code == 1
    sb.change("app.py", 5, tag="next")
    data = result(8, [at("P3", "a.py:300")], read="part")
    assert sb.judge({"general": data}).code == 1
    assert loop.serious_open(sb.state()) == ["general:P1", "general:P3"]
    both_listed(sb, ["a.py:1", "a.py:300"], 3)


@pytest.mark.parametrize(
    "one,two,split",
    [
        ("a.py:1", "a.py:9", False),
        ("criterion 1", "a.py:9", False),
        ("criterion 1", "criteria 1 and 2", False),
        ("criterion 1", "criterion 2", True),
        ("plan.md ## Database", "plan.md ## Deploy", True),
    ],
)
@pytest.mark.parametrize("words", [WORDS, "other words"])
@pytest.mark.parametrize("refused", [False, True])
def test_named_id_at_another_place(sb, one, two, split, words, refused):
    sb.start_build()
    assert sb.judge({"general": result(7, [at("P1", one)])}).code == 1
    sb.change("app.py", 5, tag="next")
    assert sb.run("brief").code == 0
    entry = at("P1", two, words)
    if refused:
        assert sb.save("general", result(10, [entry])).code == 3
        assert sb.run("brief", "--fresh", "general").code == 0
    else:
        assert sb.save("general", result(8, [entry], read="part")).code == 0
        assert sb.run("round").code == 1
    st = sb.state()
    assert len(loop.serious_open(st)) == 1 + split, st["items"]
    if split:
        assert open_places(st) == sorted([one, two])


RETRY_PLACES = [
    ("criterion 1", "criterion 2"),
    ("plan.md ## Database", "plan.md ## Deploy"),
    ("step 1", "step 2"),
    ("a.py:4", "b.py:4"),
]


@pytest.mark.parametrize("place,other", RETRY_PLACES)
@pytest.mark.parametrize("order", ["none first", "place first", "other last"])
def test_retry_every_kind_of_place(sb, place, other, order):
    start(sb)
    reports = {
        "none first": (MISSING, place),
        "place first": (place, MISSING),
        "other last": (MISSING, place, other),
    }[order]
    for evidence in reports:
        assert sb.save("general", result(10, [at("B2", evidence)])).code == 3
    assert sb.run("brief").code == 0
    places = sorted([place] + ([other] if order == "other last" else []))
    assert open_places(sb.state()) == places
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    both_listed(sb, places, 2)


def test_place_found_in_a_later_round_stays(sb):
    start(sb)
    assert sb.save("general", result(10, [at("B2", MISSING)])).code == 3
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    sb.change("app.py", 5, tag="next")
    assert sb.run("brief").code == 0
    for evidence in ("criterion 1", "criterion 2"):
        assert sb.save("general", result(10, [at("B2", evidence)])).code == 3
    assert sb.run("brief").code == 0
    assert open_places(sb.state()) == ["criterion 1", "criterion 2"]


SPOTS = (
    "a.py:1",
    "a.py:300",
    "b.py:1",
    "criterion 1",
    "criterion 2",
    "plan.md ## Database",
    "plan.md ## Deploy",
    "step 1",
    "step 2",
)


def play_places(sb, seed, counts):
    """Each problem has one place and one id; equal words meet at other places."""
    rng = random.Random(seed)
    folder = sb.loopdir(*PLAN)
    spots = rng.sample(SPOTS, rng.randint(3, len(SPOTS)))
    words = {spot: rng.choice([WORDS, "no test"]) for spot in spots}
    ids = {spot: f"P{i}" for i, spot in enumerate(spots, 1)}
    expected = set()
    seen = set()

    def names(run, n):
        """The ids the brief gives, by the place it lists under them."""
        shown = dict(ids)
        name = None
        for line in brief_of(run, "general", n)[1]:
            if line.startswith("- ["):
                name = line.split("]")[0][3:]
            elif line.startswith("  evidence: ") and name:
                shown[line.removeprefix("  evidence: ")] = name
        return shown

    for n in range(1, rng.choice([3, 4]) + 1):
        (folder / "plan.md").write_text(f"# Plan\n\nrevision {n}\n")
        run = sb.run("brief")
        assert run.code == 0, (seed, n, run)
        known = names(run, n)
        held = set()
        late = set()
        for _ in range(rng.choice([0, 1, 1, 2])):
            some = rng.sample(spots, rng.randint(1, 3))
            reports = []
            for s in some:
                # A repeat can leave its place out, a new problem gives it later.
                bare = (s in held or s not in seen) and rng.randrange(3) == 0
                if bare and s not in held:
                    late.add(s)
                counts["bare"] += bare
                reports.append(at(known[s], MISSING if bare else s, words[s]))
            seen.update(some)
            data = result(10, reports)
            run = sb.save("general", data, *PLAN)
            assert run.code == 3, (seed, n, run)
            held.update(some)
            counts["refused"] += 1
        if held and rng.randrange(2):
            step = ("brief", "--fresh", "general") if rng.randrange(2) else ("brief",)
            if step == ("brief",):
                (folder / "plan.md").write_text(f"# Plan\n\nrevised again {n}\n")
            run = sb.run(*step)
            if run.code == 0:
                counts["fresh"] += 1
                known = names(run, n)
        read = rng.choice(["part", "full"])
        counts[read] += 1
        raised = set(rng.sample(spots, rng.randint(1, 3))) | late
        seen.update(raised)
        answer = result(5 + n, [at(known[s], s, words[s]) for s in raised], read=read)
        saved = sb.save("general", answer, *PLAN)
        if saved.code:
            # Two problems under one id of the brief: the answer cannot name both.
            return seed, n, ["one id for two"], Counter()
        sb.run("round")
        st = sb.state(*PLAN)
        assert len(st["rounds"]) == n, (seed, n)
        if read == "full":
            expected.clear()
        expected |= held | raised
        for one in expected:
            counts["met"] += any(
                words[one] == words[two] for two in expected if one != two
            )
        actual = Counter(
            text["evidence"]
            for key in loop.serious_open(st)
            for text in loop.item_texts(st["items"][key])
        )
        lost = set(expected) - set(actual)
        double = actual - Counter(expected)
        if lost or double:
            return seed, n, sorted(lost), double
    return None


def test_random_places(sb, reset_plan):
    counts = Counter()
    failed = []
    for seed in range(300):
        reset_plan()
        if error := play_places(sb, seed, counts):
            failed.append(error)
    lost = sum(bool(e[2]) for e in failed)
    double = sum(bool(e[3]) for e in failed)
    print(f"{len(failed)}/300 failing loops, {lost} lost, {double} double, {counts}")
    for path in ("refused", "fresh", "part", "full", "met", "bare"):
        assert counts[path] > 100, path
    assert not failed, (len(failed), failed[:3])
