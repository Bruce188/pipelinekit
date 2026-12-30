"""What an exported record may not hold: the places and names of one computer.

An export can land in a public repository. Every text in it goes through
`hide`: a line that holds a coded character is left out, whatever it says, so
almost nothing here has to read codes. Only the separators of a Windows path look
like codes; such a line goes when they read as something private. A code or a name
cut over lines is found behind what `LEAD` says a line can start with. In the
other lines home folders, temporary and
mounted folders, e-mail addresses, tokens, and the login and host name of the
machine become short marks. No mark is longer than what it stands for, so a
text stays within the length the judge loop reads back. `left` names what is
still there; the export stops on it.
"""

# ruff: noqa: B905  (Python 3.9)
from __future__ import annotations

import contextlib
import getpass
import html.entities
import json
import os
import re
import socket
import unicodedata
from bisect import bisect_left, bisect_right
from functools import lru_cache
from itertools import accumulate, product

from ship_records import Refused


def tree(words):
    """One pattern for all the words, the longest first, with shared starts."""
    heads = {}
    for word in words:
        if word:
            heads.setdefault(word[0], set()).add(word[1:])
    if not heads:
        return ""
    body = "|".join(head + tree(rest) for head, rest in sorted(heads.items()))
    return f"(?:{body})" + "?" * ("" in words)


H = "[0-9a-fA-F]"
ENTITY = tree({name.rstrip(";") for name in html.entities.html5})
# One character written as a code. Each form runs on to the end of its code, so
# that `split_codes` sees one that goes on after a line break. \Ub needs all its
# digits or the end of the line: \Ubuntu is a folder.
CODED = re.compile(
    rf"\\(?<!\\\\)\\*(?:[xX]{H}{{1,2}}|u+{H}{{1,4}}|U(?:{H}{{8}}|{H}{{1,7}}(?![^\r\n]))"
    r"|[xXuUNo]\{(?:[^{}\r\n]*\})?"
    # Octal, and CSS with its zeros in front.
    rf"|(?:0{{2,4}}{H}{{1,2}}|[0-9]{H})[0-9]{{0,3}}"
    # CSS that starts with a letter; `coded` tells it from \b before a word.
    rf"|(?P<css>[a-fA-F]{H}{{1,5}})(?P<end>[ \t])?)"
    r"|`u\{(?:[^{}\r\n]*\})?"
    rf"|%(?:{H}{{2}}|u{H}{{4}})"
    rf"|&(?:#(?:[0-9]+|[xX]0*{H}{{1,2}}(?:{H}*(?=;)|[0-9]*))|{ENTITY});?"
    # The bytes of one UTF-8 character, each read as a character of its own.
    r"|[\xc2-\xdf][\x80-\xbf]"
    r"|(?:\xe0[\xa0-\xbf]|[\xe1-\xec\xee\xef][\x80-\xbf]|\xed[\x80-\x9f])[\x80-\xbf]"
    r"|(?:\xf0[\x90-\xbf]|[\xf1-\xf3][\x80-\xbf]|\xf4[\x80-\x8f])[\x80-\xbf]{2}"
)
CODE_START = re.compile(r"[\\%&`\xc2-\xf4]")
BREAK = re.compile(r"(\r\n|\r|\n)")

# What a line can hold before its own words: marks of a diff, a quote, a comment,
# a list or a table, several in a row too. A ; or % prefix requires a space. Every
# check that reads over a line break, or at the start of a line, takes it from here.
BLANK = r"[ \t\xa0\u1680\u2000-\u200a\u202f\u205f\u3000]"
MARKER = (
    rf"""(?:{BLANK}|[+\-<>#/*|"':!~$•‣◦▪·–—]|[0-9]{{1,4}}[.)]{BLANK}"""
    rf"""|\[[ xX]\]{BLANK})"""
)
# A number before a colon might complete a code, or belong to a login.
# Keep the original reading as well as the one without the prompt.
PROMPT = re.compile(rf"(?:[;%]|\.\.\.|PS [A-Za-z]:\\>|[0-9]{{1,4}}:){BLANK}")
LEAD = rf"(?:{MARKER}|{PROMPT.pattern})*"
LINE_LEAD = re.compile(LEAD)
WITHOUT_PROMPTS = re.compile(MARKER + "*")
# And behind them: the end of a quote or of a table row.
TAIL = " \t\"'|+"
# A break that is no line of its own in an editor.
SOFT = r"\v\f\x1c-\x1e\x85\u2028\u2029"
SOFT_BREAK = re.compile(f"[{SOFT}]+")
# The start of a code at the end of a line: it can go on in the next one. Letters
# such as \xe9 are common, so there the next line has to go on with a byte.
OPEN = (
    r"\\(?<!\\\\)\\*(?:[xXuUNo]\{[^{}\r\n]*|[0-9a-zA-Z]{0,9})"
    r"|`(?:u(?:\{[^{}\r\n]*)?)?|%[0-9a-zA-Z]{0,5}|&[#0-9a-zA-Z]*"
)
BYTES = r"[\xc2-\xf4][\x80-\xbf]{0,2}"
END = rf"[^\S\r\n]*(?:[{TAIL}]+[^\S\r\n]*)?(?:\r\n?|\n)"
OPEN_LINE = re.compile(
    rf"(?:{OPEN})(?={END})|{BYTES}(?={END}{LEAD}(?:[\r\n]{LEAD})*[\x80-\xbf])"
)
OPEN_END = re.compile(rf"(?:{OPEN}|{BYTES})\Z")
MAX_PLACES = 100  # named in one line of the report
MARKS = 256  # combining marks in a row: no word has more, and they are slow to compose
# \n, \t or \w: the letter sticks to what follows it.
SHORT = re.compile(r"\\(?<!\\\\)\\*[A-Za-z0-9]")
# Every hyphen and dash that can stand for "-" in a name.
HYPHENS = dict.fromkeys(
    [*range(0x2010, 0x2016), 0x2212, 0xFE58, 0xFE63, 0xFF0D], ord("-")
)

HYPHEN = re.compile(f"[{''.join(map(chr, HYPHENS))}]")

PART = r"[^\\/\s\"'`<>|:*?,;()\[\]{}]+"
REST = rf"(?:[\\/]+{PART})*"
# file:///x is the path /x.
FILE_URL = re.compile(r"\bfile:(?!//(?:[\s\"'`]|\Z))(?://)?(?=[\\/])", re.I)
# A mark of a diff, a comment or a script's first line right before a path, at the
# start of a line.
MARKED = re.compile(
    rf"^(?=\S){LEAD}(?:(?<=[+\-<>#*|!])(?<!\*\*)(?=[\\/])|(?=[A-Za-z]:[\\/]))", re.M
)
# \\server or \\server\C$, the hidden share of a drive.
SHARE = rf"\\{{2,}}{PART}(?:\\+[A-Za-z]\$)?"
DRIVE = "(?:(?:cygdrive/)?[a-z]/)?"
CAPITAL = r"(?!_)[^\W\da-z]"
# Unknown names require a filesystem signal. In particular, lowercase
# /users/ is common in API routes, and prose after a path is not a name.
HOME = re.compile(
    # A compiler flag, the line number of a grep and a remote editor authority also
    # introduce absolute paths. Ordinary repository components never do.
    r"""(?=[\\/v]|[A-Za-z]:)(?:(?<![^\s=:("'<>|\x60\[{,;])|(?<=-[IL])|(?<=[0-9]-)|(?<=[\s"'][+-])|vscode-remote://[^/\s]+)"""
    r"(?P<path>"
    rf"(?:[\\/]+(?:wsl\$|wsl\.localhost)[\\/]+{PART}|{SHARE})?"
    r"(?:(?:[A-Za-z]:|[\\/]+mnt[\\/]+[a-z])[\\/]+(?i:Users|Documents and Settings)"
    # /c/Users in Git Bash, /cygdrive/c/Users in Cygwin.
    r"|[\\/]+(?:home|(?:(?:cygdrive[\\/]+)?[a-z][\\/]+)?Users))[\\/]+(?![\\/])"
    r"(?:\\+[^\w/\\\r\n]|[^\\/\r\n,;]|,(?!\s))+?"
    r"(?<!\s)(?=/|\\+\w)"
    # A name with a space at the end of a path: both words start with a capital, and
    # a quote or the end of the line follows.
    rf"|/(?:home|{DRIVE}Users)/(?:{CAPITAL}[\w.-]*(?: {CAPITAL}[\w.-]*){{1,2}}"
    r"(?=[\"'\x60]|[ \t]*(?:[\r\n]|\Z))|[\w.-]+)"
    rf"|(?:[A-Za-z]:|{SHARE})\\+Users\\+[^\\\r\n,;]+"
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
# The same before a path only, so that \U in C:\Users stays.
SHORT_BEFORE_PATH = re.compile(
    r"\\(?<!\\\\)\\*[A-Za-z0-9](?=[A-Za-z]:[\\/]"
    rf"|[\\/]+(?:home|Users|root|wsl[$.]|private|{LOCAL_NAMES}))"
)
PLACE = re.compile(
    # A - before it can be the mark of a diff.
    rf"[\\/](?<![\\/][\\/][\\/])(?:(?<![A-Za-z0-9_.~-].)|(?<=^-.)|(?<=[\s\"'+<>#*|]-.))"
    rf"[\\/]*(?:private[\\/]+)?"
    rf"(?:{LOCAL_NAMES})[\\/]+{PART}{REST}",
    re.M,
)


def marks():
    """The marks of every script, as ranges for a set of characters: they belong to
    the letter before them, but \\w does not match them. Above U+FFFF each range
    costs time on every character, so two wide ones hold the scripts there."""
    ranges = []
    for code in range(0x300, 0x10000):
        if unicodedata.category(chr(code))[0] == "M":
            if ranges and ranges[-1][1] == code - 1:
                ranges[-1][1] = code
            else:
                ranges.append([code, code])
    return "".join(f"{chr(first)}-{chr(last)}" for first, last in ranges)


# A letter of any script, with marks and joiners behind it.
MARK = marks() + r"\xad\u200b-\u200d\u2060\ufeff"
MARK += r"\U00010a01-\U00011fff\U0001e000-\U0001e94a"
EMAIL = re.compile(
    rf"(?<![\w.+%{MARK}-])[\w.+%{MARK}-]+@"
    rf"(?:[\w{MARK}{''.join(map(chr, HYPHENS))}-]+\.)+(?:[^\W\d_][{MARK}]*){{2,}}"
)
SECRET = re.compile(
    r"(?=[gsxA-])(?:\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-[A-Za-z0-9_-]{20,}|xox[a-z]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,})"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
SECRET_START = re.compile(r"gh[pousr]_|github_pat_|sk-|xox|AKIA|AIza|-----BEGIN")
LOCAL_WORD = re.compile(rf"[\\/](?:root|{LOCAL_NAMES})[\\/]")
# The folder that pytest names after the login.
PYTEST = re.compile(r"pytest-of-[\w.-]*\w")
CREDENTIALS = (
    ("a token", SECRET, "[token]"),
    ("an e-mail address", EMAIL, "[mail]"),
)


# Only explicit route contexts exempt an inferred home. Known names and
# home prefixes are checked across the entire text, including request targets.
# These run over every text with a home folder in it. A pattern is fast when it
# starts with a few letters, so re.I is out and the port has a branch of its own.
def either(word):
    return "".join(f"[{c.upper()}{c.lower()}]" for c in word)


METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
ROUTES = ("http", "/api", "/v", *(m.lower() for m in METHODS))
VERB = "|".join(f"(?<={either(m[0])}){either(m[1:])}" for m in METHODS)
NAMED = (
    rf"[GHPDOghpdo/](?:(?<=[Hh])(?<!\w.){either('ttp')}[Ss]?://"
    rf"|(?<![^\W_].)(?:{VERB})[*_~`]*\s+(?:\\*[\"'`])?/"
    rf"|(?<=/)(?<![\w./-].)(?:{either('api')}|[Vv][0-9]+)/)"
)
PORT = re.compile(r":[0-9]+/")
WEB = re.compile(rf"{NAMED}[^\s\"'<>?#]*")
WEB_WITH_PORT = re.compile(
    rf"(?:{NAMED}|[\w.-](?<![\w.-].)[\w.-]*{PORT.pattern}|\[[A-Fa-f0-9:]+\]{PORT.pattern})"
    r"[^\s\"'<>?#]*"
)
FOLDERS = (
    ("a home folder", ROOT_HOME, "~"),
    ("a local folder", PLACE, "[path]"),
    ("a local folder", PYTEST, "[path]"),
)
# A normal Windows path: from a drive, a share, a home folder that is hidden
# already or the checkout, or relative with several parts. No part holds a line
# break or a character that Windows refuses in a name.
WORD = r"[\w$()~'-]{1,60}"
FILE = r"[\w.$()~+@'-]{1,120}"
FOLDER = rf"(?:\*{{1,3}}|{WORD}(?: {WORD}){{1,3}}|{FILE})"
WINDOWS = re.compile(
    rf"(?P<full>(?:(?:(?<![^\W_])|(?<=\\[nrt]))[A-Za-z]:|(?<!\w)~|(?<!\S)\./|"
    rf"(?<![\\\w])\\{{2,}}{FILE}\\+{FOLDER}(?=\\))"
    rf"\\+(?:{FOLDER}\\+)*(?:{FILE})?)"
    rf"|(?<![\w\\/:.~*-])(?:\w|\*{{1,3}}(?=\\)){FILE}?\\+"
    rf"(?:(?:{FILE}\\+)+{WORD}\.\w{{1,6}}(?![\w\\])|(?:{FILE}\\+){{2,}}{FILE})"
)
WHOLE = re.compile(r"x(?:64|86|32)(?![^\W_])")  # \x64 as a folder
HEX_RUN = re.compile(f"{H}{{1,6}}")
MAX_READINGS = 64  # of one path; one with more is left out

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
    """Match a name with quotes and backslashes in it, on either platform."""
    parts = []
    for i, char in enumerate(value):
        if char in "/\\":
            parts.append(r"[\\/]+")
        elif char == "'":
            parts.append(r"""(?:'"'"'|'\\''|\\*')""")
        elif char.isalnum() and (not i or value[i - 1] in "/\\"):
            parts.append(char)
        else:
            parts.append(r"\\*" + re.escape(char))
    return "".join(parts)


# CSI (including SGR colours), terminal strings and two-byte ESC commands. The
# ESC of a CSI can also be written ^[, \e or \E.
CONTROL = (
    r"(?:(?:\x1b|\^\[|\\[eE])\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b[]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x90\x98\x9c-\x9f]*(?:\x07|\x1b\\|\x9c)"
    r"|\x1b[ -/]*[@-Z\\-_]"
)
CONTROLS = re.compile(rf"(?=[\x1b^\\\x90-\x9f])(?:{CONTROL})")
SEEN_THROUGH = re.compile(rf"""(?=[\x1b^\\\x90-\x9f])(?:{CONTROL}|(?<!\\)\\+([/"']))""")


COLOUR = re.compile(r"\[[0-?]*[ -/]*[A-Za-z]")
# What stands for one space in a name: white space, or all from the last word of a
# line to the first one of the next. A single slash before a word stays, since it
# starts a path. One set of characters in front keeps the search fast.
NEXT = rf"{LEAD}(?:[\r\n{SOFT}]{LEAD})*(?!(?<=[^/]/)\w)"
SPACE = re.compile(
    rf"[\s\"'|+](?:(?<=[\r\n{SOFT}]){NEXT}"
    rf"|(?<=[{TAIL}])(?<![{TAIL}].)[{TAIL}]*[\r\n{SOFT}]{NEXT}"
    r"|(?<=\s)\s+|(?<=[^\S ]))"
)
LITERAL_SPACE = re.compile(SPACE.pattern.replace(LEAD, WITHOUT_PROMPTS.pattern))


def rewrite(text, layers, edits):
    """Apply ordered replacements. Each layer says where its text was edited,
    so that `place` finds a piece of the last text in the first one."""
    parts, end, size = [], 0, 0
    at, edited = [], []
    for start, stop, word in edits:
        parts.extend((text[end:start], word))
        size += start - end
        at.append(size)
        edited.append((start, stop, len(word)))
        size += len(word)
        end = stop
    if not parts:
        return text, layers
    return "".join(parts) + text[end:], (*layers, (at, edited))


def place(layers, start, stop):
    """The piece in the first text. A composed letter covers all of its own. This
    runs for every match in every view, so it is written out."""
    for at, edited in reversed(layers):
        k = bisect_right(at, start) - 1
        if k >= 0:
            first, after, size = edited[k]
            past = start - at[k] - size
            start = first if past < 0 else after + past
        k = bisect_right(at, stop - 1) - 1
        if k >= 0:
            _, after, size = edited[k]
            stop = after + max(stop - at[k] - size, 0)
    return start, stop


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


def visible(text):
    """The text a reader sees: no colour codes, and \\/ or \\" without its \\."""
    if not re.search(r"[\x1b^\\\x90-\x9f]", text):
        return text, ()
    edits = ((m.start(), m.end(), m[1] or "") for m in SEEN_THROUGH.finditer(text))
    return rewrite(text, (), edits)


def comparable(text, layers=(), plus=False, spaced=True, space=SPACE):
    """The same canonical spelling for machine identifiers and texts."""
    if not text.isascii():
        text = HYPHEN.sub("-", text)
        formats = {c for c in set(text) if unicodedata.category(c) == "Cf"}
        if formats:
            edits = ((i, i + 1, "") for i, c in enumerate(text) if c in formats)
            text, layers = rewrite(text, layers, edits)
        if not unicodedata.is_normalized("NFC", text):
            text, layers = rewrite(text, layers, compositions(text))
    if plus:
        text = text.replace("+", " ")
    if not spaced:
        return text, layers
    return rewrite(
        text, layers, ((m.start(), m.end(), " ") for m in space.finditer(text))
    )


def blanked(text):
    """The text as it is, and with its short escapes as spaces of equal length."""
    found = [text]
    if "\\" in text:
        for pattern in (SHORT, SHORT_BEFORE_PATH):
            found.append(pattern.sub(lambda m: " " * len(m[0]), text))
    return dict.fromkeys(found)


@lru_cache(maxsize=4096)
def in_a_name(digits):
    """Can the character with this number stand in a name, a host or a path?"""
    char = chr(min(int(digits, 16), 0x10FFFF))
    plain = unicodedata.normalize("NFKC", char).translate(HYPHENS)
    return unicodedata.category(char) == "Cf" or all(
        c in "0123456789.-_@/\\" or unicodedata.name(c, "").startswith("LATIN ")
        for c in plain
    )


def coded(match, masked):
    """Is this a code? In CSS \\eb is one, but it can also be \\e before a word.
    With a space behind it, it counts. Else only once the known names are
    `masked`, and not between a mark and a word, as in ***\\fagain."""
    css = match["css"]
    if not css:
        return True
    # A regex word between two boundary assertions. Other codes still count.
    if css == "ba" and match.string.startswith(r"\band\b", match.start()):
        return False
    if not match["end"]:
        text, start, end = match.string, match.start(), match.end()
        word = len(css) == 2 and css[0] in "abef" and text[end : end + 1].isalpha()
        if not masked or word and text.endswith("***", 0, start):
            return False
    return in_a_name(css)


def unseen(view, layers, seen, routes):
    """The lines of `view` that no earlier view had at the same place, and the
    lines around each: a method such as GET can stand on the line before its route. Only
    a name with a space in it goes over a line break in another way. `seen` holds
    the lines of the earlier views."""
    lines = view.split("\n")
    if seen and len(lines) != len(seen[0]):
        return view, layers
    if not seen:
        seen.append(lines)
        return view, layers
    rows = enumerate(zip(lines, *seen))
    fresh = [i for i, (line, *before) in rows if line not in before]
    if not fresh:
        return "", layers
    if len(fresh) == len(lines):
        seen.append(lines)
        return view, layers
    keep = set(fresh)
    for i in fresh if routes else ():
        for step in (-1, 1):
            near = i + step
            while 0 <= near < len(lines) and near not in keep:
                keep.add(near)
                start = lines[near].strip()[:1]
                # What starts as a path can be a route of the line above it.
                if start and (step > 0 or start not in "/\\\"'`"):
                    break
                near += step
    seen.append(lines)
    if len(keep) == len(lines):
        return view, layers
    edits, at, start = [], 0, 0
    for i, line in enumerate(lines):
        stop = at + len(line) + 1
        if i in keep:
            if start < at:
                edits.append((start, at, ""))
            start = stop
        at = stop
    if start < len(view):
        edits.append((start, len(view), ""))
    return rewrite(view, layers, edits)


@lru_cache(maxsize=4096)
def unseen_char(char):
    return char not in "\t\r\n" and unicodedata.category(char) in (
        "Cc",
        "Cf",
        "Zl",
        "Zp",
    )


def seen_line(line, prefix):
    """The line without what no reader sees, with its soft breaks closed."""
    parts = SOFT_BREAK.split(CONTROLS.sub("", line))
    parts = ["".join(c for c in part if not unseen_char(c)) for part in parts]
    if len(parts) == 1:
        return parts[0]
    return prefix.match(parts[0])[0] + "".join(inner(parts, prefix))


def inner(lines, prefix=LINE_LEAD):
    """The lines without what stands before and behind their own words. The end
    of a quote or table row goes only when the next nonblank line starts like one."""
    leads = [prefix.match(line)[0] for line in lines]
    found, before = [], ""
    for i, line in enumerate(lines):
        lead = leads[i]
        # In &#46; cut after its &, the # is part of the code.
        own = line[len(lead) :].rstrip()
        kept = before.endswith("&") and lead.rstrip().endswith("#")
        kept = "#" * (kept and own[:1] in "xX0123456789")
        if own and own[-1] in TAIL:
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            after = leads[j] if j < len(lines) else ""
            short = own.rstrip(TAIL)
            if any(c in after for c in "\"'|" if c in own[len(short) :]):
                own = short
        found.append(kept + own)
        before = found[-1] or before
    return found


def likely(match):
    """Is a code that is whole only without the line prefix meant as one? Else
    a \\ or && at the end of a command line would make one with the next word."""
    text, start, code = match.string, match.start(), match[0]
    if code[0] == "\\":
        word = re.match(
            rf"\\+(?:[a-fA-F]{H}|[xX]{H}$|u+{H}{{1,3}}$|U(?!{H}{{8}}))", code
        )
        return not word or not text[start - 1 : start].isspace()
    if code[0] == "&" and code[1] != "#":
        char = html.unescape(code.rstrip(";") + ";")
    elif re.fullmatch(f"%{H}{{2}}", code):
        char = chr(int(code[1:], 16))
    else:
        return True
    return all(c in " \xa0%&#;:'\\" or in_a_name(f"{ord(c):x}") for c in char)


def cut_codes(lines, rows, meant=None):
    """(the numbers of the lines that only together hold a code that starts in one
    of `rows`, whether it counts before the names are masked too). Empty lines
    add nothing but keep their numbers."""
    text, starts = "".join(lines), [0, *accumulate(map(len, lines))]
    for i in rows:
        tail = OPEN_END.search(lines[i])
        if not tail:
            continue
        at, end = starts[i] + tail.start(), starts[i + 1]
        while at < end:
            m = CODED.match(text, at)
            at = m.end() if m else at + 1
            if m and at > end and coded(m, True) and (not meant or meant(m)):
                yield range(i, bisect_left(starts, at)), coded(m, False)


def split_codes(text, masked=True, hider=None, runs=None):
    """(the lines, the line breaks, {index: reason} of the lines not to send).

    With a `hider` the separators of a normal Windows path are no codes, unless
    reading them as codes gives something it would hide."""
    parts = BREAK.split(text)
    lines, breaks, bad = parts[::2], parts[1::2], {}
    if not CODE_START.search(text) and text.isascii():
        return lines, breaks, bad
    views, seen = [text], lines
    literal = None
    colours = any(esc in text for esc in ("^[[", "\\e[", "\\E["))
    if colours or any(map(unseen_char, set(text))):
        seen = [seen_line(line, LINE_LEAD) for line in lines]
        if seen != lines:
            views.append("".join(map("".join, zip(seen, [*breaks, ""]))))
        if SOFT_BREAK.search(text):
            literal = [seen_line(line, WITHOUT_PROMPTS) for line in lines]
            if literal != seen and literal != lines:
                views.append("".join(map("".join, zip(literal, [*breaks, ""]))))
    paths, cut, found = {}, set(), []
    for view in views:
        rows = parts if view is text else BREAK.split(view)
        starts = [0, *accumulate(map(len, rows))][::2]
        ends = OPEN_LINE.finditer(view)
        cut.update(bisect_right(starts, m.start()) - 1 for m in ends)
        at, row, spans = 0, -1, []
        while m := CODED.search(view, at):
            at = m.end()
            if hider and m[0][0] == "\\" and (m["css"] or m[0][-1:].isalnum()):
                i = bisect_right(starts, m.start()) - 1
                if i != row:
                    row, line = i, rows[2 * i]
                    spans = list(WINDOWS.finditer(line))
                    offsets = [p.start() for p in spans]
                k = bisect_right(offsets, m.start() - starts[i]) - 1
                path = spans[k] if k >= 0 else None
                if path and path.end() > m.start() - starts[i] and separator(m, path):
                    paths.setdefault(hider.window(path), set()).add(i)
                    continue
            if coded(m, masked):
                i = bisect_right(starts, m.start()) - 1
                bad[i] = "a coded character"
                at = starts[i + 1] if i + 1 < len(starts) else len(view)
    if paths:
        excluded = set(bad)
        for key in hider.misread([p for p, rows in paths.items() if rows - excluded]):
            bad.update(dict.fromkeys(paths[key], "a coded character"))
    if cut:
        cut = sorted(cut)
        found += cut_codes(lines, cut)
        found += cut_codes(inner(seen), cut, likely)
        if literal or PROMPT.search(views[-1]):
            found += cut_codes(inner(literal or seen, WITHOUT_PROMPTS), cut, likely)
        for rows, always in found:
            if masked or always:
                bad.update(dict.fromkeys(rows, "a coded character"))
    marks = "".join(c for c in set(text) if unicodedata.combining(c))
    if marks:
        starts = [0, *accumulate(map(len, parts))][::2]
        for m in re.finditer(f"(?<![{marks}])[{marks}]{{{MARKS + 1},}}", text):
            i = bisect_right(starts, m.start()) - 1
            bad.setdefault(i, "too many combining marks")
            if runs is not None:
                runs.append((*m.span(), " " * len(m[0])))
    # A letter code cut over a line left out now could not be found later. Both
    # ways, as one can lead to the next.
    found.sort(key=lambda code: code[0].start)
    for rows, _ in [*found, *reversed(found)] if bad else ():
        if any(i in bad for i in rows):
            for i in rows:
                bad.setdefault(i, "a coded character")
    return lines, breaks, bad


def separator(match, path):
    """Can this code be the separator and the first letters of a folder?"""
    if match["css"]:
        return True
    text, at = match.string, match.start()
    while text[at] == "\\":
        at += 1
    number = text[at].isdigit() or WHOLE.match(text, at)
    return path["full"] and number and has_words(path[0])


@lru_cache(maxsize=4096)
def has_words(path):
    """A path of nothing but numbers says more as codes."""
    return re.search(r"[^\W\d_]{2}", CODED.sub("\\\\", path))


def readings(path, matters):
    """Each way to read the separators of a path as codes: (the text, the places
    of its decoded characters, the layers for `place`); None when too many."""
    text, start, stop = path
    near, choices = context(text), []
    for m in CODED.finditer(text, start, stop):
        at, head = m.start(), len(m[0]) - len(m[0].lstrip("\\"))
        run = HEX_RUN.match(text, at + head)
        digits = run[0] if run else ""
        ways = {(int(digits[:n], 16), n) for n in range(1, len(digits) + 1)}
        octal = re.match("[0-7]{0,4}", digits)[0]
        ways |= {(int(octal[:n], 8), n) for n in range(1, len(octal) + 1)}
        if whole := WHOLE.match(text, at + head):
            ways = {(int(whole[0][1:], 16), 3)}
        found = [None]
        for number, n in sorted(ways):
            end = at + head + n
            if number < 0x250 and chr(number).isprintable() or in_a_name(f"{number:x}"):
                char = chr(min(number, 0x10FFFF))
                if not matters(char, text[at - 1 : at], text[end : end + 1], near):
                    continue
                # CSS takes a space behind it as its end. Of two backslashes the
                # first can be the separator.
                ends = (end, end + 1) if text[end : end + 1] == " " else (end,)
                heads = (at, at + head - 1) if head > 1 else (at,)
                found += [(a, b, char) for a, b in product(heads, ends)]
        choices.append(found)
    size = 1
    for found in choices:
        size *= len(found)
    if size > MAX_READINGS:
        return None
    rows = []
    for edits in product(*choices):
        edits = [e for e in edits if e]
        if edits:
            row, layers = rewrite(text, (), edits)
            gone = [0, *accumulate(b - a - 1 for a, b, _ in edits)]
            spots = [a - g for (a, *_), g in zip(edits, gone)]
            rows.append((row, spots, layers))
    return rows


def in_a_home(char, before, after):
    """Can this decoded character stand in a login? The \\De of \\Desktop reads
    as a capital letter in the middle of a word."""
    if char == " ":
        return after.isalpha()
    if char.isupper():
        return not before.isalnum() or before.isupper()
    if char.isascii():
        return char.isalnum() or char in "._-@/\\"
    return char == "\xad" or ord(char) < 0x180 and char.islower() and char not in "ªº"


def context(text):
    """(a home folder, an address or a token) that can stand around a path."""
    lower = text.lower()
    return (
        any(word in lower for word in ("home", "users", "documents")),
        "@" in text or SECRET_START.search(text),
    )


def dashed(name):
    return re.sub("[^A-Za-z0-9]", "-", name)


def other_homes(text):
    """Infer a foreign home only outside URLs and HTTP request targets."""
    if "/" not in text and "\\" not in text:
        return
    lower = text.lower()
    # Repository paths such as src/home/index are common in large diffs.
    if (
        "users" not in lower
        and "documents" not in lower
        and not (
            "home" in text
            and (
                "\\\\" in text
                or "wsl" in text
                or "vscode-remote://" in text
                or re.search(r"[\\/](?<![a-z0-9._].)home[\\/]", text)
            )
        )
    ):
        return
    # As long as the text, so the places are the same.
    bare = MARKED.sub(lambda m: " " * len(m[0]), text)
    start = 0
    port = PORT.search(text)
    if not port and not any(w in lower for w in ROUTES):
        yield from HOME.finditer(bare)
        return
    if not HOME.search(bare):
        return
    web = WEB_WITH_PORT if port else WEB
    for route in web.finditer(text):
        yield from HOME.finditer(bare, start, route.start())
        start = route.end()
    yield from HOME.finditer(bare, start)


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
        self.checked_text = None
        self.withheld = []  # (field, line, reason) of each line not sent
        self.read = {}  # what `misread` found for each path
        self.possible_word = lru_cache(maxsize=4096)(self.possible)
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
            rf"(?=[{starts}/\\-]|.-)(?:(?![\\/])|{RUN_START})(?:{home})(?!\w|\\+ )",
            re.I,
        )
        variants = logins | {dashed(n) for n in logins if dashed(n).strip("-")}
        variants.update(re.sub(r"[._]", sep, n) for n in logins for sep in "._")
        private = "|".join(spelling(n) for n in sorted(variants, key=len, reverse=True))
        bounded = rf"(?:{private or '(?!)'})(?![^\W_])"
        starts = "".join(sorted({n[0] for n in variants}))
        ahead = f"(?=[{starts}])" if starts.isalnum() else ""
        self.login = re.compile(rf"{ahead}(?<![^\W_]){bounded}", re.I)
        self.after_colour = re.compile(bounded, re.I)

        self.paths = paths
        self.variants = variants | paths
        self.letters = set("".join(self.variants).lower())
        self.spaced = any(SPACE.search(n) or " " in n for n in self.variants)
        # Every spelling keeps its longest ASCII alphanumeric run intact.
        # A non-ASCII view may still compose or case-fold into a match.
        self.required = {
            max(re.findall("[a-z0-9]+", name.lower()), key=len, default="")
            for name in self.variants
        }

    def possible(self, text):
        if not text.isascii():
            if any(word in text for word in self.required):
                return True
            # NFD preserves required ASCII runs even across compositions.
            # IGNORECASE also equates dotted/dotless i and the long s.
            formats = {
                ord(c): None for c in set(text) if unicodedata.category(c) == "Cf"
            }
            if formats:
                text = text.translate(formats)
            lower = unicodedata.normalize("NFD", text.replace("İ", "i").lower())
            lower = lower.replace("ı", "i").replace("ſ", "s")
        else:
            lower = text.lower()
        lower = lower.replace("\\", "")
        return any(word in lower for word in self.required)

    def window(self, path):
        """(text, start, end) of a path with some text around it."""
        a, b = max(path.start() - 100, 0), path.end() + 100
        return path.string[a:b], path.start() - a, path.end() - a

    def misread(self, paths):
        """Those of `paths` that hold something private when their separators
        are read as codes, and that the marks for the plain path do not cover."""
        new = [p for p in paths if p not in self.read]
        rows, text, at = [], [], 0

        def matters(char, before, after, near):
            """Can this character make a difference? Most readings hold a letter
            that no name here has, so only few have to be scanned."""
            if char.isascii() or char.lower() in self.letters or not char.isalnum():
                return True
            return near[1] or near[0] and in_a_home(char, before, after)

        for path in new:
            found = readings(path, matters)
            self.read[path] = found is None
            for row, spots, layers in found or ():
                if any((m := CODED.match(row, i)) and coded(m, True) for i in spots):
                    self.read[path] = True
                    break
                if not (
                    any(context(row)) or LOCAL_WORD.search(row) or self.possible(row)
                ):
                    continue
                rows.append((at, path, row, spots, layers))
                text.append(row)
                at += len(row) + 3
        starts = [row[0] for row in rows]
        # No name, address or route goes on over a line of its own.
        for start, stop, _, what in self.scan("\n=\n".join(text)) if rows else ():
            at, path, row, spots, layers = rows[bisect_right(starts, start) - 1]
            start, stop = start - at, stop - at
            near = [i for i in spots if start - 1 <= i <= stop]
            if self.read[path] or not near or stop > len(row):
                continue
            if what == "a home folder" and not any(
                in_a_home(row[i], row[i - 1 : i], row[i + 1 : i + 2]) for i in near
            ):
                continue
            a, b = place(layers, start, stop)
            plain = self.scan(path[0])
            self.read[path] = not any(x <= a and b <= y for x, y, *_ in plain)
        return [p for p in paths if self.read[p]]

    def hide(self, text, names=True, field="text"):
        """`text` without its coded lines, and with a mark for each private one."""
        text = self.without_codes(text, field, masked=False, names=names)
        # One mark can expose another match.
        for _ in range(4):
            before = text
            text = self.once(text, names)
            if text == before:
                return self.without_codes(text, field, masked=True)
        self.withheld.extend(
            (field, i, "unstable masking")
            for i in range(1, len(BREAK.findall(text)) + 2)
        )
        return withheld(text)

    def without_codes(self, text, field, masked, names=True):
        runs = [] if self.spaced and not masked else None
        lines, breaks, bad = split_codes(text, masked, self, runs)
        if not bad:
            return text
        if runs is not None and len(bad) < len(lines):
            text = rewrite(text, (), runs)[0]
            self.mark_across(text, names, lines, breaks, bad)
        for i, reason in sorted(bad.items()):
            self.withheld.append((field, i + 1, reason))
            lines[i] = withheld(lines[i])
        return "".join(a + b for a, b in zip(lines, [*breaks, ""]))

    def name_ranges(self, text, lines, starts, bad):
        """The parts of a large text that a name over a line left out can be in."""
        if len(text) < 65536 or re.search(r"[\x1b\x90-\x9f]", text):
            yield 0, len(text)  # a terminal string can hide whole lines
            return
        # A line with these keeps a word in every view, as a short escape takes one
        # letter. Each such line needs another space in the name.
        word = re.compile("[a-z]{3}")
        width = max(len(n.split()) for n in self.variants)
        bounds = [0] * width
        bounds.extend(at for at, line in zip(starts, lines) if word.search(line))
        bounds.extend([len(text)] * (width + 1))
        start = stop = 0
        for i in sorted(bad):
            j = bisect_left(bounds, starts[i], width)
            if bounds[j - width] > stop:
                yield start, stop
                start = bounds[j - width]
            stop = bounds[j + width]
        yield start, stop

    def mark_across(self, text, names, lines, breaks, bad):
        """Mark what stays of a name that goes on in a line left out."""
        lengths = (len(line) + len(br) for line, br in zip(lines, breaks))
        starts, pieces = [0, *accumulate(lengths)], {}
        for at, end in self.name_ranges(text, lines, starts, bad):
            for a, b, *mark in self.scan(text[at:end], names, across=True):
                a, b = at + a, at + b
                rows = range(bisect_right(starts, a) - 1, bisect_left(starts, b))
                if any(i in bad for i in rows):
                    for i in rows:
                        part = max(0, a - starts[i]), min(len(lines[i]), b - starts[i])
                        if i not in bad and part[0] < part[1]:
                            pieces.setdefault(i, []).append((*part, *mark))
        for i, found in pieces.items():
            # Together: an address without its start would show its host.
            lines[i] = self.marked(lines[i], [*found, *self.scan(lines[i], names)])

    def once(self, text, names):
        text = FILE_URL.sub("", text)
        for root in self.roots:
            whole = r"\\?/" * root.startswith("/") + spelling(root.lstrip("/"))
            text = re.sub(rf"{whole}(?:\\*/(?=\S)|(?![\w.-]))", "./", text)
        matches = list(self.scan(text, names))
        # Reuse only a full scan with no matches, on exactly the same text.
        if names and not matches and len(text) >= 65536:
            self.checked_text = text
        return self.marked(text, matches)

    @staticmethod
    def marked(text, matches):
        matches.sort(key=lambda x: (x[0], -x[1]))
        out, end = [], 0
        for start, stop, mark, _ in matches:
            if start >= end:
                out.extend((text[end:start], mark[: stop - start]))
            end = max(stop, end)
        return "".join(out) + text[end:]

    def scan(self, text, names=True, across=False):
        """(start, end, mark, what) in any view. With across, only folded names."""
        possible = lru_cache(maxsize=4)(self.possible)
        seen = []
        views = dict([(text, ()), visible(text)])
        # Only HTTP methods can make adjacent lines relevant here. Blanking
        # short escapes cannot create a method, removing colour codes can.
        routes = False
        for shown, layers in views.items():
            if (
                not across
                and not routes
                and "\n" in shown
                and (len(views) > 1 or "\\" in shown)
            ):
                upper = shown.upper()
                routes = any(method in upper for method in METHODS)
            for view in blanked(shown):
                if not across:
                    fresh, below = unseen(view, layers, seen, routes)
                    fresh = self.hyphens(fresh, possible)
                    for start, stop, mark, what in self.matches(fresh, names, possible):
                        yield *place(below, start, stop), mark, what
                # Folding line breaks is safe for exact identifiers only, and
                # only a name with a space in it can go over a line break.
                if self.spaced:
                    fresh, below = view, layers
                if not possible(fresh):
                    continue
                if self.spaced and PROMPT.search(fresh):
                    literal, spans = comparable(
                        fresh, below, self.plus, space=LITERAL_SPACE
                    )
                    for a, b, mark, what in self.identifiers(literal, names, possible):
                        yield *place(spans, a, b), mark, what
                clean, below = comparable(fresh, below, self.plus, self.spaced)
                if clean != (fresh if self.spaced else HYPHEN.sub("-", fresh)):
                    for start, stop, mark, what in self.identifiers(
                        clean, names, possible
                    ):
                        yield *place(below, start, stop), mark, what

    def hyphens(self, text, possible):
        """Only scan for alternate dashes if a word with one could be a name."""
        if text.isascii() or not HYPHEN.search(text) or not possible(text):
            return text
        words = text.split("\n") if self.spaced else text.split()
        if not any(HYPHEN.search(w) and self.possible_word(w) for w in set(words)):
            return text
        plain = HYPHEN.sub("-", text)
        for pattern in (self.login, self.home):
            edits = [
                (*m.span(), m[0])
                for m in pattern.finditer(plain)
                if not text.startswith(m[0], m.start())
            ]
            text = rewrite(text, (), edits)[0]
        return text

    def matches(self, view, names, possible):
        for what, pattern, mark in CREDENTIALS + FOLDERS:
            if pattern is SECRET and not SECRET_START.search(view):
                continue
            if pattern is ROOT_HOME and "root" not in view:
                continue
            if pattern is PLACE and not LOCAL_WORD.search(view):
                continue
            if pattern is EMAIL and "@" not in view:
                continue
            for m in pattern.finditer(view):
                # A literal newline escape followed by a test decorator.
                if (
                    pattern is EMAIL
                    and m[0] == "n@pytest.mark.skip"
                    and view[m.start() - 1 : m.start()] == "\\"
                    and view[m.end() : m.end() + 1] != "/"
                ):
                    continue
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
                if hidden in result or label in (w[0] for w in self.withheld[-1:]):
                    raise Refused(f"{label} cannot be preserved")
                result[hidden] = self.walk(
                    item, fixed, names, f"{path}.{field_name(key, i)}"
                )
            return result
        return value


def withheld(text):
    return "[withheld]" if len(text) >= 10 else "***"[: len(text)]


def report(lines, names):
    """One line for each file of `names` with what was withheld from it."""
    for name in names:
        fields, count = {}, 0
        for field, line, reason in lines:
            if field == name or field.startswith((name + ".", name + "[")):
                where = fields.setdefault(reason, {}).setdefault(field, [])
                if where and where[-1][1] == line - 1:
                    where[-1][1] = line
                else:
                    where.append([line, line])
                count += 1
        if not count:
            continue
        said = []
        for reason, found in fields.items():
            places = [
                f"{field[len(name) :].lstrip('.')} "
                f"{f'line {a}' if a == b else f'lines {a}-{b}'}".strip()
                for field, where in found.items()
                for a, b in where
            ]
            more = len(places) - MAX_PLACES
            tail = f" and {more} more places" if more > 0 else ""
            said.append(f"{reason} in {', '.join(places[:MAX_PLACES])}{tail}")
        noun = "line" if count == 1 else "lines"
        yield f"Withheld from {name}: {count} {noun}, {'; '.join(said)}"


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
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid UTF-8 in export text"
    for path, one in fields(json.loads(text) if name.endswith(".json") else text):
        # check_rounds validates these literal roles before the scan.
        if name == "uat.json" and re.fullmatch(r"text\.rounds\[\d+\]\.tester", path):
            continue
        if one in public:
            continue
        for what in split_codes(one, hider=hider)[2].values():
            return f"{what} in {path}"
        if one == hider.checked_text:
            continue
        for _, _, _, what in hider.scan(one):
            return f"{what} in {path}"
    return ""
