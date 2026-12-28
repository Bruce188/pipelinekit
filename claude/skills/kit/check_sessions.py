"""The Sessions part of check.py: the lines of a CLAUDE.md that say where the
issues of the repository in the current directory are built."""

from __future__ import annotations

import importlib
import os
import re
import sys

from check_base import clean, git_value

# The judge loop's own reading of a CLAUDE.md, so that a line in a code block, a
# comment or a sentence is no setting here either.
PARSER = "loop_start"
FILES = ("CLAUDE.md", ".claude/CLAUDE.md")
MAX_BYTES = 1_000_000


def cloud_value(value: str) -> str | None:
    if value.lower() == "off":
        return "off"
    m = re.fullmatch(r"not[ \t]+(\S.*)", value, re.I)
    return f"not {m.group(1)}" if m else None


# Line -> (its reading, the values it takes, what holds without it).
SETTINGS = {
    "Cloud": (
        cloud_value,
        "neither off nor not <paths>",
        "issues are built in the cloud when they can be",
    ),
}
LINE = re.compile(rf"({'|'.join(SETTINGS)}):[ \t]*(.*?)[ \t]*", re.I)


def markdown_lines():
    """The judge loop's reader, or None in an install without it."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.normpath(os.path.join(here, "..", "judge-loop")))
    try:
        return importlib.import_module(PARSER).markdown_lines
    except Exception:  # noqa: BLE001 - no judge loop next to the kit: show nothing
        return None
    finally:
        sys.path.pop(0)


def read_text(path: str) -> str:
    try:
        if os.path.getsize(path) > MAX_BYTES or not os.path.isfile(path):
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def check_sessions(c) -> None:
    """Only `[info]`. Read from the checkout, whose CLAUDE.md is the one a session
    there has loaded, then from the user's own; the first valid line wins."""
    top = git_value("rev-parse", "--show-toplevel")
    lines_of = markdown_lines() if top else None
    if lines_of is None:
        return
    names = {name.lower(): name for name in SETTINGS}
    used = {}
    sources = [(rel, os.path.join(top, rel)) for rel in FILES]
    sources.append(("~/.claude/CLAUDE.md", os.path.join(c.home, "CLAUDE.md")))
    for shown, path in sources:
        for number, content in lines_of(read_text(path)):
            m = LINE.fullmatch(content)
            if not m:
                continue
            name = names[m.group(1).lower()]
            reading, valid, _ = SETTINGS[name]
            value = reading(m.group(2))
            if value is None:
                c.add(
                    "sessions",
                    "info",
                    f"{name}: {shown}:{number} is not used, its value is {valid}",
                )
            else:
                used.setdefault(name, f"{clean(value)} ({shown}:{number})")
    for name, (_, _, default) in SETTINGS.items():
        c.add("sessions", "info", f"{name}: {used.get(name) or f'no line, {default}'}")
