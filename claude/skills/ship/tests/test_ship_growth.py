"""Growth checks for the privacy scan on long notes."""

import random
import signal
from time import process_time

import pytest
import ship_private

RUNS = [
    "/",
    "\\",
    "//",
    "%25",
    "&",
    "%",
    "+",
    "-",
    ".",
    "@",
    " ",
    "\n",
    "a",
    "/home/",
    "/tmp/",
    "\\\\",
    "dev\\",
    "C:\\dev\\a\n",
    "\u2028+ ",
    "a%\n| ",
]


@pytest.fixture(autouse=True)
def time_limit():
    """Interrupt even a scan that never returns."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def expired(*_):
        pytest.fail("privacy scan exceeded 60 seconds")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(60)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def elapsed(scan, text):
    start = process_time()
    scan(text)
    return process_time() - start


@pytest.mark.parametrize("unit", RUNS)
def test_run_growth(unit):
    hider = ship_private.Hider(names=["zorbel.vim", "Nadia van Zorbel"])
    for size in (20000, 200000):
        small = elapsed(hider.hide, unit * (size // 2))
        large = elapsed(hider.hide, unit * size)
        assert large < 3.4 * small + 0.05


def test_double_slash():
    assert ship_private.Hider(names=[]).hide("see src//tmp/build") == "see src/[path]"


NOTES = [
    "a &amp; b &lt;c&gt; ",
    "&lt; &gt; ",
    "read src/home/index.tsx &amp; /tmp/build/docs now ",
    r"{\"path\":\"src\/lib\/app.py\"} ",
]


@pytest.mark.parametrize("unit", NOTES)
def test_note_growth(unit):
    hider = ship_private.Hider(names=["zorbel.vim"])
    small = elapsed(hider.hide, unit * 2048)
    large = elapsed(hider.hide, unit * 4096)
    assert large < 3.4 * small + 0.05


def test_repeated_offsets_and_budget():
    hider = ship_private.Hider(names=["zorbel.vim"])
    public = "see &lt;docs&gt; "
    lines = [public, "zorbel.vim", "zorbel%2evim ", "docs"]
    marks = ["[withheld]", "***", "[withheld]", "docs"]
    assert hider.hide("\n".join(lines * 20)) == "\n".join(marks * 20)
    token = "%25" * (524288 // 3 + 1)
    assert hider.hide(public + token + " end") == "[withheld]"
    assert ship_private.left("note", token.encode(), hider=hider)


VARIED = [
    r"{\"path\":\"src/a/b.py\",\"line\":%d,\"ok\":true}",
    r"{\"path\":\"src/a/b.py\",\"line\":%d,\"ok\":\"a\nb\"}",
    r"{\"path\":\"src\/a\/b.py\",\"line\":%d,\"ok\":\"a\nb\"}",
    "word%d &amp; word &lt;word&gt;",
    r"word%d\nword",
]
SPELLINGS = [
    r"%%41",
    r"\101",
    r"\0101",
    r"\x41",
    r"\u0041",
    r"\U00000041",
    "&#65;",
    "&#x41;",
    "&amp;",
]


def varied(kind):
    rng = random.Random(518014)
    lines = []
    size = 0
    while size < 2**20:
        template = kind or rng.choice(VARIED + SPELLINGS)
        if template in SPELLINGS:
            template = "word%d" + template + "word"
        line = template % len(lines) + "\n"
        lines.append(line)
        size += len(line)
    return "".join(lines)[: 2**20]


@pytest.mark.parametrize("kind", VARIED + SPELLINGS + [None])
@pytest.mark.parametrize("login", ["zorbel", "Quilla van Zorbel"])
def test_varied_growth(kind, login):
    text = varied(kind)
    hider = ship_private.Hider(names=[login])
    hider.hide(text[:4096])
    small = elapsed(hider.hide, text[: 2**18])
    large = elapsed(hider.hide, text[: 2**19])
    assert large < 3.4 * small + 0.05
    sample = text[: 2**16].rsplit("\n", 1)[0]
    coded = ("%41", "\\1", "\\0", "\\x", "\\u", "\\U", "&")
    expected = "\n".join(
        "[withheld]" if any(c in line for c in coded) else line
        for line in sample.split("\n")
    )
    assert hider.hide(sample) == expected
    assert not ship_private.left("note", expected.encode(), hider=hider)


def test_hostile():
    rng = random.Random(518015)
    size = 2**20
    hider = ship_private.Hider(names=["zorbel.vim"])
    for value in (
        "%41" * (size // 3),
        "".join(rng.choices("%&#\\0123456789", k=size)),
        "%" + "25" * (size // 2),
    ):
        text = value + " zorbel.vim"
        hidden = hider.hide(text)
        assert "zorbel" not in hidden
        assert not ship_private.left("note", hidden.encode(), hider=hider)
        assert hider.hide(hidden) == hidden
        assert hidden == "[withheld]"
