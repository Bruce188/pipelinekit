"""Local, append-only watchdog statistics, separate from judge scores."""

import json
import os
import stat

from loop_state import Loop
from loop_text import Exit, say

LOG = "agents.jsonl"
EVENTS = ("start", "stall", "stop", "retry", "finished", "failed")


def append(loop, data):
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


def take_builder_log(loop):
    """The first builder precedes start/skip, even on a reused branch."""
    if loop.kind != "build":
        return
    pending = Loop(loop.ctx, "before-build", loop.name)
    try:
        data = read_log(pending)
        if data:
            append(loop, data)
            pending.path(LOG).unlink()
    except (Exit, OSError):
        # The state is already committed. Leave the pending log for inspection.
        say("note: could not move before-build/agents.jsonl into the build")


def stats(loop):
    counts = dict.fromkeys(EVENTS, 0)
    try:
        for line in read_log(loop).splitlines():
            row = json.loads(line)
            if isinstance(row, dict) and row.get("event") in EVENTS:
                counts[row["event"]] += 1
    except (Exit, OSError, ValueError, RecursionError):
        return None
    return counts
