"""Source fragments the export can restore after checking the whole text."""

import re

# file:///x is the path /x. A bare scheme stays, but the scan reads it as //.
FILE_URL = re.compile(r"\bfile:(?://)?(?=[\\/])", re.I)
END = r"(?:[\s\"'`,)]|\{path\}|\Z)"
SOURCE_URL = re.compile(rf"\bfile:(?!//{END})(?://)?(?=[\\/])", re.I)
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
    for scheme in re.finditer(r"(?<=[|+])file:(?=///home/)", text, re.I):
        if path := home.match(text, scheme.end()):
            matches.append((scheme.start(), path.end(), "~", "a home folder"))
    return matches
