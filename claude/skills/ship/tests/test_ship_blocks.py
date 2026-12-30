"""Block boundaries for coverage declarations."""

import random
from pathlib import Path

import parser_cases
import pytest

LABEL = "Covers: alpha"


def check(body, accepted, reason=""):
    errors = []
    names = list(parser_cases.covered_names(body, [], errors))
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
    lines = body.splitlines()
    tokens = md.parse(body)
    if len(lines) > 1 and lines[-2].strip():
        # A standalone item can start coverage only after ordinary prose.
        # Check the new item independently with markdown-it. Ship also
        # excludes ambiguous markup and code in the surrounding block.
        from ship_blocks import visible_lines

        previous = list(visible_lines(body))[-2]
        if previous[3]:
            return False
        if not any(
            t.type == "list_item_open" and t.map[0] == len(lines) - 1 for t in tokens
        ):
            return False
    quoted = items = 0
    for token in tokens:
        if token.tag == "li":
            items += token.nesting
        # A complete tag at column zero inside a lazy list paragraph
        # starts a new top-level HTML block in cmark-gfm. Reparse from
        # that boundary to check indentation under both readings.
        if items and token.type == "paragraph_open":
            start, end = token.map
            for i in range(start + 1, end):
                if (
                    lines[i].startswith("<")
                    and md.parse(lines[i])[0].type == "html_block"
                ) and not ordinary_paragraph(md, "\n".join(lines[i:])):
                    return False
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
        "unticked",
        "judge record",
        "release title",
        "needs-owner",
        "gh pr merge",
    ):
        assert term in limits


@pytest.mark.parametrize("suffix", ["---", "==="])
def test_dedented_underline(suffix):
    check(f"- {LABEL}\n{suffix}", True)


def test_disputed_html_after_lazy_quote():
    check(f"> q\n    - deep\n<br>\n<!X\n\n{LABEL}\n>", False)


def test_empty_item_blank():
    check(f"- \n  \n\n    {LABEL}", False)
    check(f"- > *\n\n    code\n<br>\n```\n\n{LABEL}", False)


def test_complete_tag_can_end_a_list():
    check(f"1. item\n</pre>\n\n\t{LABEL}", False, "indented code")


def test_random_hidden_keywords():
    """Optional differential check, with no runtime parser dependencies."""
    from parser_cases import closed_by, partial_issues

    md = pytest.importorskip("markdown_it").MarkdownIt("commonmark")
    render = pytest.importorskip("cmarkgfm").markdown_to_html
    rng = random.Random(522)
    prefixes = ["", "  ", "\t", "    ", "- ", "> ", "- > "]
    fragments = [
        "text",
        "- item",
        "2. more",
        ">",
        "> q",
        "# Note",
        "---",
        "===",
        "~~~",
        "```sh",
        "<br>",
        "<div>",
        "<!--",
        "-->",
        "<!X",
        "",
        "    code",
    ]
    for _ in range(5000):
        lines = [
            rng.choice(prefixes) + rng.choice(fragments)
            for _ in range(rng.randrange(1, 9))
        ]
        if rng.randrange(2):
            lines.append("")
        lines.append(rng.choice(prefixes) + LABEL)
        body = "\n".join(lines)
        html, seen, _ = render(body).partition(LABEL)
        # cmark-gfm omits raw HTML by default. markdown-it exposes leaf
        # blocks and quote source ranges directly.
        hidden = not seen or any(
            html.count(f"<{tag}>") > html.count(f"</{tag}>")
            for tag in ("blockquote", "pre")
        )
        for token in md.parse(body):
            if token.type in ("code_block", "fence", "html_block"):
                hidden |= LABEL in token.content
            if token.type == "blockquote_open":
                hidden |= token.map[1] == len(lines)
        if hidden:
            check(body, False)
            assert not partial_issues(body.replace(LABEL, "Part of #1")), body
            assert not closed_by(body.replace(LABEL, "Closes #1")), body
