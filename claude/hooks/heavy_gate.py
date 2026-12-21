#!/usr/bin/env python3
"""Share heavy-job slots across projects. Run with -- COMMAND [ARG ...] or status."""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path
from time import monotonic, sleep
from typing import BinaryIO

import kitlog

WSL_USERS = Path("/mnt/c/Users")
GHELPER = Path("GHelper/config.json")
TIERS = ("light only", "one heavy", "full")
LOAD_LIMIT = {1: 10, 2: 16}
LOAD_TIMEOUT = 15 * 60
HHMM = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
WINDOW = re.compile(f"({HHMM})-({HHMM})")


def read_config(path: Path) -> dict:
    try:
        if path.is_file() and path.stat().st_size <= 1024 * 1024:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def ghelper() -> dict:
    override = os.environ.get("PIPELINEKIT_GHELPER_CONFIG")
    if override:
        return read_config(Path(override).expanduser())
    appdata = os.environ.get("APPDATA")
    if appdata:
        path = Path(appdata) / GHELPER
        if path.is_file():
            return read_config(path)
    # A WSL login need not have the same name as the Windows account.
    candidates = list(WSL_USERS.glob(f"*/AppData/Roaming/{GHELPER}"))
    if len(candidates) == 1:
        return read_config(candidates[0])
    return {}


def capacity() -> int:
    try:
        data = ghelper()
    except (OSError, RuntimeError):
        # Discovery can fail before the file itself is opened.
        return 1
    mode = data.get("performance_mode")
    if type(mode) is not int or mode < 0:
        return 1
    watts = data.get(f"limit_total_{mode}")
    # Built-ins are their own firmware profiles unless explicitly overridden.
    base = data.get(f"mode_base_{mode}", mode if mode <= 2 else None)
    if type(base) is not int or base not in (0, 1, 2):
        return 1
    if type(watts) not in (int, float) or watts < 0:
        return 1
    if isinstance(watts, float) and not math.isfinite(watts):
        return 1
    return (2 if watts >= 40 else 1) - int(base in (0, 2))


def quiet(now: str) -> bool:
    """Nearest project file up to the worktree root. Start inclusive, end exclusive."""
    here = Path.cwd()
    for folder in (here, *here.parents):
        path = folder / ".pipelinekit.json"
        if path.is_file():
            windows = read_config(path).get("quiet_windows")
            if not isinstance(windows, list):
                return False
            for window in windows:
                match = isinstance(window, str) and WINDOW.fullmatch(window)
                if match:
                    start, end = match.groups()
                    if start <= now < end or (
                        start > end and (start <= now or now < end)
                    ):
                        return True
            return False
        if (folder / ".git").exists():
            break
    return False


def record(rule: str, reason: str) -> None:
    kitlog.log("heavy-gate", "gate", rule, f"pid {os.getpid()}, {reason}")


def lock_file(path: Path) -> BinaryIO:
    flags = os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("not a regular lock file")
    return os.fdopen(fd, "r+b", buffering=0)


def try_lock(file: BinaryIO) -> bool:
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


@contextlib.contextmanager
def pool():
    """Serialize the snapshot and handoff, never the job or the retry sleep."""
    root = Path(kitlog.state_dir()) / "heavy"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock_file(root / "pool") as control, contextlib.ExitStack() as stack:
        fcntl.flock(control, fcntl.LOCK_EX)
        limit = capacity()
        if control.read(1) != str(limit).encode():
            control.seek(0)
            control.write(str(limit).encode())
            record("gate.tier", f"{TIERS[limit]}, heavy slots {limit}")

        # After a downgrade the only remaining job can be in either slot.
        free = []
        for i in range(2):
            slot = stack.enter_context(lock_file(root / f"slot-{i}"))
            if try_lock(slot):
                free.append(slot)
        yield root, limit, 2 - len(free), free


def queue(root: Path) -> list[str]:
    """Locks disappear even if the waiting process was killed."""
    pids = []
    for path in root.glob("wait-*"):
        pid = path.name.split("-")[1]
        if pid.isdecimal():
            with lock_file(path) as marker:
                if try_lock(marker):
                    path.unlink()
                else:
                    pids.append(pid)
    return pids


def status() -> str:
    try:
        with pool() as (root, limit, used, _):
            pids = queue(root)
            line = f"Heavy jobs: tier {TIERS[limit]}, slots in use {used}/{limit}"
            waiting = ", ".join(pids)
            return f"{line}, queue {len(pids)}" + (f" (PIDs {waiting})" if pids else "")
    except OSError:
        return f"Heavy jobs: tier {TIERS[capacity()]}, slots and queue unavailable"


def reason_to_wait(limit: int, used: int) -> str:
    with contextlib.suppress(OSError):
        if quiet(time.strftime("%H:%M")):
            return "quiet window"
    if not limit:
        return "light only"
    if used >= limit:
        return "slots full"
    try:
        if os.getloadavg()[0] >= LOAD_LIMIT[limit]:
            return "load"
    except OSError:
        pass
    return ""


def acquire() -> BinaryIO:
    """Keep one slot descriptor for the command, dropping every other lock."""
    started = last = monotonic()
    load_wait = 0.0
    previous = ""
    ticket = None
    with contextlib.ExitStack() as waiting:
        while True:
            with pool() as (root, limit, used, free):
                now = monotonic()
                if previous == "load":
                    load_wait += now - last
                why = reason_to_wait(limit, used)
                elapsed = f"{now - started:.1f}s"
                if not why or (why == "load" and load_wait >= LOAD_TIMEOUT):
                    if ticket is not None:
                        os.unlink(ticket.name)
                        if why:
                            record(
                                "gate.force", f"load {load_wait:.1f}s, waited {elapsed}"
                            )
                        else:
                            record("gate.resume", f"waited {elapsed}")
                    return os.fdopen(os.dup(free[0].fileno()), "rb")
                if ticket is None:
                    # Different PID namespaces may share the same state directory.
                    ticket = waiting.enter_context(
                        tempfile.NamedTemporaryFile(
                            dir=root, prefix=f"wait-{os.getpid()}-", delete=False
                        )
                    )
                    fcntl.flock(ticket, fcntl.LOCK_EX)
                if why != previous:
                    record("gate.wait", f"{why}, waited {elapsed}")
                previous, last = why, now
            sleep(1)


def main(argv: list[str]) -> int:
    if argv == ["status"]:
        print(status())
        return 0
    if len(argv) < 2 or argv[0] != "--":
        print("usage: heavy_gate.py -- COMMAND [ARG ...] | status", file=sys.stderr)
        return 2
    with contextlib.ExitStack() as locks:
        if os.environ.get("PIPELINEKIT_HEAVY_ACTIVE") != "1":
            try:
                slot = locks.enter_context(acquire())
                os.set_inheritable(slot.fileno(), True)
            except OSError:
                record("gate.bypass", "lock directory unavailable")
            os.environ["PIPELINEKIT_HEAVY_ACTIVE"] = "1"
            with contextlib.suppress(OSError):
                os.setpriority(os.PRIO_PROCESS, 0, 19)
        try:
            # No shell or intermediary process. The kernel releases the slot on exit.
            os.execvp(argv[1], argv[1:])
        except OSError as exc:
            print(f"heavy_gate.py: {exc.strerror}", file=sys.stderr)
            return 127 if isinstance(exc, FileNotFoundError) else 126


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
