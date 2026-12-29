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
BLOCK_TAGS = (
    "address article aside blockquote br caption dd details dialog div dl dt "
    "fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main "
    "nav ol p pre section summary table tbody td tfoot th thead tr ul"
)
BLOCK = frozenset(BLOCK_TAGS.split())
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


class Reader(HTMLParser):
    def __init__(self, here):
        super().__init__()
        self.here = here.lower()
        self.stack = []
        self.hidden = self.code = False
        self.keywords = []
        self.names = []

    def add(self, text):
        if not self.hidden:
            self.keywords.append("\x00" * len(text) if self.code else text)
            self.names.append(text)

    def handle_data(self, data):
        self.add(re.sub(r"[\r\n\t ]+", " ", data))

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag in BLOCK and "hidden" not in attr and not self.code:
            self.add("\n")
        if tag in VOID:
            return
        self.stack.append((tag, self.hidden, self.code))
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
                raise UnclearHTML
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
        was_hidden = self.hidden
        _, self.hidden, self.code = self.stack.pop()
        if tag in BLOCK and not was_hidden and not self.code:
            self.add("\n")


def rendered_lines(html, here):
    reader = Reader(here)
    reader.feed(html)
    reader.close()
    if reader.stack:
        raise UnclearHTML
    return zip(
        "".join(reader.keywords).split("\n"),
        "".join(reader.names).split("\n"),
        strict=True,
    )
