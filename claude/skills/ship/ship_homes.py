"""Home folders inferred from filesystem paths in exported text."""

import re

PART = r"[^\\/\s\"'`<>|:*?,;()\[\]{}]+"
# \\server or \\server\C$, the hidden share of a drive.
SHARE = rf"\\{{2,}}{PART}(?:\\+[A-Za-z]\$)?"
DRIVE = "(?:(?:cygdrive/)?[a-z]/)?"
CAPITAL = r"(?!_)[^\W\da-z]"
# Unknown names need a filesystem signal: lowercase /users/ is common in API
# routes, and prose after a path is not a name.
START = (
    # A compiler flag, a grep's line number and a remote editor authority also
    # introduce absolute paths, repository components never do.
    r"""(?=[\\/v]|[A-Za-z]:)(?:(?<![^\s=:("'<>|+\x60\[{,;])|(?<=-[IL])|(?<=[0-9]-)|(?<=[\s"'][+-])|vscode-remote://[^/\s]+)"""
)
ROOT = r"(?:/(?:Users|home)/|[A-Za-z]:\\+Users\\+)"
# A neighbouring home can start before the next slash (a drive letter)
# or at that slash. Keep the separator outside the first match.
PATH = (
    r"(?P<path>"
    # In a sum, another operand or trailing prose is outside the path.
    rf"(?<=\+){ROOT}[\w.-]+(?=\+|[ \t]+(?:"
    rf"(?:is|or|in|was|with|for|to|on)\b|and[ \t]+(?![ \t]|{CAPITAL})))"
    r"|"
    # In a standalone path "and" can be part of the folder name.
    rf"{ROOT}[\w.-]+?(?=\+~|[+]?{ROOT}|\s+(?:{ROOT}|"
    # A web address starts just beyond the end of the scanned region.
    rf"and[ \t]+(?:{ROOT}|[\w.]+\(|\Z)))"
    r"|"
    rf"(?:[\\/]+(?:wsl\$|wsl\.localhost)[\\/]+{PART}|{SHARE})?"
    r"(?:(?:[A-Za-z]:|[\\/]+mnt[\\/]+[a-z])[\\/]+(?i:Users|Documents and Settings)"
    # /c/Users in Git Bash, /cygdrive/c/Users in Cygwin.
    r"|[\\/]+(?:home|(?:(?:cygdrive[\\/]+)?[a-z][\\/]+)?Users))[\\/]+(?![\\/])"
    r"(?:\\+[^\w/\\\r\n]|[^\\/\r\n,;|]|,(?!\s))+?"
    r"(?<!\s)(?=/|\\+\w)"
    # A name with a space at the end of a path: both words start with a capital, and
    # a quote or the end of the line follows.
    rf"|/(?:home|{DRIVE}Users)/(?:{CAPITAL}[\w.-]*(?: {CAPITAL}[\w.-]*){{1,2}}"
    r"(?=[\"'\x60]|[ \t]*(?:[\r\n]|\Z))|[\w.-]+)"
    rf"|(?:[A-Za-z]:|{SHARE})\\+Users\\+[^\\\r\n,;|]+"
    r")"
)

HOME = re.compile(START + PATH)
NEIGHBOUR = re.compile(PATH)


def find_homes(text, start=0, stop=None):
    """Only allow a path without a left boundary immediately after a home."""
    if stop is None:
        stop = len(text)
    while match := HOME.search(text, start, stop):
        yield match
        start = match.end()
        while following := NEIGHBOUR.match(text, start, stop):
            yield following
            start = following.end()
