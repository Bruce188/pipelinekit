#!/usr/bin/env python3
"""PostToolUse hook for Edit|Write: run the project's own prettier.

Formats ts/tsx/js/jsx/json/yaml files with node_modules/.bin/prettier from
the nearest folder upward that holds a package.json. Files under
node_modules, .git, dist or build are left alone, and so is a project without
its own prettier. A prettier that another user could have put there is not run,
and one that runs longer than 5 s is stopped, each with one event in the kit's
log.

The old shell hook skipped Python for unrelated extensions. In a Linux
sandbox with Python 3.12, median time over 100 edits without prettier went
from 10 to 73 ms for .md and from 84 to 83 ms for .ts.

Formatting never blocks an edit: the hook prints nothing and always exits 0.
Python and .NET are left to their own tooling (ruff/black and dotnet format
were slow here: a PATH scan per edit and up to 5 s per .cs edit).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import stat
import subprocess
import sys

EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml")
SKIPPED = {b"node_modules", b".git", b"dist", b"build"}
LIMIT = 5  # seconds


def edited_file(event: object) -> bytes | None:
    """The edited file's path when the hook should format it, else None."""
    given = event.get("tool_input") if isinstance(event, dict) else None
    path = given.get("file_path") if isinstance(given, dict) else None
    if not isinstance(path, str) or not path.endswith(EXTENSIONS):
        return None
    # The event uses UTF-8 even when the filesystem codec is ASCII.
    path = path.encode("utf-8")
    # A symlink can lead into or out of a skipped folder.
    for candidate in (path, os.path.realpath(path)):
        if SKIPPED.intersection(candidate.split(b"/")[:-1]):
            return None
    return path if os.path.isfile(path) else None


def untrusted(prettier: bytes) -> str:
    """Why another user than this one and root could have put `prettier` there,
    or "": who owns it, .bin, node_modules and the project folder, and whether
    anyone can write to one of those folders."""
    path = prettier
    for _ in range(4):
        st = os.stat(path)
        if st.st_uid not in (0, os.geteuid()):
            return f"another user owns {os.fsdecode(path)}"
        if stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_IWOTH:
            return f"anyone can write to {os.fsdecode(path)}"
        path = os.path.dirname(path)
    return ""


def prettier_for(path: bytes) -> bytes | None:
    """node_modules/.bin/prettier beside the nearest package.json upward."""
    folder = os.path.dirname(os.path.abspath(path))
    while not os.path.isfile(os.path.join(folder, b"package.json")):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent
    prettier = os.path.join(folder, b"node_modules", b".bin", b"prettier")
    found = os.path.isfile(prettier) and os.access(prettier, os.X_OK)
    return prettier if found else None


def stop(signum: int, frame: object) -> None:
    raise SystemExit(0)  # runs main's cleanup, which stops prettier


def warn(rule: str, reason: str, event: dict) -> None:
    sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
    # With PYTHONSAFEPATH set, Python leaves this folder out of sys.path.
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import kitlog

    reason += "; the file stays as written"
    kitlog.log("post-edit-format", "warn", rule, reason, event)


def main() -> None:
    event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    path = edited_file(event)
    prettier = path and prettier_for(path)
    if not prettier:
        return
    why = untrusted(prettier)
    if why:
        warn("format.untrusted", f"prettier was not run: {why}", event)
        return
    # A separate process group lets us stop the wrapper and its children
    # together on timeout, SIGTERM, SIGHUP or SIGINT. If the hook itself gets
    # SIGKILL, cleanup cannot run and prettier can keep running indefinitely
    # in its own session.
    signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    for sig in signals[:2]:
        signal.signal(sig, stop)
    # Held while prettier starts and while it is stopped, so a signal cannot
    # land between the two and leave it running.
    signal.pthread_sigmask(signal.SIG_BLOCK, signals)
    proc = subprocess.Popen(
        [prettier, b"--write", b"--", path],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_UNBLOCK, signals),
    )
    late = False
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, signals)
        proc.wait(timeout=LIMIT)
    except subprocess.TimeoutExpired:
        late = True
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK, signals)
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    if late:
        warn("format.timeout", f"prettier was stopped after {LIMIT} s", event)


if __name__ == "__main__":
    with contextlib.suppress(BaseException):  # a format hook never fails the edit
        main()
    sys.exit(0)
