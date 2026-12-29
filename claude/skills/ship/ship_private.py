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

PART = r"[^\\/\s\"'`<>|:*?,;()\[\]{}]+"
REST = rf"(?:[\\/]+{PART})*"
# file:///x is the path /x.
FILE_URL = re.compile(r"\bfile:(?://)?(?=[\\/])", re.I)
# A home folder on Linux, macOS, WSL or Windows, whatever stands before it.
HOME = re.compile(
    rf"(?:[\\/]+(?:wsl\$|wsl\.localhost)[\\/]+{PART})?"
    r"(?:[A-Za-z]:|[\\/]+mnt[\\/]+[a-z])?[\\/]+"
    r"(?:home|Users|Documents(?:\\* +)and(?:\\* +)Settings)[\\/]+"
    # Punctuation and spaces are legal in names. Only a path separator
    # (not a shell escape) or the end of the line is a safe boundary.
    r"(?:\\+[^\w/\\\r\n]|[^\\/\r\n])+",
    re.I,
)
ROOT_HOME = re.compile(r"(?<![A-Za-z0-9_.])[\\/]+root(?=[\\/])")
# Folders that name a machine or a session, with all that is below them.
PLACE = re.compile(
    rf"(?<![A-Za-z0-9_.~-])[\\/]+(?:private[\\/]+)?"
    rf"(?:tmp|var[\\/]+folders|mnt|media|Volumes|workspaces?|run[\\/]+user)"
    rf"[\\/]+{PART}{REST}"
)
# A home folder written with dashes, as Claude Code names its project folders.
DASHED = re.compile(r"-(?:home|Users)-[A-Za-z0-9_.]+(?=-|\b)")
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
HOMES = (("a home folder", HOME, "~"),)
FOLDERS = (
    ("a home folder", ROOT_HOME, "~"),
    ("a local folder", PLACE, "[path]"),
    ("a home folder", DASHED, "-~"),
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


def machine_names():
    """The login and the host name of this machine, where they say something."""
    found = set()
    with contextlib.suppress(OSError, KeyError, ImportError):
        found.add(getpass.getuser())
    found.add(re.split(r"[\\/]", os.path.expanduser("~").rstrip("/\\"))[-1])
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
        home = os.path.expanduser("~").rstrip("/\\")
        self.home = None
        if len(home) > 1:
            # Do not mistake a prefix of another home for our own.
            end = r"(?=/|\\+\w|$)" if HOME.match(home) else r"(?![\w.-])"
            parts = re.split(r"[\\/]", home)
            leaf = spelling(parts[-1])
            quoted = rf"""(?:'{leaf}'|"{leaf}"|{leaf})"""
            path = spelling("/".join(parts[:-1]) + "/") + quoted
            self.home = re.compile(path + end, re.I | re.M)
        known = {k.lower() for k in keep}
        names = machine_names() if names is None else names
        private = "|".join(spelling(n) for n in names if n and n.lower() not in known)
        # Match from left to right. A login like "Users" must never erase
        # the prefix that identifies somebody else's home.
        self.personal = HOME
        if private:
            login = rf"(?<![A-Za-z0-9])(?:{private})(?![A-Za-z0-9])"
            self.personal = re.compile(rf"{HOME.pattern}|(?P<login>{login})", re.I)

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
        if self.home:
            text = self.home.sub("~", text)
        # Protect whole tokens and addresses before replacing a login
        # that could also be part of either.
        for _, pattern, mark in CREDENTIALS:
            text = pattern.sub(mark, text)
        personal = self.personal if names else HOME
        text = personal.sub(
            lambda m: "***"[: len(m[0])] if m.lastgroup == "login" else "~", text
        )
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


def texts_of(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from texts_of(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from texts_of(k)
            yield from texts_of(v)


def left(name, data, public=()):
    """What an export must not hold and this file still does, or ''. A text in
    `public` is a branch name, which GitHub shows anyway."""
    text = data.decode("utf-8", "replace")
    texts = [text]
    if name.endswith(".json"):
        texts = list(texts_of(json.loads(text)))
    for one in texts:
        if one in public:
            continue
        for what, pattern, _ in CREDENTIALS + HOMES + FOLDERS:
            if pattern.search(one):
                return what
    return ""
