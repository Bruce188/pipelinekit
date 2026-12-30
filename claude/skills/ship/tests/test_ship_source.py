"""A restored regex must not uncover private text behind invisible characters."""

import pytest
import ship_private


@pytest.mark.parametrize(
    "path",
    [
        "/ho\u200bme/zork/src",
        "/Us\u00aders/zork/src",
        "/tm\u200bp/zork/src",
        "/ho\x1b[0mm\u200be/zork/src",
        "/ho\u200bme/zork/src".replace("/", "\\"),
    ],
)
def test_invisible_character_in_a_path_beside_a_regex(path):
    hider = ship_private.Hider(names=["jan.kwist"])
    note = "before\n" + rf"\band\b {path}" + "\nafter"
    assert hider.hide(note) == "before\n[withheld]\nafter"
    assert hider.withheld == [("text", 2, "a coded character")]
