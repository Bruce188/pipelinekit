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
