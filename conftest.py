"""One full run of the kit's tests at a time.

A run that covers the whole suite (the folders CI runs, or the repo root)
takes an exclusive lock on a file of the user's in /tmp (the system temp
folder where there is none), whatever TMPDIR says, so a second full run
waits for the first instead of running beside it. Runs of a few files,
`-k`/`-m` selections and `--collect-only` take no lock.
`PIPELINEKIT_TEST_LOCK` names another lock file. Stdlib only; where there is
no `fcntl` (Windows) nothing is locked.
"""

from __future__ import annotations

import os
import tempfile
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


def pytest_configure(config) -> None:
    # An xdist worker runs inside its controller's run: it takes no lock.
    if fcntl is None or hasattr(config, "workerinput") or not full_run(config):
        return
    fd = os.open(lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        capman = config.pluginmanager.getplugin("capturemanager")
        with capman.global_and_fixture_disabled():
            print("Another full test run is going; this one starts when it ends.")
        fcntl.flock(fd, fcntl.LOCK_EX)
    _held.append(fd)


def pytest_unconfigure(config) -> None:
    while _held:
        os.close(_held.pop())  # closing the file drops the lock
