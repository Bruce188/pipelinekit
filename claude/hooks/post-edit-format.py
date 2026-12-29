#!/usr/bin/env python3
"""PostToolUse hook for Edit|Write: run the project's own prettier.

Formats ts/tsx/js/jsx/json/yaml files with node_modules/.bin/prettier from
the nearest folder upward that holds a package.json. Files under
node_modules, .git, dist or build are left alone, and so is a project without
its own prettier. A prettier that runs longer than 5 s is stopped.

Formatting never blocks an edit: the hook prints nothing and always exits 0.
Python and .NET are left to their own tooling (ruff/black and dotnet format
were slow here: a PATH scan per edit and up to 5 s per .cs edit).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys

EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml")
SKIPPED = {b"node_modules", b".git", b"dist", b"build"}
LIMIT = 5  # seconds


def edited_file(raw: bytes) -> bytes | None:
    """The edited file's path when the hook should format it, else None."""
    try:
        event = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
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


def prettier_for(path: bytes) -> bytes | None:
    """node_modules/.bin/prettier beside the nearest package.json upward."""
    folder = os.path.dirname(os.path.abspath(path))
    while not os.path.isfile(os.path.join(folder, b"package.json")):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent
    prettier = os.path.join(folder, b"node_modules", b".bin", b"prettier")
    if os.path.isfile(prettier) and os.access(prettier, os.X_OK):
        return prettier
    return None


def stop(signum: int, frame: object) -> None:
    raise SystemExit(0)  # runs main's cleanup, which stops prettier


def main() -> None:
    path = edited_file(sys.stdin.buffer.read())
    prettier = path and prettier_for(path)
    if not prettier:
        return
    # Its own process group, so a prettier behind a wrapper that does not
    # exec is stopped with all its children: at the limit, and when Claude
    # Code stops this hook first.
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
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, signals)
        proc.wait(timeout=LIMIT)
    except subprocess.TimeoutExpired:
        pass
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK, signals)
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


if __name__ == "__main__":
    with contextlib.suppress(BaseException):  # a format hook never fails the edit
        main()
    sys.exit(0)
