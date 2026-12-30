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


def test_restoring_a_method_cannot_turn_a_home_into_a_route():
    hider = ship_private.Hider(names=[])
    note = "\\band\\b pOsT\r\n\n/home/zork/src/app.py"
    sent = hider.hide(note)
    assert "zork" not in sent or ship_private.left("note", sent.encode(), hider=hider)


def test_regex_beside_a_legacy_windows_home():
    hider = ship_private.Hider(names=[])
    note = r"\band\b*C:\Documents and Settings\zork\x"
    assert hider.hide(note) == "[withheld]"


def test_sparse_source_does_not_mask_the_whole_export_twice(monkeypatch):
    hider = ship_private.Hider(names=["jan.kwist"])
    mask = hider.mask
    body = "/home/zork/src\n" * 5000
    source = r'prefix "file://" and \band\b and \n@pytest.mark.skip'

    def measured(text, names, sources=False):
        if sources:
            assert len(text) < len(body)
        return mask(text, names, sources)

    monkeypatch.setattr(hider, "mask", measured)
    note = body + source + "\n//home/zork is a file:// path"
    assert hider.hide(note) == "~/src\n" * 5000 + source + "\n//home/zork is a // path"
