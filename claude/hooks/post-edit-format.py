#!/usr/bin/env -S python3 -E
"""PostToolUse hook for Edit|Write: run the project's own prettier.

Formats ts/tsx/js/jsx/json/yaml files with node_modules/.bin/prettier from
the nearest package or its workspace. Files under
node_modules, .git, dist or build are left alone, and so is a project without
its own prettier. A prettier that another user could have put there is not run,
and one that runs longer than 5 s is stopped, each with one event in the kit's
log.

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
    path = os.path.abspath(path.encode("utf-8"))
    target = os.path.realpath(path)
    if not os.path.isfile(target) or not target.endswith(
        tuple(s.encode() for s in EXTENSIONS)
    ):
        return None
    for candidate in (path, target):
        folder = os.path.dirname(candidate)
        while not os.path.isfile(os.path.join(folder, b"package.json")):
            if os.path.basename(folder) in SKIPPED:
                return None
            parent = os.path.dirname(folder)
            if parent == folder:
                break
            folder = parent
    return target


def untrusted(prettier: bytes) -> str:
    """Check every component from the project down, including link targets."""
    project, *parts = prettier.rsplit(b"/", 3)
    path = project or b"/"
    parts.insert(0, b".")
    links = 0
    while parts:
        name = parts.pop(0)
        if name == b"..":
            path = os.path.dirname(path)
        elif name not in (b"", b"."):
            path = os.path.join(path, name)
        st = os.stat(path, follow_symlinks=False)
        if st.st_uid not in (0, os.geteuid()):
            return f"another user owns {os.fsdecode(path)}"
        if stat.S_ISLNK(st.st_mode):
            # Check the whole chain, including folders a final realpath hides.
            links += 1
            if links > 40:
                return f"too many symbolic links at {os.fsdecode(path)}"
            target = os.readlink(path)
            path = os.path.dirname(path)
            if os.path.isabs(target):
                # Inside the project its ancestors need no further checks.
                # Outside it, include the shared parent in the walk.
                path = os.path.commonpath((project or b"/", target))
                if path != project:
                    path = os.path.dirname(path)
                if not target.startswith(path + b"/"):
                    path = b"/"
                target = target[len(path) :]
            parts = target.split(b"/") + parts
        elif st.st_mode & stat.S_IWOTH:
            return f"anyone can write to {os.fsdecode(path)}"
    return ""


def prettier_for(path: bytes) -> bytes | None:
    """Prefer a package's own formatter, then a hoisted one."""
    folder = os.path.dirname(path)
    while True:
        if os.path.isfile(os.path.join(folder, b"package.json")):
            prettier = os.path.join(folder, b"node_modules", b".bin", b"prettier")
            try:
                os.lstat(prettier)
            except FileNotFoundError:
                pass
            else:
                return prettier
        parent = os.path.dirname(folder)
        if parent == folder or os.path.basename(folder) in SKIPPED:
            return None
        folder = parent


def stop_tree(pid: int) -> None:
    """A wrapper can start a child in another session, outside killpg."""
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError):
        rows = subprocess.check_output(["/bin/ps", "-A", "-o", "pid=,ppid="], timeout=1)
        children: dict[int, list[int]] = {}
        for row in rows.splitlines():
            child, parent = map(int, row.split())
            children.setdefault(parent, []).append(child)
        tree = [pid]
        for parent in tree:
            tree.extend(children.get(parent, ()))
        for child in reversed(tree[1:]):
            with contextlib.suppress(ProcessLookupError):
                os.kill(child, signal.SIGKILL)
    with contextlib.suppress(OSError):
        os.killpg(pid, signal.SIGKILL)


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
    try:
        prettier = path and prettier_for(path)
        if not prettier:
            return
        why = untrusted(prettier)
    except OSError as exc:
        warn("format.untrusted", f"could not check prettier: {exc}", event)
        return
    if why:
        warn("format.untrusted", f"prettier was not run: {why}", event)
        return
    if not os.path.isfile(prettier) or not os.access(prettier, os.X_OK):
        return
    # Its own process group, so a prettier behind a wrapper that does not
    # exec is stopped with all its children: at the limit, and when Claude
    # Code stops this hook first.
    signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    for sig in signals:
        signal.signal(sig, stop)
    # Held while prettier starts and while it is stopped, so a signal cannot
    # land between the two and leave it running.
    signal.pthread_sigmask(signal.SIG_BLOCK, signals)
    proc = subprocess.Popen(
        [prettier, b"--write", b"--", path],
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(prettier))),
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
            stop_tree(proc.pid)
            proc.wait()
    if late:
        warn("format.timeout", f"prettier was stopped after {LIMIT} s", event)


if __name__ == "__main__":
    with contextlib.suppress(BaseException):  # a format hook never fails the edit
        main()
    sys.exit(0)
