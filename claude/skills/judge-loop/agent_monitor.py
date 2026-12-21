"""Watch an Agent tool run through its transcript and the commands it started."""

from __future__ import annotations

import contextlib
import json
import math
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
SETTLE = 0.25
DEFAULT_TIMEOUT = 120.0
# Claude Code's answer to a background Bash call names its shell's output file.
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


def stamp(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


def call_timeout(value):
    """Seconds Claude Code lets a foreground Bash call run before it ends it:
    the call's own timeout, else the session's default, else 2 minutes."""
    for ms in (value, os.environ.get("BASH_DEFAULT_TIMEOUT_MS")):
        with contextlib.suppress(TypeError, ValueError):
            seconds = float(ms) / 1000
            if seconds > 0 and math.isfinite(seconds):
                return seconds
    return DEFAULT_TIMEOUT


def writers(pids, paths):
    """pid -> the file of paths it has open as stdout or stderr."""
    if not os.path.isdir("/proc/self/fd"):
        found = lsof_writers(paths)
        return {pid: path for pid, path in found.items() if pid in pids}
    found = {}
    for pid in pids:
        for fd in (1, 2):
            with contextlib.suppress(OSError):
                path = os.readlink(f"/proc/{pid}/fd/{fd}")
                if path in paths:
                    found[pid] = path
                    break
    return found


def lsof_writers(paths):
    """Systems without /proc (macOS): the same through lsof."""
    try:
        out = subprocess.run(
            ["lsof", "-w", "-n", "-P", "-a", "-d", "1,2", "-F", "pn", "--", *paths],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found, pid = {}, None
    for line in out.splitlines():
        if line.startswith("p") and line[1:].isdecimal():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None and line[1:] in paths:
            found[pid] = line[1:]
    return found


def claude_of(pid):
    """Linux: CLAUDE_PID from a process's environment, which every Bash call of
    a Claude Code process and what it starts inherit (checked on Claude Code
    2.1.322). Elsewhere None: nothing is listed."""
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
        # call id -> {began, ended, background, timeout, out}
        self.calls, self.usage = {}, {}

    def update(self):
        """Read what was appended; return the size read so far, -1 for none.

        The position moves only after the lines are read: a stop signal in
        between reads them again, and reading a line twice changes nothing."""
        try:
            with open(self.path, "rb") as stream:
                stream.seek(max(self.size, 0))
                data = stream.read()
        except OSError:
            return self.size
        *lines, rest = (self.rest + data).split(b"\n")
        for line in lines:
            with contextlib.suppress(ValueError, RecursionError):
                self.add(json.loads(line))
        self.size, self.rest = max(self.size, 0) + len(data), rest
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
                    # Claude Code's own answer to a background call names the
                    # file its shell writes to; the command's output is not in it.
                    found = call["background"] and OUT.search(
                        json.dumps(part.get("content"))
                    )
                    if found:
                        call["out"] = os.path.realpath(found.group(1))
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
            ):
                self.calls.setdefault(
                    str(part.get("id", len(self.calls))),
                    dict(
                        began=when,
                        ended=None,
                        background=call.get("run_in_background") is True,
                        timeout=call_timeout(call.get("timeout")),
                        out=None,
                    ),
                )

    def waiting(self, now):
        """A foreground call is running, short of the timeout Claude Code
        ends it at: a command that waits (a CI watch, a slow test) is no stall."""
        return any(
            c["ended"] is None and now < c["began"] + c["timeout"] + SKEW
            for c in self.calls.values()
        )

    @property
    def unwatched(self):
        """Background calls whose answer named no output file."""
        return sum(
            c["background"] and c["ended"] is not None and not c["out"]
            for c in self.calls.values()
        )

    @property
    def tokens(self):
        return sum(self.usage.values()) if self.usage else None


class Monitor:
    """The processes that provably belong to the agent.

    A background Bash call's answer, written by Claude Code, names a file
    only that call's shell writes to. A process with that file as stdout or
    stderr that started after the call is the agent's; so is the session of
    such a shell, once seen (the processes it started, also after the shell
    exited and with their output elsewhere), and the descendants of all of
    them. Nothing else is stopped: a foreground call's shell writes to a file
    the transcript does not name, so its processes are not proven, and what
    it left running is only listed.
    """

    def __init__(self, transcript):
        self.transcript = transcript
        self.claude = None
        self.sessions = set()  # (leader pid, start) of proven shells
        self.ended = set()  # sessions found empty: their id may be reused

    def sample(self):
        """(rows, the agent's pids)."""
        rows = processes()
        self.transcript.update()
        me = os.getpid()
        if self.claude is None and me in rows:
            # Above this watcher's own session: the Claude Code process.
            pid, sid = me, rows[me][1]
            while pid in rows and rows[pid][1] == sid:
                pid = rows[pid][0]
            self.claude = pid
        return rows, self.find(rows)

    def find(self, rows):
        outs = {
            c["out"]: c["began"] for c in self.transcript.calls.values() if c["out"]
        }
        found = set()
        if outs:
            low = min(outs.values()) - SKEW
            pids = {pid for pid, row in rows.items() if row[2] >= low}
            for pid, path in writers(pids, outs).items():
                if rows[pid][2] >= outs[path] - SKEW:
                    found.add(pid)
                    if rows[pid][1] == pid:
                        self.sessions.add((pid, rows[pid][2]))
        live = {
            pid: start
            for pid, start in self.sessions - self.ended
            # A session outlives its shell; its id is not reused meanwhile.
            if pid not in rows or same(rows[pid][2], start)
        }
        found |= {
            pid
            for pid, row in rows.items()
            if row[1] in live and row[2] >= live[row[1]] - SKEW
        }
        used = {row[1] for row in rows.values()}
        self.ended |= {(p, s) for p, s in live.items() if p not in used}
        return descendants(rows, found) - mine(rows)

    def unproven(self, rows, found):
        """pid -> args of what may be the agent's but is not proven: processes
        of this Claude Code process left in a session without its shell that
        started during one of the agent's calls."""
        now = time.time()
        spans = [
            (c["began"] - SKEW, (now if c["ended"] is None else c["ended"]) + SKEW)
            for c in self.transcript.calls.values()
        ]
        maybe = {
            pid
            for pid, row in rows.items()
            if row[1] not in rows
            and any(low <= row[2] <= high for low, high in spans)
            and claude_of(pid) == self.claude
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


def wait_for_stall(monitor, window, done=lambda: False):
    """True once done() says the agent ended; False once the transcript and
    the agent's commands were idle for window and no foreground call runs."""
    interval = min(1, window / 5)
    last = active = time.monotonic()
    rows, found = monitor.sample()
    length = monitor.transcript.size
    cpu = {pid: rows[pid][3] for pid in found}
    while not done():
        time.sleep(interval)
        now = time.monotonic()
        rows, found = monitor.sample()
        grown = monitor.transcript.size
        used = {pid: rows[pid][3] for pid in found}
        # Per process: one that exits proves nothing, a new one counts in full.
        busy = sum(max(0.0, t - cpu.get(pid, 0.0)) for pid, t in used.items())
        if (
            grown != length
            or busy >= 0.01 * (now - last)
            or monitor.transcript.waiting(time.time())
        ):
            active = now
        elif now - active >= window:
            return False
        last, cpu, length = now, used, grown
    return True


def stop(monitor):
    """TERM, then KILL after GRACE, the agent's processes, looking again for
    new ones until none was seen for SETTLE.

    Returns (stopped, left, unproven): the number signalled, and pid -> args of
    those still alive after KILL and of those that may be the agent's but
    were left alone."""
    rows, found = monitor.sample()
    unproven = monitor.unproven(rows, found)
    left = {pid: rows[pid] for pid in found}
    targets = dict(left)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        sent, quiet, end = set(), None, time.monotonic() + GRACE
        while time.monotonic() < end:
            for pid in left.keys() - sent:
                sent.add(pid)
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, sig)
            time.sleep(0.05)
            rows, found = monitor.sample()
            # A pid that started again is a new process, not a survivor.
            left = {
                p: r for p, r in left.items() if p in rows and same(rows[p][2], r[2])
            }
            # The agent may start more while it is being stopped.
            new = {p: rows[p] for p in found if p not in left}
            left.update(new)
            targets.update(new)
            if left:
                quiet = None
            elif quiet is None:
                quiet = time.monotonic()
            elif time.monotonic() - quiet >= SETTLE:
                break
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
