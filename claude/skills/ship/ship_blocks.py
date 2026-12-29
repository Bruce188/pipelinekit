"""CommonMark block boundaries for issue links and acceptance declarations."""

import re

LIST_MARKER = re.compile(r"(?:[-+*]|\d{1,9}[.)])( +)")
FENCE = re.compile(r"(`{3,})(?!`)[^`]*|(~{3,}).*")
# CommonMark HTML blocks 1–5 have explicit terminators. Types 6 and 7
# consume everything up to the next blank line, even apparent fences.
BLANK = re.compile("^$")
TAG_NAMES = """
    address article aside base basefont blockquote body caption center col colgroup
    dd details dialog dir div dl dt fieldset figcaption figure footer form frame
    frameset h1 h2 h3 h4 h5 h6 head header hr html iframe legend li link main menu
    menuitem nav noframes ol optgroup option p param search section summary table
    tbody td tfoot th thead title tr track ul
"""
BLOCK_TAGS = frozenset(TAG_NAMES.split())
TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9-]*)(?= |/?>|$)")
COMPLETE_TAG = re.compile(
    r"""(?:</[a-zA-Z][\w-]* *>|<[a-zA-Z][\w-]*"""
    r"""(?: +[a-zA-Z_:][\w.:-]*(?: *= *(?:"[^"]*"|'[^']*'|[^ "'=<>`]+))?)* */?>) *""",
    re.ASCII,
)
RAW_TAG = r"(?:pre|script|style|textarea)"
HTML_BLOCKS = (
    (
        re.compile(r"<" + RAW_TAG + r"(?= |>|$)", re.I | re.ASCII),
        re.compile(r"</" + RAW_TAG + ">", re.I | re.ASCII),
    ),
    (re.compile(r"<!--"), re.compile(r"-->")),
    (re.compile(r"<\?"), re.compile(r"\?>")),
    (re.compile(r"<![a-zA-Z]"), re.compile(r">")),
    (re.compile(r"<!\[CDATA\["), re.compile(r"\]\]>")),
)
THEMATIC = re.compile(r"(?:(?:- *){3,}|(?:_ *){3,}|(?:\* *){3,})$")
HEADING = re.compile(r"#{1,6}(?: |$)")
UNDERLINE = re.compile(r" {0,3}(?:=+|-+) *$")


def block_end(content, paragraph):
    """Recognize openers only at the content edge of a Markdown container."""
    if fence := FENCE.fullmatch(content):
        mark = fence[1] or fence[2]
        return "code fence", re.compile(rf"^ {{0,3}}{mark}{mark[0]}* *$")
    if content.startswith("<"):
        for start, stop in HTML_BLOCKS:
            if start.match(content):
                kind = "HTML comment" if content.startswith("<!--") else "HTML block"
                return kind, stop
        tag = TAG.match(content)
        if (tag and tag[1].lower() in BLOCK_TAGS) or (
            not paragraph and COMPLETE_TAG.fullmatch(content)
        ):
            return "HTML block", BLANK
    return "", None


def interrupts_paragraph(text):
    return (
        text.startswith(">")
        or re.match(r"(?:[-+*]|0*1[.)]) +\S", text)
        or block_end(text, True)[0]
        or HEADING.match(text)
        or THEMATIC.match(text)
    )


def block_lines(lines):
    """Match existing containers before opening new containers and leaves.

    Each list item requires a relative indentation. A quote (None) requires
    a fresh marker, except on lazy paragraph continuations.
    """
    containers = []
    end = uncertain = None
    block = ""
    paragraph = empty_item = ambiguous_comment = False
    separated = True
    for number, raw in enumerate(lines, 1):
        line = raw.expandtabs(4)
        edge = 0
        for depth in range(len(containers)):
            width = containers[depth]
            if width is None:
                marker = re.match(r" {0,3}> ?", line[edge:])
                if not marker:
                    break
                edge += marker.end()
            elif line.startswith(" " * width, edge):
                edge += width
            elif line[edge:].strip(" ") or empty_item:
                break
        else:
            depth = len(containers)

        content = line[edge:]
        label = content.lstrip(" ")
        indent = len(content) - len(label)
        if depth < len(containers):
            # Only a paragraph can survive missing container prefixes.
            if (
                paragraph
                and label
                and (
                    indent >= 4
                    or not (
                        interrupts_paragraph(label) or LIST_MARKER.match(label + " ")
                    )
                )
            ):
                reason = "quote" if None in containers else "lazy continuation"
                yield number, raw, label, reason
                continue
            if end and block == "code fence" and None not in containers:
                uncertain = sum(containers)
            del containers[depth:]
            paragraph = False
            end = None

        empty_item = False
        if not label:
            if end is BLANK:
                end = None
            paragraph = False
            separated = True
            yield number, raw, "", ""
            continue

        reason = ""
        if end:
            reason = block
            if end.search(content):
                end = None
        else:
            while indent < 4 and not THEMATIC.match(label):
                if label.startswith(">"):
                    containers.append(None)
                    consumed = 1 + label.startswith("> ")
                else:
                    marker = LIST_MARKER.match(label + " ")
                    if not marker or (paragraph and not interrupts_paragraph(label)):
                        break
                    empty_item = marker.end() > len(label)
                    padding = len(marker[1])
                    consumed = marker.end()
                    if empty_item or padding > 4:
                        consumed += 1 - padding
                    containers.append(indent + consumed)
                paragraph = False
                uncertain = None
                edge += indent + consumed
                content = line[edge:]
                label = content.lstrip(" ")
                indent = len(content) - len(label)

            continuing = paragraph
            if indent >= 4:
                reason = "indented code"
            elif HEADING.match(label) or THEMATIC.match(label):
                reason = "heading or thematic break"
            else:
                block, end = block_end(label, paragraph)
                reason = block
                if end and block != "code fence" and end.search(label):
                    end = None
                if block:
                    uncertain = None
                elif uncertain is not None and edge + indent >= uncertain:
                    reason = "ambiguous indentation after unclosed list fence"
                elif separated:
                    uncertain = None
            paragraph = bool(label) and (
                not reason or (continuing and reason == "indented code")
            )
            if continuing and UNDERLINE.fullmatch(content):
                paragraph = False
        if None in containers:
            reason = "quote"
        separated = False
        if ambiguous_comment or reason == "HTML comment":
            if "-->" in line:
                ambiguous_comment = "<!--" in line.rsplit("-->", 1)[1]
            if ambiguous_comment and not reason:
                reason = "ambiguous HTML comment"
        if not reason and number < len(lines):
            following = lines[number].expandtabs(4)
            if following.startswith(" " * edge) and UNDERLINE.fullmatch(
                following, edge
            ):
                reason = "setext heading"
        yield number, raw, label, reason
