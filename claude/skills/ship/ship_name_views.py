"""Find both halves of a name even when one line is withheld for a code."""

import html
import re
from urllib.parse import unquote

from ship_edits import place, rewrite

ESCAPE = re.compile(r"(?:%[0-9a-fA-F]{2})+|&nbsp;")


def name_views(text, scan, names):
    """Scan both spellings and report matches in the original coordinates."""
    yield from scan(text, names, across=True)
    edits = (
        (*m.span(), html.unescape(m[0]) if m[0][0] == "&" else unquote(m[0]))
        for m in ESCAPE.finditer(text)
    )
    decoded, layers = rewrite(text, (), edits)
    if layers:
        for a, b, *mark in scan(decoded, names, across=True):
            yield *place(layers, a, b), *mark
