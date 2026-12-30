"""Random mixes of codes, line prefixes, cuts, names and Windows paths.

`SHIP_MIXED_CASES` and `SHIP_MIXED_SEED` set the number of cases and the seed for
a longer run by hand. Made-up names only.
"""

import os
import random
import re

import pytest
import ship_private
from test_ship_coded import GONE, codes, undone

CASES = int(os.environ.get("SHIP_MIXED_CASES", "600"))
SEED = int(os.environ.get("SHIP_MIXED_SEED", "518041"))
LOGINS = ["jan.kwist", "Zoë Kwistelaar", "quen-tavrik"]
TOKEN = "ghp_" + "b2" * 18
PRIVATE = [
    *LOGINS, TOKEN, "zoë.b@bücher.example", "/home/zork/src", "/Users/zork/x",
    r"C:\Users\zork\src", r"D:\data\jan.kwist\a.txt", r"\\files01\dev\jan.kwist\a",
    "/home/Zoë Kwistelaar/src",
]  # fmt: skip
WORDS = [*LOGINS, TOKEN, "bücher.example", "zork"]
ORDINARY = [
    r"C:\dev\app\a.py", r"D:\data\2024\feature\a.txt", r"\\files01\deploy\data\a.txt",
    r"src\data\feature\a.ts", r"C:\bin\x64\debug\a.dll", "docs/guide.md at 100%",
    r"C:\Program Files (x86)\data\a.txt", "app/home/index.tsx", "a & b, 5% of it",
    "run it \\", r"^\w+\s+\d+$", "GET /home/list", "müller — één",
]  # fmt: skip
PREFIX = [
    "+",
    "-",
    ">",
    "# ",
    "// ",
    '"',
    "* ",
    "| ",
    "1. ",
    "23) ",
    " ",
    "\t",
    "- [ ] ",
]
INSIDE = ["\u2028", "\x1b[31m", "\x1b[0m", "\u200b", "\u2029+ "]
STRIP = r"(?:[\s+\-<>#/*|\"']|\d+[.)]\s|\[[ x]\]\s)*"


def prefix(rng):
    return "".join(rng.choices(PREFIX, k=rng.randint(0, 3)))


def cut(rng, code):
    """The code, whole or with breaks, prefixes or unseen characters inside."""
    parts = [code]
    for _ in range(rng.choice([0, 1, 1, 2])):
        last = parts.pop()
        if len(last) < 2:
            return "".join([*parts, last])
        at = rng.randrange(1, len(last))
        gap = "\n" + prefix(rng) if rng.random() < 0.7 else rng.choice(INSIDE)
        parts += [last[:at], gap, last[at:]]
    return "".join(parts)


def private(rng):
    text = rng.choice(PRIVATE)
    kind = rng.randrange(3)
    if kind:
        places = rng.sample(range(len(text)), rng.randint(1, 2))
        for at in sorted(places, reverse=True):
            if text[at].isascii():
                code = cut(rng, rng.choice(codes(text[at])))
                text = text[:at] + code + text[at + 1 :]
    if rng.random() < 0.6:
        text = text.replace("Zoë Kwis", f"Zoë\n{prefix(rng)}Kwis")
    return text


def views(text):
    """The text as somebody reads it who undoes everything."""
    text = re.sub("\x1b\\[[0-9;]*m|\u200b", "", text)
    for gap in ("", STRIP):
        for between in ("", " "):
            joined = re.sub(rf"[\n\u2028\u2029]{gap}", between, text)
            yield undone(joined).lower()
            yield undone(re.sub(r"\\(?=[A-Za-z])", "/", joined)).lower()


@pytest.fixture
def hider(monkeypatch):
    monkeypatch.setattr(ship_private, "homes", lambda: {"/home/fixture"})
    return ship_private.Hider(names=LOGINS)


def test_random_mixes_of_prefixes_and_codes(hider):
    print(f"seed {SEED}, {CASES} cases")
    rng = random.Random(SEED)
    for case in range(CASES):
        blocks, plain = [], []
        for _ in range(rng.randint(1, 4)):
            plain.append(rng.random() < 0.4)
            text = rng.choice(ORDINARY) if plain[-1] else private(rng)
            tail = rng.choice(["", " it", ", so"]) if text[-1] != "\\" else ""
            blocks.append(f"{prefix(rng)}see {text}{tail}")
        # Blank lines can join a trailing backslash to a numbered list marker.
        text = "\n=\n".join(blocks)
        hidden = hider.hide(text)
        for view in views(hidden):
            found = [word for word in WORDS if word.lower() in view]
            assert not found, (case, text, hidden)
        shown = hidden.split("\n=\n")
        assert len(shown) == len(blocks)
        for block, was, stays in zip(shown, blocks, plain, strict=True):
            assert block == was if stays else block != was, (case, was, block)
        assert hider.hide(hidden) == hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)
        assert ship_private.left("note", text.encode(), hider=hider) or all(plain)
    assert GONE in hider.hide("see jan%2ekwist")
