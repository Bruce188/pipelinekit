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
import html
import json
import os
import re
import socket
import unicodedata
from array import array

from ship_records import Refused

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
PLACE = re.compile(
    rf"[\\/](?<![\\/][\\/][\\/])(?<![A-Za-z0-9_.~-].)[\\/]*(?:private[\\/]+)?"
    rf"(?:tmp|var[\\/]+folders|mnt|media|Volumes|workspaces?|run[\\/]+user)"
    rf"[\\/]+{PART}{REST}"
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
    rf"|{VERB}(?:\\*[\"'])?/"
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


# Accept names even when a producer omitted the trailing semicolon.
ENTITIES = {k.rstrip(";"): v for k, v in html.entities.html5.items()}
# Longest first within each initial. Grouping by initial lets the engine
# reject unrelated names without walking the entire HTML vocabulary.
ENTITY_NAMES = "|".join(
    first
    + "(?:"
    + "|".join(
        name[1:]
        for name in sorted(ENTITIES, key=len, reverse=True)
        if name.startswith(first)
    )
    + ")"
    for first in sorted({name[0] for name in ENTITIES})
)
SHORT = dict(zip("nrtbfvaeE", "\n\r\t\b\f\v\a\x1b\x1b", strict=True))
# Match a single UTF-8 character, including a mixture of byte spellings.
# Octal escapes have variable width, so only three digits can be high bytes.
BYTE = re.compile(r"(?:%|\\[xX])[a-fA-F0-9]{2}|\\[0-3][0-7]{2}")
LEAD = r"(?:(?:%|\\[xX])[c-fC-F][a-fA-F0-9]|\\3[0-7]{2})"
CONT = r"(?:(?:%|\\[xX])[89aAbB][a-fA-F0-9]|\\2[0-7]{2})"
MARKER = re.compile(r"[%&\\^]")
ESCAPE = re.compile(
    rf"(?={MARKER.pattern})(?:"
    rf"(?P<utf8>{LEAD}{CONT}{{1,3}})"
    r"|%(?P<percent>[a-fA-F0-9]{2})"
    r"|\\(?:[u](?P<unicode>[a-fA-F0-9]{4})|U(?P<long>[a-fA-F0-9]{8})"
    r"|[xX](?P<byte>[a-fA-F0-9]{2})|(?P<octal>0[0-7]{3}|[0-7]{1,3})"
    r"""|(?P<short>[\\/"'nrtbfvaeE]))"""
    r"|(?P<caret>\^\[)"
    r"|&#(?:[xX][a-fA-F0-9]+|[0-9]+);?"
    rf"|&(?=[a-zA-Z])(?P<entity>{ENTITY_NAMES});?)"
)
DECODE_LIMIT = 12


def expansion(hit):
    """Yield decoded characters and the width of their source spelling."""
    if hit["utf8"]:
        parts = BYTE.findall(hit[0])
        data = bytes(
            int(part[-2:], 16)
            if part[0] == "%" or part[1] in "xX"
            else int(part[1:], 8)
            for part in parts
        )
        for char in data.decode("utf8", "surrogateescape"):
            size = len(char.encode("utf8", "surrogateescape"))
            width = sum(map(len, parts[:size]))
            del parts[:size]
            yield char, width
        return
    if hit["percent"]:
        yield chr(int(hit["percent"], 16)), 3
        return
    if hit["entity"]:
        word = ENTITIES[hit["entity"]]
    elif hit[0].startswith("&"):
        try:
            word = html.unescape(hit[0])
            # HTML drops ESC and remaps C1 controls to Windows-1252.
            digits = hit[0][2:].rstrip(";")
            code = int("0" + digits, 16 if digits[0] in "xX" else 10)
            if code == 27 or 0x80 <= code <= 0x9F:
                word = chr(code)
        except ValueError:
            raise Refused("invalid numeric character reference") from None
    elif hit["caret"]:
        word = "\x1b"
    elif hit["short"]:
        word = SHORT.get(hit["short"], hit["short"])
    elif hit["octal"]:
        word = chr(int(hit["octal"], 8))
    else:
        number = int(hit["unicode"] or hit["long"] or hit["byte"], 16)
        word = chr(number) if number <= 0x10FFFF else "\ufffd"
    yield word, len(hit[0])


class Source:
    """Map a decoded offset back through one layer, only on the first hit."""

    def __init__(self, text, outer):
        self.text, self.outer = text, outer
        self.starts, self.ends = array("I"), array("I")

    def __getitem__(self, index):
        if not self.starts:
            end = 0
            for hit in ESCAPE.finditer(self.text):
                pos = hit.start()
                self.starts.extend(range(end, pos))
                self.ends.extend(range(end + 1, pos + 1))
                for word, width in expansion(hit):
                    self.starts.extend([pos] * len(word))
                    pos += width
                    self.ends.extend([pos] * len(word))
                end = hit.end()
            self.starts.extend(range(end, len(self.text)))
            self.ends.extend(range(end + 1, len(self.text) + 1))
        a, b = self.starts[index], self.ends[index]
        if self.outer is None:
            return a, b
        if a + 1 == b:
            return self.outer[a]
        return self.outer[a][0], self.outer[b - 1][1]


def layers(text):
    """Decode in context. Most fields need no source map at all."""
    spans = None
    cache = {}

    def replace(hit):
        key = hit[0]
        if key not in cache:
            word = "".join(part for part, _ in expansion(hit))
            if len(cache) < 1024:
                cache[key] = word
            return word
        return cache[key]

    for depth in range(DECODE_LIMIT + 1):
        yield text, spans
        if not MARKER.search(text) or not ESCAPE.search(text):
            return
        if depth == DECODE_LIMIT:
            raise Refused("too many layers of escaping to check for private text")
        spans = Source(text, spans)
        text = ESCAPE.sub(replace, text)


# The depth limit guards a single nesting chain. Independent substitutions
# can also produce exponentially many readings at very shallow depths.
MAX_READINGS = 1024
MAX_WORK = 524288
# Only an escape marker can start a token-local decoding step. Anchor
# the lookahead at the token boundary so a long run is scanned just once.
TOKEN = re.compile(rf"(?<!\S)(?=\S*{MARKER.pattern})(\S+)")
METHOD = re.compile(VERB, re.I)


def alternatives(text, spans):
    """Take one step at any source position, including overlapping escapes."""
    for marker in MARKER.finditer(text):
        start = marker.start()
        # Pairings of identical backslashes are interchangeable. Keep
        # the full run (for the last escape) and its single-slash form.
        # The whole-field passes also visit intermediate quoting levels.
        if text.startswith("\\\\", start):
            if not start or text[start - 1] != "\\":
                end = re.compile(r"\\+").match(text, start).end()
                span = (spans[start][0], spans[end - 1][1])
                yield (
                    text[:start] + "\\" + text[end:],
                    spans[:start] + (span,) + spans[end:],
                )
            continue
        hit = ESCAPE.match(text, start)
        if not hit:
            continue
        stop = hit.end()
        for word, width in expansion(hit):
            end = start + width
            span = (spans[start][0], spans[end - 1][1])
            yield (
                text[:start] + word + text[end:],
                spans[:start] + (span,) * len(word) + spans[end:],
            )
            # Subsequent bytes have their own starting positions.
            break
        # A following digit can belong to the surrounding text.
        if hit["octal"] or (hit[0].startswith("&#") and not hit[0].endswith(";")):
            for end in range(stop - 1, start + 1, -1):
                shorter = ESCAPE.fullmatch(text, start, end)
                if not shorter:
                    continue
                word, _ = next(expansion(shorter))
                if not word:
                    continue
                span = (spans[start][0], spans[end - 1][1])
                yield (
                    text[:start] + word + text[end:],
                    spans[:start] + (span,) * len(word) + spans[end:],
                )


def readings(token):
    """Deduplicate commuting steps without losing different source ranges."""
    # The first substitution alone costs the length of the token.
    if len(token) > MAX_WORK:
        yield None, None
        return
    spans = tuple((i, i + 1) for i in range(len(token)))
    pending = [(token, spans)]
    seen = set(pending)
    budget = MAX_WORK
    while pending:
        view, mapping = pending.pop()
        for state in alternatives(view, mapping):
            budget -= len(view)
            if budget < 0 or len(seen) >= MAX_READINGS:
                yield None, None
                return
            if state not in seen:
                seen.add(state)
                pending.append(state)
                yield state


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


def rewrite(text, spans, edits):
    """Apply ordered replacements. A composed letter covers its whole source."""
    parts, end = [], 0
    source = Source(text, spans)
    for start, stop, word in edits:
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


def visible(text, spans):
    if TERMINAL.search(text):
        text, spans = rewrite(
            text, spans, ((m.start(), m.end(), "") for m in CONTROL.finditer(text))
        )
    return text, spans


def comparable(text, spans=None, plus=False):
    """The same canonical spelling for machine identifiers and decoded views."""
    text, spans = visible(text, spans)
    if not text.isascii():
        text, spans = rewrite(
            text,
            spans,
            (
                (i, i + 1, "")
                for i, c in enumerate(text)
                if unicodedata.category(c) == "Cf"
            ),
        )
        if not unicodedata.is_normalized("NFC", text):
            text, spans = rewrite(text, spans, compositions(text))
    if plus:
        text = text.replace("+", " ")
    if NONSTANDARD.search(text):
        text, spans = rewrite(
            text, spans, ((m.start(), m.end(), " ") for m in SPACE.finditer(text))
        )
    return text, spans


UTF8 = re.compile(
    r"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}"
)


def joined_bytes(text):
    """Byte spellings can differ even within one character."""
    for hit in UTF8.finditer(text):
        with contextlib.suppress(UnicodeDecodeError):
            yield hit.start(), hit.end(), hit[0].encode("latin1").decode("utf8")


def byte_views(views):
    for text, spans in views:
        yield text, spans
        if text and not text.isascii() and UTF8.search(text):
            yield rewrite(text, spans, joined_bytes(text))


def decoded(views, plus):
    """Keep literal checks as well as the visible, canonical reading."""
    for view, spans in byte_views(views):
        yield view, spans, False
        if view is None:
            continue
        shown, mapping = visible(view, spans)
        if shown != view:
            yield shown, mapping, False
        # Folding line breaks is safe for exact identifiers only. Inferred
        # paths must still stop at the end of the line.
        clean, mapping = comparable(shown, mapping, plus)
        if clean != shown:
            yield clean, mapping, True


def dashed(name):
    return re.sub("[^A-Za-z0-9]", "-", name)


def other_homes(text):
    """Infer a foreign home only outside URLs and HTTP request targets."""
    if "/" not in text and "\\" not in text:
        return
    if not HOME.search(text):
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
        # If a private identifier spans several words, explore substitutions
        # across that many tokens together. Look ahead so windows overlap.
        spaces = max((len(re.findall(r"\s+", p)) for p in paths), default=0)
        self.plus = bool(spaces)
        self.tokens = (
            re.compile(rf"(?<!\S)(?=(\S+(?:\s+\S+){{0,{spaces}}}))")
            if spaces
            else TOKEN
        )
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

    def hide(self, text, names=True):
        """Until nothing changes: hiding a hidden text again gives the same."""
        for _ in range(4):
            before, text = text, self.once(text, names)
            if text == before:
                break
        return text

    def once(self, text, names):
        text = FILE_URL.sub("", text)
        for root in self.roots:
            # a path in the repository is the same on every machine
            text = re.sub(rf"{re.escape(root)}(?:/(?=\S)|(?![\w.-]))", "./", text)
        matches = self.scan(text, names)
        out, end = [], 0
        for start, stop, mark, _ in sorted(matches, key=lambda x: (x[0], -x[1])):
            if start >= end:
                out.extend((text[end:start], mark))
            end = max(end, stop)
        text = "".join(out) + text[end:]
        for _, pattern, mark in FOLDERS:
            text = pattern.sub(mark, text)
        return text

    def scan(self, text, names=True, verify=False):
        """Check whole fields first. Reuse token-local findings at each offset."""
        if len(text) > 2**DECODE_LIMIT and not text.strip("\\"):
            yield 0, len(text), "***", "too many escape readings"
            return
        yield from self.inspect(layers(text), names, verify)
        if not MARKER.search(text) or not ESCAPE.search(text):
            return
        cache = {}
        methods = {m.end(): m.start() for m in METHOD.finditer(text)}
        for match in self.tokens.finditer(text):
            token = match[1]
            start = match.start()
            if start in methods:
                start = methods[start]
                token = text[start : match.end(1)]
            if token in cache:
                hits = cache[token]
            else:
                hits = []
                if ESCAPE.search(token):
                    hits = list(self.inspect(readings(token), names, verify))
                if len(cache) < 4096:
                    cache[token] = hits
            for a, b, mark, what in hits:
                if mark is None:
                    yield match.start(1), match.end(1), "***", what
                else:
                    yield start + a, start + b, mark, what

    def inspect(self, views, names, verify):
        for view, spans, exact in decoded(views, self.plus):
            if view is None:
                yield 0, 0, None, "too many escape readings"
                return
            matches = (
                self.identifiers(view, names)
                if exact
                else self.matches(view, names, verify)
            )
            for start, stop, mark, what in matches:
                if spans is not None and not verify:
                    start, stop = spans[start][0], spans[stop - 1][1]
                yield start, stop, mark, what

    def matches(self, view, names, verify):
        for what, pattern, mark in CREDENTIALS + (FOLDERS if verify else ()):
            if pattern is EMAIL and "@" not in view:
                continue
            for m in pattern.finditer(view):
                yield m.start(), m.end(), mark, what
        yield from self.identifiers(view, names)
        for m in other_homes(view):
            yield m.start("path"), m.end(), "~", "a home folder"

    def identifiers(self, view, names):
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

    def walk(self, value, fixed=(), names=True):
        """`value` with each text hidden. A text in `fixed` (a branch, a base) is
        public on GitHub and has to stay as it is; a key is hidden too."""
        if isinstance(value, str):
            return value if value in fixed else self.hide(value, names)
        if isinstance(value, list):
            return [self.walk(v, fixed, names) for v in value]
        if isinstance(value, dict):
            return {
                self.walk(k, fixed, False): self.walk(v, fixed, names)
                for k, v in value.items()
            }
        return value


def fields(value, path="text"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from fields(item, f"{path}[{i}]")
    elif isinstance(value, dict):
        for i, (key, item) in enumerate(value.items()):
            yield f"{path}.key[{i}]", key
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
            field = key if key in safe else f"value[{i}]"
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
