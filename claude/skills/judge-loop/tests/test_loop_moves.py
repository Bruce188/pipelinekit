"""Execution and scope checks for Python moves."""

import ast
import difflib
import random
import re
import subprocess
import textwrap
import types

import pytest
from loop_fixtures import loop
from test_loop_hunks import changed, commit_pairs, headers_hold, synthetic, unmoved

LOAD = "def load(): return 1\n"
METHOD = "    def load(self): return 1\n"
FUTURE = "from __future__ import annotations\n"


def swap(a, b, prefix=""):
    return {"a.py": prefix + a + b}, {"a.py": prefix + b + a}


def transfer(a, b):
    return {"a.py": a}, {"b.py": b}


INNER = "def outer():\n    def inner(x: Missing): pass\n"
SAVE = "def save(): pass\n"
PAIR = LOAD + SAVE
CLASS = "class C:\n"
CONTINUATION = "x = 1 \\\n"


ERROR = "class Broken(ValueError): pass\n"
SAFE_TAILS = [
    "__all__ = ['load']\n",
    "__version__ = __author__ = '1'\n",
    "M: Missing = 5\n",
    ERROR,
    "class Broken(KeyError):\n    'doc'\n    code: int = 1\n    def f(self): pass\n",
]
UNSAFE_TAILS = [
    "__name__ = 'x'\n",
    "__all__ = names()\n",
    "__all__ += ['load']\n",
    "M: int = five()\n",
    "M: int\n",
    "__name__: str = 'x'\n",
    "obj.M: int = 5\n",
    "class Broken(Base): pass\n",
    "class Broken(object): pass\n",
    "class Broken(errors.ValueError): pass\n",
    "class Broken(ValueError, KeyError): pass\n",
    "class Broken(ValueError, code=1): pass\n",
    "class Broken(metaclass=Meta): pass\n",
    "class Broken(*[ValueError]): pass\n",
    "class Broken(ValueError): x = next_id()\n",
]
REBOUND = [
    "ValueError = Base\n",
    "del ValueError\n",
    "class ValueError: pass\n",
    "def ValueError(): pass\n",
    "def f(ValueError): pass\n",
    "def f(): global ValueError\n",
    "import ValueError\n",
    "import ValueError.sub\n",
    "from errors import ValueError\n",
    "from errors import Base as ValueError\n",
    "builtins.ValueError = Base\n",
    "globals().update(ValueError=Base)\n",
    "globals()['ValueError'] = Base\n",
    "try: pass\nexcept Exception as ValueError: pass\n",
    "match x:\n    case ValueError: pass\n",
    "for ValueError in items: pass\n",
]


def above(a, b, suffix, prefix=""):
    return tuple({"a.py": side["a.py"] + suffix} for side in swap(a, b, prefix))


@pytest.mark.parametrize(
    "old,new",
    [
        swap("def setUpModule(): pass\n", "unittest.main()\n"),
        swap("def deploy(): pass\n", 'getattr(module, "deploy")()\n'),
        above(LOAD, SAVE, "for name in tuple(globals()): print(name)\n"),
        above(METHOD, "    " + SAVE, "for name in vars(C): print(name)\n", CLASS),
        swap("\n" + LOAD, "-1\n# end\n# anchor\n", CONTINUATION),
        swap(LOAD, "print(dir())\n"),
        swap(LOAD, SAVE, "from pkg import *\n"),
        swap(LOAD, SAVE, "a=1\rb=2\n"),
        swap(LOAD, SAVE, "invalid syntax\n"),
        swap("def load(x=set()): pass\n", "set = list\n"),
        transfer(FUTURE + INNER, INNER),
        ({"a.py": FUTURE + INNER + PAIR}, {"a.py": PAIR + INNER}),
        transfer(
            "LIMIT = 5\ndef f(): return LIMIT\n", "LIMIT = 9\ndef f(): return LIMIT\n"
        ),
        transfer(
            "import os\ndef f(): return os.getcwd()\n", "def f(): return os.getcwd()\n"
        ),
        swap("    def __p(self): pass\n", "    _C__p = 5\n", CLASS),
        swap(METHOD, "    " + SAVE, CLASS + "    x = Watch()\n"),
        swap(LOAD, 'if __name__ == "__main__": main()\n'),
        swap(LOAD, "import os\n"),
        swap(LOAD, 'X = re.compile("...")\nY = 1\n'),
        swap(LOAD, "@wrap\n" + SAVE),
        swap(LOAD, "class C(Base): pass\n"),
        swap(LOAD, '__name__ = "x"\n'),
        swap(LOAD, "X: int = 1\n"),
        transfer(LOAD, LOAD),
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
        *(swap(LOAD, tail, FUTURE) for tail in UNSAFE_TAILS),
        swap(METHOD, "    __all__ = ['load']\n", CLASS),
        swap(LOAD, "M: int = 5\n", FUTURE + "__annotations__ = Watch()\n"),
        *(swap(LOAD, ERROR, use) for use in REBOUND),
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
        swap(LOAD, SAVE + "A = B = (1, 2)\nclass Other:\n" + METHOD),
        swap(LOAD, SAVE + "X = 1\nclass C: pass\n", "run()\n"),
        swap(METHOD, "    def save(self): pass\n", CLASS),
        swap("def f(n: Foo): pass\n", PAIR, FUTURE),
        swap(
            "        def __init__(self): pass\n",
            "        X = 1\n        pass\n",
            CLASS + '    "doc"\n    class Inner:\n',
        ),
        swap("async def f(n=(1,2), *, k=None): pass\n", PAIR),
        *(swap(LOAD, tail, FUTURE) for tail in SAFE_TAILS),
        swap(METHOD, "    M: Missing = 5\n", FUTURE + CLASS),
        swap(METHOD, "    " + SAVE, "class Broken(ValueError):\n"),
        swap(LOAD, ERROR, "def f():\n    'ValueError is raised.'\n"),
        swap(LOAD, ERROR, "try: run()\nexcept ValueError: raise ValueError(1)\n"),
    ],
)
def test_plain_moves(tmp_path, old, new):
    text, kept, total = unmoved(tmp_path, old, new)
    assert "Moved unchanged" in text
    assert kept == 0 < total


def test_class_transfer(tmp_path):
    cls = "class C:\n" + METHOD + "    def save(self): pass\n"
    text, kept, total = unmoved(tmp_path, *transfer(cls, cls))
    assert "Moved unchanged" not in text
    assert kept == total > 0


def test_verify_rejects_cross_file_note():
    a, b = b"diff --git a/a.py b/a.py\n", b"diff --git a/b.py b/b.py\n"
    data = LOAD.encode()
    raw = a + b"@@ -1 +0,0 @@\n-" + data + b + b"@@ -0,0 +1 @@\n+" + data
    patch = a + b"# Moved unchanged, not shown: a.py:1-1 -> b.py:1-1\n" + b
    blobs = [(("a.py", data), ("a.py", b"")), (("b.py", b""), ("b.py", data))]
    with pytest.raises(ValueError):
        loop.verify(raw, patch, [((0, 1, 1), (1, 1, 1))], blobs)


def call_by_name(namespace):
    namespace["f"]()


def execute(source):
    log = []

    class Watch:
        def __set_name__(self, owner, name):
            log.append(tuple(vars(owner)))

    def register(fn):
        log.append(fn.__name__)
        return fn

    ns = dict(
        __name__="__main__", log=log, call=call_by_name, Watch=Watch, register=register
    )
    exception = None
    try:
        exec(compile(source, "case.py", "exec", dont_inherit=True), ns)
    except Exception as error:
        exception = type(error)

    def snapshot(scope):
        values = {}
        for name, value in scope.items():
            if scope is not ns and name in ("__firstlineno__", "__static_attributes__"):
                continue
            if isinstance(value, types.FunctionType):
                values[name] = (
                    type(value),
                    value.__module__,
                    value.__defaults__,
                    value.__kwdefaults__,
                )
            elif isinstance(value, (int, str, tuple)):
                values[name] = value
        return values

    return log, exception, snapshot(ns), snapshot(vars(ns["C"])) if "C" in ns else {}


def generated_move(rng):
    method = rng.choice([False, True])
    pieces = [
        "def g(): log.append('g')",
        "limit = 2",
        "pass",
        "def h(): pass",
        "A = B = (1, 2)",
        "class Other: pass",
        "flag = True",
        "def work(): f()",
        "def run(): pass",
        "log.append(tuple(globals()))",
        "log.append(tuple(vars()))",
        "log.append(dir())",
        "call(locals())",
        "f()",
        "del f",
        "try: f()\nexcept NameError: log.append('missing')",
        "@register\ndef task(): pass",
        "set = list",
        "__name__ = 'other'",
        "__builtins__ = {}",
        "if __name__ == '__main__': f()",
        "import os as f",
        "if True: f = 2",
    ]
    if method:
        pieces += ["log.append(tuple(locals()))", "x = Watch()", "_C__p = 5"]
    name = "__p" if method and rng.randrange(6) == 0 else "f"
    default = rng.choice(["", "", "x=1", "x=set()"])
    moved = f"def {name}({default}): log.append('{name}')"
    parts = rng.sample(pieces, rng.randint(1, 6))
    if not method and rng.randrange(12) == 0:
        parts = [CONTINUATION.rstrip("\n"), "-1\n# end", *parts]
        moved = "\n" + moved
        positions = [1, rng.randint(2, len(parts))]
        rng.shuffle(positions)
    else:
        # Keep the diff aligned to the single moved line even for adjacent swaps.
        parts = [f"{part}\n# {i}" for i, part in enumerate(parts)]
        positions = rng.sample(range(len(parts) + 1), 2)
    inspect = method and rng.randrange(4) == 0
    for pos in positions:
        body = "\n".join([*parts[:pos], moved, *parts[pos:]]) + "\n"
        if method:
            body = CLASS + textwrap.indent(body, "    ")
            if inspect:
                body += "log.append(tuple(vars(C)))\n"
        yield body


def test_execution_oracle():
    rng = random.Random(27309)
    hidden = different = parsed = 0
    for _ in range(4000):
        old, new = generated_move(rng)
        try:
            ast.parse(old)
            ast.parse(new)
        except SyntaxError:
            continue
        parsed += 1
        a, b = old.splitlines(), new.splitlines()
        raw = (
            "diff --git a/a b/a\n"
            + "\n".join(difflib.unified_diff(a, b, "a", "a", n=5, lineterm=""))
            + "\n"
        )
        patch, kept = synthetic(raw, {"a": a}, {"a": b})
        hidden += kept == 0
        if execute(old) != execute(new):
            different += 1
            assert changed(patch) == changed(raw), (old, new, patch)
    assert parsed >= 3000 and hidden >= 200 and different >= 400, (
        parsed,
        hidden,
        different,
    )


SHORT = "def load(): pass\n"
CONSTANTS = "b = 2\nc = 3\nd = 4\n"
MORE = CONSTANTS + "k = 5\nm = 6\n"
JOINS = ["def g(): pass;", "if x: a = 1;", "class C: a = 1;", "x = y,"]
F1 = "def f1():\n    v = 10\n    v = 11\n    return v\n"
F0 = "def f0():\n    v = 0\n    v = 1\n    return v\n"
DECORATED = "@register\ndef f2():\n    return v\n"
GROUP = "class C:\n    x = 0\n    x = 1\n    x = 2\n"
HEADERS = ["# coding: latin-1\n", "#!/usr/bin/python3\n"]


@pytest.mark.parametrize(
    "old,new",
    [
        *(swap("\n" + SHORT, CONSTANTS, start + " \\\n") for start in JOINS),
        swap("\ndef load():\n" + "    pass\n" * 13, MORE * 4, JOINS[0] + " \\\n"),
        (
            {"a.py": F1 + DECORATED + F0 + GROUP},
            {"a.py": DECORATED + F1 + GROUP + F0},
        ),
        *(swap(SHORT, header + "label = 'é'\n") for header in HEADERS),
        ({"a.py": SHORT + MORE}, {"a.py": MORE + "load()\n" + SHORT}),
    ],
)
def test_misleading_patch_stays_whole(tmp_path, old, new):
    text, kept, total = unmoved(tmp_path, old, new)
    assert kept == total > 0
    assert "Moved unchanged" not in text


@pytest.mark.parametrize("fn", [SHORT, "def load():\n" + "    pass\n" * 13])
@pytest.mark.parametrize("both", [True, False])
def test_identical_definitions_match_per_file(tmp_path, fn, both):
    anchor = MORE * 4
    old = {"a.py": fn + anchor, "b.py": "# b\n" + fn + anchor}
    new = {
        "a.py": anchor + fn,
        "b.py": "# b\n" + (anchor + fn if both else fn + anchor + "q = 7\n"),
    }
    text, kept, _ = unmoved(tmp_path, old, new)
    n = fn.count("\n")
    assert f"a.py:1-{n} -> a.py:21-{20 + n}" in text
    if both:
        assert f"b.py:2-{1 + n} -> b.py:22-{21 + n}" in text
    assert text.count("Moved unchanged") == 1 + both
    assert kept == (0 if both else 1)
    assert changed(text) == ([] if both else ["+q = 7"])


@pytest.mark.parametrize("bad", ["x =", "x = " + "+".join(["1"] * 3000)])
def test_parse_failure_is_local(tmp_path, bad):
    old = {"a.py": SHORT + MORE, "b.py": SAVE + MORE}
    new = {"a.py": MORE + SHORT, "b.py": MORE + SAVE + bad + "\n"}
    text, kept, total = unmoved(tmp_path, old, new)
    assert (kept, total) == (3, 5)
    assert "a.py:1-1 -> a.py:6-6" in text
    assert changed(text) == ["-" + SAVE.strip(), "+" + SAVE.strip(), "+" + bad]


def test_rejected_moves_are_local(tmp_path):
    old = {"a.py": SHORT + MORE, "b.py": SAVE + MORE}
    new = {
        "a.py": MORE + "load()\n" + SHORT,
        "b.py": MORE + SAVE,
    }
    text, kept, total = unmoved(tmp_path, old, new)
    assert (kept, total) == (3, 5)
    assert text.count("Moved unchanged") == 1
    assert "b.py:1-1 -> b.py:6-6" in text
    assert changed(text) == ["-def load(): pass", "+load()", "+def load(): pass"]


def apply_shown(old, patch):
    """Apply the rendered hunks using only their old coordinates and context."""
    lines = old.splitlines(keepends=True)
    result = []
    cursor = 0
    for row in patch.splitlines(keepends=True):
        if row.startswith("@@"):
            first, count = map(int, re.match(r"@@ -(\d+),(\d+)", row).groups())
            start = first - bool(count)
            assert cursor <= start
            result.extend(lines[cursor:start])
            cursor = start
        elif row.startswith((" ", "-", "+")) and not row.startswith(("--- ", "+++ ")):
            if row[0] != "+":
                assert lines[cursor] == row[1:]
                cursor += 1
            if row[0] != "-":
                result.append(row[1:])
    return "".join(result + lines[cursor:]).encode()


def patch_case(rng):
    prefix = rng.choice([""] * 5 + [*HEADERS, *(start + " \\\n" for start in JOINS)])
    fixed = [
        "k = 5\nm = 6\nn = 7\n",
        "label = 'é'\n",
        *rng.sample(
            [GROUP, DECORATED, "load()\n", "log.append(tuple(globals()))\n", "pass\n"],
            rng.randrange(4),
        ),
    ]
    rng.shuffle(fixed)
    moving = rng.sample([SHORT, F0, F1], rng.randint(1, 2))
    if prefix in HEADERS:
        fixed.insert(0, prefix)
        prefix = ""
    if prefix:
        moving[0] = "\n" + moving[0]
        fixed.insert(0, CONSTANTS)
    old = fixed.copy()
    new = fixed.copy()
    for i, fn in enumerate(moving):
        if i == 0:
            a, b = 0, rng.randint(1, len(old))
        else:
            a, b = rng.sample(range(1, len(old) + 1), 2)
        old.insert(a, fn)
        new.insert(b, fn)
    if rng.randrange(2):
        new.insert(
            rng.randint(1, len(new)),
            rng.choice(["load()\n", "q = 7\n", "@register\ndef added(): pass\n"]),
        )
    return prefix + "".join(old), prefix + "".join(new)


def function(name, size, last=None, args=""):
    last = last or f"return '{name}'"
    if size == 1:
        return f"def {name}({args}): {last}\n"
    body = "".join(f"    {name}_{i} = {i}\n" for i in range(size - 2))
    return f"def {name}({args}):\n{body}    {last}\n"


def nested(source, method):
    return CLASS + textwrap.indent(source, "    ") if method else source


def check_shown(tmp_path, old, new):
    """The rendered patch applies with Git and gives new, apart from the
    place of the functions it lists."""
    text, kept, total = unmoved(tmp_path, {"a.py": old}, {"a.py": new})
    headers_hold(text)
    listed = [int(n) for n in re.findall(r"^# Moved .*?a.py:(\d+)-", text, re.M)]
    if changed(text):
        for flags in (["--check"], []):
            subprocess.run(
                ["git", "apply", "-p2", *flags],
                input=text.encode(),
                cwd=tmp_path / "old",
                check=True,
            )
    shown = (tmp_path / "old" / "a.py").read_text()
    assert outline(shown) == outline(new)
    names = {
        re.search(r"def (\w+)", "".join(old.splitlines(True)[n - 1 :]))[1]
        for n in listed
    }
    return names, changed(text), kept, total


def outline(source):
    """The program without its functions, and those functions in any order."""
    tree = ast.parse(source)
    found = []

    def strip(node, scope):
        rest = []
        for child in node.body:
            if isinstance(child, ast.FunctionDef):
                found.append((scope, ast.dump(child)))
                continue
            if isinstance(child, ast.ClassDef):
                strip(child, (*scope, child.name))
            rest.append(child)
        node.body = rest

    strip(tree, ())
    return ast.dump(tree), sorted(found)


@pytest.mark.parametrize("method", [False, True])
@pytest.mark.parametrize("gap", ["", "\n\n"])
@pytest.mark.parametrize("size", [1, 6, 14])
def test_edit_before_a_move(tmp_path, size, gap, method):
    ann, edited = function("ann", size), function("ann", size, "return 0")
    bob, cat = function("bob", size), function("cat", size + 1)
    old = nested(gap.join([ann, bob, cat]), method)
    new = nested(gap.join([edited, cat, bob]), method)
    names, rows, kept, total = check_shown(tmp_path, old, new)
    assert names == {"bob"} and kept == 2 < total
    indent = "    " * method
    assert rows == [
        "-" + indent + ann.splitlines()[-1],
        "+" + indent + edited.splitlines()[-1],
    ]


@pytest.mark.parametrize("method", [False, True])
@pytest.mark.parametrize("size", [1, 6, 14])
@pytest.mark.parametrize("last", [None, "return x"])
@pytest.mark.parametrize("edit", ["ann", "cat", "def"])
def test_edit_beside_a_move(tmp_path, size, method, last, edit):
    def build(name, extra=0, **changes):
        return function(name, size + extra, **{"last": last, **changes})

    ann, bob, cat = build("ann"), build("bob"), build("cat", 4)
    changes = {"args": "y"} if edit == "def" else {"last": "return 0"}
    if edit == "ann":
        old, new = ann + bob + cat, build("ann", **changes) + cat + bob
    else:
        old, new = bob + cat, build("cat", 4, **changes) + bob
    names, rows, kept, total = check_shown(
        tmp_path, nested(old, method), nested(new, method)
    )
    assert names == {"bob"} and kept < total
    assert not any("bob" in row for row in rows)
    row = "def cat(y)" if edit == "def" else "return 0"
    assert sum(row in line for line in rows) == 1


@pytest.mark.parametrize("size", [1, 6, 14])
def test_edited_def_line_of_a_short_neighbour(tmp_path, size):
    bob = function("bob", size + 3)
    old, new = bob + function("cat", size), function("cat", size, args="y") + bob
    names, rows, kept, total = check_shown(tmp_path, old, new)
    assert names == set() and kept == total
    assert not any("bob" in row for row in rows)


@pytest.mark.parametrize("size", [1, 6, 14])
@pytest.mark.parametrize("header", ["class C:\n", "class C(ValueError):\n"])
def test_class_moved_beside_a_function(tmp_path, size, header):
    anchor = "".join(f"k{i} = {i}\n" for i in range(size * 4))
    methods = function("load", size) + function("save", size)
    cls = header + textwrap.indent(methods, "    ")
    bob = function("bob", size)
    names, rows, kept, _ = check_shown(tmp_path, bob + cls + anchor, anchor + cls + bob)
    assert names == {"bob"} and kept == 2 * cls.count("\n")
    assert not any("bob" in row for row in rows)


def test_split_that_shows_more_than_the_diff_stays(tmp_path):
    body = "".join(f"    step({i})\n" for i in range(5))
    bob, cat = "def bob():\n" + body, "def cat():\n" + body
    names, rows, kept, total = check_shown(
        tmp_path, bob + cat, cat.replace("()", "(y)", 1) + bob
    )
    assert names == set() and kept == total == len(rows) == 4


SPLIT_OLD = "def bob():\n    b()\n    return x\ndef cat():\n    c()\n    return x\n"
SPLIT_RAW = """\
diff --git a/a.py b/a.py
@@ -1,6 +1,6 @@
-def bob():
-    b()
+def cat():
+    d()
     return x
-def cat():
-    c()
+def bob():
+    b()
     return x
"""
SPLIT_NOTE = "# Moved unchanged, not shown: a.py:1-3 -> a.py:4-6\n"
SPLIT_SHOWN = """\
diff --git a/a.py b/a.py
@@ -1,6 +1,6 @@
 def bob():
     b()
     return x
-def cat():
-    c()
-    return x
+def cat():
+    d()
+    return x
"""


@pytest.mark.parametrize(
    "find,put",
    [
        ("", ""),
        ("-    return x\n+def", "     return x\n+def"),
        ("+    return x", "+    return y"),
        ("     return x\n-", "-    return x\n-"),
        ("+    d()\n+    return x\n", "+    return x\n+    d()\n"),
        ("     b()\n", "-    b()\n+    b()\n"),
    ],
)
def test_verify_takes_only_split_context(find, put):
    old = SPLIT_OLD.encode()
    new = b"def cat():\n    d()\n    return x\n" + old[: old.index(b"def cat")]
    moves = [((0, 1, 3), (0, 4, 6))]
    blobs = [(("a.py", old), ("a.py", new))]
    patch = SPLIT_SHOWN.replace(find, put)
    # Recount, so that only the rows themselves can be refused.
    rows = patch.splitlines()[2:]
    count = [sum(row[0] in " " + sign for row in rows) for sign in "-+"]
    patch = patch.replace("-1,6 +1,6", "-1,{} +1,{}".format(*count))
    data = (SPLIT_NOTE + patch).encode()
    if not find:
        loop.verify(SPLIT_RAW.encode(), data, moves, blobs)
        return
    assert patch != SPLIT_SHOWN
    with pytest.raises(ValueError):
        loop.verify(SPLIT_RAW.encode(), data, moves, blobs)


def edited_case(rng):
    """Functions, classes and tail statements in a new order, with one edit."""
    shared = rng.choice([None, None, "return x"])
    size = rng.choice([1, 2, 6, 14])

    def build(name, **changes):
        return function(name, sizes[name], **{"last": shared, **changes})

    names = ["ann", "bob", "cat", "dan"][: rng.randint(2, 4)]
    sizes = {name: max(1, size + rng.randint(-2, 4)) for name in names}
    pieces = [(build(name), build(name)) for name in names]
    for _ in range(rng.randrange(3)):
        i = rng.randrange(len(names))
        changes = rng.choice([{"last": "return 0"}, {"args": "y=1"}])
        pieces[i] = pieces[i][0], build(names[i], **changes)
    method = rng.randrange(4) == 0
    prefix = rng.choice(["", FUTURE]) + PRELUDE
    if method:
        pieces += [(row, row) for row in rng.sample(CLASS_TAILS, rng.randrange(3))]
    else:
        prefix += rng.choice(["", "", "", *SPIES])
        if rng.randrange(3) == 0:
            base = rng.choice(["", "", "(ValueError)", "(Hook)"])
            methods = function("load", size, shared) + function("save", size, shared)
            cls = f"class C{base}:\n" + textwrap.indent(methods, "    ")
            pieces.append((cls, cls))
        tails = SAFE if rng.randrange(3) else SAFE + UNSAFE
        pieces += [(row, row) for row in rng.sample(tails, rng.randrange(4))]
    rng.shuffle(pieces)
    after = pieces.copy()
    for _ in range(rng.randint(1, 2)):
        after.insert(rng.randrange(len(after)), after.pop(rng.randrange(len(after))))
    gap = rng.choice(["", "\n", "\n\n"])
    old = gap.join(piece[0] for piece in pieces)
    new = gap.join(piece[1] for piece in after)
    return prefix + nested(old, method), prefix + nested(new, method)


PRELUDE = """\
class Hook:
    def __init_subclass__(cls, **options): log.append(tuple(globals()))
class Spy(dict):
    def __setitem__(self, key, value): log.append(tuple(globals()))
"""
SPIES = ["ValueError = Hook\n", "__annotations__ = Spy()\n"]
SAFE = [
    "__all__ = ['ann']\n",
    "__version__ = '1'\n",
    "M: int = 5\n",
    "LIMIT = 3\n",
    "class Broken(ValueError): pass\n",
    "class Wrong(KeyError):\n    code: int = 1\n",
]
UNSAFE = [
    "__name__ = 'other'\n",
    "N: log.append(tuple(globals())) = 5\n",
    "class Child(Hook): pass\n",
    "class Child(Hook, code=1): pass\n",
    "log.append(tuple(globals()))\n",
]
CLASS_TAILS = ["M: int = 5\n", "K = 1\n", "w = Watch()\n", "log.append(dir())\n"]


def test_edited_moves_oracle(sb):
    """Real Git diffs: what the patch shows is the program that was written."""
    rng = random.Random(27311)
    cases = [edited_case(rng) for _ in range(2500)]
    cases = [(old, new) for old, new in cases if old != new]
    commit_pairs(
        [
            tuple({"a.py": [(None, side.splitlines())]} for side in pair)
            for pair in cases
        ]
    )
    log = sb.git("log", "--reverse", "--format=%x00", "-p", "-U5", "cases")
    # The commits alternate: the old file of a case, then its new file.
    raws = [part.lstrip("\n") for part in log.split("\0")[1:]][1::2]
    hidden = different = 0
    for (old, new), raw in zip(cases, raws, strict=True):
        blobs = [(("a.py", old.encode()), ("a.py", new.encode()))]
        body, kept, total, moves = loop.unmoved(raw.encode(), blobs)
        loop.verify(raw.encode(), body, moves, blobs)
        assert total == len(changed(raw))
        if not moves:
            assert kept == total and changed(body.decode()) == changed(raw)
            continue
        assert kept < total
        hidden += 1
        shown = apply_shown(old, body.decode()).decode()
        different += (outline(shown), execute(shown)) != (outline(new), execute(new))
    assert hidden >= 550 and different == 0, (hidden, different)


def test_judges_file_oracle():
    rng = random.Random(27310)
    hidden = different = 0
    for _ in range(2500):
        old, new = patch_case(rng)
        a, b = old.splitlines(), new.splitlines()
        raw = (
            "diff --git a/a b/a\n"
            + "\n".join(difflib.unified_diff(a, b, "a", "a", n=5, lineterm=""))
            + "\n"
        )
        patch, _ = synthetic(raw, {"a": a}, {"a": b})
        if "Moved unchanged" in patch:
            hidden += 1
            shown = apply_shown(old, patch)
            actual = new.encode()
            different += (execute(shown), shown.startswith(b"#!")) != (
                execute(actual),
                actual.startswith(b"#!"),
            )
    assert hidden >= 200 and different == 0, (hidden, different)
