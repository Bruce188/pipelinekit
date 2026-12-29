"""The Sessions part of check.py: the lines of a CLAUDE.md that say where the
issues of the repository in the current directory are built, and how many at once."""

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


def number(value: str) -> str | None:
    return str(int(value)) if re.fullmatch(r"0?[1-9]|[1-9][0-9]", value) else None


# Line -> (its reading, the values it takes, what holds without it).
SETTINGS = {
    "Cloud": (
        cloud_value,
        "neither off nor not <paths>",
        "issues are built in the cloud when they can be",
    ),
    "Side sessions": (
        number,
        "not a number from 1 to 99",
        "at most 3 at once on this computer",
    ),
    "Cloud sessions": (
        number,
        "not a number from 1 to 99",
        "at most 8 at once in the cloud",
    ),
}
LINE = re.compile(rf"({'|'.join(SETTINGS)}):[ \t]*(.*?)[ \t]*", re.I)


def near_name(key: str, name: str) -> bool:
    """One missing, extra, changed or transposed character."""
    if abs(len(key) - len(name)) > 1:
        return False
    if len(key) > len(name):
        key, name = name, key
    i = next((i for i, ch in enumerate(key) if ch != name[i]), len(key))
    if len(key) < len(name):
        return key[i:] == name[i + 1 :]
    return key[i + 1 :] == name[i + 1 :] or (
        key[i : i + 2][::-1] == name[i : i + 2] and key[i + 2 :] == name[i + 2 :]
    )


# These words are one edit from Cloud, even with a plausible value after them.
ORDINARY_WORDS = {"aloud", "clod", "clouds", "cloudy", "clout", "loud"}


def looks_like_value(name: str, value: str) -> bool:
    """Without a colon, require clear evidence of a setting."""
    value = value.removesuffix(".").lower()
    if name != "Cloud":
        return number(value) is not None
    if value in ("off", "on"):
        return True
    # "not" also starts ordinary prose. Require each path to look like one.
    if not re.match(r"not[ \t]+", value):
        return False
    paths = value[3:].replace(",", " ").split()
    return bool(paths) and all(re.search(r"[/.*]", path) for path in paths)


def setting_error(content: str) -> tuple[str, str] | None:
    """Suggest a correction without ever reading the line as a setting."""
    key, colon, value = content.partition(":")
    for name, (read, _, _) in SETTINGS.items():
        size = len(name)
        if (
            content[:size].lower() == name.lower()
            and content[size : size + 1] in (" ", "\t")
            and looks_like_value(name, content[size:].strip())
        ):
            return name, f"missing colon after {name}"
        if not colon or not key[:1].isalpha() or read(value.strip()) is None:
            continue
        if key.rstrip().lower() == name.lower():
            return name, f"{name}: remove the space before the colon"
        if key.lower() in ORDINARY_WORDS:
            continue
        if near_name(key.lower(), name.lower()):
            return name, f"{clean(key)}: not understood, use {name}:"
    return None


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
    used, invalid = {}, set()
    sources = [(rel, os.path.join(top, rel)) for rel in FILES]
    sources.append(("~/.claude/CLAUDE.md", os.path.join(c.home, "CLAUDE.md")))
    for shown, path in sources:
        for number, content in lines_of(read_text(path)):
            m = LINE.fullmatch(content)
            if not m:
                if error := setting_error(content):
                    name, message = error
                    invalid.add(name)
                    c.add("sessions", "info", f"{shown}:{number} {message}")
                continue
            name = names[m.group(1).lower()]
            reading, valid, _ = SETTINGS[name]
            value = reading(m.group(2))
            if name in used:
                c.add(
                    "sessions",
                    "info",
                    f"{name}: {clean(m.group(2))} ({shown}:{number}) ignored",
                )
            elif value is None:
                invalid.add(name)
                c.add(
                    "sessions",
                    "info",
                    f"{name}: {shown}:{number} is not used, its value is {valid}",
                )
            else:
                used[name] = f"{clean(value)} ({shown}:{number})"
    for name, (_, _, default) in SETTINGS.items():
        none = "no valid line" if name in invalid else "no line"
        c.add("sessions", "info", f"{name}: {used.get(name) or f'{none}, {default}'}")
