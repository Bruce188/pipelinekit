"""Issue and coverage declarations must be visible to a reader."""

from ship_links import closed_by, wanted


def test_attributes():
    body = 'text <a title="Part of #1">x</a>\n\nCovers: one'
    assert wanted("feat/1-thing", body) == ([1], {}, None)
    assert not closed_by('text <img alt="Closes #4">')


def test_inline_markup():
    for wrapper in (
        '<a title="{}">',
        "<!-- {} -->",
        "<?x {} ?>",
        "<!X {}>",
        "<![CDATA[{}]]>",
        '[label](a(b) "{}")',
        "[label](<{}>)",
    ):
        assert closed_by("text " + wrapper.format("Closes #1") + " Closes #2") == {2}
    assert closed_by("text <a>Closes #3</a>") == {3}
