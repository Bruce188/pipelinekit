"""Watch an Agent tool run through its transcript and the commands it started."""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import time
from datetime import datetime

MAX_TAIL = 8 * 1024 * 1024
# A command starts after the transcript line that asks for it; allow clock skew.
SKEW = 2.0
GRACE = 2.0
# The result of a background Bash call names its shell's output file.
OUT = re.compile(r"written to: (\S+?\.output)\b")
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
    """Claude Code runs each Bash call as eval '<command>' in a session of its
    own, under the Claude Code process; a test holds this against a captured
    process list."""
    return "eval '" + command.replace("'", "'\"'\"'") + "'"


def stamp(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


def stdout_of(pid):
    """Linux: the file a process writes its output to."""
    with contextlib.suppress(OSError):
        return os.readlink(f"/proc/{pid}/fd/1")
    return None


def claude_of(pid):
    """Linux: CLAUDE_PID from a process's environment, which every Bash call of
    a Claude Code process and what it starts inherit."""
    with (
        contextlib.suppress(OSError, ValueError),
        open(f"/proc/{pid}/environ", "rb") as f,
    ):
        for item in f.read().split(b"\0"):
            if item.startswith(b"CLAUDE_PID="):
                return int(item[11:])
    return None


def same(a, b):
    """Start times read in two samples; ps rounds etime to seconds."""
    return abs(a - b) < SKEW


class Transcript:
    """Reads the agent's transcript as it grows: its Bash calls and its tokens."""

    def __init__(self, path):
        self.path, self.size, self.rest = path, -1, b""
        # call id -> {key, began, ended, out}
        self.calls, self.usage = {}, {}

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
        if not isinstance(row, dict):
            return
        msg = row.get("message")
        if not isinstance(msg, dict):
            return
        content = msg.get("content")
        parts = (
            [p for p in content if isinstance(p, dict)]
            if isinstance(content, list)
            else []
        )
        when = stamp(row.get("timestamp")) or time.time()
        if row.get("type") == "user":
            for part in parts:
                call = self.calls.get(part.get("tool_use_id"))
                if part.get("type") == "tool_result" and call:
                    call["ended"] = when
                    # A background call names the file its shell writes to.
                    found = OUT.search(json.dumps(part.get("content")))
                    call["out"] = found.group(1) if found else None
            return
        if row.get("type") != "assistant":
            return
        usage = msg.get("usage")
        if isinstance(usage, dict):
            # Each line of one message repeats its usage: count a message once.
            key = msg.get("id") or row.get("uuid") or len(self.usage)
            self.usage[key] = sum(v for k in USAGE if type(v := usage.get(k)) is int)
        for part in parts:
            call = part.get("input")
            if (
                part.get("type") == "tool_use"
                and part.get("name") == "Bash"
                and isinstance(call, dict)
                and isinstance(call.get("command"), str)
            ):
                self.calls[str(part.get("id", len(self.calls)))] = dict(
                    key=quoted(call["command"]), began=when, ended=None, out=None
                )

    @property
    def open(self):
        return any(call["ended"] is None for call in self.calls.values())

    @property
    def tokens(self):
        return sum(self.usage.values()) if self.usage else None


class Monitor:
    """The processes that provably belong to the agent.

    A Bash call's shell is the agent's when it is a session leader whose parent
    is the Claude Code process above this watcher, its command line holds the
    call, it started after the call, and either the call was still open when
    the shell was seen (a foreground call's shell ends before its result) or
    its output goes to the file the call's background result names. A call
    with two such shells proves neither. The agent's processes are then the
    members of those shells' sessions, which only their descendants can be,
    including those left behind after the shell exits, the processes writing
    to a background call's file, and the descendants of all of them.
    Everything else that may be the agent's is only listed, never stopped.
    """

    def __init__(self, transcript):
        self.transcript = transcript
        self.claude = None
        self.seen = {}  # call id -> {shell pid: start}
        self.ended = set()  # sessions found empty: their id may be reused

    def sample(self):
        """(rows, the agent's pids); processes before the transcript, so a
        call still open in it was open when the processes were read."""
        rows = processes()
        self.transcript.update()
        me = os.getpid()
        if self.claude is None and me in rows:
            # Above this watcher's own session: the Claude Code process.
            pid, sid = me, rows[me][1]
            while pid in rows and rows[pid][1] == sid:
                pid = rows[pid][0]
            self.claude = pid
        shells = {
            pid: row
            for pid, row in rows.items()
            if row[0] == self.claude and row[1] == pid
        }
        # ponytail: an open call's shell can be taken for another's with the
        # same text that started between the call and its own shell; that one
        # shows up later and makes the call prove neither, unless it ended
        # between two samples. Without /proc (macOS), background calls prove
        # nothing and their processes are only listed.
        for cid, call in self.transcript.calls.items():
            for pid, row in shells.items():
                if call["key"] not in row[4] or row[2] < call["began"] - SKEW:
                    continue
                if call["ended"] is not None and (
                    row[2] > call["ended"] + SKEW
                    or not call["out"]
                    or stdout_of(pid) != call["out"]
                ):
                    continue
                self.seen.setdefault(cid, {})[pid] = row[2]
        return rows, self.find(rows)

    def find(self, rows):
        sessions = {}
        for found in self.seen.values():
            if len(found) == 1:
                ((pid, start),) = found.items()
                if pid not in self.ended and (
                    pid not in rows or same(rows[pid][2], start)
                ):
                    sessions[pid] = start
        outs = {c["out"] for c in self.transcript.calls.values() if c["out"]}
        found = {
            pid
            for pid, row in rows.items()
            if (row[1] in sessions and row[2] >= sessions[row[1]] - SKEW)
            or (row[1] not in rows and outs and stdout_of(pid) in outs)
        }
        self.ended |= sessions.keys() - {row[1] for row in rows.values()}
        return descendants(rows, found) - mine(rows)

    def unproven(self, rows, found):
        """pid -> args of what may be the agent's but is not proven: the shells
        of a call that matched more than one and their sessions, and processes
        of this Claude Code process left in a session without its shell that
        started during one of the agent's calls."""
        shells = {
            pid
            for seen in self.seen.values()
            if len(seen) > 1
            for pid, start in seen.items()
            # A session outlives its shell; its id is not reused meanwhile.
            if pid not in rows or same(rows[pid][2], start)
        }
        spans = [
            (c["began"] - SKEW, c["ended"] + SKEW)
            for c in self.transcript.calls.values()
            if c["ended"] is not None
        ]
        maybe = {
            pid
            for pid, row in rows.items()
            if row[1] in shells
            or (
                row[1] not in rows
                and any(low <= row[2] <= high for low, high in spans)
                and claude_of(pid) == self.claude
            )
        }
        maybe = descendants(rows, maybe) - found - mine(rows)
        return {pid: rows[pid][4] for pid in sorted(maybe)}


def descendants(rows, found):
    found, children = set(found), {}
    for pid, row in rows.items():
        children.setdefault(row[0], []).append(pid)
    todo = list(found)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


def mine(rows):
    """This watcher and the processes above it."""
    pid, seen = os.getpid(), set()
    while pid in rows and pid not in seen:
        seen.add(pid)
        pid = rows[pid][0]
    return seen | {os.getpid(), os.getppid()}


def wait_for_stall(monitor, window):
    """Return once the transcript and the agent's commands were idle for window."""
    interval = min(5, window / 5)
    last = active = time.monotonic()
    rows, found = monitor.sample()
    length = monitor.transcript.size
    cpu = {pid: rows[pid][3] for pid in found}
    while True:
        # An open call's shell is proven only while the call is open: look often.
        time.sleep(min(interval, 1) if monitor.transcript.open else interval)
        now = time.monotonic()
        rows, found = monitor.sample()
        grown = monitor.transcript.size
        used = {pid: rows[pid][3] for pid in found}
        # Per process: one that exits proves nothing, a new one counts in full.
        busy = sum(max(0.0, t - cpu.get(pid, 0.0)) for pid, t in used.items())
        if grown != length or busy >= 0.01 * (now - last):
            active = now
        elif now - active >= window:
            return
        last, cpu, length = now, used, grown


def stop(monitor):
    """TERM, then KILL after GRACE, the agent's processes.

    Returns (stopped, left, unproven): the number signalled, and pid -> args of
    those still alive after KILL and of those that may be the agent's but
    were left alone."""
    rows, found = monitor.sample()
    unproven = monitor.unproven(rows, found)
    targets = {pid: rows[pid] for pid in found}
    left = dict(targets)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in left:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, sig)
        end = time.monotonic() + GRACE
        while left and time.monotonic() < end:
            time.sleep(0.05)
            rows = processes()
            # A pid that started again is a new process, not a survivor.
            left = {
                p: r for p, r in left.items() if p in rows and same(rows[p][2], r[2])
            }
        if not left:
            break
    return len(targets), {p: r[4] for p, r in left.items()}, unproven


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
