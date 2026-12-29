"""Replay seed 523522 without installing either reference renderer."""

import random
from pathlib import Path

from ship_blocks import visible_lines
from ship_checks import coverage_lines
from ship_links import closed_by, partial_issues

keywords = ["Part of #37", "Closes #37", "Covers: alpha"]
prefix = [
    "",
    "",
    " ",
    "  ",
    "   ",
    "    ",
    "\t",
    "- ",
    "-\t",
    "+ ",
    "> ",
    "- > ",
    "1. ",
    "2) ",
    "10. ",
]
pieces = [
    "",
    "text",
    "~~~",
    "```sh",
    "```",
    "~~~x",
    "> q",
    "- item",
    "1. a",
    "2) b",
    "10. item",
    "# Note",
    "---",
    "===",
    "<div>",
    "<pre>",
    "</pre>",
    "<br>",
    "<!--",
    "-->",
    "text <!--",
    "x `a",
    "b`",
    "x ``a",
    "b``",
    "[a]: b",
    '[b]: /url "title"',
    'a <i title="',
    '">end',
    "\\`x",
    "    code",
    "\tx",
    "- > # Note",
    "- > ---",
    "- ```\n  a",
    "2) > hello",
    "",
]
wrappers = ["{}"] * 9 + [
    'text <a title="{}">a</a>',
    '<img alt="{}">',
    "text <!-- {} -->",
    "`{}`",
    "``{} ``",
    "x `a\n{}\n2) x\nb`",
    "x ``a\n{}\n10. x\nb``",
    'x \\<i title="{}">',
    'x \\\\<i title="{}">',
    'a <b title="x\n{}\n">',
    '[x](url "{}")',
    '[x](url "x\n{}\ny")',
    '[a]: b "{}"',
    "<?x {} ?>",
    "<!X {}>",
    "x <![CDATA[{}]]>",
    "```\n{}\n```",
    "> {}",
    "- > # Note\n  ~~~\n\n  {}",
    "Covers: `a\n{}`",
    'Covers: <i title="\n{}">',
]


def generate(rng):
    def block():
        return rng.choice(prefix) + rng.choice(pieces)

    lines = [block() for _ in range(rng.randrange(7))]
    if rng.randrange(3) == 0:
        lines.append("")
    lines.append(rng.choice(prefix) + rng.choice(wrappers))
    lines.extend(block() for _ in range(rng.randrange(4)))
    body = "\n".join(lines).replace("\n", rng.choice(["\n", "\r\n"]))
    marker = rng.choice(keywords)
    return body.format(marker), marker


def test_seeded_visibility():
    # One row per generated marker. The first two flags record text outside
    # quotes and code in markdown-it-py and cmarkgfm respectively. The last
    # records the helper's decision, including conservative refusals.
    expected = Path(__file__).with_name("visibility.txt").read_text().splitlines()
    rng = random.Random(523522)
    assert len(expected) == 240
    for flags in expected:
        body, marker = generate(rng)
        row = next(row for row in visible_lines(body) if marker in row[1])
        number, raw, _, reason, shown = row
        visible = not reason and marker in shown
        assert visible == (flags[2] == "1"), body
        if marker == "Covers: alpha":
            accepted = any(
                n == number and match and not why
                for n, _, match, why in coverage_lines(body)
            )
        elif marker == "Closes #37":
            accepted = bool(closed_by(body))
        else:
            accepted = bool(partial_issues(body))
        if flags[:2] != "11":
            assert not visible and not accepted, body
        elif not visible:
            assert reason or "\x00" in shown, raw
