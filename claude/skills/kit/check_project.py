"""The project section of check.py: which standard checks of `ship.py` the
repository of the current directory switched off with a line in its CLAUDE.md."""

from __future__ import annotations

import re

from check_base import PLAIN_BRANCH, git_value, run

# The same lines `ship_checks.py` honours; a test holds the two equal.
LINE_LEAD = re.compile(
    r"^(?:<!--\s*)?(?:>\s*)*(?:#{1,6}\s+)?(?:(?:[-*+]|\d{1,9}[.)])\s+)?"
    r"(?:\[[ xX]\]\s+)?"
)
SWITCH = re.compile(
    r"^[*_]*(green base|acceptance test|combined test)[*_]*\s*:[*_]*\s*off"
    r"[*_.\s]*(?:-->)?\s*$",
    re.I,
)
FILES = ("CLAUDE.md", ".claude/CLAUDE.md")
ALL_ON = "green base, acceptance test and combined test are on"
MAX_BYTES = 1_000_000
# ponytail: names the branch read instead of finding each pull request's base,
# which needs gh; read the PR base here if the two keep getting confused.
BASE_NOTE = (
    "read {where}; ship.py reads these lines on the base branch of each pull "
    "request, which can be another branch"
)


def switch_name(raw: str) -> str | None:
    line = LINE_LEAD.sub("", raw.strip(), count=1).replace("`", "")
    m = SWITCH.match(line)
    return m.group(1).lower() if m else None


def read_files() -> tuple[list[tuple[str, str]], str]:
    """([(file, text)], where): from the remote default branch, else the tree."""
    ref = git_value("symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    if ref:
        branch = ref.removeprefix("refs/remotes/origin/")
        where = f"on {branch}" if PLAIN_BRANCH.fullmatch(branch) else "on origin"
        found = []
        for rel in FILES:
            rc, out, _ = run(["git", "show", f"{ref}:{rel}"], timeout=5)
            if rc == 0 and len(out) <= MAX_BYTES:
                found.append((rel, out))
        return found, where
    top = git_value("rev-parse", "--show-toplevel")
    found = []
    for rel in FILES:
        try:
            with open(f"{top}/{rel}", encoding="utf-8", errors="replace") as f:
                found.append((rel, f.read(MAX_BYTES)))
        except OSError:
            pass
    return found, "(working tree)"


def check_project(c) -> None:
    """Only `[info]`: a switched-off check is the project's choice."""
    if git_value("rev-parse", "--is-inside-work-tree") != "true":
        c.add("project", "info", "not in a git repository")
        return
    files, where = read_files()
    off = []
    for rel, text in files:
        for number, raw in enumerate(text.lstrip("﻿").splitlines(), 1):
            name = switch_name(raw)
            if name and name not in {n for n, _ in off}:
                off.append((name, f"{rel}:{number} {where}"))
    for name, at in off:
        c.add("project", "info", f"{name} is off ({at})")
    if not off:
        c.add("project", "info", ALL_ON)
    if where.startswith("on "):
        c.add("project", "info", BASE_NOTE.format(where=where))
