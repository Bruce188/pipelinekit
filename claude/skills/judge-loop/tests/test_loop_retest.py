"""Regression cases for held problems and question forms."""

import random

import pytest
from loop_fixtures import item, loop, result
from test_loop_counted_ids import checked, refuse, state

KEY = "general:B1"


@pytest.mark.parametrize("settle", [True, False])
def test_repeat_after_retry(sb, settle):
    sb.start_build()
    old = item("B1", evidence="app.py:1", about="security")
    assert sb.judge({"general": result(9, blocking=[old])}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    repeat = dict(old, about="other" if not settle else "security")
    assert sb.save("general", result(10, blocking=[repeat])).code == 3
    if settle:
        assert (
            sb.run(
                "settle", "general", "B1", "--done", "--user-ok", "--note", "ok"
            ).code
            == 0
        )
        repeat["evidence"] = "app.py:5"
    assert sb.save("general", result(9, blocking=[repeat])).code == 0
    assert sb.run("round").code == 1
    items = sb.state()["items"]
    assert list(items) == [KEY]
    assert items[KEY]["about"] == "security"
    if settle:
        assert items[KEY]["settled"]["raised_again"] == 2


@pytest.mark.parametrize("case", ["stored", "other", "settled", "closed", "line"])
def test_hold_identity(case):
    st = state("general")
    old = item("B1", evidence="app.py:1", about="security")
    loop.update_items(
        st, "general", checked(st, "general", result(9, blocking=[old])), 1
    )
    known = st["items"][KEY]
    if case == "settled":
        known["settled"] = dict(raised_again=0)
    if case == "closed":
        known["open"] = False
    if case == "line":
        st["items"].clear()
    before = set(st["items"])
    refuse(st, "general", 2, [dict(old, about="other") if case == "other" else old])
    loop.hold_items(st, 2, before)
    if case == "stored":
        known.update(problem="changed", evidence="new.py:7", last=2)
    if case == "line":
        refuse(st, "general", 2, [dict(old, evidence="app.py:5")])
    loop.hold_items(st, 2, before)
    assert list(st["items"]) == [KEY]
    assert st["items"][KEY]["about"] == "security"
    if case == "settled":
        assert known["settled"]["raised_again"] == 2


def test_two_occurrences_in_one_answer():
    st = state("general")
    for _ in range(2):
        refuse(st, "general", 1, [item("B1"), item("B1")])
        loop.hold_items(st, 1, set())
        assert set(st["items"]) == {KEY, KEY + "-2"}


def test_other_improvement_is_recovered_before_filtering():
    raw = result(10, improvements=["B1"])
    held = loop.serious_of(raw, "general", True, (), "answer", {"B1": "money"})
    assert [v["about"] for v in held] == ["money"]


def test_retry_model():
    """Track a known id and a bag of unrelated reports by file, text and PR."""
    rng = random.Random(508506)
    for _ in range(400):
        run_sequence(rng)


def run_sequence(rng):
    judge = rng.choice(["general", "correctness+tests"])
    role = "general" if judge == "general" else rng.choice(["correctness", "tests"])
    prefix = "" if role == "general" else role + ":"
    key = role + ":B1"
    prs = rng.choice([(), (11, 12)])
    plain, retry = state(judge), state(judge)
    expected = {}

    def check_step():
        counted = {k: v for k, v in retry["items"].items() if "refused" not in v}
        assert counted.keys() == plain["items"].keys()
        for k, v in counted.items():
            reference = plain["items"][k]
            assert v["open"] == reference["open"]
            assert {**v["settled"], "raised_again": 0} == {
                **reference["settled"],
                "raised_again": 0,
            }
        actual = {}
        for k, v in retry["items"].items():
            if not v["open"]:
                continue
            identity = (
                "known"
                if k == key
                else (
                    v["evidence"].split(":")[0],
                    " ".join(v["problem"].lower().split()),
                    v.get("pr"),
                )
            )
            assert identity not in actual
            actual[identity] = (v["kind"] == "blocking", v["about"] != "other")
        assert actual.keys() == expected.keys()
        for problem, severity in expected.items():
            assert all(a >= b for a, b in zip(actual[problem], severity, strict=True))

    def settle():
        for st in (plain, retry):
            st["items"][key]["settled"] = dict(
                round=n - 1, raised_again=0, note="done", user_ok=True
            )
        check_step()

    for n in range(1, 5):
        before = set(retry["items"])
        timing = rng.randrange(3)
        if n > 1 and timing == 1:
            settle()
        reports = {}
        for attempt in range(rng.randrange(2, 6) if n > 1 else 0):
            path = rng.choice(["app.py", "other.py", "log.py"])
            text = rng.choice(["lost data", "Lost  DATA", "lost rows"])
            pr = rng.choice(prs) if prs else None
            block = rng.choice([True, False])
            topic = rng.choice(["money", "security", "correctness"])
            if block and rng.randrange(2):
                topic = "other"
            if path == "app.py":
                # A different serious improvement has its own identity.
                text = (
                    rng.choice(["lost data", "missing records"])
                    if block
                    else "lost data"
                )
                pr = prs[0] if prs else None
            identity = (
                "known"
                if path == "app.py"
                else (path, " ".join(text.lower().split()), pr)
            )
            v = item(
                prefix + "B1",
                problem=text,
                evidence=f"{path}:{rng.choice([1, 1, 5])}",
                fix=rng.choice(["fix", str(attempt)]),
                about=topic,
                pr=pr,
                owner_kind=None,
            )
            raw = result(
                10, blocking=[v] if block else [], improvements=[] if block else [v]
            )
            held = loop.serious_of(raw, judge, True, prs, "answer")
            assert len(held) == 1
            retry["refused"].append(
                dict(round=n, judge=judge, answer=attempt + 1, items=held)
            )
            loop.hold_items(retry, n, before)
            for model in (reports, expected):
                old = model.get(identity, (False, False))
                model[identity] = (old[0] or block, old[1] or topic != "other")
            check_step()
            if timing == 2 and not attempt:
                settle()
        read = rng.choice(["full", "part"])
        still = [prefix + "B1"] if n > 1 and rng.randrange(2) else []
        v = item(
            prefix + "B1",
            problem="lost data",
            evidence=f"app.py:{n}",
            about="security",
            pr=prs[0] if prs else None,
            owner_kind=None,
        )
        raw = result(9, blocking=[v], read=read, still_open=still)
        for st in (plain, retry):
            answer = loop.check_result(
                raw,
                judge,
                loop.open_ids(st, judge),
                prs=prs,
                about=loop.open_abouts(st, judge),
            )
            loop.update_items(st, judge, answer, n)
            loop.hold_items(st, n, before)
            st["rounds"].append(dict(n=n))
        if read == "full":
            expected = {p: expected[p] for p in reports}
        expected["known"] = (True, True)
        check_step()


def test_still_open_does_not_replace_a_different_held_blocker():
    st = state("general")
    refuse(st, "general", 1, [item("B1")])
    loop.hold_items(st, 1, set())
    other = item("B1", problem="different", about="security")
    raw = result(9, improvements=[other], still_open=["B1"])
    loop.update_items(st, "general", checked(st, "general", raw), 2)
    assert {v["problem"] for v in st["items"].values() if v["open"]} == {
        "problem B1",
        "different",
    }


@pytest.mark.parametrize("gather", [False, True])
def test_retry_supplying_missing_evidence_before_or_after_gather(gather):
    st = state("general")
    refuse(st, "general", 1, [item("B1", evidence="somewhere")])
    if gather:
        loop.hold_items(st, 1, set())
    raw = result(9, blocking=["B1"])
    loop.update_items(st, "general", checked(st, "general", raw), 1)
    loop.hold_items(st, 1, set())
    assert list(st["items"]) == [KEY]


@pytest.mark.parametrize("prefix", ["", "default: "])
def test_unmarked_or_unexplained_answer(sb, prefix):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text(
        f"Q: Format?\nA: {prefix}awaiting consensus\n"
    )
    run = sb.run("brief")
    assert run.code == 3 and "questions.md line 2" in run.out


@pytest.mark.parametrize("old", [True, False])
def test_answer_form_travels_with_plan(sb, old):
    sb.start_plan()
    st = sb.state("plan", "p1")
    assert st["answer_forms"]
    if old:
        del st["answer_forms"]
        sb.put_state(st, "plan", "p1")
    (sb.loopdir("plan", "p1") / "questions.md").write_text(
        "Q: Reply?\nA: yes\n" if old else "Q: Reply?\nA: user: yes\n"
    )
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    assert sb.run("finish", "--kind", "plan", "--name", "p1").code == 0
    sb.start_build("--plan-loop", "p1")
    assert sb.state()["answer_forms"] is not old
    (sb.loopdir() / "questions.md").write_text("Q: Reply?\nA: yes\n")
    assert sb.run("brief").code == (0 if old else 3)


def test_required_answer_parts(sb):
    sb.start_build()
    for bad in (
        "",
        "user:",
        "user: pending",
        "default: x because cheap",
        "default: x, because",
        "default: x, because <reason>",
        'default: "x, because y"',
        "default: pending, because cheap",
        "user: I am not sure",
    ):
        (sb.loopdir() / "questions.md").write_text(
            f"Q: Format?\nA: {bad}\nA: user: yes\n"
        )
        run = sb.run("brief")
        assert run.code == 3 and "questions.md line 2" in run.out, bad
    choices = [
        '"not decided"',
        "~",
        "$",
        "*",
        "&",
        "-",
        "List<String>",
        "<main>",
        "unknown-host",
        "because.py",
        "pending orders only",
    ]
    (sb.loopdir() / "questions.md").write_text(
        "".join(
            f"Q: Which?\nA: default: {choice}, because cheap\n" for choice in choices
        )
        + "Q: Reply?\nA: user: yes\n"
    )
    assert sb.run("brief").code == 0


@pytest.mark.parametrize("moved", [False, True])
def test_reused_counted_ids_do_not_duplicate_a_hold(moved):
    """Reword either counted id while holds move between the same two files, and
    when moved between two lines of one: then two ids may stay two items, and no
    finding of the round is lost."""
    rng = random.Random(5506)
    for _ in range(500):
        st = state("general")
        lines = [1, 2] if moved else [rng.choice([1, 2])]

        def finding(name, lines=lines):
            return item(
                name,
                problem=rng.choice(["one", "two"]),
                evidence=rng.choice(["b.py:2", *(f"a.py:{i}" for i in lines)]),
                kind="blocking",
                label="blocker",
                about="other",
            )

        for n in range(1, 5):
            before = {k for k, v in st["items"].items() if v["open"]}
            for i in range(rng.randrange(1, 4)):
                v = finding(rng.choice(["B1", "B2"]))
                st["refused"].append(
                    dict(
                        round=n,
                        judge="general",
                        answer=i + 1,
                        items=[dict(v, role="general")],
                    )
                )
                if rng.randrange(2):
                    loop.hold_items(st, n, before)
            raised = [finding(k) for k in ("B1", "B2") if rng.randrange(2)]
            answer = dict(
                blocking=raised, improvements=[], read=rng.choice(["full", "part"])
            )
            loop.update_items(st, "general", answer, n)
            loop.hold_items(st, n, before)
            st["rounds"].append(dict(n=n))
            active = [v for v in st["items"].values() if v["open"]]
            if moved:
                kept = {
                    (t["problem"], t["evidence"].split(":")[0])
                    for v in active
                    for t in loop.item_texts(v)
                }
                held = [h for r in st["refused"] if r["round"] == n for h in r["items"]]
                for v in raised + held:
                    assert (v["problem"], v["evidence"].split(":")[0]) in kept
                continue
            problems = [(v["problem"], v["evidence"].split(":")[0]) for v in active]
            for v, problem in zip(active, problems, strict=True):
                if "refused" in v:
                    assert problems.count(problem) == 1
