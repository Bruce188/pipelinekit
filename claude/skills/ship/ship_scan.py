"""Reduce nested escapes at the end of a growing output buffer."""

import re
import unicodedata
from array import array

# At most 31 letters in an HTML name, plus punctuation.
WIDTH = 34
RUN = re.compile(r"\\{5,}(?=\\\\\\\\)")
REFERENCE = re.compile(r"&#([xX][a-fA-F0-9]{6,}|[0-9]{7,})")
PARTIAL = re.compile(r"(?:\\[0-7]{1,2}|&#(?:[xX][\da-fA-F]*|\d*))(?=[%&\\])")


class Odd(Exception):
    def __init__(self, pos, reason):
        self.pos, self.reason = pos, reason


def validate(text, raw=True):
    """Keep numeric conversion and Unicode normalization bounded."""
    for hit in REFERENCE.finditer(text):
        digits = hit[1]
        if len(digits) > WIDTH - 3 or (
            raw and int("0" + digits, 16 if digits[0] in "xX" else 10) > 0x10FFFF
        ):
            raise Odd(hit.start(), "invalid character reference")
    if not text.isascii():
        run = 0
        for pos, c in enumerate(text):
            run = run + 1 if unicodedata.combining(c) else 0
            if run > 256:
                raise Odd(pos, "too many combining marks")


def options_for(hit, word, escape, expansion):
    """The local symbol can also spell a shorter escape and trailing digits."""
    options = set()
    if hit["short"]:
        options.add(hit["short"])
    if hit["octal"] or (hit[0].startswith("&#") and not hit[0].endswith(";")):
        for cut in range(2, len(hit[0])):
            part = escape.fullmatch(hit[0], 0, cut)
            if part:
                options.add(next(expansion(part))[0] + hit[0][cut:])
    if options - {word}:
        return frozenset(options | {word})


def reduce_text(text, escape, marker, expansion, limit):
    """Keep unfinished prefixes on a stack. A reduction consumes source
    once and can complete its parent. Only the last WIDTH symbols matter.
    Positions in choices carry alternative local spellings, never whole views.
    """
    out = []
    starts = array("I")
    ends = array("I")
    depths = bytearray()
    pending = []
    optional_end = set()
    choices = {}
    i = 0
    while i < len(text):
        found = marker.search(text, i)
        end = found.start() if found else len(text)
        if end > i:
            out.extend(text[i:end])
            starts.extend(range(i, end))
            ends.extend(range(i + 1, end + 1))
            depths.extend(bytes(end - i))
            i = end
            if not found:
                break
        pending.append(len(out))
        run = RUN.match(text, i)
        stop = run.end() if run else i + 1
        out.append(text[i])
        starts.append(i)
        ends.append(stop)
        depths.append(0)
        i = stop
        while pending:
            start = pending[-1]
            size = len(out) - start
            if size > WIDTH:
                pending.clear()
                break
            tail = "".join(out[start:]) + text[i : i + WIDTH]
            if tail.startswith("\\\\") and size == 1:
                break
            hit = escape.match(tail)
            if hit and hit["octal"] and len(hit["octal"]) == 4:
                hit = escape.match(tail, 0, 4)
            if not hit or hit.end() < size:
                break
            # A following encoded digit or semicolon can still extend it.
            if PARTIAL.match(tail) and not marker.fullmatch(next(expansion(hit))[0]):
                break
            pending.pop()
            i += hit.end() - size
            depth = max(depths[start:]) + 1
            if depth > limit:
                raise Odd(starts[start], "escapes nested too deep")
            word = "".join(c for c, _ in expansion(hit))
            if hit[0].startswith("&#") and not hit[0].endswith(";"):
                optional_end.add(start)
            if word == ";" and start - 1 in optional_end:
                optional_end.remove(start - 1)
                ends[start - 1] = i
                word = ""
            options = options_for(hit, word, escape, expansion)
            for k in range(start, len(out)):
                choices.pop(k, None)
            if word and options:
                choices[start] = options
            first = starts[start]
            out[start:] = word
            starts[start:] = array("I", [first]) * len(word)
            ends[start:] = array("I", [i]) * len(word)
            depths[start:] = bytes([depth]) * len(word)
            if word and marker.fullmatch(word):
                pending.append(start)
    return "".join(out), starts, ends, choices
