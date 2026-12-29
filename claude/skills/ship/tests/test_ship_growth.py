"""Growth checks for the privacy scan on long notes."""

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
def test_note_growth(unit, monkeypatch):
    calls = 0
    readings = ship_private.readings

    def counted(*args):
        nonlocal calls
        calls += 1
        return (yield from readings(*args))

    monkeypatch.setattr(ship_private, "readings", counted)
    hider = ship_private.Hider(names=["zorbel.vim"])
    small = elapsed(hider.hide, unit * 2048)
    large = elapsed(hider.hide, unit * 4096)
    assert large < 3.4 * small + 0.05
    assert calls <= 12


def test_repeated_offsets_and_budget():
    hider = ship_private.Hider(names=["zorbel.vim"])
    public = "see &lt;docs&gt; "
    value = public + "zorbel%2evim "
    assert hider.hide(value * 20) == (public + "*** ") * 20
    token = "%25" * (ship_private.MAX_WORK // 3 + 1)
    assert hider.hide(public + token + " end") == public + "*** end"
    assert ship_private.left("note", token.encode(), hider=hider)
