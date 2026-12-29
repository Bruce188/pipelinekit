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
from urllib.parse import unquote

from ship_records import Refused

PART = r"[^\\/\s\"'`<>|:*?,;()\[\]{}]+"
REST = rf"(?:[\\/]+{PART})*"
# file:///x is the path /x.
FILE_URL = re.compile(r"\bfile:(?://)?(?=[\\/])", re.I)
# Unknown names require a filesystem signal. In particular, lowercase
# /users/ is common in API routes, and prose after a path is not a name.
HOME = re.compile(
    rf"(?:[\\/]+(?:wsl\$|wsl\.localhost)[\\/]+{PART})?"
    r"(?:(?:[A-Za-z]:|[\\/]+mnt[\\/]+[a-z])[\\/]+(?i:Users|Documents and Settings)"
    r"|[\\/]+(?:home|Users))[\\/]+"
    r"(?:\\+[^\w/\\\r\n]|[^\\/\r\n,;]|,(?!\s))+?"
    r"(?<!\s)(?=/|\\+\w)"
    r"|(?<=HOME=)/home/[\w.-]+"
    r"|[A-Za-z]:\\+Users\\+[^\\\r\n,;]+"
)
ROOT_HOME = re.compile(r"(?<![A-Za-z0-9_.])[\\/]+root(?=[\\/])")
# Folders that name a machine or a session, with all that is below them.
PLACE = re.compile(
    rf"(?<![A-Za-z0-9_.~-])[\\/]+(?:private[\\/]+)?"
    rf"(?:tmp|var[\\/]+folders|mnt|media|Volumes|workspaces?|run[\\/]+user)"
    rf"[\\/]+{PART}{REST}"
)
EMAIL = re.compile(r"[A-Za-z0-9_.+%-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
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
WEB = re.compile(
    r"(?:\bhttps?://|(?:\b[\w.-]+|\[[a-f0-9:]+\]):[0-9]+/|\b(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)\s+/)\S*",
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


# Start only at the first backslash so a long unmatched run is scanned once.
ESCAPE = re.compile(
    r"(?:%[a-f0-9]{2})+|(?<!\\)\\+(?:u([a-f0-9]{4})|x([a-f0-9]{2}))", re.I
)
DECODE_LIMIT = 8


def decoded(text):
    """Match escaped spellings without rewriting unrelated escapes."""
    offsets = None
    for _ in range(DECODE_LIMIT):
        view, inner = decode_once(text)
        if inner is None:
            return text, offsets
        # Compose each map so replacements still index the original text.
        offsets = inner if offsets is None else [offsets[i] for i in inner]
        text = view
    raise Refused("too many layers of escaping to check for private text")


def decode_once(text):
    if not ESCAPE.search(text):
        return text, None
    parts, offsets, end = [], [], 0
    for hit in ESCAPE.finditer(text):
        parts.append(text[end : hit.start()])
        offsets.extend(range(end, hit.start()))
        pos, end = hit.span()
        if hit[1] or hit[2]:
            parts.append(chr(int(hit[1] or hit[2], 16)))
            offsets.append(pos)
        else:
            word = unquote(hit[0], errors="surrogateescape")
            parts.append(word)
            for char in word:
                offsets.append(pos)
                pos += 3 * len(char.encode("utf8", "surrogateescape"))
    offsets.extend(range(end, len(text) + 1))
    return "".join(parts) + text[end:], offsets


def dashed(name):
    return re.sub("[^A-Za-z0-9]", "-", name)


def other_homes(text):
    """Infer a foreign home only outside URLs and HTTP request targets."""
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
        paths = homes()
        for login in logins:
            paths.update(("/home/" + login, "/Users/" + login))
        forms = []
        for path in sorted(paths, key=len, reverse=True):
            parts = re.split(r"[\\/]", path)
            leaf = spelling(parts[-1])
            quoted = rf"""(?:'{leaf}'|"{leaf}"|{leaf})"""
            forms.append(spelling("/".join(parts[:-1]) + "/") + quoted)
            drive = r"(?:[a-z]-)?" if path.startswith("/Users/") else ""
            forms.append(drive + re.escape(dashed(path)))
        home = "|".join(forms) or "(?!)"
        self.home = re.compile(rf"(?:{home})(?!\w|\\+ )", re.I)
        variants = logins | {dashed(n) for n in logins if dashed(n).strip("-")}
        variants.update(re.sub(r"[._]", sep, n) for n in logins for sep in "._")
        private = "|".join(spelling(n) for n in sorted(variants, key=len, reverse=True))
        self.login = re.compile(rf"(?<![^\W_])(?:{private or '(?!)'})(?![^\W_])", re.I)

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
        view, offsets = decoded(text)
        # Work on the decoded view, copying unmatched spans verbatim.
        matches = []
        for _, pattern, mark in CREDENTIALS:
            matches.extend((m.start(), m.end(), mark) for m in pattern.finditer(view))
        matches.extend((m.start(), m.end(), "~") for m in self.home.finditer(view))
        matches.extend((m.start(), m.end(), "~") for m in other_homes(view))
        if names:
            for m in self.login.finditer(view):
                matches.append((m.start(), m.end(), "***"[: len(m[0])]))
        out, end = [], 0
        for start, stop, mark in sorted(matches, key=lambda x: (x[0], -x[1])):
            if offsets:
                start, stop = offsets[start], offsets[stop]
            if start >= end:
                out.extend((text[end:start], mark))
                end = stop
        text = "".join(out) + text[end:]
        for _, pattern, mark in FOLDERS:
            text = pattern.sub(mark, text)
        return text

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
        view, _ = decoded(one)
        if hider.home.search(view) or hider.login.search(view):
            return f"a private name in {path}"
        if any(other_homes(view)):
            return f"a home folder in {path}"
        for what, pattern, _ in CREDENTIALS + FOLDERS:
            if pattern.search(view):
                return f"{what} in {path}"
    return ""
