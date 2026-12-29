"""Filter exact, contiguous moves from hunks.patch, preserving line endings."""

from __future__ import annotations

import re
from collections import defaultdict, deque

PARTIAL = b"# Moved lines were left out of this partial file change."
CONTEXT = 5
MIN_BLOCK = 20
HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)")
ALNUM = re.compile(rb"[A-Za-z0-9]")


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


def runs(hunk):
    """The runs of a hunk: [indices] of neighbouring lines with the same sign."""
    out, last = [], None
    for j, line in enumerate(hunk.lines):
        tag = line[:1]
        if tag in (b"+", b"-") and tag == last:
            out[-1].append(j)
        elif tag in (b"+", b"-"):
            out.append([j])
        last = tag
    return out


def substantial(block):
    return (
        sum(bool(line.strip()) for line in block) >= 2
        and len(ALNUM.findall(b"".join(block))) >= MIN_BLOCK
    )


def windows(runs_on_side, width):
    """Index exact blocks. Short pairs need corroboration across an edit."""
    for hunk, start, text in runs_on_side:
        for i in range(len(text) - width + 1):
            block = text[i : i + width]
            if width < 5 and not substantial(block):
                continue
            if 2 < width < 5 and sum(bool(line.strip()) for line in block) < 3:
                continue
            if width == 2:
                # Match only when another substantial pair follows the edit
                # at the same distance on both sides.
                support = text[i + 3 : i + 5]
                if not substantial(support):
                    continue
                block += support
            yield block, (hunk, start, text, i)


def mark_block(left, right, width):
    """Extend in lockstep up to an edit, run boundary or previously used line."""
    old, start, text, i = left
    new, offset, other, j = right
    lo, hi = 0, width
    while (
        i + lo > 0
        and j + lo > 0
        and text[i + lo - 1] == other[j + lo - 1]
        and not old.moved[start + i + lo - 1]
        and not new.moved[offset + j + lo - 1]
    ):
        lo -= 1
    while (
        i + hi < len(text)
        and j + hi < len(other)
        and text[i + hi] == other[j + hi]
        and not old.moved[start + i + hi]
        and not new.moved[offset + j + hi]
    ):
        hi += 1
    old.moved[start + i + lo : start + i + hi] = [True] * (hi - lo)
    new.moved[offset + j + lo : offset + j + hi] = [True] * (hi - lo)


def mark_moved(files):
    """Match longer blocks first. Each side spends each line at most once."""
    sides = {b"-": [], b"+": []}
    for _, hunks in files:
        for hunk in hunks:
            for run in runs(hunk):
                text = tuple(key(hunk, j) for j in run)
                sides[hunk.lines[run[0]][:1]].append((hunk, run[0], text))

    if not all(sides.values()):
        return
    for width in (5, 4, 3, 2):
        span = 5 if width == 2 else width

        def available(position, span=span):
            hunk, start, _, i = position
            return not any(hunk.moved[start + i : start + i + span])

        added = defaultdict(deque)
        for block, right in windows(sides[b"+"], width):
            added[block].append(right)
        for block, left in windows(sides[b"-"], width):
            matches = added.get(block)
            if not matches or not available(left):
                continue
            while matches:
                right = matches.popleft()
                if available(right):
                    mark_block(left, right, width)
                    if width == 2:
                        for hunk, start, _, i in (left, right):
                            hunk.moved[start + i + 3 : start + i + 5] = [True, True]
                    break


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


def unmoved(patch):
    """(patch without the lines that only moved, changed lines kept, changed
    lines in all). Every file keeps its header (a deleted or new file, binary,
    mode); a hunk with nothing left goes."""
    files = parse(patch)
    mark_moved(files)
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
