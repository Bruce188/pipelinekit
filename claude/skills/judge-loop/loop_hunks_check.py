"""Audit the rendered patch independently of the move filter."""

from __future__ import annotations

import re
from io import BytesIO

from loop_text import MAX_PATH_SHOWN, clean


def require(condition):
    if not condition:
        raise ValueError("inconsistent hunks patch")


def scan(patch):
    """Count both sides until the next boundary, independent of declared sizes."""
    sections, notes, context = [], [], []
    remaining = None
    rows = list(BytesIO(patch))
    for j, row in enumerate(rows):
        if row.startswith(b"\\"):
            continue
        if row.startswith((b"@@", b"diff --git ", b"# ")):
            require(remaining is None or remaining == [0, 0])
            remaining = None
        if row.startswith(b"# Moved unchanged, not shown: "):
            notes.append((len(sections), row))
        elif row.startswith((b"diff --git ", b"# diff --git ")):
            sections.append(({}, {}))
            context.append([])
        elif row.startswith(b"@@"):
            hit = re.match(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", row)
            require(hit)
            numbers = [int(hit[1]), int(hit[3])]
            remaining = [int(hit[2] or 1), int(hit[4] or 1)]
        elif remaining is not None:
            require(row[:1] in (b" ", b"-", b"+"))
            if row.startswith(b" "):
                context[-1].append(tuple(numbers))
            for side, sign in enumerate((b"-", b"+")):
                if row.startswith(sign):
                    changes = sections[-1][side]
                    require(numbers[side] not in changes)
                    text = row[1:]
                    if j + 1 < len(rows) and rows[j + 1].startswith(b"\\"):
                        text = text.removesuffix(b"\n")
                    changes[numbers[side]] = text
                if row.startswith((sign, b" ")):
                    remaining[side] -= 1
                    numbers[side] += 1
    require(remaining is None or remaining == [0, 0])
    return sections, notes, context


def verify(raw, patch, moves, blobs):
    expected, _, context = scan(raw)
    actual, notes, _ = scan(patch)
    require(len(expected) == len(actual))
    if blobs is None:
        require(not moves)
    else:
        require(len(expected) == len(blobs))
    seen, lines, labels = set(), {}, []
    for move in moves:
        require(move[0][0] == move[1][0])
        places, contents = [], []
        for side, (i, first, last) in enumerate(move):
            require(0 <= i < len(blobs))
            path, data = blobs[i][side]
            require(path.endswith(".py"))
            if (i, side) not in lines:
                lines[i, side] = list(BytesIO(data))
            source = lines[i, side]
            require(1 <= first <= last <= len(source))
            contents.append(source[first - 1 : last])
            places.append(f"{clean(path, MAX_PATH_SHOWN)}:{first}-{last}")
            for n in range(first, last + 1):
                require((i, side, n) not in seen)
                seen.add((i, side, n))
                changed = expected[i][side].pop(n, None)
                require(changed is None or changed == source[n - 1])
        require(contents[0] == contents[1])
        labels.append(
            (
                move[1][0],
                (
                    f"# Moved unchanged, not shown: {places[0]} -> {places[1]}\n"
                ).encode(),
            )
        )
    require(notes == sorted(labels, key=lambda label: label[0]))
    # A context row that moved on one side only is a change on the other side.
    for i, pairs in enumerate(context):
        for pair in pairs:
            moved = [(i, side, n) in seen for side, n in enumerate(pair)]
            if moved[0] != moved[1]:
                side = moved.index(False)
                n = pair[side]
                expected[i][side][n] = lines[i, side][n - 1]
    for before, after in zip(expected, actual, strict=True):
        for wanted, got in zip(before, after, strict=True):
            require([wanted[n] for n in sorted(wanted)] == list(got.values()))
