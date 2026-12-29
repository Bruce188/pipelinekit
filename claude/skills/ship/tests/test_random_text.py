"""Generate punctuation and words independently of the Markdown scanner."""

import random
import string
from pathlib import Path

from ship_checks import covered_names
from ship_links import closed_by, partial_issues

TOKENS = (
    list(string.punctuation + string.ascii_letters + string.digits)
    + [
        " ",
        "  ",
        "\t",
        "\n",
        "\n\n",
        "- ",
        "+ ",
        "* ",
        "1. ",
        "2) ",
        "|",
        "[^1]",
        "]:",
        "style",
        "script",
        "template",
        "title",
        "textarea",
        "svg",
        "iframe",
        "span",
        "hidden",
        "href=",
        "class=",
        "id=",
        "alt=",
        "src=",
        "title=",
    ]
    + list(string.punctuation + "     \n\n\n\t") * 2
)
KEYS = ("Part of #37", "Closes #37", "Covers: alpha")


def generate(rng):
    parts = rng.choices(TOKENS, k=rng.randrange(1, 25))
    marker = rng.choice(KEYS)
    parts.insert(
        rng.randrange(len(parts) + 1),
        rng.choice(("", " ", "\n", "\n\n")) + marker + rng.choice(("", " ", "\n")),
    )
    return "".join(parts), marker


def counts(body, marker):
    if marker == KEYS[0]:
        return bool(partial_issues(body))
    if marker == KEYS[1]:
        return bool(closed_by(body))
    return bool(list(covered_names(body, [])))


def test_random_text():
    rng = random.Random(523)
    # cmark-gfm without/with footnotes, markdown-it, then the ship decision.
    flags = Path(__file__).with_name("random_text.txt").read_text().splitlines()
    assert len(flags) == 200
    for row in flags:
        body, marker = generate(rng)
        assert counts(body, marker) == (row[3] == "1"), body
        assert row[3] == "0" or row[:3] == "111", body
