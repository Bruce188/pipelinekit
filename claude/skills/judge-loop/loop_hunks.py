"""Filter exact, contiguous moves from hunks.patch, preserving line endings."""

from __future__ import annotations

import ast
import re
from collections import defaultdict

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


def key(hunk, j):
    """Include whitespace and the final newline in a move's identity."""
    text = hunk.lines[j][1:]
    unterminated = j + 1 < len(hunk.lines) and hunk.lines[j + 1].startswith(b"\\")
    return text if unterminated else text + b"\n"


HEADER = re.compile(rb"^([ \t]*)(?:async\s+)?(?:def|class)\s+(\w+)\b")


class Definition:
    def __init__(self, source, name, start, end, parent):
        self.source = source
        self.name = name
        self.start = start
        self.end = end
        self.parent = parent
        self.scope = (source.file, parent)
        self.complete = all(i in source.changes for i in range(start, end))

    def text(self):
        return tuple(self.source.lines[i] for i in range(self.start, self.end))


def definitions(lines, offset):
    """Yield outer definitions before their members. Fragments in a bare
    patch may be indented or unfinished, so also handle simple headers."""
    if not any(HEADER.match(line) for line in lines):
        return
    try:
        tree = ast.parse(b"".join(lines))
    except (SyntaxError, ValueError, RecursionError):
        stack = []
        for i, line in enumerate(lines, offset):
            if not line.strip() or line.lstrip().startswith(b"#"):
                continue
            indent = len(line) - len(line.lstrip())
            while stack and indent <= stack[-1][0]:
                stack.pop()
            if hit := HEADER.match(line):
                entry = [hit[2], i, i + 1]
                stack.append((indent, entry))
                yield entry
            for _, entry in stack:
                entry[2] = i + 1
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = (node.decorator_list or [node])[0]
            yield (
                node.name.encode(),
                offset + first.lineno - 1,
                offset + node.end_lineno,
            )


class Source:
    """One side of a file. Only changed coordinates can be marked as moved."""

    def __init__(self, file, hunks, sign, blob):
        self.file = file
        self.changes = {}
        self.lines = {}
        self.owner = {}
        self.defs = []
        fragments = []
        for hunk in hunks:
            start = hunk.old if sign == b"-" else hunk.new
            lines = []
            for j, row in enumerate(hunk.lines):
                if row[:1] == sign:
                    self.changes[start + len(lines)] = (hunk, j)
                if row[:1] in (sign, b" "):
                    lines.append(key(hunk, j))
            fragments.append((start, lines))
        if blob is not None:
            rows = blob.split(b"\n")
            lines = [row + b"\n" for row in rows[:-1]]
            if rows[-1]:
                lines.append(rows[-1])
            fragments = [(1, lines)]
        for start, lines in fragments:
            self.lines.update(enumerate(lines, start))
            for name, lo, hi in list(definitions(lines, start)):
                parent = self.owner.get(lo)
                definition = Definition(self, name, lo, hi, parent)
                self.defs.append(definition)
                for i in range(lo, hi):
                    self.owner[i] = definition

    def mark(self, i):
        hunk, j = self.changes[i]
        hunk.moved[j] = True


def pair_definitions(old, new):
    """Pair whole removals with additions. Never use a shared body to
    infer identity. A copied definition spends only one removal."""
    groups = defaultdict(lambda: ([], []))
    for side, sources in enumerate((old, new)):
        for source in sources:
            for d in source.defs:
                groups[d.name][side].append(d)
    for left, right in groups.values():
        if not left or not right:
            continue
        if len(left) == len(right) == 1:
            a, b = left[0], right[0]
            if a.complete and b.complete:
                yield a, b
            continue
        # A same-scope redefinition can change which implementation wins.
        repeated = any(
            len({d.scope for d in side}) < len(side) for side in (left, right)
        )
        if repeated and (
            len(left) == len(right) or len({d.text() for d in left + right}) != 1
        ):
            continue
        copies = defaultdict(list)
        for d in right:
            if d.complete:
                copies[d.text()].append(d)
        for d in left:
            if d.complete and (matches := copies.get(d.text())):
                yield d, matches.pop()


def mark_pair(a, b):
    left, right = a.text(), b.text()
    for i, (x, y) in enumerate(zip(left, right, strict=False)):
        if x == y:
            a.source.mark(a.start + i)
            b.source.mark(b.start + i)
    # Keep unmatched separators, including newly inserted blank lines.
    for step, i, j in ((-1, a.start - 1, b.start - 1), (1, a.end, b.end)):
        while i in a.source.changes and j in b.source.changes:
            line = a.source.lines[i]
            if line.strip() or line != b.source.lines[j]:
                break
            a.source.mark(i)
            b.source.mark(j)
            i += step
            j += step


def mark_moved(files, read_blob):
    if not all(
        any(
            row.startswith(sign) for _, hunks in files for h in hunks for row in h.lines
        )
        for sign in (b"-", b"+")
    ):
        return
    old, new = [], []
    for file, (header, hunks) in enumerate(files):
        if not hunks:
            continue
        for sign, side in ((b"-", old), (b"+", new)):
            blob = read_blob(header, sign) if read_blob else None
            if blob is False:
                return
            side.append(Source(file, hunks, sign, blob))
    for a, b in pair_definitions(old, new):
        mark_pair(a, b)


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


def unmoved(patch, read_blob=None):
    """(patch without the lines that only moved, changed lines kept, changed
    lines in all). Every file keeps its header (a deleted or new file, binary,
    mode); a hunk with nothing left goes."""
    files = parse(patch)
    mark_moved(files, read_blob)
    out, kept, total = [], 0, 0
    for header, found in files:
        body = []
        before = kept
        moved = False
        for hunk in found:
            moved |= any(hunk.moved)
            for j, line in enumerate(hunk.lines):
                if line[:1] in (b"+", b"-"):
                    total += 1
                    kept += not hunk.moved[j]
            body += chunks(hunk)
        if (
            moved
            and kept > before
            and any(
                row.startswith((b"deleted file mode ", b"new file mode "))
                for row in header
            )
        ):
            out.append(PARTIAL)
        out += header + body
    return (b"\n".join(out) + b"\n" if out else b""), kept, total
