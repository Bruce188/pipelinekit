"""The project section of check.py: which standard checks of `ship.py` the
repository of the current directory switched off with a line in its CLAUDE.md."""

from __future__ import annotations

import os
import re

from check_base import PLAIN_BRANCH, git_value, load_json, run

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


def read_files(top: str, quick: bool) -> tuple[list[tuple[str, str]], str]:
    """([(file, text)], where): from the remote default branch, else the tree."""
    ref = git_value("symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    if ref:
        branch = ref.removeprefix("refs/remotes/origin/")
        where = f"on {branch}" if PLAIN_BRANCH.fullmatch(branch) else "on origin"
        # A missing file has no switches. A failed read tells us nothing.
        # At startup the listing and the two reads must fit in four seconds.
        limit = 1 if quick else 5
        rc, names, _ = run(
            ["git", "-C", top, "ls-tree", "--name-only", ref, "--", *FILES],
            timeout=limit,
        )
        if rc != 0:
            raise OSError(f"could not list CLAUDE.md files {where}")
        found = []
        for rel in FILES:
            if rel not in names.splitlines():
                continue
            rc, out, _ = run(["git", "show", f"{ref}:{rel}"], timeout=limit)
            if rc != 0:
                why = " (command failed to start or timed out)" if rc is None else ""
                raise OSError(f"could not read {rel} {where}{why}")
            if len(out) > MAX_BYTES:
                raise OSError(f"could not read {rel} {where}: too large")
            found.append((rel, out))
        return found, where
    found = []
    for rel in FILES:
        try:
            with open(f"{top}/{rel}", encoding="utf-8", errors="replace") as f:
                text = f.read(MAX_BYTES + 1)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise OSError(f"could not read {rel}: {exc.strerror}") from exc
        if len(text) > MAX_BYTES:
            raise OSError(f"could not read {rel}: too large")
        found.append((rel, text))
    return found, "(working tree)"


def check_project(c) -> None:
    """Warn about disabled hooks and report the project's ship switches."""
    top = git_value("rev-parse", "--show-toplevel")
    for rel in (".claude/settings.json", ".claude/settings.local.json"):
        path = os.path.join(top or ".", rel)
        if os.path.islink(path) or (os.path.exists(path) and not os.path.isfile(path)):
            c.add(
                "install", "warn", f"{rel}: cannot check disableAllHooks on this path"
            )
            continue
        settings, why = load_json(path)
        if why and why != "missing":
            c.add("install", "warn", f"{rel}: cannot check disableAllHooks ({why})")
        elif settings and settings.get("disableAllHooks") is True:
            c.add(
                "install",
                "warn",
                f"{rel}: disableAllHooks is set, so Claude Code runs no hook",
                fix=f"remove disableAllHooks from {rel}",
            )
    if not top:
        c.add("project", "info", "not in a git repository")
        return
    try:
        files, where = read_files(top, c.quick)
    except OSError as exc:
        c.add("project", "info", str(exc))
        return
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
