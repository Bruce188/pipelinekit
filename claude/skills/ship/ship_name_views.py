"""Find both halves of a name even when one line is withheld for a code."""

import html
import re
from urllib.parse import unquote

from ship_edits import place, rewrite

ESCAPE = re.compile(
    r"(?:%[0-9a-fA-F]{2})+|&nbsp;|&#(?:0*[0-9]{1,7}|[xX]0*[0-9a-fA-F]{1,6});"
    r"|\\u[0-9a-fA-F]{4}"
)


def decode(code):
    if code.startswith("\\"):
        return chr(int(code[2:], 16))
    if code.startswith("&#"):
        # Bound decimal conversion even for arbitrarily padded entities.
        code = re.sub(r"^(&#[xX]?)0+(?=[0-9a-fA-F])", r"\1", code)
    return html.unescape(code) if code.startswith("&") else unquote(code)


def name_views(text, scan, names):
    """Scan both spellings and report matches in the original coordinates."""
    yield from scan(text, names, across=True)
    edits = ((*m.span(), decode(m[0])) for m in ESCAPE.finditer(text))
    decoded, layers = rewrite(text, (), edits)
    if layers:
        for a, b, *mark in scan(decoded, names, across=True):
            yield *place(layers, a, b), *mark
