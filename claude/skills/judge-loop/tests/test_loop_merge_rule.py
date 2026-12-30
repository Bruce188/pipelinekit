"""One role, several problems per file. The oracle knows only the brief and reports."""

import os
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from loop_fixtures import loop


@dataclass
class Item:
    main: tuple
    open: bool = True
    settled: int | None = None
    extras: set = field(default_factory=set)
    refused: bool = False
    reported: set = field(default_factory=set)
    reports: set = field(default_factory=set)
    kind: str = "blocking"

    def texts(self):
        return {self.main} | self.extras


def free(rows, name):
    trial = name
    i = 1
    while trial in rows:
        i += 1
        trial = f"{name}-{i}"
    return trial


def choose(rows, name, text, shown, taken):
    available = {k: v for k, v in rows.items() if k not in taken}
    same = [k for k, v in available.items() if text in v.texts()]
    live = [k for k in same if rows[k].open]
    if live:
        return name if name in live else live[0]
    v = available.get(name)
    if v and (name in shown or v.settled is not None) and v.main[1] == text[1]:
        return name
    return same[0] if same else free(rows, name)


class Model:
    def __init__(self):
        self.rows = {}
        self.shown = set()
        self.held = {}

    def refuse(self, n, i, answer):
        taken = set()
        for name, text in answer:
            key = choose(self.rows, name, text, self.shown, taken)
            taken.add(key)
            row = self.rows.setdefault(key, Item(text, refused=True))
            row.open = True
            if row.settled == 0:
                row.settled = n
            row.reports.add((n, i))
            row.reported.add(text)
            self.held.setdefault(key, set()).add(text)
            if text != row.main:
                row.extras.add(text)

    def count(self, n, answer, part):
        rows = self.rows
        keep = {k for k, v in rows.items() if v.open and (part or k not in self.shown)}
        keep.update(self.held)
        if answer:
            name, text = answer
            src = choose(rows, name, text, self.shown, set())
            if src not in rows:
                src = None
            old = rows.get(name)
            if old and src != name and (name in keep or old.refused or old.reported):
                spare = free(rows, name)
                rows[spare] = rows.pop(name)
                if rows[spare].open:
                    keep.add(spare)
                if name in self.held:
                    self.held[spare] = self.held.pop(name)
            target = rows.setdefault(name, Item(text))
            sources = [name]
            if src != name and src in rows:
                other = rows[src]
                # Two items listed apart in a refused answer cannot coalesce.
                if (src in keep or other.refused or other.reported) and not (
                    target.reports & other.reports
                ):
                    sources.append(src)
            extra = set()
            counted = set()
            for k in sources:
                row = rows[k]
                if part or k not in self.shown:
                    extra.update(row.reported)
                if part and row.open:
                    counted.update(row.texts())
                extra.update(self.held.get(k, ()))
                target.reports.update(row.reports)
                if target.settled is None:
                    target.settled = row.settled
                if k != name:
                    del rows[k]
            target.main = text
            target.reported = extra
            target.extras = (extra | counted) - {text}
            target.open = True
            target.refused = False
            if target.settled == 0:
                target.settled = n
            keep.add(name)
        for k, v in rows.items():
            if k not in keep:
                v.open = False
        self.held.clear()
        self.shown.clear()


def finding(pair):
    name, (text, path) = pair
    return dict(
        id=name,
        problem=text,
        evidence=path + ":4",
        kind="blocking",
        about="security",
        label="blocker",
        fix="fix",
        check="check",
    )


def snapshot(st):
    out = {}
    for key, v in st["items"].items():
        settled = v["settled"].get("raised_again")
        live = v["open"] and settled != 0
        texts = [
            (x["problem"], x["evidence"].split(":")[0])
            for x in [v, *v.get("held_texts", {}).get("others", [])]
        ]
        assert len(texts) == len(set(texts))
        out[key.split(":")[1]] = live, settled, v["kind"], set(texts)
    return out


def play(seed, case, patterns):
    rng = random.Random(seed)
    st = dict(
        schema=loop.SCHEMA,
        kind="build",
        rounds=[],
        items={},
        refused=[],
        panel=["general"],
        budget=7,
        switches=[],
        streak=0,
        notes=[],
    )
    run = SimpleNamespace(
        st=st,
        kind="build",
        read=lambda *args: None,
        exists=lambda path: False,
        ctx=SimpleNamespace(root="repo"),
        rel="work",
    )
    model = Model()
    path = rng.choice(["db.py", "service.py"])
    a, b, c, d, e = [
        (s, path)
        for s in (
            "sql injection",
            "password in log",
            "token in log",
            "session token is logged",
            "bad query",
        )
    ]
    pool = [a, b, c, d, e, ("unsafe fallback", "other.py")]
    unseen = set()

    def brief(n):
        prompt = loop.judge_prompt(run, "general", n, "full", "kit", [], "opus")
        for text in unseen:
            assert text in prompt, (seed, n, text)
        unseen.clear()
        told = {}
        for line in prompt.splitlines():
            if match := re.match(r"^- \[(B[0-9-]+)\] ", line):
                key = match[1]
                assert key not in told
                told[key] = set()
            elif line.startswith("  problem: "):
                problem = line.removeprefix("  problem: ")
            elif line.startswith("  evidence: "):
                told[key].add((problem, line.split(": ")[1].split(":")[0]))
        assert told == {k: v.texts() for k, v in model.rows.items() if v.open}
        model.shown.update(told)
        return told

    def random_report(told):
        if told and seed % 3 and rng.randrange(3):
            key = rng.choice(list(told))
            text = rng.choice(sorted(told[key]))
            if rng.randrange(4) == 0:
                key = "B" + str(rng.randint(1, 5))
            return key, text
        return "B" + str(rng.randint(1, 4)), rng.choice(pool)

    for n in range(1, 6):
        st["pending"] = dict(round=n, commit=str(n))
        told = brief(n)
        closed = {k: v.texts() for k, v in model.rows.items() if not v.open}
        initial = told
        part = bool(rng.randrange(2))
        reports = []
        settle = None
        if n == 1:
            answer = ("B2" if case == 3 else "B1", a)
        elif n == 2 and case == 1:
            reports = [[("B1", b)]]
            answer = rng.choice([None, ("B1", a), ("B3", c)])
        elif n == 2 and case == 2:
            reports = [[("B1", a), ("B2", c)]]
            settle = "B1"
            answer = ("B2", d)
        elif n == 2 and case == 3:
            answer = ("B3", a)
            part = False
        elif n == 3 and case == 3:
            reports = [[("B2", a)]]
            answer = ("B1", b)
            part = True
        else:
            reports = [[random_report(told)] for _ in range(rng.randrange(3))]
            if reports and told and rng.randrange(4) == 0:
                settle = rng.choice(list(told))
            answer = "random"
        for i, report in enumerate(reports, 1):
            model.refuse(n, i, report)
            unseen.update(text for _, (text, _) in report)
            st["refused"].append(
                dict(
                    round=n,
                    judge="general",
                    answer=i,
                    briefed=str(n),
                    items=[dict(finding(x), role="general") for x in report],
                )
            )
            if settle or rng.randrange(2):
                loop.gather_now(run, save=False)
        if settle:
            row = model.rows[settle]
            row.open = False
            row.settled = 0
            st["items"]["general:" + settle]["settled"] = dict(
                round=n - 1, raised_again=0, note="done"
            )
            settled = st["items"]["general:" + settle]
            unseen.difference_update(
                t["problem"]
                for t in [settled, *settled.get("held_texts", {}).get("others", [])]
            )
            told = brief(n)
        if answer == "random":
            answer = random_report(told) if rng.randrange(5) else None
        part = bool(answer and part)
        # Count actual report/brief combinations before applying the answer.
        for report in reports:
            for name, text in report:
                if (
                    name in initial
                    and text not in initial[name]
                    and (text[1] in {path for _, path in initial[name]})
                    and (not answer or answer[1] != text)
                ):
                    patterns[1] += 1
                if (
                    name not in initial
                    and name in told
                    and answer
                    and (
                        name == answer[0]
                        and text != answer[1]
                        and text[1] == answer[1][1]
                    )
                ):
                    patterns[2] += 1
                if (
                    name in closed
                    and text in closed[name]
                    and any(text in texts for texts in initial.values())
                    and part
                    and answer[1] != text
                ):
                    patterns[3] += 1
        model.count(n, answer, part)
        result = dict(
            overall=9 if answer else 10,
            read="part" if part else "full",
            win="H",
            risk="L",
            tokens=None,
            still_open=[],
            blocking=[finding(answer)] if answer else [],
            improvements=[],
        )
        loop.count_round(run, {"general": (b"answer", result)})
        assert not unseen or st["outcome"] != "done"
        expected = {
            k: (v.open, v.settled, v.kind, v.texts()) for k, v in model.rows.items()
        }
        assert snapshot(st) == expected, (seed, n, reports, answer, part, settle)
        if st["outcome"] == "done":
            break
    if unseen:
        st["pending"] = dict(round=n + 1, commit=str(n + 1))
        brief(n + 1)


@pytest.mark.parametrize("case", [1, 2, 3, 4])
def test_rule(case):
    patterns = Counter()
    for i in range(case - 1, int(os.environ.get("JUDGE_LOOPS", "500")), 4):
        play(506000 + i, case, patterns)
    print("patterns", case, dict(patterns))
    if case <= 3:
        assert patterns[case]
