"""Block boundaries for coverage declarations."""

import random
from pathlib import Path

import pytest
import ship_checks

LABEL = "Covers: alpha"


def check(body, accepted, reason=""):
    errors = []
    names = list(ship_checks.covered_names(body, [], errors))
    assert bool(names) == accepted, (body, names, errors)
    if not accepted:
        number = body[: body.index(LABEL)].count("\n") + 1
        assert len(errors) == 1 and f"line {number} (" in errors[0], body
        assert reason in errors[0], errors


@pytest.mark.parametrize("span", ["`<!--`", "```x```"])
def test_inline(span):
    check(f"See {span} here.\n\n{LABEL}", True)
    check(f"{span} here.\n\n{LABEL}", True)


def test_list_fence():
    check(f"- ```sh\n  code\n```\n\n{LABEL}", False, "code fence")


def test_uncertain_list_indent():
    check(f"- ```\ncode\n\n  {LABEL}", False, "ambiguous indentation")


def test_declaration():
    check(f"<!X\n\n{LABEL}\n>", False, "HTML block")


@pytest.mark.parametrize(
    ("prefix", "accepted"),
    [
        ("", True),
        ("   ", True),
        ("    ", False),
        ("> quote\ntext\n2. item\n\n    ", True),
        ("  1. a\n- \n    ~~~\n\n  ", False),
        ("title\n-\n<x>\n- item\n\n    ", False),
        ("- \n\n    ", False),
        ("abc\n    ~~~\n2. item\n\n    ", False),
        ("-\n    ~~~\n\n  ", False),
        ("\t", False),
        ("- ", True),
        ("+ ", True),
        ("1) ", True),
        ("2. ", True),
        ("- - ", True),
        ("-     ", False),
        ("- \t", True),
        ("- item\n\n    ", True),
        ("- item\n\n      ", False),
        ("- item\n  - sub\n\n    ", True),
        ("text\n", False),
        ("text\n\n", True),
        ("text\r\n\t\r\n", True),
        ("> ", False),
        ("> - ", False),
        ("- > ", False),
        ("> q\n", False),
        ("> q\n\n", True),
        ("> ~~~\n\n", True),
        ("```\n\n", False),
        ("~~~sh\n\n", False),
        ("~~~~\n~~~\n\n", False),
        ("~~~\n~~~~\n\n", True),
        ("```\n~~~\n\n", False),
        ("```\n    ```\n\n", False),
        ("    ```\n\n", True),
        ("- ~~~\n  ~~~\n\n", True),
        ("- ~~~\n~~~\n\n", False),
        ("- - ~~~\n  ~~~\n\n  ", False),
        ("<pre>\n\n", False),
        ("<SCRIPT>\n</script>\n\n", True),
        ("<style>\n\n", False),
        ("<textarea>\n\n", False),
        ("<!--\n\n", False),
        ("<!-- -->\n\n", True),
        ("<?pi\n\n", False),
        ("<?pi?>\n\n", True),
        ("<!DOCTYPE\n\n", False),
        ("<!X>\n\n", True),
        ("<![CDATA[\n\n", False),
        ("<![CDATA[]]>\n\n", True),
        ("<div>\n~~~\n\n", True),
        ('<x-tag id="1">\n~~~\n\n', True),
        ("<div>\n", False),
        ("<x-tag>\n", False),
        ("inline `<!--`\n\n", True),
        ("```a```\n\n", True),
        ("Part of #1\n", True),
        ("Closes #1\n", True),
    ],
)
def test_blocks(prefix, accepted):
    check(prefix + LABEL, accepted)


def random_body(rng):
    fence = rng.choice("`~") * rng.randint(3, 6)
    closer = fence[0] * (len(fence) + rng.choice([-1, 0, 1]))
    fragments = [
        "paragraph",
        "```x```",
        "see `<!--`",
        "- item",
        "- item\n  + nested",
        "1. item",
        "\tcode",
        "    code",
        "> quote",
        "> " + fence,
        "",
        fence + "sh",
        closer,
        fence + "\ncode\n" + closer,
        "- " + fence + "\n  code\n" + rng.choice(["", "  "]) + closer,
        "<pre>",
        "</pre>",
        "<!--",
        "-->",
        "<?pi",
        "?>",
        "<!X",
        ">",
        "<![CDATA[",
        "]]>",
        "<div>",
        "<custom-tag a='b'>",
    ]
    parts = [rng.choice(fragments) for _ in range(rng.randint(0, 7))]
    lead = rng.choice(["", " ", "  ", "    ", "\t", "- ", "- - ", "> ", "1. ", "-\t"])
    parts.append(lead + LABEL)
    body = parts[0]
    for part in parts[1:]:
        body += rng.choice(["\n", "\n\n", "\n\t\n"]) + part
    return body.replace("\n", rng.choice(["\n", "\r\n"]))


def ordinary_paragraph(md, body):
    # The generator puts one declaration last, without issue introductions.
    # Require a blank separator independently of the Markdown token type.
    lines = body.splitlines()
    tokens = md.parse(body)
    if len(lines) > 1 and lines[-2].strip():
        return False
    quoted = 0
    for token in tokens:
        if token.tag == "blockquote":
            quoted += token.nesting
        if token.type == "paragraph_open" and token.map[0] == len(lines) - 1:
            return not quoted
    return False


def test_random_blocks():
    md = pytest.importorskip("markdown_it").MarkdownIt("commonmark")
    rng = random.Random(523)
    for _ in range(5000):
        body = random_body(rng)
        check(body, ordinary_paragraph(md, body))


def test_lazy_quote_continuation():
    check(f"> quote\n</pre>\n<pre>\n\n{LABEL}", False, "HTML block")


def test_heading():
    check(f"{LABEL}\n===", False, "heading")


@pytest.mark.parametrize(
    "doc", ["claude/skills/ship/SKILL.md", "docs-source/shipping.md"]
)
def test_merge_window(doc):
    text = (Path(__file__).resolve().parents[4] / doc).read_text()
    limits = next(line for line in text.splitlines() if "last read" in line)
    for term in (
        "closing list",
        "CI",
        "base",
        "requested changes",
        "test record",
        "criterion",
        "gh pr merge",
    ):
        assert term in limits


@pytest.mark.parametrize("suffix", ["---", "==="])
def test_dedented_underline(suffix):
    check(f"- {LABEL}\n{suffix}", True)
