"""Counted results keep their judge's ids through refused retries."""

import random

import pytest
from loop_fixtures import item, loop, result


def state(judge):
    return dict(
        schema=loop.SCHEMA,
        items={},
        refused=[],
        rounds=[],
        panel=list(loop.covers(judge)),
    )


def checked(st, judge, raw):
    return loop.check_result(
        raw, judge, loop.open_ids(st, judge), about=loop.open_abouts(st, judge)
    )


def refuse(st, judge, n, entries):
    raw = result(10, blocking=entries)
    with pytest.raises(loop.NoScore):
        checked(st, judge, raw)
    held = loop.serious_of(raw, judge, True, (), "answer")
    st["refused"].append(dict(round=n, judge=judge, answer=1, items=held))


def check_next(st, judge):
    entries = [
        item(name, evidence=v["evidence"], problem=v["problem"])
        for name, v in loop.own_open(st, judge)
    ]
    ids = [e["id"] for e in entries]
    raw = result(9 if entries else 10, blocking=entries, still_open=ids)
    assert checked(st, judge, raw)["still_open"] == ids


def test_counted_sequences_with_and_without_refusals():
    rng = random.Random(506508)
    for sequence in range(1000):
        judge = rng.choice(["general", "correctness+tests"])
        plain, retry = state(judge), state(judge)
        names = [
            prefix + name
            for prefix in ([""] if judge == "general" else ["correctness:", "tests:"])
            for name in ("B1", "B2", "B1-2")
        ]
        for n in range(1, 6):
            for key, v in plain["items"].items():
                if loop.effective_open(v) and rng.randrange(4) == 0:
                    for st in (plain, retry):
                        st["items"][key]["settled"] = dict(
                            round=n - 1, user_ok=True, note="done", raised_again=0
                        )
            before = {k for k, v in retry["items"].items() if loop.effective_open(v)}
            if n == 1 or rng.randrange(2):
                refuse(
                    retry,
                    judge,
                    n,
                    [
                        item(
                            rng.choice(names),
                            evidence=f"held{n}.py:1",
                            pr=None,
                            owner_kind=None,
                        )
                    ],
                )
                if rng.randrange(2):
                    loop.hold_items(retry, n, before)
            # Omission after a fix closes an item on a full read.
            entries = [
                item(
                    name,
                    problem=rng.choice(["leak", "still leaking"]),
                    evidence=f"app.py:{rng.randrange(1, 6)}",
                    fix=f"fix {n}",
                    pr=None,
                    owner_kind=None,
                )
                for name in names
                if rng.randrange(2)
            ]
            still = [
                e["id"]
                for e in entries
                if e["id"] in loop.open_ids(plain, judge) and rng.randrange(2)
            ]
            read = rng.choice(["full", "part"]) if entries else "full"
            raw = result(
                9 if entries else 10, blocking=entries, read=read, still_open=still
            )
            for st in (plain, retry):
                loop.update_items(st, judge, checked(st, judge, raw), n)
                loop.hold_items(st, n, before if st is retry else set())
                st["rounds"].append(dict(n=n))
                check_next(st, judge)
            counted = {k: v for k, v in retry["items"].items() if "refused" not in v}
            for field in ("open", "settled", "problem", "evidence"):
                assert {k: v[field] for k, v in counted.items()} == {
                    k: v[field] for k, v in plain["items"].items()
                }, (sequence, n, field)


@pytest.mark.parametrize(
    "file,still,split",
    [("a.py", False, False), ("b.py", True, False), ("b.py", False, True)],
)
def test_prior_hold_follows_its_key(file, still, split):
    st = state("general")
    refuse(st, "general", 1, [item("B1", evidence="a.py:1")])
    loop.hold_items(st, 1, set())
    old = "general:B1"
    st["items"][old]["settled"] = dict(raised_again=1, note="kept")
    st["accepted_open"] = {old: dict(kind="blocking", about="other")}
    raw = result(
        9,
        blocking=[item("B1", problem="reworded", evidence=f"{file}:4")],
        still_open=["B1"] if still else [],
    )
    loop.update_items(st, "general", checked(st, "general", raw), 2)
    key = old + "-2" if split else old
    assert st["items"][old]["problem"] == "reworded"
    assert st["items"][key]["settled"]["note"] == "kept"
    assert list(st["accepted_open"]) == [key]
    assert st["refused"][0]["items"][0]["key"] == key
    assert {name for name, _ in loop.own_open(st, "general")} == (
        {"B1", "B1-2"} if split else {"B1"}
    )
    check_next(st, "general")
