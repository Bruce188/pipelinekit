"""Watch an Agent tool run through its transcript and the commands it started."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import time
from datetime import datetime

MAX_TAIL = 8 * 1024 * 1024
# A command starts after the transcript line that asks for it; allow clock skew.
SKEW = 2.0
GRACE = 2.0
# Real transcripts end a final message with end_turn, rarely stop_sequence.
FINAL = ("end_turn", "stop_sequence")
USAGE = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


def clock(stamp):
    """ps etime/time: [[dd-]hh:]mm:ss[.cc] in seconds."""
    days, _, rest = stamp.rpartition("-")
    seconds = 0.0
    for field in rest.split(":"):
        seconds = 60 * seconds + float(field)
    return int(days or 0) * 86400 + seconds


def proc_rows():
    """Linux: exact CPU ticks, including reaped children; ps rounds to seconds."""
    tick = os.sysconf("SC_CLK_TCK")
    with open("/proc/uptime") as up:
        boot = time.time() - float(up.read().split()[0])
    uid, rows = os.getuid(), {}
    for name in os.listdir("/proc"):
        if not name.isdecimal():
            continue
        try:
            if os.stat(f"/proc/{name}").st_uid != uid:
                continue
            with open(f"/proc/{name}/stat", "rb") as f:
                # comm can hold spaces and ")"; fields 3 onward follow the last ")".
                fields = f.read().rsplit(b")", 1)[1].split()
            with open(f"/proc/{name}/cmdline", "rb") as f:
                args = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if fields[0] == b"Z":
            continue
        rows[int(name)] = (
            int(fields[1]),
            int(fields[3]),
            boot + int(fields[19]) / tick,
            sum(map(int, fields[11:15])) / tick,
            args.strip(),
        )
    return rows


def ps_rows():
    """Other systems: -S adds the CPU of reaped children."""
    try:
        out = subprocess.run(
            [
                "ps",
                "-S",
                "-ww",
                "-axo",
                "pid=,ppid=,pgid=,uid=,stat=,etime=,time=,args=",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    now, uid, rows = time.time(), os.getuid(), {}
    for line in out.splitlines():
        parts = line.split(None, 7)
        try:
            if int(parts[3]) != uid or parts[4].startswith("Z"):
                continue
            rows[int(parts[0])] = (
                int(parts[1]),
                int(parts[2]),
                now - clock(parts[5]),
                clock(parts[6]),
                " ".join(parts[7:]),
            )
        except (ValueError, IndexError):
            continue
    return rows


def processes():
    """pid -> (ppid, session, started, cpu, args) of this user's processes."""
    if os.path.isfile("/proc/uptime"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            return proc_rows()
    return ps_rows()


def quoted(command):
    """Claude Code runs each Bash call as eval '<command>' in a session of its own."""
    return "eval '" + command.replace("'", "'\"'\"'") + "'"


def stamp(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


class Transcript:
    """Reads the agent's transcript as it grows: its Bash calls and its tokens."""

    def __init__(self, path):
        self.path, self.size, self.rest = path, -1, b""
        self.calls, self.usage = [], {}

    def update(self):
        """Read what was appended; return the size read so far, -1 for none."""
        try:
            with open(self.path, "rb") as stream:
                stream.seek(max(self.size, 0))
                data = stream.read()
        except OSError:
            return self.size
        self.size = max(self.size, 0) + len(data)
        *lines, self.rest = (self.rest + data).split(b"\n")
        for line in lines:
            with contextlib.suppress(ValueError, RecursionError):
                self.add(json.loads(line))
        return self.size

    def add(self, row):
        if not isinstance(row, dict) or row.get("type") != "assistant":
            return
        msg = row.get("message")
        if not isinstance(msg, dict):
            return
        usage = msg.get("usage")
        if isinstance(usage, dict):
            # Each line of one message repeats its usage: count a message once.
            key = msg.get("id") or row.get("uuid") or len(self.usage)
            self.usage[key] = sum(v for k in USAGE if type(v := usage.get(k)) is int)
        content = msg.get("content")
        for part in content if isinstance(content, list) else ():
            if not isinstance(part, dict):
                continue
            call = part.get("input")
            if (
                part.get("type") == "tool_use"
                and part.get("name") == "Bash"
                and isinstance(call, dict)
                and isinstance(call.get("command"), str)
            ):
                self.calls.append(
                    (quoted(call["command"]), stamp(row.get("timestamp")))
                )

    @property
    def tokens(self):
        return sum(self.usage.values()) if self.usage else None


def owned(rows, calls):
    """The agent's commands: each shell that runs one of its Bash calls, started
    no earlier than the call, the rest of that shell's session, and all their
    descendants. Never this watcher or the processes above it."""
    # ponytail: tied to Claude Code's eval '<command>' wrapper. If that changes,
    # no command is found and only transcript writes count; a foreground call
    # ends within the Bash tool's 10-minute limit and writes its result.
    roots = {
        pid
        for pid, row in rows.items()
        if any(key in row[4] and row[2] >= at - SKEW for key, at in calls)
    }
    # A session leader only: a shell in the session of Claude Code itself
    # would take the whole session with it.
    sessions = {pid for pid in roots if rows[pid][1] == pid}
    found = {pid for pid, row in rows.items() if pid in roots or row[1] in sessions}
    children = {}
    for pid, row in rows.items():
        children.setdefault(row[0], []).append(pid)
    todo = list(found)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in found:
                found.add(child)
                todo.append(child)
    pid, mine = os.getpid(), set()
    while pid in rows and pid not in mine:
        mine.add(pid)
        pid = rows[pid][0]
    return found - mine - {os.getpid(), os.getppid()}


def wait_for_stall(transcript, window):
    """Return once the transcript and the agent's commands were idle for window."""
    interval = min(5, window / 5)
    last = active = time.monotonic()
    length = transcript.update()
    rows = processes()
    cpu = {pid: rows[pid][3] for pid in owned(rows, transcript.calls)}
    while True:
        time.sleep(interval)
        now = time.monotonic()
        grown = transcript.update()
        rows = processes()
        used = {pid: rows[pid][3] for pid in owned(rows, transcript.calls)}
        # Per process: one that exits proves nothing, a new one counts in full.
        busy = sum(max(0.0, t - cpu.get(pid, 0.0)) for pid, t in used.items())
        if grown != length or busy >= 0.01 * (now - last):
            active = now
        elif now - active >= window:
            return
        last, cpu, length = now, used, grown


def stop(transcript):
    """TERM, then KILL after GRACE, the agent's commands; (stopped, left)."""
    rows = processes()
    targets = {pid: rows[pid][4] for pid in owned(rows, transcript.calls)}
    left = dict(targets)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in left:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, sig)
        end = time.monotonic() + GRACE
        while left and time.monotonic() < end:
            time.sleep(0.05)
            rows = processes()
            # The same pid with other args is a new process, not a survivor.
            left = {p: a for p, a in left.items() if p in rows and rows[p][4] == a}
        if not left:
            break
    return len(targets), len(left)


def message_lines(path):
    """The transcript's message lines, read from the tail only."""
    with open(path, "rb") as stream:
        end = os.fstat(stream.fileno()).st_size
        start = max(0, end - MAX_TAIL)
        lines = os.pread(stream.fileno(), end - start, start).splitlines()
    if start:
        lines = lines[1:]
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") in ("assistant", "user"):
            yield row


def final_answer(path):
    """The final text answer, when the agent's last turn ended.

    Claude Code writes one transcript line per content block; each carries
    the message's stop_reason.
    """
    chunks, msg_id = [], None
    try:
        for row in message_lines(path):
            msg = row.get("message")
            if row["type"] != "assistant" or not isinstance(msg, dict):
                break
            if msg_id is None:
                if msg.get("stop_reason") not in FINAL:
                    return None
                msg_id = msg.get("id")
            elif msg.get("id") != msg_id:
                break
            content = msg.get("content")
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            if not isinstance(content, list):
                return None
            for part in reversed(content):
                if not isinstance(part, dict) or part.get("type") == "tool_use":
                    return None
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
    except (OSError, KeyError, RecursionError):
        return None
    answer = "".join(reversed(chunks))
    return answer if answer.strip() else None
