"""Audit the rendered patch independently of the move filter."""

from __future__ import annotations

import re
from io import BytesIO

from loop_text import MAX_PATH_SHOWN, clean

END_NOTES = b"# No newline", b"# Newline"


def require(condition):
    if not condition:
        raise ValueError("inconsistent hunks patch")


def scan(patch):
    """Count both sides until the next boundary, independent of declared sizes."""
    sections, notes, context, noted = [], [], [], []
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
            noted.append(set())
        elif row.startswith(END_NOTES):
            noted[-1].add(row)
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
                        noted[-1].add(sign)
                    changes[numbers[side]] = text
                if row.startswith((sign, b" ")):
                    remaining[side] -= 1
                    numbers[side] += 1
    require(remaining is None or remaining == [0, 0])
    return sections, notes, context, noted


def closed(row, last):
    """The row, with a newline if it is the last one of its file."""
    return row + b"\n" if last and not row.endswith(b"\n") else row


def verify(raw, patch, moves, blobs):
    expected, _, context, _ = scan(raw)
    actual, notes, _, noted = scan(patch)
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
            rows = source[first - 1 : last]
            contents.append([*rows[:-1], closed(rows[-1], last == len(source))])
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
    for i, (before, after) in enumerate(zip(expected, actual, strict=True)):
        for side, (wanted, got) in enumerate(zip(before, after, strict=True)):
            wanted, got = [wanted[n] for n in sorted(wanted)], list(got.values())
            # A listed function can follow the last new line at its old place.
            if side and wanted and (i, side) in lines:
                wanted[-1] = closed(wanted[-1], got[-1:] == [wanted[-1] + b"\n"])
            require(wanted == got)
    # The patch must show a last newline that was added or removed.
    for i in {i for i, _ in lines}:
        ends = [lines[i, side][-1].endswith(b"\n") for side in (0, 1)]
        path = clean(blobs[i][1][0], MAX_PATH_SHOWN)
        note = END_NOTES[ends[1]] + f" at the end of the new file: {path}\n".encode()
        require(
            ends[0] == ends[1] or noted[i] & {note, (b"-", b"+")[ends[1] < ends[0]]}
        )
