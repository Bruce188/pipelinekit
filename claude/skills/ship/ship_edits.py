"""Replacements in a text, and where a piece of the result was before them."""

from __future__ import annotations

from bisect import bisect_right


def rewrite(text, layers, edits):
    """Apply ordered replacements. Each layer says where its text was edited,
    so that `place` finds a piece of the last text in the first one."""
    parts, end, size = [], 0, 0
    at, edited = [], []
    for start, stop, word in edits:
        parts.extend((text[end:start], word))
        size += start - end
        at.append(size)
        edited.append((start, stop, len(word)))
        size += len(word)
        end = stop
    if not parts:
        return text, layers
    return "".join(parts) + text[end:], (*layers, (at, edited))


def place(layers, start, stop):
    """The piece in the first text. A composed letter covers all of its own. This
    runs for every match in every view, so it is written out."""
    for at, edited in reversed(layers):
        k = bisect_right(at, start) - 1
        if k >= 0:
            first, after, size = edited[k]
            past = start - at[k] - size
            start = first if past < 0 else after + past
        k = bisect_right(at, stop - 1) - 1
        if k >= 0:
            _, after, size = edited[k]
            stop = after + max(stop - at[k] - size, 0)
    return start, stop
