"""The open work a new session should hear about, as counts.

session-check.py calls summary() when a session starts. It looks in the
checkout the session starts in for:

- judge loops that stopped for the owner: a loop folder,
  docs/loops/<name>/<plan|build>, whose state.json says ask, blocked or stalled;
- items that wait for the owner's answer, in loops not yet finished: an open
  item whose last changes.md row is an `owner:` row, and an `Answer:` line in
  questions.md with nothing after it;
- branches whose last ship round failed: a test record, docs/uat/<branch>.json,
  whose last round has result fail, for a branch that still exists here.

What it returns holds counts and fixed text only, never text from those files.
It reads at most MAX_LOOPS loop folders and MAX_RECORDS records, each file up to
a size limit; a file it cannot read, a link and a file over its limit are left
out. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess

KINDS = ("plan", "build")
WAITING = ("ask", "blocked", "stalled")  # the loop stopped for the owner
UNFINISHED = ("open", *WAITING)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
ROW = re.compile(
    r"- r([0-9]{1,4}) \[([a-z-]+) ([A-Z][A-Za-z0-9_-]{0,19})\] "
    r"(fixed|answered|owner): \S"
)
EMPTY_ANSWER = re.compile(r"\s*(?:[-*+]\s+|[0-9]+[.)]\s+)?(\*\*|__)?Answer:\1?\s*")
MAX_LOOPS = 200
MAX_RECORDS = 200
MAX_STATE = 5 * 1024 * 1024  # as in judge-loop
MAX_TEXT = 200_000  # changes.md and questions.md, as in judge-loop
MAX_RECORD = 1_000_000
GIT_WAIT = 1  # seconds for the list of branches


def checkout_root(start):
    """The nearest folder at or above start that holds .git; None without one."""
    here = os.path.abspath(start)
    while True:
        if os.path.lexists(os.path.join(here, ".git")):
            return here
        up = os.path.dirname(here)
        if up == here:
            return None
        here = up


def read(path, limit):
    """The bytes of a plain file of at most limit bytes, else None."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, limit + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if len(data) <= limit else None


def read_json(path, limit):
    data = read(path, limit)
    try:
        value = json.loads(data.decode("utf-8")) if data else None
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def read_text(path):
    data = read(path, MAX_TEXT)
    return data.decode("utf-8", "replace") if data else ""


def real_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def entries(folder, limit):
    """Up to limit entries of a folder that is not a link, by name."""
    if not real_dir(folder):
        return []
    try:
        with os.scandir(folder) as it:
            found = sorted(it, key=lambda e: e.name)
    except OSError:
        return []
    return found[:limit]


def loop_folders(root):
    folder = os.path.join(root, "docs", "loops")
    if not real_dir(os.path.join(root, "docs")):
        return
    for entry in entries(folder, MAX_LOOPS):
        if not NAME.fullmatch(entry.name) or not real_dir(entry.path):
            continue
        for kind in KINDS:
            path = os.path.join(entry.path, kind)
            if real_dir(path):
                yield path


def is_open(item):
    """judge-loop's effective_open, read leniently."""
    if not isinstance(item, dict) or not item.get("open"):
        return False
    settled = item.get("settled")
    return not settled or (
        isinstance(settled, dict) and bool(settled.get("raised_again"))
    )


def owner_items(folder, st):
    items = st.get("items")
    if not isinstance(items, dict):
        return 0
    last = {}
    for line in read_text(os.path.join(folder, "changes.md")).splitlines():
        m = ROW.match(line)
        if m:
            last[f"{m.group(2)}:{m.group(3)}"] = m.group(4)
    return sum(
        1 for key, kind in last.items() if kind == "owner" and is_open(items.get(key))
    )


def empty_answers(folder):
    text = read_text(os.path.join(folder, "questions.md"))
    return sum(1 for line in text.splitlines() if EMPTY_ANSWER.fullmatch(line))


def loops(root):
    """(loops that wait for the owner, items that wait for an answer)."""
    waiting = answers = 0
    for folder in loop_folders(root):
        st = read_json(os.path.join(folder, "state.json"), MAX_STATE)
        outcome = st.get("outcome") if st else None
        if outcome not in UNFINISHED:
            continue
        waiting += outcome in WAITING
        answers += owner_items(folder, st) + empty_answers(folder)
    return waiting, answers


def branches(root):
    """The local branch names; None when git cannot list them."""
    try:
        p = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_WAIT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    return set(p.stdout.decode("utf-8", "replace").splitlines())


def failed_ships(root):
    """Branches here whose last ship round failed (a stopped loop included)."""
    folder = os.path.join(root, "docs", "uat")
    if not real_dir(os.path.join(root, "docs")):
        return 0
    found = []
    for entry in entries(folder, MAX_RECORDS):
        if not entry.name.endswith(".json"):
            continue
        data = read_json(entry.path, MAX_RECORD)
        rounds = data.get("rounds") if data else None
        if not isinstance(rounds, list) or not rounds:
            continue
        last = rounds[-1]
        if isinstance(last, dict) and last.get("result") == "fail":
            found.append(data.get("branch"))
    if not found:
        return 0
    here = branches(root)
    return sum(1 for b in found if here is None or b in here)


def count(n, word, plural=None):
    return f"{n} {word}" if n == 1 else f"{n} {plural or word + 's'}"


def summary(start):
    """(line for the user, note for Claude), or None when nothing is open."""
    root = checkout_root(start)
    if root is None:
        return None
    waiting, answers = loops(root)
    failed = failed_ships(root)
    parts = []
    loop_parts = []
    if waiting:
        verb = "waits" if waiting == 1 else "wait"
        loop_parts.append(f"{count(waiting, 'judge loop')} {verb} for you")
    if answers:
        verb = "waits" if answers == 1 else "wait"
        loop_parts.append(f"{count(answers, 'item')} {verb} for your answer")
    if loop_parts:
        parts.append(", ".join(loop_parts) + " (loop.py status)")
    if failed:
        branch = count(failed, "branch", "branches")
        parts.append(f"the last ship round failed on {branch} (ship.py status)")
    if not parts:
        return None
    found = "; ".join(parts)
    return (
        f"pipelinekit: {found}.",
        f"The pipelinekit session-start hook found open work in this checkout: "
        f"{found}. `python3 ~/.claude/skills/judge-loop/loop.py status` shows the "
        f"loops and `python3 ~/.claude/skills/ship/ship.py status` the ship "
        f"record of the branch it runs on. Tell the user about it before you "
        f"start new work.",
    )
