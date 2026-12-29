"""Filter exact, contiguous moves from hunks.patch, preserving line endings."""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from io import BytesIO

from loop_text import MAX_PATH_SHOWN, clean

PARTIAL = b"# Moved lines were left out of this partial file change."
CONTEXT = 5
HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)")


class Hunk:
    """One hunk: its start lines, the text after its header, its lines."""

    def __init__(self, old, new, section):
        self.old, self.new, self.section = old, new, section
        self.lines: list[bytes] = []
        self.moved: list[bool] = []


def parse(patch):
    """[(header lines, [Hunk])] of a git diff. A hunk takes as many lines as its
    header counts, so a removed line that starts with "--" stays a line."""
    files = []
    lines = patch.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        hit = HUNK.match(line) if files else None
        if line.startswith(b"diff --git ") or not files:
            files.append(([line], []))
            continue
        if not hit:
            files[-1][0].append(line)
            continue
        old_left = int(hit[2]) if hit[2] is not None else 1
        new_left = int(hit[4]) if hit[4] is not None else 1
        # An empty range names the preceding line. Track the next line
        # internally so chunks converts back to patch coordinates only once.
        old = int(hit[1]) + (old_left == 0)
        new = int(hit[3]) + (new_left == 0)
        hunk = Hunk(old, new, hit[5])
        while i < len(lines) and (old_left > 0 or new_left > 0):
            body = lines[i]
            tag = body[:1]
            if tag == b"-":
                old_left -= 1
            elif tag == b"+":
                new_left -= 1
            elif tag != b"\\":
                old_left -= 1
                new_left -= 1
            hunk.lines.append(body)
            i += 1
        while i < len(lines) and lines[i].startswith(b"\\"):
            hunk.lines.append(lines[i])
            i += 1
        hunk.moved = [False] * len(hunk.lines)
        files[-1][1].append(hunk)
    return files


def python_definitions(nodes, scope=()):
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = (node.decorator_list or [node])[0]
            name = (*scope, node.name)
            yield name, first.lineno, node.end_lineno
            if isinstance(node, ast.ClassDef):
                yield from python_definitions(node.body, name)


IDENT = r"[a-zA-Z_$][\w$]*"
PARAMS = r"(?:<[^{};]+>\s*)?\([^;{}]*\)\s*(?::\s*[^;{}=]+)?"
OPEN = re.compile(
    rf"""
    (?:export\s+(?:default\s+)?)?
    (?:
        (?:abstract\s+)?class\s+(?P<cls>{IDENT})(?:[<\s][^;{{}}]*)?
      | (?:async\s+)?function(?:\s*\*\s*|\s+)(?P<fn>{IDENT})\s*{PARAMS}
      | (?:const|let|var)\s+(?P<var>{IDENT})\s*(?::[^={{}}]+)?=\s*(?:async\s+)?
        (?:function(?:\s+{IDENT})?\s*{PARAMS}|(?:{PARAMS}|{IDENT})\s*=>)
    )\s*\{{
    """.encode(),
    re.VERBOSE,
)
METHOD = re.compile(
    (
        r"(?:(?:public|private|protected|static|override|async|get|set)\s+)*"
        rf"\*?(?P<method>#?{IDENT})\s*{PARAMS}\s*\{{"
    ).encode()
)


def js_definitions(lines):
    """Only recognize single-line openers with a matching indented body."""
    rows = [line.rstrip() for line in lines]
    indents = [len(row) - len(row.lstrip()) for row in rows]

    def scan(start, stop, indent, scope):
        i = start
        while i < stop:
            row = rows[i].lstrip()
            pattern = METHOD if scope else OPEN
            if indents[i] != indent or not (hit := pattern.fullmatch(row)):
                i += 1
                continue
            end = i + 1
            while end < stop and (not rows[end] or indents[end] > indent):
                end += 1
            if (
                end == stop
                or indents[end] != indent
                or not rows[end].lstrip().startswith(b"}")
            ):
                i += 1
                continue
            first = i
            while (
                first > start
                and indents[first - 1] == indent
                and rows[first - 1].lstrip().startswith(b"@")
            ):
                first -= 1
            name = (*scope, hit[hit.lastgroup])
            yield name, first + 1, end + 1
            if hit.lastgroup == "cls":
                level = min(
                    (indents[k] for k in range(i + 1, end) if rows[k]),
                    default=indent + 1,
                )
                yield from scan(i + 1, end, level, name)
            i = end + 1

    yield from scan(0, len(rows), 0, ())


def definitions(path, lines):
    if path.endswith((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")):
        return js_definitions(lines)
    if path.endswith(".py"):
        return python_definitions(ast.parse(b"".join(lines)).body)
    return ()


class Source:
    """Full file with one-based coordinates into the original patch."""

    def __init__(self, path, blob, hunks, side):
        self.lines = [b"", *BytesIO(blob)]
        self.changes = {}
        for hunk in hunks:
            number = (hunk.old, hunk.new)[side]
            for j, row in enumerate(hunk.lines):
                if row.startswith((b"-", b"+")[side]):
                    self.changes[number] = hunk, j
                    number += 1
                elif row.startswith(b" "):
                    number += 1
        self.used = set()
        self.defs = list(definitions(path, self.lines[1:]))

    def mark(self, number):
        self.used.add(number)
        if number in self.changes:
            hunk, j = self.changes[number]
            hunk.moved[j] = True


def mark_moved(files, blobs):
    """Match unique qualified names and exact bytes, outer classes first."""
    sources = {}
    groups = defaultdict(lambda: ([], []))
    invalid = set()
    for i, ((_, hunks), pair) in enumerate(zip(files, blobs, strict=True)):
        for side, (path, blob) in enumerate(pair):
            try:
                source = Source(path, blob, hunks, side)
            except (SyntaxError, ValueError, UnicodeError):
                invalid.add(i)
                continue
            sources[i, side] = source
            counts = Counter(name for name, _, _ in source.defs)
            for name, lo, hi in source.defs:
                key = name, b"".join(source.lines[lo : hi + 1])
                groups[key][side].append((i, lo, hi) if counts[name] == 1 else None)

    moves = []
    for left, right in groups.values():
        if len(left) != 1 or len(right) != 1 or not left[0] or not right[0]:
            continue
        move = left[0], right[0]
        if any(i in invalid for i, _, _ in move):
            continue
        spans = [
            (sources[i, side], range(lo, hi + 1))
            for side, (i, lo, hi) in enumerate(move)
        ]
        if any(src.used.intersection(span) for src, span in spans):
            continue
        if not any(n in src.changes for src, span in spans for n in span):
            continue
        moves.append(move)
        for src, span in spans:
            for n in span:
                src.mark(n)
        (a, old), (b, new) = spans
        for step, x, y in ((-1, old.start - 1, new.start - 1), (1, old.stop, new.stop)):
            while (
                x in a.changes
                and y in b.changes
                and x not in a.used
                and y not in b.used
            ):
                if a.lines[x].strip() or a.lines[x] != b.lines[y]:
                    break
                a.mark(x)
                b.mark(y)
                x += step
                y += step
    return moves


def location(blobs, side, place):
    i, lo, hi = place
    return f"{clean(blobs[i][side][0], MAX_PATH_SHOWN)}:{lo}-{hi}"


def kept_lines(hunk):
    """[bool] per line: a change that did not only move, its context within
    CONTEXT lines (up to a moved line), and the "\\ No newline" note after a
    kept line."""
    lines, keep = hunk.lines, [False] * len(hunk.lines)
    changes = [
        j
        for j, line in enumerate(lines)
        if line[:1] in (b"+", b"-") and not hunk.moved[j]
    ]
    for j in changes:
        keep[j] = True
        for step in (-1, 1):
            k, seen = j + step, 0
            while 0 <= k < len(lines) and seen < CONTEXT:
                tag = lines[k][:1]
                if tag in (b"+", b"-"):
                    break
                if tag != b"\\":
                    keep[k] = True
                    seen += 1
                k += step
    for j, line in enumerate(lines):
        if line[:1] == b"\\" and j and keep[j - 1]:
            keep[j] = True
    return keep


def chunks(hunk):
    """The kept lines of a hunk as hunks of their own, each with a header that
    counts its lines."""
    out = []
    keep = kept_lines(hunk)
    old, new = hunk.old, hunk.new
    current = None
    for j, line in enumerate(hunk.lines):
        tag = line[:1]
        if keep[j]:
            if current is None:
                current = [old, new, 0, 0, []]
                out.append(current)
            current[4].append(line)
            if tag != b"+" and tag != b"\\":
                current[2] += 1
            if tag != b"-" and tag != b"\\":
                current[3] += 1
        else:
            current = None
        if tag != b"+" and tag != b"\\":
            old += 1
        if tag != b"-" and tag != b"\\":
            new += 1
    text = []
    for o, n, oc, nc, body in out:
        o -= 1 if oc == 0 else 0
        n -= 1 if nc == 0 else 0
        head = f"@@ -{o},{oc} +{n},{nc} @@".encode() + hunk.section
        text += [head, *body]
    return text


def projected(hunk, offset):
    """For a patch against retained files, omitted removals are still
    present in the base. Use them as context and skip omitted additions."""
    result = Hunk(hunk.old, hunk.new + offset, hunk.section)
    skip_note = False
    for line, moved in zip(hunk.lines, hunk.moved, strict=True):
        if line.startswith(b"\\") and skip_note:
            continue
        skip_note = moved and line.startswith(b"+")
        if skip_note:
            offset -= 1
            continue
        if moved:
            line = b" " + line[1:]
            offset += 1
        result.lines.append(line)
    result.moved = [False] * len(result.lines)
    return result, offset


def unmoved(patch, blobs=None):
    """Return the patch, kept and original counts, and pairs of inclusive
    ranges (file index, first line, last line) for independent verification."""
    files = parse(patch)
    moves = mark_moved(files, blobs) if blobs is not None else []
    notes = defaultdict(list)
    for old, new in moves:
        notes[new[0]].append(
            (
                f"# Moved unchanged, not shown: {location(blobs, 0, old)}"
                f" -> {location(blobs, 1, new)}"
            ).encode()
        )
    out, kept, total = [], 0, 0
    for i, (header, found) in enumerate(files):
        out.extend(notes[i])
        body = []
        before = kept
        moved = False
        offset = 0
        retained = not any(
            row.startswith((b"deleted file mode ", b"new file mode ")) for row in header
        )
        for hunk in found:
            moved |= any(hunk.moved)
            for j, line in enumerate(hunk.lines):
                if line[:1] in (b"+", b"-"):
                    total += 1
                    kept += not hunk.moved[j]
            if retained and moved:
                hunk, offset = projected(hunk, offset)
            body += chunks(hunk)
        if moved and kept > before and not retained:
            out.append(PARTIAL)
        if moved and retained and not body:
            # Git rejects an ordinary file header with no changes. Retain
            # metadata changes, or just identify the file in a comment.
            if not any(
                row.startswith((b"rename from ", b"old mode ")) for row in header
            ):
                out.append(b"# " + header[0] + b" (moved lines only)")
                continue
            header = [row for row in header if not row.startswith((b"--- ", b"+++ "))]
        out += header + body
    return (b"\n".join(out) + b"\n" if out else b""), kept, total, moves
