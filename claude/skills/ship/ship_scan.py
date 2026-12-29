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
    """Return terminal readings and whether the production can continue."""
    if s in NUMBERS or s in ("&", "^"):
        return None, True
    if s == "^[":
        return "\x1b", False
    if s[0] == "\\" and len(s) == 2 and s[1] in SHORT:
        # Shell quoting can leave the letter itself in an identifier.
        return (SHORT[s[1]], s[1]), False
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
    prefix = s[:3]
    if prefix not in NUMBERS:
        prefix = s[:2]
    if prefix not in NUMBERS:
        prefix = s[0]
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
    furthest = start
    pending = [(text[start], start + 1, 0)]
    found = {}
    seen = set()
    steps = 0
    while pending:
        prefix, pos, depth = pending.pop()
        furthest = max(pos, furthest)
        if pos == len(text):
            continue
        choices = chart.get(pos, ())
        for char, width, level in ((text[pos], 1, 0), *choices):
            end = pos + width
            steps += 1
            if len(char) != 1:
                continue
            if prefix == char == "\\" and level == 0 and pos == start + 1:
                # The right-hand escape already represents every way to
                # consume the pair as a single introducer (see chart_for).
                continue
            token = prefix + char
            try:
                word, more = transition(token)
            except Odd:
                charge(steps)
                raise
            if word == "" and not (level or depth):
                charge(steps)
                raise Odd(start, "invalid character reference")
            if not word and not more:
                continue
            height = max(depth, level)
            if more and (token, end) not in seen:
                seen.add((token, end))
                pending.append((token, end, height))
            if not word:
                continue
            for symbol in word if isinstance(word, tuple) else (word,):
                steps += 1
                if height >= DECODE_LIMIT:
                    charge(steps)
                    raise Odd(start, "escapes nested too deep")
                if (symbol, end) in found:
                    continue
                found[symbol, end] = height + 1
                if len(found) > MAX_CHOICES:
                    charge(steps)
                    raise Odd(start, "too many escape readings")
                if MARKER.fullmatch(symbol):
                    pending.append((symbol, end, height + 1))
        if steps >= 128:
            charge(steps)
            steps = 0
    charge(steps + len(found))
    return tuple((w, e - start, d) for (w, e), d in found.items()), furthest


def chart_for(text, charge, odd, memoize=True):
    """Cache only transitions whose complete input fits in the key.

    Include the next marker and its edges. A lookup beyond that offset,
    even an unsuccessful one, disqualifies this entry. Widths are relative.
    """
    memo = {}
    pairs = {}
    following = len(text)
    # Learn the necessary lookahead per prefix from actual transitions.
    # A longer dependency always falls back to the full grammar.
    windows = {}
    cached_steps = 0

    chart = {}
    positions = [m.start() for m in MARKER.finditer(text)]
    charge(len(positions))
    if not text.isascii():
        charge(len(text))
        run = 0
        for i, c in enumerate(text):
            run = run + 1 if unicodedata.combining(c) else 0
            if run == 257:
                odd(i, "too many combining marks")
    skip = len(text)
    for i in reversed(positions):
        next_pos, following = following, i
        if i >= skip:
            continue
        # A run of literal separators can contract to any positive length.
        # The last one already starts every possible non-separator suffix.
        if cached_steps >= 128:
            charge(cached_steps)
            cached_steps = 0
        # A cached transition that read just one following symbol
        # only depends on the pair, provided the second has no edges.
        key2 = text[i : i + 2]
        pair = key2 == "\\\\"
        if pair and i + 1 not in chart:
            continue
        if key2 in pairs and i + 1 not in chart:
            options = pairs[key2]
            cached_steps += 1 + len(options)
            if options:
                chart[i] = options
            continue
        try:
            bound = min(i + windows.get(key2, 4), next_pos)
            key = (text[i : bound + 1], chart.get(bound, ()))
            options = memo.get(key) if bound < len(text) else None
            if options is None:
                options, furthest = readings(text, i, chart, charge)
                if (
                    memoize
                    and furthest == i + 1
                    and i + 1 not in chart
                    and len(pairs) < 256
                ):
                    pairs[key2] = options
                elif (
                    memoize
                    and furthest <= bound
                    and bound < len(text)
                    and len(memo) < 16384
                ):
                    memo[key] = options
                elif bound < furthest and bound < next_pos and len(windows) < 256:
                    windows[key2] = min(10, furthest - i)
            else:
                cached_steps += 1 + len(options)
        except Odd as exc:
            if exc.reason == "work limit reached":
                raise
            skip = odd(i, exc.reason)
            continue
        if pair:
            charge(len(chart[i + 1]))
            inherited = tuple((w, n + 1, d) for w, n, d in chart[i + 1])
            options = tuple(dict.fromkeys(inherited + options))
            if len(options) > MAX_CHOICES:
                skip = odd(i, "too many escape readings")
                continue
        if options:
            chart[i] = options
    charge(cached_steps)
    return chart


def projection(text, chart):
    """One maximal reading for the ordinary regex checks. Retain the chart."""
    end = 0
    parts = []
    for start in reversed(chart):
        if start < end:
            continue
        word, width, _ = max(chart[start], key=lambda edge: edge[1])
        parts.extend((text[end:start], word))
        end = start + width
    return "".join(parts) + text[end:]
