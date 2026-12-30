"""Read declaration lines from GitHub HTML without retaining the markup."""

import os
import re
from html.parser import HTMLParser

HIDDEN = {
    "pre",
    "script",
    "style",
    "template",
    "title",
    "textarea",
    "select",
    "object",
    "noembed",
    "noscript",
    "iframe",
    "svg",
    "math",
}
# Treat unrecognised containers as blocks, so they cannot grant permission.
INLINE_TAGS = (
    "a abbr b bdi bdo big button cite code data del dfn em font i ins kbd label "
    "mark q ruby rp rt s samp small span strike strong sub sup time tt u var "
    "g-emoji"
)
INLINE = frozenset(INLINE_TAGS.split())
AROUND = {"ul", "ol", "li", "details", "div"}
VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


class UnclearHTML(ValueError):
    pass


class UnreadableReference(UnclearHTML):
    pass


class Reader(HTMLParser):
    def __init__(self, here):
        super().__init__()
        self.here = here.lower()
        self.stack = []
        self.hidden = self.code = False
        self.blocks = []
        self.lines = []
        self.keywords = []
        self.names = []

    def flush(self):
        if self.keywords:
            self.lines.append(
                ("".join(self.keywords), "".join(self.names), tuple(self.blocks))
            )
            self.keywords.clear()
            self.names.clear()

    def add(self, text):
        if not self.hidden:
            self.keywords.append("\x00" * len(text) if self.code else text)
            self.names.append(text)

    def handle_data(self, data):
        self.add(re.sub(r"[\r\n\t ]+", " ", data))

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        block = (
            not self.hidden
            and "hidden" not in attr
            and tag not in INLINE
            and tag not in VOID
            and (tag == "pre" or tag not in HIDDEN)
        )
        if (block or tag in ("br", "hr")) and not self.hidden and "hidden" not in attr:
            self.flush()
        if tag in VOID:
            return
        self.stack.append((tag, self.hidden, self.code, block))
        if block:
            self.blocks.append(
                "div with class" if tag == "div" and "class" in attr else tag
            )
        self.hidden |= tag in HIDDEN or "hidden" in attr
        if self.hidden:
            return
        if tag == "code":
            self.code = True
            self.add(" ")
        if tag == "a" and "issue-link" in (attr.get("class") or "").split():
            host = re.escape(os.environ.get("GH_HOST") or "github.com")
            issue = re.fullmatch(
                rf"https://{host}/([\w-]+/[\w.-]+)/(?:issues|pull)/(\d+)(?:[?#].*)?",
                attr.get("href") or "",
                re.I,
            )
            if not issue:
                raise UnreadableReference
            repo = issue[1].lower()
            self.add(("" if repo == self.here else repo) + "#" + issue[2])
            self.hidden = True

    def handle_startendtag(self, tag, attrs):
        if tag not in VOID:
            raise UnclearHTML
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            raise UnclearHTML
        _, self.hidden, self.code, block = self.stack.pop()
        if block:
            self.flush()
            self.blocks.pop()


def ordinary(blocks):
    return bool(blocks and blocks[-1] in ("p", "li") and AROUND.issuperset(blocks[:-1]))


def rendered_lines(html, here):
    reader = Reader(here)
    reader.feed(html)
    reader.close()
    if reader.stack:
        raise UnclearHTML
    reader.flush()
    return reader.lines
