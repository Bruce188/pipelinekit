"""CommonMark block boundaries for issue links and acceptance declarations."""

import re
from bisect import bisect_right
from itertools import groupby, repeat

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


def block_readings(body):
    """Require both readings of a dedented complete tag to allow prose.

    cmark can start type 7 HTML outside an unmatched container where
    markdown-it continues the paragraph. The two leaves may then hide
    different block openers, even across a blank line.
    """
    text = body if isinstance(body, str) else ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    # Deep indentation can also end a lazy paragraph in markdown-it.
    readings = (
        parse_blocks(lines, lazy_tags=True, lazy_indent=True),
        parse_blocks(lines, lazy_tags=True, lazy_indent=False),
        parse_blocks(lines, lazy_tags=False, lazy_indent=True),
    )
    references = set()
    if any("]:" in line for line in lines):
        # cmark keeps the definition in the paragraph until it closes.
        # markdown-it starts a fresh block immediately after the definition.
        readings += (
            parse_blocks(
                lines, lazy_tags=True, lazy_indent=True, definitions=references
            ),
        )
    return [list(reading) for reading in readings], references


def block_rows(readings):
    disputed_fence = False
    for rows in zip(*readings, strict=True):
        if len(readings) > 3 and bool(rows[-1][3]) != bool(rows[0][3]):
            number, raw, label, reason, continues = rows[-1]
            disputed_fence = reason == "code fence"
            if reason == "link definition":
                yield rows[-1]
            else:
                yield (
                    number,
                    raw,
                    label,
                    "ambiguous block after link definition",
                    continues,
                )
            continue
        # A dedented line can end the disputed list fence. Require a
        # clear return to the outer margin before accepting its content.
        if disputed_fence and rows[0][2]:
            disputed_fence = False
            number, raw, label, reason, continues = rows[0]
            if raw.startswith((" ", "\t")) and not reason:
                yield (
                    number,
                    raw,
                    label,
                    "ambiguous indentation after link definition",
                    continues,
                )
                continue
        for row in rows:
            if row[3]:
                yield row
                break
        else:
            yield rows[0]


def parse_blocks(lines, *, lazy_tags, lazy_indent, definitions=None):
    """Match existing containers before opening new containers and leaves.

    Each list item requires a relative indentation. A quote (None) requires
    a fresh marker, except on lazy paragraph continuations.
    """
    definition_end = 0
    containers = []
    end = uncertain = None
    block = ""
    paragraph = empty_item = ambiguous_comment = False
    separated = True
    disputed_quote = False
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
            elif (
                empty_item
                and depth == len(containers) - 1
                and not line[edge:].strip(" ")
            ):
                break
            elif line.startswith(" " * width, edge):
                edge += width
            elif line[edge:].strip(" "):
                break
        else:
            depth = len(containers)

        content = line[edge:]
        label = content.lstrip(" ")
        indent = len(content) - len(label)
        if (
            lazy_tags
            and depth < len(containers)
            and None in containers[depth:]
            and indent >= 4
        ):
            # An indented line without the quote prefix can still be
            # absorbed by a quoted list in markdown-it.
            disputed_quote = True
        if depth < len(containers):
            # Only a paragraph can survive missing container prefixes.
            if (
                paragraph
                and label
                and (
                    (indent >= 4 and lazy_indent)
                    or (
                        indent < 4
                        and not (
                            interrupts_paragraph(label)
                            or LIST_MARKER.match(label + " ")
                            or (not lazy_tags and COMPLETE_TAG.fullmatch(label))
                        )
                    )
                )
            ):
                reason = "quote" if None in containers else ""
                yield number, raw, label, reason, True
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
            disputed_quote = False
            yield number, raw, "", "", False
            continue

        continuing = False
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
            if (
                definitions is not None
                and not paragraph
                and indent < 4
                and number > definition_end
                and label.startswith("[")
            ):
                definition_end = reference_end(lines, number, label, definitions)
            if number <= definition_end:
                reason = "link definition"
            elif indent >= 4:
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
                not reason
                or reason.startswith("ambiguous")
                or (continuing and reason == "indented code")
            )
            if continuing and UNDERLINE.fullmatch(content):
                paragraph = False
        if (None in containers or disputed_quote) and not reason:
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
        yield number, raw, label, reason, continuing and paragraph


# Inline constructs are consumed left to right. A delimiter in an attribute
# cannot open a span, and a delimiter inside code cannot open an HTML tag.
INLINE_HTML = re.compile(
    r"""</[a-zA-Z][a-zA-Z0-9-]*\s*>"""
    r"""|<[a-zA-Z][a-zA-Z0-9-]*(?:\s+[a-zA-Z_:][\w.:-]*"""
    r"""(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>\x00-\x1f`]+))?)*\s*/?>"""
    r"|<!--(?:>|->|.*?-->)|<\?.*?\?>|<!\[CDATA\[.*?\]\]>"
    r"|<![A-Za-z]+(?:\s+[^>]*)?>"
    r"|<[A-Za-z][A-Za-z0-9+.\-]{1,31}:[^<>\x00-\x20]*>"
    r"|<[\w.!#$%&'*+/=?^`{|}~-]+@[\w.-]+>",
    re.ASCII | re.S,
)
TITLE = re.compile(
    r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)""", re.S
)
ESCAPE = re.compile(r"\\[!-/:-@\[-`{-~]")
TICKS = re.compile(r"`+")


def destination(text, pos):
    """Return the end of a link destination with balanced parentheses."""
    if text.startswith("<", pos):
        match = re.compile(r"<(?:\\.|[^<>\n\\])*>").match(text, pos)
        return match.end() if match else None
    depth = 0
    while pos < len(text) and ord(text[pos]) > 32:
        if ESCAPE.match(text, pos):
            pos += 2
            continue
        if text[pos] == "(":
            depth += 1
        elif text[pos] == ")":
            if not depth:
                break
            depth -= 1
        pos += 1
    return None if depth else pos


def link_end(text, start):
    pos = re.compile(r"\s*").match(text, start).end()
    end = destination(text, pos)
    if end is None:
        return None
    after = re.compile(r"\s*").match(text, end).end()
    if after > end and (title := TITLE.match(text, after)):
        after = re.compile(r"\s*").match(text, title.end()).end()
    if text.startswith(")", after):
        return after + 1
    return None


def reference_key(label):
    return " ".join(label.split()).casefold()


def inline_ranges(text, references):
    """Collect hidden ranges, folding nested markup into image descriptions."""
    runs = {}
    for run in TICKS.finditer(text):
        runs.setdefault(len(run[0]), []).append(run.start())
    pos = 0
    brackets = []
    ranges = []
    while pos < len(text):
        if ESCAPE.match(text, pos):
            pos += 2
            continue
        end = None
        start = pos
        char = text[pos]
        if char == "`":
            run = TICKS.match(text, pos)
            size = len(run[0])
            offsets = runs.get(size, [])
            index = bisect_right(offsets, pos)
            if index == len(offsets):
                pos = run.end()
                continue
            end = offsets[index] + size
        elif char == "<" and (tag := INLINE_HTML.match(text, pos)):
            end = tag.end()
        elif text.startswith("![", pos):
            brackets.append((pos + 1, True))
            pos += 2
            continue
        elif char == "[":
            brackets.append((pos, False))
        elif char == "]" and brackets:
            opening, image = brackets.pop()
            if text.startswith("(", pos + 1):
                end = link_end(text, pos + 2)
            if not end and references:
                label = LINK_LABEL.match(text, pos + 1)
                key = label[1] if label and label[1] else text[opening + 1 : pos]
                if reference_key(key) in references:
                    end = label.end() if label else pos + 1
            if end:
                start = opening - 1 if image else pos + 1
                while ranges and ranges[-1][0] >= start:
                    ranges.pop()
        if end:
            ranges.append((start, end))
            pos = end
        else:
            pos += 1
    return ranges


def inline_text(text, keep_inline, references):
    pieces = []
    last = 0
    for start, end in inline_ranges(text, references):
        pieces.append(text[last:start])
        if keep_inline:
            # Checklist text is compared verbatim. Collapse multiline markup
            # so its continuation cannot introduce a second checkbox.
            fragment = text[start:end]
            pieces.append(
                " " if fragment.startswith("<!--") else fragment.replace("\n", " ")
            )
        else:
            # Preserve offsets and prevent a match from joining across markup.
            pieces.append(re.sub("[^\n]", "\x00", text[start:end]))
        last = end
    return "".join(pieces) + text[last:]


def paragraphs(reading):
    start = 0
    for index, row in enumerate(reading):
        if index and not row[4]:
            yield start, index
            start = index
    yield start, len(reading)


def checklist_prose(body):
    readings, references = block_readings(body)
    rows = list(block_rows(readings))
    return "\n".join(
        inline_text("\n".join(row[1] for row in rows[start:end]), True, references)
        for start, end in paragraphs(rows)
        if rows[start][3] in ("", "quote")
    )


LINK_LABEL = re.compile(r"\[((?:\\.|[^\[\]\\]){0,999})\]")


def reference_end(lines, number, label, references):
    """Last line of a reference definition, including an optional title."""
    while "]" not in label and len(label) <= 1000 and number < len(lines):
        if not lines[number].strip():
            return 0
        label += "\n" + lines[number]
        number += 1
    prefix = LINK_LABEL.match(label)
    if not prefix or not prefix[1].strip() or not label.startswith(":", prefix.end()):
        return 0
    rest = label[prefix.end() + 1 :].lstrip(" \t")
    end = definition_end(lines, number, rest)
    if end:
        references.add(reference_key(prefix[1]))
    return end


def definition_end(lines, number, rest):
    if not rest and number < len(lines):
        rest = lines[number].lstrip()
        number += 1
    end = destination(rest, 0)
    if not end:
        return 0
    tail = rest[end:]
    if tail and not tail[0].isspace():
        return 0
    fallback = 0 if tail.strip() else number
    if not tail.strip() and number < len(lines):
        tail = lines[number]
        number += 1
    title = tail.strip()
    if not title.startswith(('"', "'", "(")):
        return fallback
    # A title may continue on nonblank lines. If it fails, only a title
    # beginning on the next line can be dropped from the definition.
    parts = [title]
    close = ")" if title[0] == "(" else title[0]
    while not re.search(
        r"(?<!\\)" + re.escape(close), parts[-1][1:] if len(parts) == 1 else parts[-1]
    ):
        index = number + len(parts) - 1
        if index >= len(lines) or not lines[index].strip():
            return fallback
        parts.append(lines[index])
    if TITLE.fullmatch("\n".join(parts).rstrip()):
        return number + len(parts) - 1
    return fallback


# Declarations admit only ordinary text/punctuation (including emphasis and
# list markers), escapes, closed same-line code and comments, simple inline
# links/images and these attribute-free formatting tags. Refuse anything else.
PLAIN = re.compile(r"[^\\`<>\[\]]+|>|\\")
LESS_THAN = re.compile(r"<(?= )")
FORMAT = re.compile(r"</?(?:a|b|br|em|i|s|span|strong|sub|sup|u) */?>", re.I | re.ASCII)
COMMENT = re.compile(r"<!--(?!>|->)(?:(?!--).)*-->")
LINK = re.compile(r"!?\[(?:\\.|[^\[\]\\`<])*\]\(")
INDENT = re.compile(r"^[ \t]*(?:(?:[-+*]|\d{1,9}[.)])[ \t]+)*")
DELIMITER = re.compile(r"(?=.*[|:])(?=.*-)[ |:-]+$")


def unsupported(raw, label):
    if not raw[INDENT.match(raw).end() :].isprintable():
        return "control character"
    if "`" in raw and "[" in raw:
        # A bracket inside a code span cannot open or close a link label.
        chars = list(raw)
        for start, end in inline_ranges(raw, ()):
            if raw[start] == "`":
                chars[start:end] = "x" * (end - start)
        raw = "".join(chars)
    if "[^" in raw:
        return "footnote"
    if "]:" in raw:
        return "link definition"
    if DELIMITER.fullmatch(label):
        return "table delimiter"
    pos = 0
    while pos < len(raw):
        if token := (
            ESCAPE.match(raw, pos)
            or PLAIN.match(raw, pos)
            or FORMAT.match(raw, pos)
            or LESS_THAN.match(raw, pos)
            or COMMENT.match(raw, pos)
        ):
            pos = token.end()
        elif ticks := TICKS.match(raw, pos):
            close = next(
                (m for m in TICKS.finditer(raw, ticks.end()) if m[0] == ticks[0]), None
            )
            if not close:
                return "unclosed code span"
            pos = close.end()
        elif link := LINK.match(raw, pos):
            end = link_end(raw, link.end())
            if not end or any(c in raw[link.end() : end] for c in "[]`"):
                return "complex link"
            if raw.startswith(("(", ")"), end) and raw.count("(") != raw.count(")"):
                return "unbalanced link parentheses"
            pos = end
        else:
            return "HTML" if raw[pos] == "<" else "bracket or incomplete link"
    return ""


# Raw HTML elements can swallow text beyond a paragraph in an HTML reader.
ELEMENT = re.compile(r"<(/?)([a-z][\w-]*)(?=[\s/>]|$)([^<>]*)", re.I)
OPAQUE = frozenset(
    ("style", "script", "title", "textarea", "template", "svg", "iframe")
)


def update_elements(raw, elements):
    # A tag in a code span, comment, attribute or link target is inert.
    starts = {a for a, _ in inline_ranges(raw, ())}
    for tag in ELEMENT.finditer(raw):
        if tag.start() not in starts and INLINE_HTML.match(raw, tag.start()):
            continue
        name = tag[2].lower()
        if tag[1]:
            if elements and elements[-1] == name:
                elements.pop()
        elif name in OPAQUE or re.search(r"\bhidden\b", tag[3], re.I):
            elements.append(name)


def block_problems(rows):
    """Check complete physical runs, even when a reading splits a paragraph."""
    footnote = False
    elements = []
    for blank, group in groupby(rows, key=lambda row: not row[1].strip(" \t")):
        run = list(group)
        if blank:
            yield from repeat("", len(run))
            continue
        if not run[0][1].startswith((" ", "\t")):
            footnote = False
        problem = "open HTML element" if elements else ""
        if footnote:
            problem = "footnote continuation"
        for _, raw, label, reason, _ in run:
            if reason == "code fence":
                continue
            footnote |= "[^" in raw and "]:" in raw
            issue = unsupported(raw, label)
            problem = problem or issue
            if "<" in raw and (issue or elements) and reason != "HTML comment":
                update_elements(raw, elements)
        yield from repeat("ambiguous " + problem if problem else "", len(run))


def visible_lines(body, *, declarations=True):
    """Keep the original declaration text and an offset-aligned visibility mask."""
    readings, references = block_readings(body)
    rows = list(block_rows(readings))
    shown = [row[1] for row in rows]
    # Scan each distinct paragraph once. Mask the union of hidden ranges
    # without letting a mask change delimiter matching in another reading.
    ranges = dict.fromkeys(span for reading in readings for span in paragraphs(reading))
    for start, end in ranges:
        source = "\n".join(row[1] for row in rows[start:end])
        masked = inline_text(source, False, references)
        if source == masked:
            continue
        for index, line in enumerate(masked.split("\n"), start):
            if shown[index] == rows[index][1]:
                shown[index] = line
            elif shown[index] != line:
                shown[index] = "".join(
                    "\x00" if a == "\x00" else b
                    for a, b in zip(shown[index], line, strict=True)
                )
    # Follow-ups in issue checklists need the original mask, including
    # the checkbox itself. Only PR declarations require a proven block.
    problems = block_problems(rows) if declarations else repeat("", len(rows))
    for row, line, problem in zip(rows, shown, problems, strict=True):
        reason = row[3]
        if problem == "ambiguous footnote continuation" and reason == "indented code":
            reason = problem
        yield (*row[:3], reason or problem, line)
