#!/usr/bin/env python3
"""SessionStart hook: check the kit on startup, name the open work and remind
Claude on resume.

On startup, runs the self-check in quick mode (no probes, well under a
second). A healthy install, warnings included, prints nothing. Problems print
one JSON object: a line for the user and a short note for Claude, both naming
/kit. Both carry the number of problems and no text from the report, so
nothing a file holds can end up in them.

On startup, resume or compaction, carry.py names the next step of a run.
Only its own session is told to continue. Resume also gives Claude a fixed
note about finished side sessions. Other sources are left alone. An input
that names no source counts as a startup.

On startup, after the install check, openwork.py counts what waits in the
checkout the session starts in: judge loops that stopped for the owner, loops
on hold, items that wait for the owner's answer and branches whose last ship
round failed. Those counts add one more line, after any install problem. The
count ends 4 seconds after the hook started; a count that runs out of time
gives what it counted so far and says more may wait (logged as a warning,
`session-check.late`), a count that fails is dropped, never the install
check's line. PIPELINEKIT_OPEN_WORK=0 switches that line off.

It never holds up a session: every path exits 0, a check that takes too long
is dropped without a word, together with every process it started (on Linux
also one that left its process group), and it reads a bounded amount of input
and of the check's output, waiting at most a second for its input to end. Its
own failures go to the event log as `session-check.timeout`,
`session-check.failed` and `session-check.stopped` (the hook was ended from
outside), where /kit shows them.

In a project whose last /garden run (docs/garden/last.json) is more than 30
days old it adds one line naming /garden and the number of days, at most once
in 7 days per project. That line holds a number and fixed words only. A
project never audited, a last.json that cannot be read, the line
`Garden reminder: off` in the project's CLAUDE.md and PIPELINEKIT_GARDEN=0
give no line.

Exactly PIPELINEKIT_SESSION_CHECK=0 switches it all off. Stdlib only.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone

# With PYTHONSAFEPATH set, Python leaves this folder out of sys.path.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

HOOK = "session-check"
TIMEOUT = 4  # seconds; settings.json gives the hook 5
WORK_UNTIL = 4.0  # seconds after the start by which the open-work count ends
INPUT_WAIT = 1  # seconds for Claude Code's input to end; it is sent at once
MAX_INPUT = 1_000_000  # bytes; the input is a few hundred
MAX_OUTPUT = 1_000_000  # bytes; check.py --quick --json prints a few thousand
PR_SET_CHILD_SUBREAPER = 36  # Linux prctl option
STOP_SIGNALS = ("SIGTERM", "SIGHUP", "SIGINT")
REPAIR = "The kit's installer is the repair path and the user runs it."
RESUMED = (
    "This session was opened again. If it has the tools to list and archive "
    "sessions (Claude Code Desktop), list the side sessions it started and "
    "archive each one whose work is finished: its pull request merged or closed, "
    "or it reported done and its branch, pull request or files were checked. "
    "Never archive one that is still working, one the user drove themself, "
    "a pinned one, one with an open pull request of its own, or one "
    "waiting on the user. "
    "Then say in one line which ones you archived; with none to archive, say nothing. "
    "Without those tools, as in the CLI, skip this and say nothing about it."
)
GARDEN_DAYS = 30  # a last run older than this gets the reminder
GARDEN_EVERY = 7 * 86400  # at most one reminder per project in this time
GARDEN_MAX_BYTES = 256 * 1024
# The switch, after a line's leading space, quote, list, heading and code marks.
# Checked line by line: one pattern over the whole file backtracks on long
# runs of blank space and could hold the hook past its time limit.
GARDEN_OFF = re.compile(r"garden\s+reminder\s*:\s*off\b", re.IGNORECASE)
LINE_MARKS = " \t\r\f\v>*#-`"
# Text that does not count for the switch: code fences and HTML comments.
NOT_PROSE = re.compile(
    r"<!--.*?(?:-->|\Z)|^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1|\Z)", re.S | re.M
)


def record(rule, reason, data=None, kind="error"):
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import kitlog

        kitlog.log(HOOK, kind, rule, reason, data)
    except Exception:
        pass


def utf8_io() -> None:
    """Claude Code sends and reads UTF-8, whatever the locale or
    PYTHONIOENCODING would make of these streams."""
    for stream, errors in (
        (sys.stdin, "strict"),
        (sys.stdout, "strict"),
        (sys.stderr, "backslashreplace"),
    ):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8", errors=errors)  # None: no stream


class TooMuchOutput(Exception):
    """The checker printed more than MAX_OUTPUT bytes."""


class Stopped(Exception):
    """The hook got a signal that ends it, for example at Claude Code's limit."""

    def __init__(self, name):
        super().__init__(name)
        self.name = name


def on_stop_signal(signum, frame):
    for name in STOP_SIGNALS:  # a second signal must not cut the cleanup short
        signal.signal(getattr(signal, name), signal.SIG_IGN)
    raise Stopped(signal.Signals(signum).name)


def adopt_orphans():
    """Become the parent of what the checker's processes leave behind (Linux).

    A process that left the checker's process group with setsid and then lost
    its parent would otherwise go to init, out of reach of descendants().
    """
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        one, zero = ctypes.c_ulong(1), ctypes.c_ulong(0)
        libc.prctl(ctypes.c_int(PR_SET_CHILD_SUBREAPER), one, zero, zero, zero)
    except (OSError, AttributeError, ImportError):
        pass


def descendants(root):
    """Pids of the live processes below root, from /proc; [] without /proc."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    children = {}
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                fields = f.read().rsplit(b")", 1)[1].split()
            state, parent = fields[0], int(fields[1])
        except (OSError, IndexError, ValueError):
            continue
        if state != b"Z":
            children.setdefault(parent, []).append(int(name))
    found, todo = [], [root]
    while todo:
        kids = children.get(todo.pop(), [])
        found += kids
        todo += kids
    return found


def reap():
    """Collect the exit status of every child that has ended."""
    with contextlib.suppress(ChildProcessError, OSError):
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass


def read_bounded(fd, deadline, limit):
    """What fd gives until it ends, the deadline passes or more than limit came.

    (data, why): why is "" at the end, "time" or "size" when it stopped early.
    """
    data = bytearray()
    while len(data) <= limit:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return bytes(data), "time"
        chunk = os.read(fd, 65536)
        if not chunk:
            return bytes(data), ""
        data += chunk
    return bytes(data), "size"


def hook_input():
    """What Claude Code sent on stdin, or {} when that is not a JSON object.

    An input that never ends is read for INPUT_WAIT seconds: what came by then
    still counts when it is a whole JSON object.
    """
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        deadline = time.monotonic() + INPUT_WAIT
        raw, _ = read_bounded(sys.stdin.fileno(), deadline, MAX_INPUT)
        data = json.loads(raw.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


class Out:
    """What the hook says: one JSON object, however many lines it holds."""

    def __init__(self):
        self.messages, self.contexts = [], []

    def say(self, message, context):
        self.messages.append(message)
        self.contexts.append(context)

    def flush(self):
        if not self.contexts:
            return
        out = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": " ".join(self.contexts),
            },
        }
        messages = [m for m in self.messages if m is not None]
        if messages:  # a note for Claude alone shows the user nothing
            out["systemMessage"] = "\n".join(messages)
        print(json.dumps(out))


def open_work(out, data, deadline):
    """Add openwork.summary() for the folder the session starts in, by deadline.

    A failure adds nothing and goes to the event log as an error; a count cut
    short goes there as a warning, as its line already says so.
    """
    if os.environ.get("PIPELINEKIT_OPEN_WORK") == "0":
        return
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import openwork

        cwd = data.get("cwd")
        start = cwd if isinstance(cwd, str) and cwd else os.getcwd()
        work = openwork.summary(start, deadline)
        if openwork.Budget.late:
            reason = "open work: cut short, more may wait"
            record("session-check.late", reason, data, kind="warn")
    except Stopped:
        raise
    except Exception as exc:
        name = type(exc).__name__
        if name == "OutOfTime":  # the install check used up the time
            name = "no time left after the install check"
        record("session-check.failed", f"open work: {name}", data)
        return
    if work:
        out.say(*work)


def could_not_run(out, reason, advice, data):
    record("session-check.failed", reason, data)
    out.say(
        f"pipelinekit: the session-start check could not run ({reason}). {advice}",
        "The pipelinekit session-start check could not run, so the state of "
        f"the kit's guard hooks is unknown. {REPAIR}",
    )


def project_root(start):
    """The top of the git checkout holding `start`, else `start` itself.

    Without a working openwork.py, `start` itself, so the reminder still runs.
    """
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import openwork

        return openwork.checkout_root(start) or os.path.abspath(start)
    except Exception:
        return os.path.abspath(start)


def small_text(path):
    """The text of a small file, or None."""
    try:
        if os.path.getsize(path) > GARDEN_MAX_BYTES:
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def last_garden_run(root):
    """The date of the last recorded /garden run, or None; any fault is None."""
    text = small_text(os.path.join(root, "docs", "garden", "last.json"))
    if text is None:
        return None
    try:
        date = json.loads(text)["date"]
        when = datetime.fromisoformat(date.replace("Z", "+00:00"))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def reminded_recently(root, now):
    """True when this project had the reminder within GARDEN_EVERY; else note it now.

    The note sits in the kit's state folder, keyed by a hash of the project's
    path. When it cannot be kept, no reminder is given, so it never repeats.
    """
    try:
        sys.dont_write_bytecode = True
        import kitlog

        folder = kitlog.state_dir()
    except Exception:
        return True
    path = os.path.join(folder, "garden-reminders.json")
    key = hashlib.sha256(os.path.realpath(root).encode()).hexdigest()[:24]
    seen = {}
    text = small_text(path)
    if text is not None:
        try:
            seen = json.loads(text)
        except (ValueError, RecursionError):
            seen = {}
        if not isinstance(seen, dict):
            seen = {}
    last = seen.get(key)
    if isinstance(last, (int, float)) and 0 <= now - last < GARDEN_EVERY:
        return True
    seen = {
        k: v
        for k, v in seen.items()
        if isinstance(v, (int, float)) and now - v < GARDEN_EVERY
    }
    seen[key] = int(now)
    try:
        kitlog.private_dir(folder)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(seen, f)
        os.replace(tmp, path)
    except OSError:
        return True
    return False


def switched_off(text: str) -> bool:
    return any(GARDEN_OFF.match(line.lstrip(LINE_MARKS)) for line in text.splitlines())


def garden_reminder(out, data):
    """One line when the project's last /garden run is old; silent on any fault."""
    if os.environ.get("PIPELINEKIT_GARDEN") == "0":
        return
    cwd = data.get("cwd")
    root = project_root(cwd if isinstance(cwd, str) and cwd else os.getcwd())
    when = last_garden_run(root)
    if when is None:
        return
    days = int((datetime.now(timezone.utc) - when).total_seconds() // 86400)
    if days <= GARDEN_DAYS:
        return
    for name in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md")):
        text = small_text(os.path.join(root, name))
        if text and switched_off(NOT_PROSE.sub("", text)):
            return
    if reminded_recently(root, time.time()):
        return
    out.say(
        f"pipelinekit: the last /garden run in this project was {days} days ago.",
        f"The last /garden audit of this project was {days} days ago. Mention it "
        "once if it fits the user's task; run /garden only when the user asks.",
    )


def stop(p):
    """End the checker and all it started, also what left its process group.

    Takes at most about a second; a stop signal that comes meanwhile waits
    until the end, so it cannot cut this short.
    """
    stops = {getattr(signal, name) for name in STOP_SIGNALS}
    signal.pthread_sigmask(signal.SIG_BLOCK, stops)
    try:
        end = time.monotonic() + 1
        while True:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                with contextlib.suppress(OSError):
                    p.kill()
            left = descendants(os.getpid())
            for pid in left:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                p.wait(timeout=max(end - time.monotonic(), 0.01))
            reap()
            if not left or time.monotonic() >= end:
                return
            time.sleep(0.01)  # let what was just killed end before looking again
    finally:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, stops)


def run_checker(checker, env):
    """The checker's exit code and output, of which at most MAX_OUTPUT is read.

    A timeout or more output than that ends it and all it started, and raises
    subprocess.TimeoutExpired or TooMuchOutput.
    """
    deadline = time.monotonic() + TIMEOUT
    p = subprocess.Popen(
        [sys.executable, checker, "--quick", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,  # its own process group, so a child can go too
    )
    with p.stdout:
        try:
            out, why = read_bounded(p.stdout.fileno(), deadline, MAX_OUTPUT)
            if why == "size":
                raise TooMuchOutput
            if why == "time":
                raise subprocess.TimeoutExpired(p.args, TIMEOUT)
            # Its output ended; give it what is left of the time to exit.
            code = p.wait(timeout=max(deadline - time.monotonic(), 0.1))
        except BaseException:  # a timeout, too much output or a stop signal
            stop(p)
            raise
    return code, out.decode("utf-8", "replace")


def main():
    if os.environ.get("PIPELINEKIT_SESSION_CHECK") == "0":
        return
    utf8_io()
    for name in STOP_SIGNALS:
        signal.signal(getattr(signal, name), on_stop_signal)
    started = time.monotonic()
    data = {}
    out = Out()
    try:
        data = hook_input()
        source = data.get("source")
        if source in ("startup", "resume", "compact"):
            sys.dont_write_bytecode = True
            with contextlib.suppress(
                ImportError,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
            ):
                import carry

                if note := carry.reminder(
                    data.get("cwd") or os.getcwd(), data.get("session_id")
                ):
                    out.say(None, note)
        if source == "resume":
            out.say(None, RESUMED)
            return
        if isinstance(source, str) and source != "startup":
            return  # /clear or a compaction: no session starts
        adopt_orphans()
        try:
            kit_check(out, data)
        finally:
            garden(out, data)
        open_work(out, data, started + WORK_UNTIL)
    except Stopped as exc:
        record("session-check.stopped", f"ended from outside by {exc.name}", data)
    finally:
        out.flush()


def garden(out, data):
    """The reminder never gets in the way, and never says why it is quiet."""
    try:
        garden_reminder(out, data)
    except Stopped:
        raise
    except Exception:
        pass


def kit_check(out, data):
    home = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    checker = os.path.join(home, "skills", "kit", "check.py")
    if not os.path.isfile(checker):
        could_not_run(
            out,
            "skills/kit/check.py is missing",
            "Run the kit's installer again.",
            data,
        )
        return
    env = dict(os.environ, PYTHONIOENCODING="utf-8")  # its report is read as UTF-8
    if not env.get("CLAUDE_HOME") and os.path.isfile(
        os.path.join(home, "settings.json")
    ):
        env["CLAUDE_HOME"] = home  # check the install this hook sits in
    try:
        code, report = run_checker(checker, env)
    except subprocess.TimeoutExpired:
        record("session-check.timeout", f"no result within {TIMEOUT} seconds", data)
        return
    except TooMuchOutput:
        reason = f"check.py printed more than {MAX_OUTPUT // 1_000_000} MB"
        could_not_run(out, reason, "Run /kit to see why.", data)
        return
    except OSError as exc:
        reason = f"check.py did not start: {exc.strerror or type(exc).__name__}"
        could_not_run(out, reason, "Run the kit's installer again.", data)
        return
    try:
        results = json.loads(report)["results"]
        fails = [r for r in results if r["level"] == "fail"]
    except (ValueError, KeyError, TypeError, RecursionError):
        reason = f"check.py gave no report, exit {code}"
        could_not_run(out, reason, "Run /kit to see why.", data)
        return
    if not fails:
        return
    found = "1 problem" if len(fails) == 1 else f"{len(fails)} problems"
    out.say(
        f"pipelinekit: the quick check found {found} in this install. "
        "Run /kit for the report.",
        f"The pipelinekit session-start check ran the kit's quick check, without "
        f"the live probes, and found {found} in the kit install, so some of its "
        f"guard hooks may not be working. /kit gives the full report, which can "
        f"list more. {REPAIR}",
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken check must not get in the way of a session
        record("session-check.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
