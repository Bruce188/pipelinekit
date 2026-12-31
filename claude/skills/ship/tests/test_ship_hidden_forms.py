"""Private names and home folders in exported records."""

import pytest
from ship_private import Hider


@pytest.mark.parametrize("dot", ["&#46;", "&#x2e;", r"\u002e"])
@pytest.mark.parametrize("split", ["\n", " |\n| "])
@pytest.mark.parametrize("first", [True, False])
def test_encoded_split_name(dot, split, first):
    words = ["Lum.ra", "Fend.rix"]
    hider = Hider(names=[" ".join(words)])
    index = 0 if first else 1
    words[index] = words[index].replace(".", dot)
    sent = hider.hide(split.join(words))
    assert "Lum" not in sent and "Fend" not in sent


@pytest.mark.parametrize("root", ["/Users/", "/home/", "C:\\Users\\"])
@pytest.mark.parametrize("gap", ["|", "+", ""])
def test_neighbouring_homes(root, gap):
    text = root + "Mivra" + gap + root + "Nolvik"
    assert Hider(names=[]).hide(text) == "~" + gap + "~"


@pytest.mark.parametrize("gap", [" ", " and "])
def test_windows_homes_in_prose(gap):
    text = r"C:\Users\Mivra" + gap + r"C:\Users\Nolvik"
    assert Hider(names=[]).hide(text) == "~" + gap + "~"


def test_neighbouring_file_homes():
    text = "src/a+file:///Users/Mivra+file:///Users/Nolvik/x"
    assert Hider(names=[]).hide(text) == "src/a+~+~/x"
