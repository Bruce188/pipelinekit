"""Local, append-only watchdog statistics, separate from judge scores."""

import contextlib
import json
import os
import stat

from loop_state import Loop
from loop_text import Exit, say, slug

LOG = "agents.jsonl"
TAIL = 1024 * 1024
EVENTS = (
    "start",
    "stall",
    "stop",
    "retry-due",
    "retry",
    "finished",
    "ended",
    "failed",
)


def untracked(loop, name=LOG):
    """An ignore rule does not cover a file git already tracks."""
    rel = f"{loop.rel}/{name}"
    if loop.ctx.git.run("ls-files", "-z", "--", rel).stdout:
        raise OSError(f"{rel} is tracked by git")


def append(loop, data):
    untracked(loop)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(loop.path(LOG), flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("unsafe event log")
        if os.write(fd, data) != len(data):
            raise OSError("short event write")
    finally:
        os.close(fd)


def read_log(loop):
    path = loop.path(LOG)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise OSError("unsafe event log")
    return loop.read(LOG) or b""


def read_rows(loop):
    """The rows of the log's last TAIL bytes; a line that is no JSON object is
    passed over, so one bad append does not stop every later watcher."""
    path = loop.path(LOG)
    if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
        raise OSError("unsafe event log")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
    except FileNotFoundError:
        return []
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("unsafe event log")
        # ponytail: counts cover the tail only; a log past TAIL undercounts.
        start = max(0, info.st_size - TAIL)
        lines = os.pread(fd, info.st_size - start, start).splitlines()
    finally:
        os.close(fd)
    rows = []
    for line in lines[1 if start else 0 :]:
        with contextlib.suppress(ValueError, RecursionError):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def pending(ctx):
    """The log of runs before start build on this branch, such as the first builder."""
    return Loop(ctx, "before-build", slug(ctx.branch))


def take_builder_log(loop):
    """The first builder precedes start/skip, even on a reused branch."""
    if loop.kind != "build":
        return
    before = Loop(loop.ctx, "before-build", loop.name)
    try:
        untracked(before)
        data = read_log(before)
        if data:
            append(loop, data)
            before.path(LOG).unlink()
    except (Exit, OSError):
        # The state is already committed. Leave the pending log for inspection.
        say("note: could not move before-build/agents.jsonl into the build")


def stats(loop):
    counts = dict.fromkeys(EVENTS, 0)
    try:
        for row in read_rows(loop):
            if row.get("event") in EVENTS:
                counts[row["event"]] += 1
    except (Exit, OSError, ValueError, RecursionError):
        return None
    return counts
