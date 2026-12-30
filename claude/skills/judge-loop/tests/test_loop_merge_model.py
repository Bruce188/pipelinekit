"""A file per hidden problem. Only the driver calls the production loop."""

import os
import random
import re
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace

import pytest
from loop_fixtures import loop


def live(v):
    return v["open"] and (not v["settled"] or v["settled"]["raised_again"])


def strength(v):
    return v["kind"] == "blocking", v["about"] != "other"


def old_update(items, entries, partial, n, judge):
    """Independent counted record, including wording omitted by a part read."""
    for key, entry in entries.items():
        prior = items.get(key)
        if partial and prior and live(prior) and file(prior) != file(entry):
            i = 2
            while f"{key}-{i}" in items or f"{key}-{i}" in entries:
                i += 1
            items[f"{key}-{i}"] = items.pop(key)
        v = items.setdefault(key, dict(first=n, settled={}))
        if not partial or not v.get("open") or not live(v):
            v.pop("held_texts", None)
        elif v["problem"] != entry["problem"]:
            text = {
                k: v[k] for k in ("problem", "evidence", "fix", "check", "pr") if k in v
            }
            text.update(text_round=v["last"], judge=judge)
            v.setdefault("held_texts", {}).setdefault("others", []).insert(0, text)
        if v["settled"]:
            v["settled"]["raised_again"] = v["settled"]["raised_again"] or n
        previous = v.get("about")
        v.update({k: x for k, x in entry.items() if k != "id"})
        if v.get("held_texts") and v["about"] == "other":
            v["about"] = previous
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


def brief(run, judge, n, expected):
    prompt = loop.judge_prompt(run, judge, n, "full", "kit", [], "opus")
    ids = re.findall(r"^- \[([^]]+)\] ", prompt, re.M)
    keys = [x if "+" in judge else f"{judge}:{x}" for x in ids]
    assert sorted(keys) == sorted(expected), (n, keys, expected)
    return keys


def observe(patterns, prior, held, entries, partial, refused, names):
    """Count each pattern once per loop, based on the actual answers."""
    if held.keys() & prior.keys():
        patterns.add("repeat")
    if not partial:
        return
    changes = set()
    for key, entry in entries.items():
        name = names[file(entry)]
        if any(other != name and old == key for other, (old, _) in prior.items()):
            changes.add("reuse")
        if name in prior:
            old, item = prior[name]
            if key != old and item["problem"] == entry["problem"]:
                changes.add("rename+reuse" if old in entries else "rename")
    if {"rename", "rename+reuse"} <= changes:
        changes.add("both")
    for pattern in changes:
        patterns.add((pattern, refused))


def work_answer(rng, case, n, told, work, expected, prefix, report):
    """Only explicit fixes remove work. A partial read can omit live problems."""
    targets = [name for name in told if name in work]
    partial = False
    fresh = n * 5
    if n == 1:
        targets = [5, 6]
    elif n == 2:
        # Cases 0/1 simulate a fix between attempts. For the other pairs,
        # rename the first problem, reuse its id, or do both in one answer.
        if case < 2:
            work.difference_update(targets)
            targets = []
        else:
            partial = True
            if case < 8:
                targets.remove(6)
            if case in (6, 7):
                targets.remove(5)
            if case >= 4:
                targets.append(fresh)
    else:
        partial = bool(rng.randrange(2))
        if partial and len(targets) > 1:
            targets.remove(rng.choice(targets))
        if rng.randrange(2):
            targets.append(fresh)
    work.update(targets)
    entries, counted = {}, {}
    for name in targets:
        key = expected.get(name, prefix + f"N{name}")
        if n == 1:
            key = prefix + ("B1" if name == 5 else "B2")
        elif n == 2:
            key = prefix + ("B1" if name == fresh else f"A{name}")
        elif partial and name in expected and rng.randrange(3) == 0:
            key = prefix + f"X{n}P{name}"
        entries[key] = report(name, key, True, "gap")
        counted[name] = key
    return entries, counted, partial and bool(entries)


def play(seed, case, guided_work, patterns):
    """Mix arbitrary answers with judges that know only their brief."""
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
    run = SimpleNamespace(
        st=st,
        kind="build",
        read=lambda *args: None,
        exists=lambda path: False,
        ctx=SimpleNamespace(root="repo"),
        rel="work",
    )
    paths = [f"unit{i}.py" for i in range(30)]
    rng.shuffle(paths)
    names = {path: i for i, path in enumerate(paths)}
    reference = {}
    work = set()
    expected = {}
    resolved = set()
    moved = set()
    # Under a new id a problem is known by its line: a line moves under its own id.
    lines = {}
    rounds = rng.randint(4, 5) if guided_work else rng.randint(2, 4)
    for n in range(1, rounds + 1):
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
            if case == 0 and not guided_work:
                reference[key]["settled"] = items[key]["settled"].copy()
            settled.add(name)

        for name, (_, v) in prior.items():
            lines[name] = int(v["evidence"].split(":")[1])

        def report(name, key, block, text, prior=prior):
            line = rng.randint(1, 99)
            if name not in prior or prior[name][0] != key:
                line = lines.setdefault(name, line)
            v = dict(
                id=key if combined else key.split(":")[1],
                kind="blocking" if block else "improvement",
                label="blocker" if block else "should",
                about=rng.choice(["other", "security"]) if block else "money",
                evidence=f"{paths[name]}:{line}",
                problem=text,
                fix="fix",
                check="check",
            )
            if "stack" in st:
                v["pr"] = 11 + name % 2
            return v

        if prior and not guided and not guided_work and rng.randrange(4) == 0:
            settle(rng.choice(list(prior)))
        if guided_work:
            # Only fixes change the work. A settlement changes the open list.
            if n > 3 and expected and rng.randrange(4) == 0:
                name = rng.choice(list(expected))
                settle(name)
                resolved.add(name)
                del expected[name]
            for name in sorted(work):
                if n > 2 and rng.randrange(4) == 0:
                    work.remove(name)
            by_key = {key: name for name, key in expected.items()}
        else:
            by_key = {
                key: name for name, (key, _) in prior.items() if name not in settled
            }
        told = [by_key[key] for key in brief(run, judge, n, by_key)]
        if moved.intersection(by_key):
            patterns.add(("moved", bool(st["refused"])))
        b1 = prefix + "B1"
        if guided_work:
            if n == 2 and case % 2:
                assert 5 in told
                h = dict(report(5, b1, True, "gap"), role=role, id="B1")
                held[5] = [h]
                st["refused"].append(
                    dict(round=n, judge=judge, answer=1, briefed=str(n), items=[h])
                )
            entries, counted, partial = work_answer(
                rng, case, n, told, work, expected, prefix, report
            )
            # Only round two reuses a key. An omitted problem gets its
            # first free suffix, a re-reported one gets the counted key.
            for name, key in expected.items():
                if key in entries and name not in counted:
                    expected[name] += "-2"
            expected = {
                name: key for name, key in expected.items() if partial or name in held
            }
            expected.update(counted)
            still = []
        else:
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
                    dict(
                        round=n,
                        judge=judge,
                        answer=i + 1,
                        briefed=str(n),
                        items=reports,
                    )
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
                elif (
                    case
                    and (name in held or (partial and old))
                    and rng.randrange(3) == 0
                ):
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
        observe(patterns, prior, held, entries, partial, bool(st["refused"]), names)
        loop.count_round(run, {judge: (b"answer", answer)})
        verify(st, names, prior, held, settled, entries, partial, n)
        moved = {
            key
            for key, v in items.items()
            if (old := prior.get(names[file(v)])) and key.startswith(old[0] + "-")
        }
        if guided_work:
            assert {names[file(v)]: k for k, v in items.items() if live(v)} == expected
            if st["outcome"] == "done":
                assert not work - resolved
        elif case == 0:
            assert items == reference


@pytest.mark.parametrize("case", range(10))
def test_round_model(case):
    patterns = Counter()
    for i in range(case, int(os.environ.get("JUDGE_LOOPS", "500")), 10):
        seen = set()
        play(506508 + i, case, i % 20 >= 10, seen)
        patterns.update(seen)
    print("patterns", case, dict(patterns))
    if case % 2:
        assert patterns["repeat"]
    required = {
        "reuse": case >= 4,
        "rename": case in (2, 3, 8, 9),
        "rename+reuse": case in (4, 5, 8, 9),
        "both": case >= 8,
        "moved": case in (6, 7),
    }
    for pattern, needed in required.items():
        if needed:
            assert patterns[pattern, bool(case % 2)]
