"""What an exported record may not hold: the places and names of one computer.

An export can land in a public repository. Every text in it goes through
`hide`: home folders, temporary and mounted folders, e-mail addresses, tokens,
and the login and host name of the machine become short marks. No mark is
longer than what it stands for, so a text stays within the length the judge
loop reads back. `left` names what is still there; the export stops on it.
"""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import re
import socket
import unicodedata
from array import array
from functools import lru_cache

from ship_records import Refused
from ship_scan import DECODE_LIMIT as DECODE_LIMIT
from ship_scan import MARKER, Odd, chart_for, projection

PART = r"[^\\/\s\"'`<>|:*?,;()\[\]{}]+"
REST = rf"(?:[\\/]+{PART})*"
# file:///x is the path /x.
FILE_URL = re.compile(r"\bfile:(?://)?(?=[\\/])", re.I)
# Unknown names require a filesystem signal. In particular, lowercase
# /users/ is common in API routes, and prose after a path is not a name.
HOME = re.compile(
    # A compiler include flag and a remote editor authority also introduce
    # absolute paths. Ordinary repository components never do.
    r"""(?:(?<![^\s=:("'<>|\x60\[{,;])|(?<=-I)|vscode-remote://[^/\s]+)"""
    r"(?P<path>"
    rf"(?:[\\/]+(?:wsl\$|wsl\.localhost)[\\/]+{PART})?"
    r"(?:(?:[A-Za-z]:|[\\/]+mnt[\\/]+[a-z])[\\/]+(?i:Users|Documents and Settings)"
    r"|[\\/]+(?:home|Users))[\\/]+(?![\\/])"
    r"(?:\\+[^\w/\\\r\n]|[^\\/\r\n,;]|,(?!\s))+?"
    r"(?<!\s)(?=/|\\+\w)"
    r"|/(?:home|Users)/[\w.-]+"
    r"|[A-Za-z]:\\+Users\\+[^\\\r\n,;]+"
    r")"
)
# A second separator can introduce a local path after a repository
# component. Later starts in the same run cannot add a match.
RUN_START = r"(?<![\\/][\\/])"
ROOT_HOME = re.compile(
    r"[\\/](?<![\\/][\\/][\\/])(?<![A-Za-z0-9_.].)[\\/]*root(?=[\\/])"
)
# Folders that name a machine or a session, with all that is below them.
LOCAL = (
    "tmp",
    "var/folders",
    "mnt",
    "media",
    "Volumes",
    "workspace",
    "workspaces",
    "run/user",
)
LOCAL_NAMES = "|".join(name.replace("/", r"[\\/]+") for name in LOCAL)
LOCAL_START = re.compile(r"(?<![\\/][\\/])(?<![A-Za-z0-9_.~-])")
LOCAL_TAIL = re.compile(PART + REST)
PLACE = re.compile(
    rf"[\\/](?<![\\/][\\/][\\/])(?<![A-Za-z0-9_.~-].)[\\/]*(?:private[\\/]+)?"
    rf"(?:{LOCAL_NAMES})[\\/]+{PART}{REST}"
)
EMAIL = re.compile(
    r"(?<![A-Za-z0-9_.+%-])[A-Za-z0-9_.+%-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}"
)
SECRET = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-[A-Za-z0-9_-]{20,}|xox[a-z]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,})"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
CREDENTIALS = (
    ("a token", SECRET, "[token]"),
    ("an e-mail address", EMAIL, "[mail]"),
)
# Only explicit route contexts exempt an inferred home. Known names and
# home prefixes are checked across the entire text, including request targets.
VERB = r"(?<![^\W_])(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)[*_~`]*\s+"
WEB = re.compile(
    r"(?:\bhttps?://|(?:(?<![\w.-])[\w.-]+|\[[a-f0-9:]+\]):[0-9]+/"
    rf"|{VERB}(?:\\*[\"'`])?/"
    r"|(?<![\w./-])/(?:api|v[0-9]+)/)"
    r"[^\s\"'<>?#]*",
    re.I,
)
FOLDERS = (
    ("a home folder", ROOT_HOME, "~"),
    ("a local folder", PLACE, "[path]"),
)
# Names every machine has: they say nothing about whose it is.
COMMON = frozenset(
    [
        "root",
        "user",
        "ubuntu",
        "debian",
        "runner",
        "node",
        "admin",
        "claude",
        "home",
        "localhost",
        "local",
        "host",
        "vscode",
        "codespace",
        "docker",
        "git",
        "test",
        "build",
        "kit",
        "main",
        "linux",
        "macbook",
        "desktop",
        "laptop",
        "none",
        "session",
        "general",
    ]
)


def spelling(value):
    """Match literal, shell-escaped and quoted names on either platform."""
    parts = []
    for char in value:
        if char in "/\\":
            parts.append(r"[\\/]+")
        elif char == "'":
            parts.append(r"""(?:'"'"'|'\\''|\\*')""")
        elif not char.isalnum():
            parts.append(r"\\*" + re.escape(char))
        else:
            parts.append(char)
    return "".join(parts)


# The escaped-boundary export took 37 steps per character to mask
# including the retry. Allow 48 for hiding and another 48 for verification.
STEPS_PER_CHAR = 96
WORK_LIMIT = 128 * 1024 * 1024


class Source:
    """Map offsets lazily, using the same edges that built the view."""

    def __init__(self, text, outer, chart=None, charge=None):
        self.charge = charge
        self.text, self.outer, self.chart = text, outer, chart
        self.starts, self.ends = array("I"), array("I")

    def __getitem__(self, index):
        if self.charge:
            self.charge(1)
        if not self.starts:
            self.charge(2 * len(self.text) + len(self.chart))
            end = 0
            for pos in reversed(self.chart):
                if pos < end:
                    continue
                self.starts.extend(range(end, pos))
                self.ends.extend(range(end + 1, pos + 1))
                word, width, _ = max(self.chart[pos], key=lambda edge: edge[1])
                end = pos + width
                self.starts.extend([pos] * len(word))
                self.ends.extend([end] * len(word))
            self.starts.extend(range(end, len(self.text)))
            self.ends.extend(range(end + 1, len(self.text) + 1))
        a, b = self.starts[index], self.ends[index]
        if self.outer is None:
            return a, b
        return self.outer[a][0], self.outer[b - 1][1]


# CSI (including SGR colours), terminal strings and two-byte ESC commands.
TERMINAL = re.compile(r"[\x1b\x90\x98\x9b\x9d-\x9f]")
CONTROL = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b[]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|\x1b[ -/]*[@-Z\\-_]"
)


COLOUR = re.compile(r"\[[0-?]*[ -/]*[A-Za-z]")
SPACE = re.compile(r"\s+")
NONSTANDARD = re.compile(r"  |[^\S ]")


def rewrite(text, spans, edits, charge):
    """Apply ordered replacements. A composed letter covers its whole source."""
    parts, end = [], 0
    source = Source(text, spans, charge=charge)
    for start, stop, word in edits:
        if not parts and charge:
            charge(2 * len(text))
        parts.extend((text[end:start], word))
        source.starts.extend(range(end, start))
        source.ends.extend(range(end + 1, start + 1))
        source.starts.extend([start] * len(word))
        source.ends.extend([stop] * len(word))
        end = stop
    if not parts:
        return text, spans
    source.starts.extend(range(end, len(text)))
    source.ends.extend(range(end + 1, len(text) + 1))
    return "".join(parts) + text[end:], source


def compositions(text):
    """Keep combining marks with their starter, including Hangul sequences."""
    start = 0
    for i, char in enumerate(text):
        if not i or unicodedata.combining(char):
            continue
        group = text[start:i]
        word = unicodedata.normalize("NFC", group)
        if unicodedata.normalize("NFC", word + char) != word + unicodedata.normalize(
            "NFC", char
        ):
            continue
        if word != group:
            yield start, i, word
        start = i
    yield start, len(text), unicodedata.normalize("NFC", text[start:])


def visible(text, spans, charge):
    if TERMINAL.search(text):
        text, spans = rewrite(
            text,
            spans,
            ((m.start(), m.end(), "") for m in CONTROL.finditer(text)),
            charge,
        )
    return text, spans


def comparable(text, spans=None, plus=False, charge=None):
    """The same canonical spelling for machine identifiers and decoded views."""
    text, spans = visible(text, spans, charge)
    if not text.isascii():
        text, spans = rewrite(
            text,
            spans,
            (
                (i, i + 1, "")
                for i, c in enumerate(text)
                if unicodedata.category(c) == "Cf"
            ),
            charge,
        )
        if not unicodedata.is_normalized("NFC", text):
            text, spans = rewrite(text, spans, compositions(text), charge)
    if plus:
        text = text.replace("+", " ")
    if NONSTANDARD.search(text):
        text, spans = rewrite(
            text,
            spans,
            ((m.start(), m.end(), " ") for m in SPACE.finditer(text)),
            charge,
        )
    return text, spans


class CanonicalSource:
    """Defer mapping control removals and NFC groups until a match."""

    def __init__(self, text, outer, plus, charge):
        self.text, self.outer, self.plus, self.charge = text, outer, plus, charge
        self.mapping = None

    def __getitem__(self, index):
        if self.mapping is None:
            if self.plus is None:
                _, self.mapping = visible(self.text, self.outer, self.charge)
            else:
                _, self.mapping = comparable(
                    self.text, self.outer, self.plus, self.charge
                )
        if self.mapping is None:
            return index, index + 1
        return self.mapping[index]


def decoded(views, plus, possible, charge):
    """Keep literal checks as well as the visible, canonical reading."""
    for view, spans in views:
        yield view, spans, False
        shown = view
        if TERMINAL.search(view):
            shown, n = CONTROL.subn("", view)
            charge(n)
            if n:
                spans = CanonicalSource(view, spans, None, charge)
                yield shown, spans, False
        # Folding line breaks is safe for exact identifiers only.
        if not possible(shown):
            continue
        clean = shown
        if TERMINAL.search(clean):
            clean, n = CONTROL.subn("", clean)
            charge(n)
        if not clean.isascii():
            formats = {
                ord(c): None for c in set(clean) if unicodedata.category(c) == "Cf"
            }
            if formats:
                charge(len(clean))
                clean = clean.translate(formats)
            charge(len(clean))
            clean = unicodedata.normalize("NFC", clean)
        if plus:
            clean = clean.replace("+", " ")
        if NONSTANDARD.search(clean):
            clean, n = SPACE.subn(" ", clean)
            charge(n)
        if clean != shown:
            yield clean, CanonicalSource(shown, spans, plus, charge), True


def dashed(name):
    return re.sub("[^A-Za-z0-9]", "-", name)


def other_homes(text):
    """Infer a foreign home only outside URLs and HTTP request targets."""
    if "/" not in text and "\\" not in text:
        return
    if not (
        "home" in text or "users" in text.lower() or "documents" in text.lower()
    ) or not HOME.search(text):
        return
    start = 0
    for route in WEB.finditer(text):
        yield from HOME.finditer(text, start, route.start())
        start = route.end()
    yield from HOME.finditer(text, start)


def homes():
    paths = {os.path.expanduser("~"), os.getenv("HOME"), os.getenv("USERPROFILE")}
    if os.getenv("HOMEPATH"):
        paths.add(os.getenv("HOMEDRIVE", "") + os.environ["HOMEPATH"])
    return {p.rstrip("/\\") for p in paths if p and len(p.rstrip("/\\")) > 1}


def machine_names():
    """The login and the host name of this machine, where they say something."""
    found = set()
    with contextlib.suppress(OSError, KeyError, ImportError):
        found.add(getpass.getuser())
    found.update(re.split(r"[\\/]", path)[-1] for path in homes())
    found.update(os.getenv(key) for key in ("LOGNAME", "USER", "USERNAME"))
    host = socket.gethostname()
    found |= {host, host.split(".")[0]}
    return sorted(
        (n for n in found if n and n.lower() not in COMMON),
        key=len,
        reverse=True,
    )


class Hider:
    """Hides what belongs to this checkout and machine in texts and records."""

    def __init__(self, root="", names=None, keep=()):
        """`keep`: names that are public already, such as the GitHub login."""
        roots = {str(root), os.path.realpath(root)} if root else set()
        self.roots = sorted((r for r in roots if len(r) > 1), key=len, reverse=True)
        known = COMMON | {k.lower() for k in keep}
        names = machine_names() if names is None else names
        logins = {n for n in names if n and n.lower() not in known}
        logins.update(comparable(n)[0] for n in list(logins))
        logins.discard("")
        paths = homes()
        paths.update(comparable(p)[0] for p in list(paths))
        paths.discard("")
        for login in logins:
            paths.update(("/home/" + login, "/Users/" + login))
        self.plus = any(" " in p for p in paths)
        self.work = 0
        self.limit = WORK_LIMIT
        self.reserved = None
        self.verified = set()
        self.withheld = []
        # Factor shared parent directories out of the alternatives. Otherwise
        # every slash retries the same parent once per machine identifier.
        folders = {}
        for path in sorted(paths, key=len, reverse=True):
            parts = re.split(r"[\\/]", path)
            leaf = spelling(parts[-1])
            quoted = rf"""(?:'{leaf}'|"{leaf}"|{leaf})"""
            directory = "/".join(parts[:-1]) + "/"
            parent = spelling(directory)
            folders.setdefault(parent, []).append(quoted)
            drive = r"(?:[a-z]-)?" if path.startswith("/Users/") else ""
            alias = drive + re.escape(dashed(directory))
            folders.setdefault(alias, []).append(re.escape(dashed(parts[-1])))
        forms = [
            prefix + "(?:" + "|".join(leaves) + ")"
            for prefix, leaves in folders.items()
        ]
        home = "|".join(forms) or "(?!)"
        starts = re.escape("".join(sorted({p[0] for p in paths})))
        self.home = re.compile(
            rf"(?=[{starts}/\\-]|[a-z]-)(?:(?![\\/])|{RUN_START})(?:{home})(?!\w|\\+ )",
            re.I,
        )
        variants = logins | {dashed(n) for n in logins if dashed(n).strip("-")}
        variants.update(re.sub(r"[._]", sep, n) for n in logins for sep in "._")
        private = "|".join(spelling(n) for n in sorted(variants, key=len, reverse=True))
        bounded = rf"(?:{private or '(?!)'})(?![^\W_])"
        self.login = re.compile(rf"(?<![^\W_]){bounded}", re.I)
        self.after_colour = re.compile(bounded, re.I)

        self.paths = paths
        self.variants = variants | paths
        # Every spelling keeps its longest ASCII alphanumeric run intact.
        # A non-ASCII view may still compose or case-fold into a match.
        self.required = {
            max(re.findall("[a-z0-9]+", name.lower()), key=len, default="")
            for name in self.variants
        }

    def possible(self, text):
        lower = text.lower()
        if not text.isascii():
            # NFD preserves required ASCII runs even across compositions.
            # IGNORECASE also equates dotted/dotless i and the long s.
            formats = {
                ord(c): None for c in set(text) if unicodedata.category(c) == "Cf"
            }
            if formats:
                text = text.translate(formats)
            lower = unicodedata.normalize("NFD", text.replace("İ", "i").lower())
            lower = lower.replace("ı", "i").replace("ſ", "s")
        return any(word in lower for word in self.required)

    def hide(self, text, names=True, field="text"):
        """Only edits that can expose another match need a stability check."""
        self.limit = self.work + len(text) * (STEPS_PER_CHAR // 2)
        try:
            for _ in range(4):
                start = self.work
                before = text
                text, retry = self.once(text, names, field)
                if text == before or not retry:
                    if self.reserved is not None:
                        cost = len(text) if text in self.verified else self.work - start
                        self.limit = WORK_LIMIT
                        self.require(cost)
                        self.reserved += cost
                    return text
            return self.withhold(field, text, 1, "unstable masking")
        except Odd as exc:
            return self.withhold(
                field,
                text,
                text.count("\n", 0, min(len(text), exc.pos)) + 1,
                exc.reason,
            )

    def withhold(self, field, text, line, reason):
        self.withheld.append(field)
        print(f"{field} line {line}: {reason}")
        return "[withheld]" if len(text) >= 10 else "***"[: len(text)]

    def once(self, text, names, field):
        original = text
        text = FILE_URL.sub("", text)
        for root in self.roots:
            text = re.sub(rf"{re.escape(root)}(?:/(?=\S)|(?![\w.-]))", "./", text)
        retry = text != original
        text, chart = self.prepare(text, field)
        matches = sorted(
            self.scan(text, names, chart=chart), key=lambda x: (x[0], -x[1])
        )
        if not matches:
            # The exact immutable string passed all of left's checks.
            # Never cache partial scans, keys or a pre-edit spelling.
            if names and self.reserved is not None:
                self.verified.add(text)
            return text, retry
        out, end = [], 0
        for start, stop, mark, _ in matches:
            if start >= end:
                out.extend((text[end:start], mark[: stop - start]))
            end = max(stop, end)
        return "".join(out) + text[end:], True

    @contextlib.contextmanager
    def reserve_verification(self):
        """Reserve comparison or rescan costs before fixing manifest sizes."""
        self.verified.clear()
        self.reserved = 0
        try:
            yield
        finally:
            self.reserved = None

    def require(self, size):
        remaining = min(self.limit, WORK_LIMIT - (self.reserved or 0)) - self.work
        if size > remaining:
            raise Odd(remaining, "work limit reached")

    def charge(self, size):
        self.require(size)
        self.work += size

    def prepare(self, text, field):
        """Drop unknown lines before matching. An unknown can spell a
        whole identifier. Rebase surviving offsets without reparsing.
        """
        bad = {}

        def odd(i, reason):
            if field is None:
                raise Odd(i, reason)
            start = text.rfind("\n", 0, i) + 1
            end = text.find("\n", i)
            bad[start] = (len(text) if end < 0 else end, reason)
            return start

        self.charge(len(text))
        chart = chart_for(text, self.charge, odd)
        if not bad:
            return text, chart
        self.charge(len(chart) + len(bad))
        line = 1
        last = removed = 0
        parts = []
        kept = []
        positions = iter(reversed(chart))
        pos = next(positions, None)
        for start, (end, reason) in sorted(bad.items()):
            while pos is not None and pos < end:
                if pos < start:
                    kept.append((pos - removed, chart[pos]))
                pos = next(positions, None)
            line += text.count("\n", last, start)
            mark = self.withhold(field, text[start:end], line, reason)
            parts.extend((text[last:start], mark))
            removed += end - start - len(mark)
            last = end
        while pos is not None:
            kept.append((pos - removed, chart[pos]))
            pos = next(positions, None)
        return "".join(parts) + text[last:], dict(reversed(kept))

    def scan(self, text, names=True, verify=False, chart=None):
        try:
            if chart is None:
                self.limit = self.work + len(text) * (STEPS_PER_CHAR // 2)
                if verify and text in self.verified:
                    self.charge(len(text))
                    return
                text, chart = self.prepare(text, None)
            views = [(text, None)]
            if chart:
                self.charge(len(chart) + sum(map(len, chart.values())))
                views.append(
                    (projection(text, chart), Source(text, None, chart, self.charge))
                )
            yield from self.inspect(views, names, verify)
            if chart:
                yield from self.local_names(text, chart, names)
        except Odd as exc:
            if not verify:
                raise
            yield 0, len(text), "***", exc.reason

    def local_names(self, text, chart, names):
        """Intersect the source graph with the identifier language.

        Equal states at the same offset need only the earliest start.
        A raw edge can always be taken, even inside another escape.
        """
        self.charge(len(chart) + sum(map(len, chart.values())))
        letters = set(text.lower())
        symbols = {word for edges in chart.values() for word, _, _ in edges}
        for word in symbols:
            letters.update(word.lower())
        letters.update(unicodedata.normalize("NFD", "".join(letters)))

        def fold(word):
            return unicodedata.normalize("NFD", word.lower()).replace("\\", "/")

        # Intern shared prefixes, including the leading path separator.
        # The node number is the matcher state, independent of how the
        # prefix was spelled in the source.
        initial = {}
        nodes = [initial]
        final = {}

        def include(name, mark):
            value = fold(name)
            if not letters.issuperset(c for c in value if c.isalnum()):
                return
            node = 0
            for char in value:
                if char not in nodes[node]:
                    nodes[node][char] = len(nodes)
                    nodes.append({})
                node = nodes[node][char]
            final[node] = mark

        for name in self.variants:
            if name in self.paths:
                include(name, "~")
            elif names:
                include(name, "***")
        for root in self.roots:
            include(root.rstrip("/\\") + "/", "./")
        for name in LOCAL:
            for prefix in ("/", "/private/"):
                include(prefix + name + "/", "[path]")
        if not initial:
            return
        first = {word for word in symbols if fold(word)[0] in initial}
        boundaries = {hit.end() for hit in COLOUR.finditer(text)}
        starts = set()
        for i, edges in chart.items():
            for word, width, _ in edges:
                end = i + width
                if not word[-1].isalnum():
                    boundaries.add(end)
                if word in first:
                    starts.add(i)
        # For a raw separator the following edge must be able to
        # start the next symbol. A marker can supply any such symbol.
        heads = set(initial)
        patterns = [r"[^\x00-\x7f]"] if not text.isascii() else []
        if "/" in heads:
            heads.remove("/")
            tails = nodes[initial["/"]]
            guard = ""
            if initial["/"] not in final and all(t.isalnum() for t in tails):
                second = re.escape("".join(tails))
                guard = rf"(?=[{second}]|[^\x00-\x7f]|{MARKER.pattern})"
            patterns.append(r"[\\/]" + guard)
        if heads:
            patterns.append("[" + re.escape("".join(heads)) + "]")
        candidates = re.compile("|".join(patterns), re.I)
        starts.update(m.start() for m in candidates.finditer(text))
        self.charge(len(starts) + len(boundaries))
        seen = set()
        steps = 0
        for start in sorted(starts):
            boundary = not start or not text[start - 1].isalnum() or start in boundaries
            pending = [(start, 0)]
            while pending:
                i, node = pending.pop()
                steps += 1
                if steps >= 128:
                    self.charge(steps)
                    steps = 0
                if i >= len(text) or (i, node, boundary) in seen:
                    continue
                seen.add((i, node, boundary))
                for word, width, _ in ((text[i], 1, 0), *chart.get(i, ())):
                    end = i + width
                    value = fold(word)
                    if word.isspace() or (word == "+" and self.plus):
                        value = " "
                    if node and (
                        unicodedata.category(word[0]) == "Cf"
                        or (
                            value == " "
                            and " " not in nodes[node]
                            and text[i - 1].isspace()
                        )
                    ):
                        pending.append((end, node))
                    dest = node
                    for char in value:
                        steps += 1
                        dest = nodes[dest].get(char)
                        if dest is None:
                            break
                    if dest is None:
                        continue
                    if nodes[dest]:
                        pending.append((end, dest))
                    mark = final.get(dest)
                    if mark is None or (mark == "***" and not boundary):
                        continue
                    # left() may stop at the very first yield.
                    self.charge(steps)
                    steps = 0
                    if mark == "[path]":
                        if LOCAL_START.match(text, start):
                            tail = LOCAL_TAIL.match(text, end)
                            if tail:
                                self.charge(tail.end() - end)
                                yield start, tail.end(), mark, "a local folder"
                    elif mark == "./":
                        yield start, end, mark, "a local folder"
                    elif (
                        end == len(text)
                        or not text[end].isalnum()
                        or any(not w[0].isalnum() for w, _, _ in chart.get(end, ()))
                    ):
                        a = start
                        if (
                            mark == "***"
                            and a
                            and text[a - 1] == "\\"
                            and a - 1 in chart
                        ):
                            a -= 1
                        yield a, end, mark, "a private name"

        self.charge(steps)

    def inspect(self, views, names, verify):
        possible = lru_cache(maxsize=4)(self.possible)
        for view, spans, exact in decoded(views, self.plus, possible, self.charge):
            self.charge(len(view))
            matches = (
                self.identifiers(view, names, possible)
                if exact
                else self.matches(view, names, possible)
            )
            for start, stop, mark, what in matches:
                self.charge(1)
                if spans is not None and not verify:
                    start, stop = spans[start][0], spans[stop - 1][1]
                yield start, stop, mark, what

    def matches(self, view, names, possible):
        for what, pattern, mark in CREDENTIALS + FOLDERS:
            if pattern is SECRET and not any(
                p in view
                for p in (
                    "gh",
                    "github_pat_",
                    "sk-",
                    "xox",
                    "AKIA",
                    "AIza",
                    "-----BEGIN",
                )
            ):
                continue
            if pattern is EMAIL and "@" not in view:
                continue
            for m in pattern.finditer(view):
                yield m.start(), m.end(), mark, what
        yield from self.identifiers(view, names, possible)
        for m in other_homes(view):
            yield m.start("path"), m.end(), "~", "a home folder"

    def identifiers(self, view, names, possible):
        if not possible(view):
            return
        for m in self.home.finditer(view):
            yield m.start(), m.end(), "~", "a private name"
        if names:
            for m in self.login.finditer(view):
                yield m.start(), m.end(), "***"[: len(m[0])], "a private name"

            # Even a damaged ESC leaves the final bracket code. Only a known
            # identifier may use this extra left boundary.
            for code in COLOUR.finditer(view):
                m = self.after_colour.match(view, code.end())
                if m:
                    yield m.start(), m.end(), "***"[: len(m[0])], "a private name"

    def walk(self, value, fixed=(), names=True, path="text"):
        """`value` with each text hidden. A text in `fixed` (a branch, a base) is
        public on GitHub and has to stay as it is; a key is hidden too."""
        if isinstance(value, str):
            return value if value in fixed else self.hide(value, names, path)
        if isinstance(value, list):
            return [
                self.walk(v, fixed, names, f"{path}[{i}]") for i, v in enumerate(value)
            ]
        if isinstance(value, dict):
            result = {}
            for i, (key, item) in enumerate(value.items()):
                label = f"{path}.key[{i}]"
                hidden = self.walk(key, fixed, False, label)
                if hidden in result or (self.withheld and self.withheld[-1] == label):
                    raise Refused(f"{label} cannot be preserved")
                result[hidden] = self.walk(
                    item, fixed, names, f"{path}.{field_name(key, i)}"
                )
            return result
        return value


def field_name(key, i):
    # Only schema fields belong in a diagnostic, never arbitrary keys.
    safe = {
        "rounds",
        "criteria",
        "notes",
        "items",
        "problem",
        "text",
        "extra",
        "open",
        "title",
        "detail",
        "tester",
        "summary",
    }
    return key if key in safe else f"value[{i}]"


def fields(value, path="text"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from fields(item, f"{path}[{i}]")
    elif isinstance(value, dict):
        for i, (key, item) in enumerate(value.items()):
            yield f"{path}.key[{i}]", key
            field = field_name(key, i)
            yield from fields(item, f"{path}.{field}")


def left(name, data, public=(), hider=None):
    """Report only the file-relative field and category of any remaining match."""
    hider = hider or Hider()
    text = data.decode("utf-8", "replace")
    for path, one in fields(json.loads(text) if name.endswith(".json") else text):
        # check_rounds validates these literal roles before the scan.
        if name == "uat.json" and re.fullmatch(r"text\.rounds\[\d+\]\.tester", path):
            continue
        if one in public:
            continue
        for _, _, _, what in hider.scan(one, verify=True):
            return f"{what} in {path}"
    return ""
