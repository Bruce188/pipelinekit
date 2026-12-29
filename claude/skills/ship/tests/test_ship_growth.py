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
    value = public + "zorbel%2evim "
    assert hider.hide(value * 20) == (public + "*** ") * 20
    token = "%25" * (524288 // 3 + 1)
    assert hider.hide(public + token + " end") == public + token + " end"
    assert not ship_private.left("note", token.encode(), hider=hider)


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
    last = 0
    for power in range(16, 21):
        hider = ship_private.Hider(names=[login])
        sample = text[: 2**power]
        assert hider.hide(sample) == sample
        assert not ship_private.left("note", sample.encode(), hider=hider)
        assert not last or hider.work <= last * 2.15
        last = hider.work


def test_hostile(capsys):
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
    assert "text line 1: escapes nested too deep" in capsys.readouterr().out


def test_shared_limit(monkeypatch, capsys):
    monkeypatch.setattr(ship_private, "WORK_LIMIT", 100)
    hider = ship_private.Hider(names=["zorbel.vim"])
    assert hider.hide("a" * 40) == "a" * 40
    assert hider.walk({"notes": "first\n" + "x" * 200 + "zorbel.vim"}) == {
        "notes": "[withheld]"
    }
    assert capsys.readouterr().out == "text.notes line 2: work limit reached\n"
