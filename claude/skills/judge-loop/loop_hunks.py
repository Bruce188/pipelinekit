"""Filter exact, contiguous moves from hunks.patch, preserving line endings."""

from __future__ import annotations

import ast
import re
from collections import defaultdict, deque
from itertools import pairwise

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
        self.path = (*parent.path, name) if parent else (name,)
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
        tree = ast.parse(b"".join(lines).decode("utf-8"))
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


def pair_definitions(old, new, protected):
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
        # Even an ambiguous moved definition must not donate its body
        # to an unrelated match.
        if any(d.complete for d in left) and any(d.complete for d in right):
            protected.update(left + right)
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
        copies = defaultdict(deque)
        for d in right:
            if d.complete:
                copies[d.text()].append(d)
        for d in left:
            if d.complete and (matches := copies.get(d.text())):
                yield d, matches.popleft()


def equal_lines(left, right):
    """Match the ends first. In the middle, shared lines must occur in
    the same order. Any crossing leaves the entire changed span visible."""
    lo, end, stop = 0, len(left), len(right)
    while lo < min(end, stop) and left[lo] == right[lo]:
        yield lo, lo
        lo += 1
    while min(end, stop) > lo and left[end - 1] == right[stop - 1]:
        end -= 1
        stop -= 1
        yield end, stop
    if end == lo or stop == lo:
        return
    before, after = set(left[lo:end]), set(right[lo:stop])
    old = [i for i in range(lo, end) if left[i] in after]
    new = [i for i in range(lo, stop) if right[i] in before]
    if [left[i] for i in old] == [right[i] for i in new]:
        yield from zip(old, new, strict=True)


def mark_pair(a, b):
    def own(d):
        return [i for i in range(d.start, d.end) if d.source.owner[i] is d]

    if a.text() == b.text():
        for d in (a, b):
            for i in range(d.start, d.end):
                d.source.mark(i)
    else:
        # Never align a nested definition with its enclosing body.
        old, new = own(a), own(b)
        for i, j in equal_lines(
            [a.source.lines[k] for k in old], [b.source.lines[k] for k in new]
        ):
            a.source.mark(old[i])
            b.source.mark(new[j])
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


def unique_blocks(sources):
    """Index five-line anchors across *all* changes, counting whitespace
    variants as duplicates. Exact bytes are checked separately."""
    index = {}
    for source in sources:
        recent = deque(maxlen=5)
        for i in source.changes:
            recent.append(b"".join(source.lines[i].split()))
            if len(recent) == 5 and i - 4 in source.changes:
                block = tuple(recent)
                index[block] = None if block in index else (source, i - 4)
    return index


def block_place(source, start, protected):
    owner = source.owner.get(start)
    if any(source.owner.get(i) is not owner for i in range(start, start + 5)):
        return None
    ancestor = owner
    while ancestor:
        if ancestor in protected:
            return None
        ancestor = ancestor.parent
    return source.file, owner.path if owner else None


def mark_blocks(old, new, protected):
    removed, added = unique_blocks(old), unique_blocks(new)
    groups = defaultdict(list)
    for block, left in removed.items():
        right = added.get(block)
        if not left or not right:
            continue
        a, i = left
        b, j = right
        src, dst = block_place(a, i, protected), block_place(b, j, protected)
        if not src or not dst:
            continue
        if a.file == b.file and (not src[1] or not dst[1] or src == dst):
            continue
        if all(a.lines[i + k] == b.lines[j + k] for k in range(5)):
            groups[src, dst].append((a, i, b, j))
    for matches in groups.values():
        # The removal index is in source order, including across hunks.
        if any(y[3] <= x[3] for x, y in pairwise(matches)):
            continue
        for a, i, b, j in matches:
            for k in range(5):
                a.mark(i + k)
                b.mark(j + k)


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
    protected = set()
    for a, b in pair_definitions(old, new, protected):
        mark_pair(a, b)
    mark_blocks(old, new, protected)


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
            if retained and read_blob and moved:
                hunk, offset = projected(hunk, offset)
            body += chunks(hunk)
        if moved and kept > before and not retained:
            out.append(PARTIAL)
        if moved and retained and read_blob and not body:
            # Git rejects an ordinary file header with no changes. Retain
            # metadata changes, or just identify the file in a comment.
            if not any(
                row.startswith((b"rename from ", b"old mode ")) for row in header
            ):
                out.append(b"# " + header[0] + b" (moved lines only)")
                continue
            header = [row for row in header if not row.startswith((b"--- ", b"+++ "))]
        out += header + body
    return (b"\n".join(out) + b"\n" if out else b""), kept, total
