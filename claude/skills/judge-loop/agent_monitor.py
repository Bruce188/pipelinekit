"""Watch an Agent tool run through its transcript and the commands it starts."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time

MAX_TAIL = 8 * 1024 * 1024
OWN = "skills/judge-loop/watch.py"
# A helper started this long before the watcher still counts as the agent's.
LEAD = 60


def clock(stamp):
    """ps etime/time: [[dd-]hh:]mm:ss[.cc] in seconds."""
    days, _, rest = stamp.rpartition("-")
    seconds = 0.0
    for field in rest.split(":"):
        seconds = 60 * seconds + float(field)
    return int(days or 0) * 86400 + seconds


def proc_rows():
    """Linux: exact CPU ticks; ps rounds CPU time to whole seconds."""
    tick = os.sysconf("SC_CLK_TCK")
    with open("/proc/uptime") as up:
        uptime = float(up.read().split()[0])
    rows = {}
    for name in os.listdir("/proc"):
        if not name.isdecimal():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                # comm can hold spaces and ")"; fields 3 onward follow the last ")".
                fields = f.read().rsplit(b")", 1)[1].split()
            with open(f"/proc/{name}/cmdline", "rb") as f:
                args = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        rows[int(name)] = (
            int(fields[1]),
            uptime - int(fields[19]) / tick,
            (int(fields[11]) + int(fields[12])) / tick,
            args.strip(),
        )
    return rows


def processes():
    """pid -> (ppid, age, cpu, args) for every process, or {} without ps."""
    if os.path.isfile("/proc/uptime"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            return proc_rows()
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,etime=,time=,args="],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    rows = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        try:
            pid, ppid = int(parts[0]), int(parts[1])
            rows[pid] = (ppid, clock(parts[2]), clock(parts[3]), " ".join(parts[4:]))
        except (ValueError, IndexError):
            continue
    return rows


def session(rows):
    """The Claude Code process that runs both the agent and this watcher."""
    pid, seen = os.getpid(), set()
    while pid in rows and pid not in seen:
        seen.add(pid)
        args = rows[pid][3].split(None, 1)
        if args and os.path.basename(args[0]).startswith("claude"):
            return pid
        pid = rows[pid][0]
    parent = rows.get(os.getppid())
    return parent[0] if parent else None


def agent_cpu(rows, root, watched):
    """CPU seconds of the commands the session started for its agents.

    The session process itself and its long-lived servers (MCP, language
    servers) are left out: they are shared with the session, idle or not.
    Other watchers and their shells are left out too.
    """
    # ponytail: parallel agents share this count, so one busy agent delays
    # the stall of another until it is idle too; a stop is never early.
    children = {}
    for pid, row in rows.items():
        children.setdefault(row[0], []).append(pid)
    total, todo = 0.0, list(children.get(root, ()))
    while todo:
        pid = todo.pop()
        _, age, cpu, args = rows[pid]
        if OWN in args:
            continue
        if age <= watched + LEAD:
            total += cpu
        todo.extend(children.get(pid, ()))
    return total


def size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return -1


def wait_for_stall(path, window):
    """Return once the transcript and the agent's commands were idle for window."""
    interval = min(5, window / 5)
    begin = last = active = time.monotonic()
    rows = processes()
    root = session(rows)
    cpu = agent_cpu(rows, root, 0) if root else 0.0
    length = size(path)
    while True:
        time.sleep(interval)
        now = time.monotonic()
        rows = processes()
        used = agent_cpu(rows, root, now - begin) if root else 0.0
        grown = size(path)
        # A command that exits lowers the total; that sample proves nothing.
        if grown != length or used < cpu or used - cpu >= 0.01 * (now - last):
            active = now
        elif now - active >= window:
            return
        last, cpu, length = now, used, grown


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
    """The final text answer and its tokens, when the agent's last turn ended.

    Claude Code writes one transcript line per content block; the last one
    of the final message carries stop_reason end_turn.
    """
    chunks, msg_id, tokens = [], None, None
    try:
        for row in message_lines(path):
            msg = row.get("message")
            if row["type"] != "assistant" or not isinstance(msg, dict):
                break
            if msg_id is None:
                if msg.get("stop_reason") != "end_turn":
                    return None, None
                msg_id = msg.get("id")
                usage = msg.get("usage")
                if isinstance(usage, dict):
                    tokens = sum(
                        v
                        for k in (
                            "input_tokens",
                            "cache_creation_input_tokens",
                            "cache_read_input_tokens",
                            "output_tokens",
                        )
                        if type(v := usage.get(k)) is int
                    )
            elif msg.get("id") != msg_id:
                break
            content = msg.get("content")
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            if not isinstance(content, list):
                return None, None
            for part in reversed(content):
                if not isinstance(part, dict) or part.get("type") == "tool_use":
                    return None, None
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
    except (OSError, KeyError, RecursionError):
        return None, None
    answer = "".join(reversed(chunks))
    return (answer, tokens) if answer.strip() else (None, None)
