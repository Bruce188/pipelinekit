"""A file per hidden problem. Only the driver calls the production loop."""

import os
import random
from copy import deepcopy
from types import SimpleNamespace

import pytest
from loop_fixtures import loop


def live(v):
    return v["open"] and (not v["settled"] or v["settled"]["raised_again"])


def strength(v):
    return v["kind"] == "blocking", v["about"] != "other"


def old_update(items, entries, partial, n, judge):
    """Independent old counted record for the generated fields, plus fix 6."""
    for key, entry in entries.items():
        prior = items.get(key)
        if partial and prior and live(prior) and file(prior) != file(entry):
            i = 2
            while f"{key}-{i}" in items or f"{key}-{i}" in entries:
                i += 1
            items[f"{key}-{i}"] = items.pop(key)
        v = items.setdefault(key, dict(first=n, settled={}))
        if v["settled"]:
            v["settled"]["raised_again"] = v["settled"]["raised_again"] or n
        v.update({k: x for k, x in entry.items() if k != "id"})
        v.update(last=n, open=True, needed=True)
        if "+" in judge:
            v["judge"] = judge
    for key, v in items.items():
        if key not in entries and not (partial and live(v)):
            v["open"] = False


def file(v):
    return v["evidence"].split(":")[0]


def verify(st, names, prior, held, settled, entries, partial, n):
    items = st["items"]
    for rnd in st["rounds"]:
        assert set(rnd["serious"]) <= items.keys()
    assert st.get("accepted_open", {}).keys() <= items.keys()
    for r in st["refused"]:
        keys = [v["key"] for v in r["items"]]
        assert len(keys) == len(set(keys))
        assert set(keys) <= items.keys()
    active = {}
    for key, v in items.items():
        if live(v):
            name = names[file(v)]
            assert name not in active, (n, name, key, active)
            active[name] = key
    counted = {names[file(v)]: k for k, v in entries.items()}
    for name, key in counted.items():
        assert active[name] == key
        assert items[key]["problem"] == entries[key]["problem"]
    if partial:
        for name, (_, v) in prior.items():
            if live(v) and name not in settled:
                assert name in active
    for name, reports in held.items():
        keys = {v["key"] for v in reports}
        assert len(keys) == 1, (name, keys)
        (key,) = keys
        v = items[key]
        assert names[file(v)] == name
        if name in settled and name not in counted:
            assert v["settled"] and not v["settled"]["raised_again"]
            assert name not in active
        else:
            assert active[name] == key and v["last"] == n and v["needed"]
        sources = list(reports)
        if name in prior:
            sources.append(prior[name][1])
        if name in counted:
            sources.append(entries[counted[name]])
        for source in sources:
            assert all(
                a >= b for a, b in zip(strength(v), strength(source), strict=True)
            )


def play(seed, case):
    rng = random.Random(seed)
    combined = rng.choice([False, True])
    judge = "correctness+tests" if combined else "general"
    role = rng.choice(judge.split("+"))
    prefix = role + ":"
    st = dict(
        schema=loop.SCHEMA,
        kind="build",
        rounds=[],
        items={},
        refused=[],
        panel=[judge],
        budget=6,
        switches=[],
        streak=0,
        notes=[],
    )
    if rng.randrange(2):
        st["stack"] = dict(prs=[dict(pr=11), dict(pr=12)])
    run = SimpleNamespace(st=st, kind="build", read=lambda *args: None)
    paths = [f"unit{i}.py" for i in range(25)]
    rng.shuffle(paths)
    names = {path: i for i, path in enumerate(paths)}
    reference = {}
    for n in range(1, rng.randint(2, 4) + 1):
        st["pending"] = dict(round=n, commit=str(n))
        items = st["items"]
        prior = {names[file(v)]: (k, deepcopy(v)) for k, v in items.items() if live(v)}
        held, settled = {}, set()
        fresh = 5 * n
        pool = list(prior) + [fresh, fresh + 1]
        guided = case in range(1, 7) and n <= 2

        def settle(name, items=items, n=n, settled=settled):
            key = next(
                k for k, v in items.items() if names[file(v)] == name and live(v)
            )
            items[key]["settled"] = dict(round=n - 1, raised_again=0, note="done")
            if case == 0:
                reference[key]["settled"] = items[key]["settled"].copy()
            settled.add(name)

        def report(name, key, block, text):
            v = dict(
                id=key if combined else key.split(":")[1],
                kind="blocking" if block else "improvement",
                label="blocker" if block else "should",
                about=rng.choice(["other", "security"]) if block else "money",
                evidence=f"{paths[name]}:{rng.randint(1, 99)}",
                problem=text,
                fix="fix",
                check="check",
            )
            if "stack" in st:
                v["pr"] = 11 + name % 2
            return v

        if prior and not guided and rng.randrange(4) == 0:
            settle(rng.choice(list(prior)))
        b1 = prefix + "B1"
        attempts = 0 if case == 0 else rng.randint(1, 3)
        if guided:
            attempts = 0 if n == 1 or case == 6 else (2 if case in (4, 5) else 1)
        # Outside the directed cases, vary wording or kind per problem.
        reword = {name for name in prior if not guided and rng.randrange(2)}
        for i in range(attempts):
            reports = []
            used = set()
            targets = [5] if guided else rng.sample(pool, rng.randint(1, 2))
            for name in sorted(targets, key=lambda x: x not in prior):
                key, old = prior.get(name, (rng.choice([b1, prefix + "B2"]), {}))
                text = old.get("problem", "gap")
                block = rng.choice([True, False])
                if guided:
                    key = b1
                    block = case != 5 or i == 1
                    if case == 4 or (case == 5 and i == 0):
                        text = f"revised {i}"
                elif name in reword:
                    text = f"revised {i}"
                    block = strength(old)[0]
                if key in used:
                    key = prefix + "R3"
                    text = old.get("problem", "gap")
                used.add(key)
                v = dict(
                    report(name, key, block, text), role=role, id=key.split(":")[1]
                )
                reports.append(v)
                held.setdefault(name, []).append(v)
                settled.discard(name)
            st["refused"].append(
                dict(round=n, judge=judge, answer=i + 1, briefed=str(n), items=reports)
            )
            if case == 1 or rng.randrange(2):
                loop.gather_now(run, save=False)
                if not guided and rng.randrange(5) == 0:
                    settle(rng.choice(targets))

        entries, still = {}, []
        partial = bool(rng.randrange(2))
        if guided:
            partial = case == 6 and n == 2
            targets = (
                [6 if case == 1 else 5]
                if n == 1
                else {1: [5], 3: [fresh], 6: [fresh]}.get(case, [])
            )
        else:
            targets = rng.sample(pool, rng.randint(0, min(3, len(pool))))
        for name in sorted(targets, key=lambda x: x not in prior):
            key, old = prior.get(name, (rng.choice([b1, prefix + "B2"]), {}))
            if guided:
                key = prefix + "B2" if case == 1 and n == 2 else b1
                if case == 1 and n == 1:
                    key = prefix + "X"
            elif name in held and rng.randrange(3) == 0:
                key = prefix + f"A{n}"
            if key in entries:
                key = prefix + f"C{n}{len(entries)}"
            text = old.get("problem", "gap")
            block = case != 5 if guided else rng.choice([True, False])
            if name in reword and key == prior[name][0]:
                text = f"changed {n}"
                block = strength(old)[0]
            v = entries[key] = report(name, key, block, text)
            if (
                old
                and key == prior[name][0]
                and name not in settled
                and rng.randrange(2)
            ):
                still.append(v["id"])
        partial = partial and bool(entries)
        if case == 0:
            old_update(reference, entries, partial, n, judge)
        answer = dict(
            overall=9 if entries else 10,
            read="part" if partial else "full",
            win="H",
            risk="L",
            tokens=None,
            still_open=still,
            blocking=[v for v in entries.values() if strength(v)[0]],
            improvements=[v for v in entries.values() if not strength(v)[0]],
        )
        loop.count_round(run, {judge: (b"answer", answer)})
        verify(st, names, prior, held, settled, entries, partial, n)
        if case == 0:
            assert items == reference


@pytest.mark.parametrize("case", range(10))
def test_round_model(case):
    for i in range(case, int(os.environ.get("JUDGE_LOOPS", "500")), 10):
        play(506508 + i, case)
