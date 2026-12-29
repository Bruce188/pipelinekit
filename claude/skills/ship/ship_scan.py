"""A chart of all one-symbol reductions, indexed by source offset.

Build from the right. At i every possible following symbol is already
available, including shorter reductions and intermediate spellings.
An edge runs from i to its exclusive end. Raw edges are implicit.
"""

import html.entities
import re
import unicodedata
from functools import lru_cache

DECODE_LIMIT = 12
MAX_CHOICES = 48
MARKER = re.compile(r"[%&\\^\xc2-\xf4]")
SHORT = dict(zip("nrtbfvaeE\\/\"'", "\n\r\t\b\f\v\a\x1b\x1b\\/\"'", strict=True))
ENTITIES = {"&" + k.rstrip(";"): v for k, v in html.entities.html5.items()}
PREFIXES = {key[:i] for key in ENTITIES for i in range(1, len(key) + 1)}
HEX = "0123456789abcdefABCDEF"
# introducer -> alphabet, minimum and maximum digit counts
NUMBERS = {
    "%": (HEX, 2, 2),
    "\\x": (HEX, 2, 2),
    "\\X": (HEX, 2, 2),
    "\\u": (HEX, 4, 4),
    "\\U": (HEX, 8, 8),
    "\\": ("01234567", 1, 4),
    "&#": ("0123456789", 1, 31),
    "&#x": (HEX, 1, 30),
    "&#X": (HEX, 1, 30),
}


class Odd(Exception):
    def __init__(self, pos, reason):
        self.pos, self.reason = pos, reason


@lru_cache(maxsize=8192)
def transition(s):
    """Return a terminal value and whether the production can continue."""
    if s in NUMBERS or s in ("&", "^"):
        return None, True
    if s == "^[":
        return "\x1b", False
    if s[0] == "\\" and len(s) == 2 and s[1] in SHORT:
        return SHORT[s[1]], False
    if s.startswith("&") and not s.startswith("&#"):
        return ENTITIES.get(s.removesuffix(";")), s in PREFIXES
    if 194 <= ord(s[0]) <= 244:
        width = 2 + (ord(s[0]) >= 224) + (ord(s[0]) >= 240)
        if not 128 <= ord(s[-1]) <= 191:
            return None, False
        if len(s) < width:
            return None, True
        try:
            return s.encode("latin1").decode(), False
        except UnicodeDecodeError:
            return None, False
    entity = s.startswith("&#")
    prefix = (
        s[:3]
        if s.startswith(("&#x", "&#X"))
        else s[:2]
        if entity or s.startswith(("\\x", "\\X", "\\u", "\\U"))
        else s[:1]
    )
    if prefix not in NUMBERS:
        return None, False
    alphabet, low, high = NUMBERS[prefix]
    closed = entity and s.endswith(";")
    digits = s[len(prefix) : len(s) - closed]
    if not digits or digits[-1] not in alphabet:
        return None, False
    if len(digits) > high:
        raise Odd(0, "invalid character reference")
    if len(digits) < low:
        return None, True
    n = int(digits, len(alphabet) if alphabet != HEX else 16)
    if n > 0x10FFFF and entity:
        return "", False
    return chr(n) if n <= 0x10FFFF else "\ufffd", not closed and (
        entity or len(digits) < high
    )


def readings(text, start, chart, charge):
    pending = [(text[start], start + 1, 0)]
    found = {}
    seen = set()
    steps = 0
    while pending:
        prefix, pos, depth = pending.pop()
        if pos == len(text):
            continue
        choices = chart.get(pos, ())
        for char, end, level in ((text[pos], pos + 1, 0), *choices):
            steps += 1
            if len(char) != 1:
                continue
            if prefix == char == "\\" and level == 0 and pos == start + 1:
                # The right-hand escape already represents every way to
                # consume the pair as a single introducer (see chart_for).
                continue
            token = prefix + char
            word, more = transition(token)
            if word == "" and not (level or depth):
                raise Odd(start, "invalid character reference")
            if not word and not more:
                continue
            height = max(depth, level)
            if more and (token, end) not in seen:
                seen.add((token, end))
                pending.append((token, end, height))
            if word:
                steps += 1
                if height >= DECODE_LIMIT:
                    raise Odd(start, "escapes nested too deep")
                if (word, end) in found:
                    continue
                found[word, end] = height + 1
                if len(found) > MAX_CHOICES:
                    raise Odd(start, "too many escape readings")
                if MARKER.fullmatch(word):
                    pending.append((word, end, height + 1))
        if steps >= 128:
            charge(steps)
            steps = 0
    charge(steps + len(found))
    return tuple((w, e, d) for (w, e), d in found.items())


def chart_for(text, charge, odd):
    chart = {}
    positions = [m.start() for m in MARKER.finditer(text)]
    charge(len(positions))
    if not text.isascii():
        run = 0
        for i, c in enumerate(text):
            run = run + 1 if unicodedata.combining(c) else 0
            if run == 257:
                odd(i, "too many combining marks")
    skip = len(text)
    for i in reversed(positions):
        if i >= skip:
            continue
        # A run of literal separators can contract to any positive length.
        # The last one already starts every possible non-separator suffix.
        pair = text.startswith("\\\\", i)
        if pair and i + 1 not in chart:
            continue
        try:
            options = readings(text, i, chart, charge)
        except Odd as exc:
            if exc.reason == "work limit reached":
                raise
            skip = odd(i, exc.reason)
            continue
        if pair:
            options = tuple(dict.fromkeys(chart[i + 1] + options))
            if len(options) > MAX_CHOICES:
                skip = odd(i, "too many escape readings")
                continue
        if options:
            chart[i] = options
    return chart


def projection(text, chart):
    """One maximal reading for the ordinary regex checks. Retain the chart."""
    end = 0
    parts = []
    for start in reversed(chart):
        if start < end:
            continue
        word, stop, _ = max(chart[start], key=lambda edge: edge[1])
        parts.extend((text[end:start], word))
        end = stop
    return "".join(parts) + text[end:]
