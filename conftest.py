"""One full run of the kit's tests at a time.

A run that covers the whole suite (the folders CI runs, or the repo root)
takes an exclusive lock on a file of the user's in /tmp (the system temp
folder where there is none), whatever TMPDIR says, so a second full run
waits for the first instead of running beside it. Runs of a few files,
`-k`/`-m` selections and `--collect-only` take no lock.
`PIPELINEKIT_TEST_LOCK` names another lock file. The run that holds the lock
writes its pid, start time and folder into it, and a waiting run names them.
A wait gives up after `PIPELINEKIT_TEST_LOCK_WAIT` seconds (480 by default,
inside an agent's 10-minute limit) with an error. A lock file that cannot be
opened, is a symlink, is not the user's alone (another owner, or writable
by others) or holds anything but a holder line is skipped with one line, and
the run goes on without it. Stdlib
only; where there is no `fcntl` (Windows) nothing is locked.
"""

from __future__ import annotations

import math
import os
import stat
import tempfile
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent
SUITE = (
    "claude/hooks/tests",
    "claude/skills/kit/tests",
    "claude/skills/ship/tests",
    "claude/skills/judge-loop/tests",
    "claude/skills/garden/tests",
)
_held: list[int] = []


def full_run(config) -> bool:
    """The run takes in every test folder CI runs, or the whole repo."""
    opt = config.option
    if opt.keyword or opt.markexpr or opt.collectonly:
        return False
    here = Path(config.invocation_params.dir)
    paths = {(here / a.split("::")[0]).resolve() for a in config.args}
    return ROOT in paths or {ROOT / s for s in SUITE} <= paths


def lock_path() -> str:
    folder = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()
    name = f"pipelinekit-tests-{os.getuid()}.lock"
    return os.environ.get("PIPELINEKIT_TEST_LOCK") or os.path.join(folder, name)


def say(config, line: str) -> None:
    """Print past pytest's capture, which may be switched off."""
    capman = config.pluginmanager.getplugin("capturemanager")
    if capman is None:
        print(line, flush=True)
        return
    with capman.global_and_fixture_disabled():
        print(line, flush=True)


def wait_limit() -> float:
    """PIPELINEKIT_TEST_LOCK_WAIT seconds; 480 unless it is a finite number >= 0."""
    try:
        value = float(os.environ.get("PIPELINEKIT_TEST_LOCK_WAIT", "480"))
    except ValueError:
        return 480.0
    return value if math.isfinite(value) and value >= 0 else 480.0


def pytest_configure(config) -> None:
    # An xdist worker runs inside its controller's run: it takes no lock.
    if fcntl is None or hasattr(config, "workerinput") or not full_run(config):
        return
    import pytest

    path = lock_path()
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        say(
            config,
            f"Cannot open the test lock {path} ({exc}); running without it. "
            "Set PIPELINEKIT_TEST_LOCK to a writable file.",
        )
        return
    st = os.fstat(fd)
    if st.st_uid != os.getuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        os.close(fd)
        say(
            config,
            f"The test lock {path} is not yours alone (owner or mode); running "
            "without it. Set PIPELINEKIT_TEST_LOCK to a file of your own.",
        )
        return
    held = os.pread(fd, 200, 0)
    if held and not held.startswith(b"pid "):
        os.close(fd)
        say(
            config,
            f"The test lock {path} holds other data; running without it. "
            "Set PIPELINEKIT_TEST_LOCK to a lock file.",
        )
        return
    limit = wait_limit()
    deadline = time.monotonic() + limit
    told = tried = False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            pass
        holder = os.pread(fd, 200, 0).decode(errors="replace").strip()
        # A run that just took the lock writes its line a moment later: an
        # empty file gets a second look before the wait is told without a name.
        if not told and (holder or tried):
            who = f" ({holder})" if holder else ""
            say(
                config,
                f"Another full test run{who} holds {path}; this one starts when "
                f"it ends, or gives up after {limit:g} s "
                "(PIPELINEKIT_TEST_LOCK_WAIT). Stop that run to go on.",
            )
            told = True
        if time.monotonic() >= deadline:
            os.close(fd)
            raise pytest.UsageError(
                f"Gave up after {limit:g} s waiting for the test lock {path}; "
                "another full test run still holds it. Stop that run, or set "
                "PIPELINEKIT_TEST_LOCK_WAIT to wait longer."
            )
        tried = True
        time.sleep(0.2)  # ponytail: flock has no timeout; poll until the deadline
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"pid {os.getpid()}, started {stamp}, in {os.getcwd()}\n".encode(), 0)
    _held.append(fd)


def pytest_unconfigure(config) -> None:
    while _held:
        os.close(_held.pop())  # closing the file drops the lock
