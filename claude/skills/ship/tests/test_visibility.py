"""Issue and coverage declarations must be visible to a reader."""

from ship_links import closed_by, partial_issues, wanted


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


def test_ordered_continuation():
    assert not partial_issues("`a\nPart of #1\n2) x\nend`")


def test_interruptions():
    for marker in ("1)", "1.", "-", "*", "+"):
        assert partial_issues(f"`a\nPart of #1\n{marker} x\nend`") == [1]
    for marker in ("2)", "10.", "    "):
        assert not partial_issues(f"``a\nPart of #1\n{marker} x\nend``")
