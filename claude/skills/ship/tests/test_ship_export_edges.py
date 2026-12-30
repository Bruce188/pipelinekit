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
