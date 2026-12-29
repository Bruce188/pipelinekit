"""Execution and scope checks for Python moves."""

import difflib
import random

import pytest
from test_loop_hunks import synthetic, unmoved

LOAD = "def load(): return 1\n"
METHOD = "    def load(self): return 1\n"
FUTURE = "from __future__ import annotations\n"


def swap(a, b, prefix=""):
    return {"a.py": prefix + a + b}, {"a.py": prefix + b + a}


def transfer(a, b):
    return {"a.py": a}, {"b.py": b}


@pytest.mark.parametrize(
    "old,new",
    [
        swap("@register\n" + LOAD, "@register\ndef save(): pass\n"),
        swap("def f(n=LIMIT): pass\n", "LIMIT = 5\n"),
        swap("def f(n: Foo): pass\n", "class Foo: pass\n"),
        swap(LOAD, "load()\n"),
        swap(LOAD, "main()\n", "def main(): load()\n"),
        swap(LOAD, "from fast import load\n"),
        swap(LOAD, "if flag:\n    def load(): pass\n"),
        swap("class A:\n    key = next_id()\n", "class B:\n    key = next_id()\n"),
        swap("class Base: pass\n", "class Child(Base): pass\n"),
        swap("    def _g(self): pass\n", "    g = property(_g)\n", "class C:\n"),
        swap(METHOD, "class C:\n    x = 1\n", "class C:\n    y = 2\n"),
        transfer("class C: \n" + METHOD, "class C:\n" + METHOD),
        transfer("@(\n    deco\n)\nclass C:\n" + METHOD, "@deco\nclass C:\n" + METHOD),
        transfer("class C(A):\n" + METHOD, "class C(B):\n" + METHOD),
        transfer("a=1\rb=2\n" + LOAD + "run()\n", "a=1\rb=2\n" + LOAD + "run()\n"),
        transfer(
            "# coding: utf-8\ndef f(): return 'é'\n",
            "# coding: latin-1\ndef f(): return 'é'\n",
        ),
        transfer(FUTURE + "def f(n: Foo): pass\n", "def f(n: Foo): pass\n"),
        swap(LOAD, "if flag:\n    import os\n"),
        swap(LOAD, "'doc'\n"),
        swap(LOAD, "print(vars())\n"),
        swap(LOAD, "def other(): global load\n"),
        swap(LOAD, "obj.load()\n"),
        swap(LOAD, "try: pass\nexcept Exception as load: pass\n"),
        swap(LOAD, "for load in items: pass\n"),
        swap(LOAD, "with ctx as load: pass\n"),
    ],
)
def test_order_sensitive_moves_stay(tmp_path, old, new):
    text, kept, total = unmoved(tmp_path, old, new)
    assert kept == total > 0
    assert "Moved unchanged" not in text


@pytest.mark.parametrize(
    "old,new",
    [
        swap(LOAD, "X = 1\nY = 2\n"),
        swap(LOAD, 'X = re.compile("...")\nY = 1\n'),
        swap(LOAD, "class Other:\n    def f(self): load()\n"),
        swap(METHOD, "    def save(self): pass\n", "class C:\n"),
        transfer(LOAD, LOAD),
        transfer(FUTURE + "def f(n: Foo): pass\n", FUTURE + "def f(n: Foo): pass\n"),
        transfer(
            "async def f(n=(1,2), *, k=None): pass\n",
            "async def f(n=(1,2), *, k=None): pass\n",
        ),
    ],
)
def test_plain_moves(tmp_path, old, new):
    text, kept, total = unmoved(tmp_path, old, new)
    assert "Moved unchanged" in text
    assert kept == (2 if FUTURE in old["a.py"] else 0) < total


def test_class_transfer(tmp_path):
    cls = "class C:\n" + METHOD + "    def save(self): pass\n"
    text, kept, total = unmoved(tmp_path, *transfer(cls, cls))
    assert text.count("Moved unchanged") == 2
    assert kept == 2 < total


def execute(source):
    log = []
    try:
        exec(source, {"log": log})
    except Exception as error:
        return log, type(error)
    return log, None


def test_execution_oracle():
    rng = random.Random(27309)
    pieces = [
        "def f(): log.append('f')",
        "def g(): f()",
        "def h(): log.append('h')",
        "@register\ndef task(): pass",
        "def use(x=limit): pass",
        "f()",
        "g()",
        "limit = 2",
        "f = 1",
        "log.append('run')",
        "class A: key = log.append('a')",
        "class B(A): key = log.append('b')",
        "if True: f = 2",
    ]
    prefix = ["def register(fn): log.append(fn.__name__); return fn"]
    hidden = different = 0
    for _ in range(1500):
        old = rng.sample(pieces, rng.randint(2, 7))
        new = rng.sample(old, len(old))
        if new == old:
            new.reverse()
        a, b = [("\n".join(prefix + parts) + "\n").splitlines() for parts in (old, new)]
        raw = (
            "diff --git a/a b/a\n"
            + "\n".join(difflib.unified_diff(a, b, "a", "a", n=5, lineterm=""))
            + "\n"
        )
        _, kept = synthetic(raw, {"a": a}, {"a": b})
        before, after = execute("\n".join(a)), execute("\n".join(b))
        different += before != after
        if not kept:
            hidden += 1
            assert before == after, (a, b)
    assert hidden >= 100 and different >= 100
