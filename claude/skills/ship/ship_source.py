"""Source fragments the export can restore after checking the whole text."""

import re

from ship_homes import NEIGHBOUR
from ship_line_breaks import END as ROW_END

HOME_LEFT = re.compile(
    r"[\\/](?:home|users|documents and settings)[\\/]+[^\\/\s]", re.I
)

# file:///x is the path /x. A bare scheme stays, but the scan reads it as //.
FILE_START = r"(?://(?=[A-Za-z]:\\+Users\\)|(?://)?(?=[\\/]))"
FILE_URL = re.compile(rf"\bfile:{FILE_START}", re.I)
END = r"(?:[\s\"'`,)]|\{path\}|\Z)"
SOURCE_URL = re.compile(rf"\bfile:(?!//{END}){FILE_START}", re.I)
BARE_URL = re.compile(r"\bfile:(?=//)", re.I)
WORD_BOUNDARY = re.compile(r"\\b(?i:and(?:\|or)?)\\b")
DECORATOR = re.compile(r"[nt]@pytest\.mark\.skip(?:if)?")
SOURCE = re.compile(
    rf"(?i:\bfile://){END}|{WORD_BOUNDARY.pattern}|\\{DECORATOR.pattern}"
)


def decorator(m):
    """A literal newline or tab escape followed by a test decorator."""
    return (
        DECORATOR.fullmatch(m[0])
        and m.string[m.start() - 1 : m.start()] == "\\"
        and m.string[m.end() : m.end() + 1] != "/"
    )


def adjacent_homes(text, home):
    """The colon in a file URL introduces a path even inside a table row."""
    matches = []
    # HOME accepts spaces in a folder name. Bound it before another cell
    # or URL so its first slash cannot end the preceding folder name.
    boundary = re.compile(r"[|\r\n]|[+]?(?:https?|file)://", re.I)
    row_end = re.compile(ROW_END)
    for scheme in re.finditer(r"(?<=[|+])file://(?=/(?:home|Users)/)", text, re.I):
        start = scheme.end()
        stop = boundary.search(text, start)
        # Keep the operator visible to the same matcher used after stripping file://.
        cell = (
            text[scheme.start() - 1] + text[start : stop.start() if stop else len(text)]
        )
        # Leave partial matches (e.g. the start of an email address)
        # to the scan that masks overlapping private text together.
        path = home.match(cell, 1)
        if not path:
            continue
        end = start + path.end() - 1
        # A name at a line break can continue on the next line.
        if path.end() == len(cell) and row_end.match(text, end):
            continue
        # Mask concatenated homes together in the normal scan. Replacing
        # only the first one here would erase the next one's left boundary.
        if NEIGHBOUR.match(cell, path.end()):
            continue
        if path.end() == len(cell) or cell[path.end()] in "/\\":
            matches.append((scheme.start(), end, "~", "a home folder"))
    return matches


def safe_regex(line, shown, scan):
    """Check the visible spelling too. Invisible characters can split a path."""
    if HOME_LEFT.search(line):
        return False
    return shown == line or not (
        HOME_LEFT.search(shown) or any(scan(shown, sources=True))
    )


def source_mask(hider, text, strict, names, source):
    """Reuse masked lines when only a few can change. A spaced name or a
    terminal string can span lines, so keep those texts together."""
    if (
        len(text) >= 65536
        and not hider.spaced
        and not re.search(r"[\r\x1b\x90-\x9f]", text)
    ):
        rows = text.split("\n")
        changed = [i for i, row in enumerate(rows) if source.search(row)]
        if (
            len(changed) <= 16
            and sum(len(rows[i]) for i in changed) < len(text) // 2
            and text.count("\n") == strict.count("\n")
        ):
            parts = strict.split("\n")
            for i in changed:
                # A line can depend on its neighbours, e.g. after GET.
                if hider.mask(rows[i], names)[0] != parts[i]:
                    break
                line, bad = hider.mask(rows[i], names, True)
                if bad is None:
                    break
                if not bad and not hider.check(line, sources=True)[0]:
                    parts[i] = line
            else:
                return "\n".join(parts), set()
    return hider.mask(text, names, True)
