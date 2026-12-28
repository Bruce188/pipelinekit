#!/usr/bin/env python3
"""SessionStart hook: check the kit on startup, name the open work and remind
Claude on resume.

On startup, runs the self-check in quick mode (no probes, well under a
second). A healthy install, warnings included, prints nothing. Problems print
one JSON object: a line for the user and a short note for Claude, both naming
/kit. Both carry the number of problems and no text from the report, so
nothing a file holds can end up in them.

On resume, prints only a fixed note for Claude about its side sessions,
with no text from input or files. Any other `source` (/clear, a compaction)
is left alone, wherever the hook is wired; an input that names no source
counts as a startup.

On startup, after the install check, openwork.py counts what waits in the
checkout the session starts in: judge loops that stopped for the owner, loops
on hold, items that wait for the owner's answer, branches whose last ship
round failed and releases whose last combined check failed. Those counts add
one more line after any install problem. The count gets 4 seconds from
process start. With an install warning ready, the
main thread can print it even if the checkout stops responding. A count that
runs out of time reports what it counted so far and says more may wait
(logged as a warning, `session-check.late`). A failed count is dropped.
PIPELINEKIT_OPEN_WORK=0 switches the count off.

It never holds up a session: every path exits 0. A check that takes too long
is dropped without a word, along with its process group on POSIX and even
children that left the group on Linux. It reads a bounded amount of input and
of the check's output, waiting at most a second for its input to end. Its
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
import threading
import time
from datetime import datetime, timezone

HOOK = "session-check"
TIMEOUT = 4  # seconds; settings.json gives the hook 5
WORK_UNTIL = 4.0  # seconds after the start by which the open-work count ends
INPUT_WAIT = 1  # seconds for Claude Code's input to end; it is sent at once
MAX_INPUT = 1_000_000  # bytes; the input is a few hundred
MAX_OUTPUT = 1_000_000  # bytes; check.py --quick --json prints a few thousand
PR_SET_CHILD_SUBREAPER = 36  # Linux prctl option
STOP_SIGNALS = tuple(
    getattr(signal, name)
    for name in ("SIGTERM", "SIGHUP", "SIGINT")
    if hasattr(signal, name)
)
REPAIR = "The kit's installer is the repair path and the user runs it."
RESUMED = (
    "This session was opened again. If it has the tools to list, message and "
    "archive sessions (Claude Code Desktop), go through its list of side sessions "
    "(docs/loops/sessions-<name>.md in this checkout; without a list, the side "
    "sessions it started) by the rules under Side sessions in CLAUDE.md. "
    "Look up each one's real state; none stays idle without a reason in the list. "
    "A cloud session can finish without a message: look at its branch. "
    "Archive each one whose work is finished: its pull request merged or closed, "
    "or it delivered its result and you checked it. Send one that "
    "stopped before it was done its next step once, put waiting questions to the "
    "user, and start the next issue when there is room. "
    "Before archiving, commit and push what is left to the session's branch. "
    "Never archive one the user opened, a pinned one or a running one. "
    "Passing on an answer passes on no other approval: "
    "what needed the user's yes still needs it. "
    "Then say in one line what changed; with nothing to do, say nothing. "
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


def work_deadline():
    """Include interpreter startup in the count's monotonic deadline."""
    now = time.monotonic()
    try:
        if sys.platform == "linux":
            with open("/proc/self/stat", "rb") as f:
                # Field 22, after the pid and the parenthesized process name.
                ticks = int(f.read().rsplit(b")", 1)[1].split()[19])
            age = time.clock_gettime(time.CLOCK_BOOTTIME) - ticks / os.sysconf(
                "SC_CLK_TCK"
            )
            return now + WORK_UNTIL - max(0, age)
        if sys.platform == "win32":
            import ctypes

            # GetProcessTimes takes the current process handle (-1) and four
            # FILETIMEs, each in 100 ns units since 1601.
            times = [ctypes.c_uint64() for _ in range(4)]
            if ctypes.windll.kernel32.GetProcessTimes(
                ctypes.c_void_p(-1), *(ctypes.byref(t) for t in times)
            ):
                started = (times[0].value - 116444736000000000) / 10_000_000
                return now + WORK_UNTIL - max(0, time.time() - started)
    except (AttributeError, ImportError, IndexError, OSError, ValueError):
        pass
    return now + WORK_UNTIL - 0.5  # allow for startup without a process clock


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
    for sig in STOP_SIGNALS:  # a second signal must not cut the cleanup short
        signal.signal(sig, signal.SIG_IGN)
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
    can_select = os.name == "posix" and hasattr(select, "select")

    def read(source):
        while len(data) <= limit:
            left = deadline - time.monotonic()
            if left <= 0 or (
                can_select and not select.select([source], [], [], left)[0]
            ):
                return "time"
            chunk = os.read(source, min(65536, limit + 1 - len(data)))
            if not chunk:
                return ""
            data.extend(chunk)
        return "size"

    if can_select:
        why = read(fd)
        return bytes(data), why

    # Windows select only accepts sockets. A blocked read must neither hold
    # up closing the original descriptor nor keep the hook alive at exit.
    why, error = "time", None

    def read_pipe():
        nonlocal why, error
        try:
            with open(os.dup(fd), "rb", buffering=0) as pipe:
                why = read(pipe.fileno())
        except OSError as exc:
            error = exc

    reader = threading.Thread(target=read_pipe, daemon=True)
    reader.start()
    reader.join(max(0, deadline - time.monotonic()))
    if error:
        raise error
    return bytes(data), why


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
        self.messages = []

    def say(self, message, context):
        self.messages.append((message, context))

    def flush(self):
        # Snapshot complete pairs even if the checkout worker is still running.
        notes = self.messages.copy()
        if not notes:
            return
        out = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": " ".join(context for _, context in notes),
            },
        }
        messages = [m for m, _ in notes if m is not None]
        if messages:  # a note for Claude alone shows the user nothing
            out["systemMessage"] = "\n".join(messages)
        print(json.dumps(out), flush=True)


def open_work(out, data, deadline):
    """Add openwork.summary() for the folder the session starts in, by deadline.

    A failure adds nothing and goes to the event log as an error. A count cut
    short gets a warning only when there is a partial result to report.
    """
    if os.environ.get("PIPELINEKIT_OPEN_WORK") == "0":
        return
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import openwork

        cwd = data.get("cwd")
        start = cwd if isinstance(cwd, str) and cwd else os.getcwd()
        work = openwork.summary(start, deadline)
        if work and openwork.Budget.late:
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
    except Stopped:
        raise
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
        os.makedirs(folder, mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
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
    """End the checker and, on POSIX, the processes it started.

    Takes at most about a second; a stop signal that comes meanwhile waits
    until the end, so it cannot cut this short.
    """
    if not hasattr(os, "killpg") or not hasattr(signal, "pthread_sigmask"):
        with contextlib.suppress(OSError):
            p.kill()
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            p.wait(timeout=1)
        return
    signal.pthread_sigmask(signal.SIG_BLOCK, STOP_SIGNALS)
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
        signal.pthread_sigmask(signal.SIG_UNBLOCK, STOP_SIGNALS)


def run_checker(checker, env):
    """The checker's exit code and output, of which at most MAX_OUTPUT is read.

    A timeout or more output than that stops the checker and raises
    subprocess.TimeoutExpired or TooMuchOutput.
    """
    deadline = time.monotonic() + TIMEOUT
    p = subprocess.Popen(
        [sys.executable, checker, "--quick", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=hasattr(os, "killpg"),  # its own process group on POSIX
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
    for sig in STOP_SIGNALS:
        signal.signal(sig, on_stop_signal)
    deadline = work_deadline()
    data = {}
    out = Out()
    stalled = False
    try:
        data = hook_input()
        source = data.get("source")
        if source == "resume":
            out.say(None, RESUMED)
            return
        if isinstance(source, str) and source != "startup":
            return  # /clear or a compaction: no session starts
        if sys.platform == "linux":
            adopt_orphans()
        try:
            kit_check(out, data)
        except Exception:
            garden(out, data)
            raise

        def checkout_notes():
            garden(out, data)
            open_work(out, data, deadline)

        if not out.messages:
            checkout_notes()
            return
        # Only the main thread writes stdout. Leave a little time for a count
        # that noticed the deadline to return its partial result.
        worker = threading.Thread(target=checkout_notes, daemon=True)
        worker.start()
        worker.join(max(0, deadline + 0.1 - time.monotonic()))
        stalled = worker.is_alive()
    except Stopped as exc:
        record("session-check.stopped", f"ended from outside by {exc.name}", data)
    finally:
        out.flush()
    if stalled:
        record(
            "session-check.late", "checkout did not respond in time", data, kind="warn"
        )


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
