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
