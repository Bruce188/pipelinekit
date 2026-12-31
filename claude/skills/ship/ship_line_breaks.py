"""Line endings and empty rows in split character codes."""

# And behind them: the end of a quote or of a table row.
TAIL = " \t\"'|+"
# Anchor the optional tail at its first and last non-space marks. Otherwise
# every partition of a run of spaces is tried before rejecting the line.
EDGE = rf"[{TAIL.strip()}]"
END = rf"[^\S\r\n]*(?:{EDGE}(?:[{TAIL}]*{EDGE})?[^\S\r\n]*)?(?:\r\n?|\n)"


def css_rows(lines, prefix):
    """Treat prefix-only rows as empty without stripping the space before
    a backslash. That space would otherwise rule out a split CSS escape."""
    plain = ["" if prefix.fullmatch(line) else line for line in lines]
    if plain != lines:
        return plain
