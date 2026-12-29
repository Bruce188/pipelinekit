"""The move filter on Python files without a newline at the end."""

from __future__ import annotations

import random
import re
import subprocess

import pytest
from loop_fixtures import loop
from test_loop_hunks import changed, headers_hold
from test_loop_moves import edited_case, execute, function, nested, outline

LOAD = "def load():\n    return 1\n"
ROWS = "A = 1\nB = 2\nC = 3\nD = 4\n"
CUTS = [(False, False), (True, False), (False, True), (True, True)]
OPEN = "\\ No newline at end of file"


def cut(source, open_end):
    return source.removesuffix("\n") if open_end else source


def git_diff(folder, old, new):
    folder.mkdir(exist_ok=True)
    (folder / "old").write_bytes(old)
    (folder / "new").write_bytes(new)
    proc = subprocess.run(
        ["git", "diff", "--no-index", "-U5", "old", "new"],
        cwd=folder,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 1, proc.stderr
    return proc.stdout


def rebuilt(folder, old, new):
    """Git applies the patch to old. Returns the patch, the listed functions
    and the counts."""
    raw = git_diff(folder, old, new)
    blobs = [(("a.py", old), ("a.py", new))]
    body, kept, total, moves = loop.unmoved(raw, blobs)
    loop.verify(raw, body, moves, blobs)
    text = body.decode()
    headers_hold(text)
    shown = old
    if changed(text):
        for flags in (["--check"], []):
            subprocess.run(
                ["git", "apply", *flags],
                input=re.sub(rb"(?m)^(--- a|\+\+\+ b)/.*", rb"\1/old", body).replace(
                    b"a/old b/new", b"a/old b/old"
                ),
                cwd=folder,
                check=True,
            )
        shown = (folder / "old").read_bytes()
    # The patch and its note give the end of the new file.
    ends = re.findall(
        r"^# (No n|N)ewline at the end of the new file: a.py$", text, re.M
    )
    wrong = moves and shown.endswith(b"\n") != new.endswith(b"\n")
    assert ends == ([("N" if new.endswith(b"\n") else "No n")] if wrong else [])
    # A listed range can start with blank lines.
    lines = old.decode().splitlines(keepends=True)
    names = {
        re.search(r"def (\w+)", "".join(lines[a[1] - 1 : a[2]]))[1] for a, _ in moves
    }
    return text, names, kept, total, shown


def check(tmp_path, old, new, ends):
    old, new = (cut(side, end) for side, end in zip((old, new), ends, strict=True))
    text, names, kept, total, shown = rebuilt(tmp_path, old.encode(), new.encode())
    assert outline(shown.decode()) == outline(new)
    return text, names, kept, total


@pytest.mark.parametrize("ends", CUTS)
def test_function_moved_past_statements(tmp_path, ends):
    text, names, kept, total = check(
        tmp_path, LOAD + "\n" + ROWS, ROWS + "\n" + LOAD, ends
    )
    assert names == {"load"} and kept < total
    assert "load" not in "".join(changed(text)) and "return" not in "".join(
        changed(text)
    )
    assert ("-D = 4\n" + OPEN + "\n+D = 4\n" in text) == ends[0]


@pytest.mark.parametrize("ends", CUTS)
def test_function_moved_before_statements(tmp_path, ends):
    text, names, *_ = check(tmp_path, ROWS + "\n" + LOAD, LOAD + "\n" + ROWS, ends)
    assert names == {"load"}
    assert not any("load" in row or "return" in row for row in changed(text))


@pytest.mark.parametrize("gap", ["", "\n\n"])
@pytest.mark.parametrize("size", [1, 2, 6, 14])
@pytest.mark.parametrize("method", [False, True])
@pytest.mark.parametrize("ends", CUTS)
def test_last_functions_swap(tmp_path, ends, method, size, gap):
    ann, bob, cat = (function(name, size) for name in ("ann", "bob", "cat"))
    old, new = gap.join([ann, bob, cat]), gap.join([ann, cat, bob])
    text, names, *_ = check(tmp_path, nested(old, method), nested(new, method), ends)
    # Git takes either of the two as the one that moved.
    assert names & {"bob", "cat"} and "ann" not in names
    rows = changed(text)
    for name in names:
        assert not any(name in row for row in rows)
    # Of the other one, no more than its last line is shown.
    assert len(rows) <= 2 + 2 * len(gap)


@pytest.mark.parametrize("gap", ["", "\n\n"])
@pytest.mark.parametrize("size", [1, 2, 6, 14])
@pytest.mark.parametrize("ends", CUTS)
def test_class_and_functions_change_places(tmp_path, ends, size, gap):
    methods = function("load", 6) + function("save", 6)
    cls = nested(methods, True).replace("class C:", "class K:")
    ann, bob = function("ann", size), function("bob", size)
    old, new = gap.join([cls, bob, ann]), gap.join([ann, bob, cls])
    text, names, *_ = check(tmp_path, old, new, ends)
    # A function longer than the class can be the part that stays in place.
    assert names == {"ann", "bob"} or (size == 14 and len(names) == 1)
    assert not any("ann" in row or "bob" in row for row in changed(text))


def ones(names, size=3):
    """Functions that all end in the same row."""
    return "".join(function(name, size, "return 1") for name in names.split())


@pytest.mark.parametrize("method", [False, True])
@pytest.mark.parametrize("size", [3, 30])
@pytest.mark.parametrize(
    "old,new,ends,listed,shown",
    [
        *(
            ("ann dan joe", "joe dan", ends, "joe", "ann")
            for ends in [(False, False), (True, True)]
        ),
        ("joe dan", "ann dan joe", (False, False), "joe", "ann"),
        ("eve bob kim", "bob kim eve ann", (True, True), "eve", "ann"),
    ],
)
def test_move_beside_an_added_or_deleted_function(
    tmp_path, old, new, ends, listed, shown, size, method
):
    """Git matches the last row of the moved function with that of the other."""
    old, new = (nested(ones(side, size), method) for side in (old, new))
    text, names, kept, total = check(tmp_path, old, new, ends)
    assert listed in names and shown not in names
    assert kept == size < total
    # Only the added or deleted function is shown, and all of it. Git may start
    # with the equal last row of the function above.
    rows = changed(text)
    assert len({row[0] for row in rows}) == 1
    want = nested(ones(shown, size), method).splitlines()[method:]
    assert sorted(row[1:] for row in rows) == sorted(want)


WRAPPED = "@register\n" + ones("ann")


@pytest.mark.parametrize(
    "old,new",
    [
        # Decorated in the only version that has it.
        (WRAPPED + ones("dan joe"), ones("joe dan")),
        # Plain in one version, another kind of name in the other one.
        (ones("ann dan joe"), "ann = 1\n" + ones("joe dan")),
        (ones("ann dan joe"), "class ann: pass\n" + ones("joe dan")),
        (ones("ann dan joe"), "if x:\n    def ann(): pass\n" + ones("joe dan")),
        # The same for a method of a class in another block.
        (
            nested(ones("ann dan"), True) + ones("joe eve"),
            "if x:\n    class C:\n        def ann(): pass\n" + ones("eve joe"),
        ),
    ],
)
def test_a_row_shared_with_another_kind_of_function_is_refused(tmp_path, old, new):
    text, names, kept, total = check(tmp_path, old, new, (False, False))
    assert names == set() and kept == total


def test_a_function_added_after_the_old_end_does_not_hide_a_move(tmp_path):
    """The long last function stays in place; only its end changed."""
    old = ones("joe") + ones("ola", 30)
    new = ones("ola", 30) + ones("sam joe")
    text, names, kept, total = check(tmp_path, old, new, (True, True))
    assert names == {"joe"} and kept < total
    assert not any("joe" in row or "ola" in row for row in changed(text))


def test_a_refused_row_costs_only_its_own_function(tmp_path):
    lea, sam = function("lea", 6), function("sam", 8)
    old = WRAPPED + ones("dan joe") + ROWS * 4 + lea + sam
    new = ones("joe dan") + ROWS * 4 + sam + lea
    text, names, kept, total = check(tmp_path, old, new, (False, False))
    assert names == {"lea"} and kept == total - 12
    assert sum("def joe" in row for row in changed(text)) == 2


@pytest.mark.parametrize("ends", CUTS[1:])
@pytest.mark.parametrize("size", [1, 2, 6])
def test_an_end_in_place_is_no_move(tmp_path, size, ends):
    """Only the last newline changed, or a statement came after it."""
    fn = function("ann", size)
    for i, tail in enumerate(["", "k = 5\n"] if ends == (True, False) else [""]):
        old, new = ROWS + fn, ROWS + fn + tail
        if cut(old, ends[0]) == cut(new, ends[1]):
            continue
        text, names, kept, total = check(tmp_path / str(i), old, new, ends)
        assert names == set() and kept == total and OPEN in text


@pytest.mark.parametrize("ends", CUTS[1:])
@pytest.mark.parametrize("put", ["return 1 ", "return 1\t", "return 1\r", "return 1\f"])
def test_other_bytes_at_the_end_are_shown(tmp_path, put, ends):
    old, new = LOAD + ROWS, ROWS + LOAD
    for i, (a, b) in enumerate(
        [(old, new.replace("return 1", put)), (new.replace("return 1", put), old)]
    ):
        a, b = (cut(side, end) for side, end in zip((a, b), ends, strict=True))
        _, names, kept, total, _ = rebuilt(tmp_path / str(i), a.encode(), b.encode())
        assert names == set() and kept == total


def test_a_line_is_never_joined_to_the_old_end(tmp_path):
    """The rows after a listed method at the old end belong to another scope."""
    old = nested(LOAD + function("save", 1), True)
    new = nested(function("save", 1) + LOAD, True) + "# end\nk = 5\n"
    text, names, kept, total = check(tmp_path, old, new, (True, False))
    assert "+# end\n" in text
    if names:
        assert "+k = 5" in changed(text)


NOTE = b"# Newline at the end of the new file: a.py\n"


@pytest.mark.parametrize(
    "find,put",
    [
        (b"", b""),
        (NOTE, b""),
        (NOTE, NOTE.replace(b"Newline", b"No newline")),
        (NOTE, NOTE.replace(b"a.py", b"b.py")),
    ],
)
def test_verify_wants_the_changed_end(tmp_path, find, put):
    old, new = (ROWS + LOAD).removesuffix("\n").encode(), (LOAD + ROWS).encode()
    raw, blobs = git_diff(tmp_path, old, new), [(("a.py", old), ("a.py", new))]
    body, _, _, moves = loop.unmoved(raw, blobs)
    assert moves and body.count(NOTE) == 1
    data = body.replace(find, put) if find else body
    if not find:
        loop.verify(raw, data, moves, blobs)
        return
    with pytest.raises(ValueError):
        loop.verify(raw, data, moves, blobs)


def test_verify_takes_no_other_line_end(tmp_path):
    """Two functions that differ in more than the last newline are no pair."""
    old = (LOAD + ROWS).encode()
    for i, end in enumerate([b" ", b"\r", b"\f", b"  \n"]):
        new = (ROWS + LOAD).removesuffix("\n").encode() + end
        raw, blobs = (
            git_diff(tmp_path / str(i), old, new),
            [(("a.py", old), ("a.py", new))],
        )
        with pytest.raises(ValueError):
            loop.verify(raw, raw, [((0, 1, 2), (0, 5, 6))], blobs)


def commit_blobs(pairs):
    """Commit the files as they are, also without a last newline."""
    stream = bytearray()
    for blob in (blob for pair in pairs for blob in pair):
        stream += (
            b"commit refs/heads/ends\ncommitter Test <test@example.com> 1000000000 "
            b"+0000\ndata 4\ncase\ndeleteall\nM 100644 inline a.py\ndata %d\n"
            % len(blob)
        )
        stream += blob + b"\n\n"
    subprocess.run(["git", "fast-import", "--quiet"], input=stream, check=True)


def apply_bytes(old, patch):
    """Apply the shown rows by their old coordinates and context."""
    lines, rows = old.splitlines(keepends=True), patch.splitlines(keepends=True)
    result, cursor, inside = [], 0, False
    for j, row in enumerate(rows):
        if row.startswith("@@"):
            first, count = map(int, re.match(r"@@ -(\d+),(\d+)", row).groups())
            start, inside = first - bool(count), True
            result += lines[cursor:start]
            cursor = start
        elif inside and row[0] in " +-":
            text = row[1:]
            if rows[j + 1 : j + 2] and rows[j + 1].startswith("\\"):
                text = text.removesuffix("\n")
            if row[0] != "+":
                assert lines[cursor] == text
                cursor += 1
            if row[0] != "-":
                result.append(text)
    result += lines[cursor:]
    assert all(line.endswith("\n") for line in result[:-1])
    return "".join(result)


@pytest.mark.parametrize("ends", CUTS[1:])
def test_random_files_without_a_last_newline(sb, ends):
    """What the patch shows is the program that was written."""
    rng = random.Random(561)
    pairs = []
    while len(pairs) < 1200:
        old, new = (cut(s, end) for s, end in zip(edited_case(rng), ends, strict=True))
        if old != new:
            pairs.append((old, new))
    commit_blobs([(old.encode(), new.encode()) for old, new in pairs])
    log = sb.git("log", "--reverse", "--format=%x00", "-p", "-U5", "ends")
    raws = [part.lstrip("\n") for part in log.split("\0")[1:]][1::2]
    hidden = different = 0
    for (old, new), raw in zip(pairs, raws, strict=True):
        blobs = [(("a.py", old.encode()), ("a.py", new.encode()))]
        body, kept, total, moves = loop.unmoved(raw.encode(), blobs)
        loop.verify(raw.encode(), body, moves, blobs)
        text = body.decode()
        if not moves:
            assert kept == total and text.rstrip() == raw.rstrip()
            continue
        hidden += 1
        shown = apply_bytes(old, text)
        different += (outline(shown), execute(shown)) != (outline(new), execute(new))
        note = f"# {'N' if new.endswith(chr(10)) else 'No n'}ewline at the end"
        assert (note in text) == (shown.endswith("\n") != new.endswith("\n"))
    assert hidden >= 300 and different == 0, (hidden, different)
