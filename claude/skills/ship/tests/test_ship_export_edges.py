"""Export regressions for padded lines and mixed source and private text."""

from time import monotonic

import pytest
from ship_private import Hider


@pytest.fixture
def hider():
    return Hider(names=["Zoe Kwistelaar"])


@pytest.mark.parametrize("many", [True, False])
def test_percent_padding(hider, many):
    row = "50 %" + " " * 76 + "x\n"
    padded = row * (65536 // len(row)) if many else "grew 100%" + " " * 10000 + "x"
    ordinary = padded.replace("%", ".") if many else ""

    def elapsed(text):
        start = monotonic()
        assert hider.hide(text) == text
        assert not hider.check(text, sources=True)[0]
        return monotonic() - start

    baseline = elapsed(ordinary)
    assert elapsed(padded) < baseline + 1


@pytest.mark.parametrize(
    "text",
    [
        "file://,",
        "(file://)",
        "file://{path}",
        r"\bAND\b",
        r"\band|or\b",
        r"\n@pytest.mark.skipif",
        r"\t@pytest.mark.skip",
    ],
)
def test_source(hider, text):
    assert hider.hide(text) == text
    assert not hider.check(text, sources=True)[0]


def test_source_with_private_text(hider):
    assert hider.hide("file:///home/zork/x") == "~/x"
    assert hider.hide(r"\ba here") == "***"
    assert "example.org" not in hider.hide(r"\nlocal@example.org")


@pytest.mark.parametrize(
    "text",
    [
        "by Zoe\nKwist%65laar on",
        "by Zoe\n%4bwistelaar on",
        "by Zoe\n&nbsp;Kwistelaar on",
        "by Zoe%20\nKwistelaar on",
    ],
)
def test_split_name(hider, text):
    sent = hider.hide(text)
    assert "Zoe" not in sent and "wist" not in sent
    assert hider.hide("by Zoe\nanother line") == "by Zoe\nanother line"


@pytest.mark.parametrize("prefix", ["https://x.example/a|", "src/a+"])
def test_adjacent_file_url(hider, prefix):
    assert hider.hide(prefix + "file:///home/zork/x") == prefix + "~/x"
    url = "https://x.example/home/a/b"
    assert hider.hide(url) == url


@pytest.mark.parametrize("middle", ["  ", "\t", ">"])
def test_split_css(hider, middle):
    text = "it is \\\n" + middle + "\neb here"
    assert hider.hide(text) == "***\n" + "*" * len(middle) + "\n***"
    assert [row for _, row, _ in hider.withheld] == [1, 2, 3]


@pytest.mark.parametrize(
    "tail, expected",
    [
        ("|/home/alice/x", "|~/x"),
        ("@example.org", ""),
        ("|file:///home/alice", "|~"),
        ("|https://x.example/home/a/b", "|https://x.example/home/a/b"),
        (" and https://x.example/a", " and https://x.example/a"),
        ("+file:///home/alice/x", "+~/x"),
    ],
)
def test_adjacent_home_stops_at_next_path(hider, tail, expected):
    assert hider.hide("|file:///home/zork" + tail) == "|~" + expected


@pytest.mark.parametrize("prefix", ["|", "src/a+"])
def test_adjacent_home_overlaps_split_name(hider, prefix):
    text = prefix + "file:///home/Zoe\n> Kwistelaar on"
    assert hider.hide(text) == prefix + "~ on"
