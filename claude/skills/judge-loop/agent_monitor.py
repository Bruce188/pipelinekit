"""Monitor a headless agent and its process group, including silent work."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GRACE = 1.0
MAX_TAIL = 8 * 1024 * 1024


def group_cpu(group):
    """Cumulative CPU seconds, including helpers working for a quiet agent."""
    if sys.platform.startswith("linux"):
        ticks = 0
        for pid in os.listdir("/proc"):
            if not pid.isdecimal():
                continue
            try:
                if os.getpgid(int(pid)) != group:
                    continue
                # comm can contain spaces and closing parentheses. Count
                # utime, stime and reaped child time (fields 14 through 17).
                fields = Path("/proc", pid, "stat").read_bytes().rsplit(b")", 1)[1]
                ticks += sum(map(int, fields.split()[11:15]))
            except (ProcessLookupError, FileNotFoundError):
                continue
        return ticks / os.sysconf("SC_CLK_TCK")

    # BSD ps reports minutes:seconds.hundredths or hours:minutes:seconds.
    rows = subprocess.check_output(["ps", "-axo", "pgid=,time="], text=True, timeout=5)
    total = 0.0
    for row in rows.splitlines():
        pgid, stamp = row.split()
        if int(pgid) == group:
            days, _, clock = stamp.rpartition("-")
            seconds = 0.0
            for field in clock.split(":"):
                seconds = 60 * seconds + float(field)
            total += int(days or 0) * 86400 + seconds
    return total


def stop_group(proc):
    """A leader can exit before a TERM-resistant server in its group."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
        end = time.monotonic() + GRACE
        while time.monotonic() < end:
            proc.poll()
            os.killpg(proc.pid, 0)
            time.sleep(0.025)
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=GRACE)


def monitor(proc, stream, window):
    """Return the transcript length at a stall, or None for a normal exit."""
    interval = min(5, window / 5)
    last = active = time.monotonic()
    cpu = group_cpu(proc.pid)
    size = 0
    while True:
        try:
            proc.wait(timeout=interval)
            return None
        except subprocess.TimeoutExpired:
            pass
        used = group_cpu(proc.pid)
        now = time.monotonic()
        length = os.fstat(stream.fileno()).st_size
        # A disappearing child can lower the total. Restart the window
        # then too, since the sample cannot establish inactivity.
        if length != size or used < cpu or used - cpu >= 0.01 * (now - last):
            active = now
        elif now - active >= window:
            return length if proc.poll() is None else None
        last, cpu, size = now, used, length


def answer_text(event):
    """Only explicit final messages count. Never search backwards for success."""
    kind = event.get("type")
    if event.get("parent_tool_use_id") is not None or event.get("is_error"):
        return None
    if kind == "result" and event.get("subtype") == "success":
        return event.get("result")
    if kind == "assistant":
        msg = event.get("message")
        if isinstance(msg, dict) and msg.get("stop_reason") == "end_turn":
            content = msg.get("content")
            if isinstance(content, list):
                chunks = []
                for part in content:
                    if not isinstance(part, dict) or part.get("type") == "tool_use":
                        return None
                    if part.get("type") == "text":
                        chunks.append(part["text"])
                return "".join(chunks) or None
    return None


def final_answer(stream, length, codex):
    """Read only the tail, even after a long run with many tool results."""
    start = max(0, length - MAX_TAIL)
    lines = os.pread(stream.fileno(), length - start, start).splitlines()
    if start:
        lines = lines[1:]
    try:
        last = json.loads(lines[-1])
        usage = last.get("usage") or {}
        if codex:
            complete = last.get("type") == "turn.completed"
            record = json.loads(lines[-2]) if complete else last
            item = record.get("item", {})
            if (
                record.get("type") != "item.completed"
                or item.get("type") != "agent_message"
                or item.get("phase") not in (None, "final_answer")
                or not (complete or item.get("phase") == "final_answer")
            ):
                return None, None
            answer = item.get("text")
        else:
            answer = answer_text(last)
        if isinstance(answer, str) and answer.strip():
            tokens = None
            if isinstance(usage, dict) and usage:
                tokens = sum(
                    v
                    for k, v in usage.items()
                    if k in ("input_tokens", "output_tokens") and type(v) is int
                )
            return answer, tokens
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RecursionError,
    ):
        pass
    return None, None


def attempt(command, prompt, root, window, event):
    """File-backed I/O avoids waiting for pipe EOF from inherited handles."""
    with tempfile.TemporaryFile() as brief, tempfile.TemporaryFile() as stream:
        brief.write(prompt)
        brief.seek(0)
        proc = subprocess.Popen(
            command, cwd=root, stdin=brief, stdout=stream, start_new_session=True
        )
        stalled = False
        try:
            length = monitor(proc, stream, window)
            if length is not None:
                stalled = True
                event("stall")
            else:
                length = os.fstat(stream.fileno()).st_size
        finally:
            stop_group(proc)
        if stalled:
            event("stop")
        answer, tokens = final_answer(stream, length, command[0] == "codex")
        return stalled, proc.returncode, answer, tokens
