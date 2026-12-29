#!/usr/bin/env python3
"""Share job slots across projects. Run with -- COMMAND [ARG ...] or status.

Agents (claude, codex) and heavy commands (test suites, browsers, builds) are
counted apart. Heavy commands get slots by the power limit; agents get a cap
per power tier while the load and free memory allow.
"""

from __future__ import annotations

import contextlib
import ctypes
import fcntl
import json
import math
import os
import re
import signal
import stat
import subprocess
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
# Limits of the built-in modes (Balanced, Turbo, Silent) when G-Helper stores
# none, which it may do only once a limit is customized. Measured on the dev
# laptop; another model's stock limits can differ.
STOCK_WATTS = {0: 30, 1: 45, 2: 15}
LOAD_LIMIT = {1: 10, 2: 16}
LOAD_TIMEOUT = 15 * 60
AGENTS = {"claude", "codex"}
AGENT_SLOTS = (1, 2, 4)  # per tier; PIPELINEKIT_AGENT_SLOTS overrides
AGENT_LOAD = 0.6  # of the thread count: 12 on 20 threads
AGENT_MEMORY = 3.0  # GB free; PIPELINEKIT_AGENT_MEMORY_GB overrides
AGENT_WAIT = "agent-wait-"
LOCK_TIMEOUT = 5  # seconds to wait for a possibly stopped pool owner
POLL = 5  # seconds between a running heavy job's checks of the limit
GRACE = 4 * 60  # a job over a lowered limit pauses after this
KILL_AFTER = 10  # seconds a cancelled job's workers get before SIGKILL
HHMM = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
WINDOW = re.compile(f"({HHMM})-({HHMM})")
ACTIVE = "PIPELINEKIT_HEAVY_ACTIVE"  # names the running gate's marker file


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
    override = os.environ.get("PIPELINEKIT_HEAVY_SLOTS")
    if override is not None:
        if override not in ("0", "1", "2"):
            raise ValueError("PIPELINEKIT_HEAVY_SLOTS must be 0, 1 or 2")
        return int(override)
    try:
        data = ghelper()
    except (OSError, RuntimeError):
        # Discovery can fail before the file itself is opened.
        return 1
    mode = data.get("performance_mode")
    if type(mode) is not int or mode < 0:
        return 1
    watts = data.get(f"limit_total_{mode}", STOCK_WATTS.get(mode))
    # Built-ins are their own firmware profiles unless explicitly overridden.
    base = data.get(f"mode_base_{mode}", mode if mode <= 2 else None)
    if type(base) is not int or base not in (0, 1, 2):
        return 1
    if type(watts) not in (int, float) or watts < 0:
        return 1
    if isinstance(watts, float) and not math.isfinite(watts):
        return 1
    return (2 if watts >= 40 else 1) - int(base in (0, 2))


def agent_caps() -> tuple[int, ...]:
    """Agent slots for light only, one heavy and full, from
    PIPELINEKIT_AGENT_SLOTS (`1,2,4`); anything else gives the defaults."""
    raw = os.environ.get("PIPELINEKIT_AGENT_SLOTS", "")
    if re.fullmatch(r" *\d+ *(, *\d+ *){2}", raw, re.ASCII):
        return tuple(min(int(part), 32) for part in raw.split(","))
    return AGENT_SLOTS


def agent_memory() -> float:
    """Free memory an agent needs to start, in bytes."""
    with contextlib.suppress(ValueError):
        value = float(os.environ.get("PIPELINEKIT_AGENT_MEMORY_GB", ""))
        if math.isfinite(value) and value >= 0:
            return value * 1024**3
    return AGENT_MEMORY * 1024**3


def free_memory() -> float:
    with contextlib.suppress(OSError, ValueError):
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    return math.inf  # unknown: no memory check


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


def heavy_dir() -> Path:
    return Path(kitlog.state_dir()) / "heavy"


@contextlib.contextmanager
def pool(agent: bool = False):
    """Serialize the snapshot and handoff, never the job or the retry sleep.

    Yields the state directory, the tier, the limit for this kind of job, which
    slots are held and the slot files.
    """
    root = heavy_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock_file(root / "pool") as control, contextlib.ExitStack() as stack:
        deadline = monotonic() + LOCK_TIMEOUT
        while not try_lock(control):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for the pool lock")
            sleep(min(remaining, 0.05))
        tier = capacity()
        if control.read(1) != str(tier).encode():
            control.seek(0)
            control.write(str(tier).encode())
            record("gate.tier", f"{TIERS[tier]}, heavy slots {tier}")

        if agent:
            limit = agent_caps()[tier]
            # A lowered cap can leave running agents in the higher slots.
            names = {path.name for path in root.glob("agent-slot-*")}
            names |= {f"agent-slot-{i}" for i in range(limit)}
        else:
            # After a downgrade the only remaining job can be in either slot.
            limit, names = tier, {"slot-0", "slot-1"}
        slots = [stack.enter_context(lock_file(root / n)) for n in sorted(names)]
        busy = [not try_lock(slot) for slot in slots]
        yield root, tier, limit, busy, slots


def queue(root: Path, prefix: str = "wait-") -> list[tuple[int, str, str]]:
    """Live tickets as (number, pid, reason), oldest first.

    Locks disappear even if the waiting process was killed.
    """
    tickets = []
    for path in root.glob(f"{prefix}*"):
        number, pid = (path.name[len(prefix) :].split("-") + ["", ""])[:2]
        if number.isdecimal() and pid.isdecimal():
            with lock_file(path) as marker:
                if try_lock(marker):
                    path.unlink()
                else:
                    reason = marker.read(64).decode("ascii", "replace")
                    tickets.append((int(number), pid, reason))
    return sorted(tickets)


def summary(running: str, waiting: str, line: list[tuple[int, str, str]]) -> str:
    pids = ", ".join(pid for _, pid, _ in line)
    return f"{running}, {waiting} {len(line)}" + (f" (PIDs {pids})" if pids else "")


def status() -> str:
    try:
        with pool() as (root, tier, limit, busy, _):
            heavy = summary(f"slots in use {sum(busy)}/{limit}", "queue", queue(root))
        with pool(agent=True) as (root, _, cap, busy, _):
            agents = summary(
                f"agents running {sum(busy)}/{cap}",
                "agents waiting",
                queue(root, AGENT_WAIT),
            )
        return f"Heavy jobs: tier {TIERS[tier]}, {heavy}; {agents}"
    except (TimeoutError, ValueError) as exc:
        return f"Heavy jobs unavailable: {exc}"
    except OSError:
        return f"Heavy jobs: tier {TIERS[capacity()]}, slots and queue unavailable"


def reason_to_wait(limit: int, used: int, agent: bool = False) -> str:
    """Agents are light: only the quiet window, their cap, free memory and the
    load hold them back."""
    with contextlib.suppress(OSError):
        if quiet(time.strftime("%H:%M")):
            return "quiet window"
    if not limit and not agent:
        return "light only"
    if used >= limit:
        return "slots full"
    # Before the load, which alone can be waited out.
    if agent and free_memory() < agent_memory():
        return "memory"
    with contextlib.suppress(OSError):
        threads = os.cpu_count() or 1
        if os.getloadavg()[0] >= (AGENT_LOAD * threads if agent else LOAD_LIMIT[limit]):
            return "load"
    return ""


def say(text: str) -> None:
    # An agent behind a Bash tool sees why it waits. A closed stderr is no
    # reason to stop waiting.
    with contextlib.suppress(OSError):
        print(f"heavy_gate.py: {text}", file=sys.stderr, flush=True)


def acquire(agent: bool = False) -> tuple[BinaryIO, int]:
    """Keep one slot descriptor for the command, dropping every other lock.
    Returns it with the slot's number.

    Waiters of each kind go in ticket order. One waiting out its own project's
    quiet window holds nobody up.
    """
    prefix, kind = (AGENT_WAIT, "agent, ") if agent else ("wait-", "")
    started = last = monotonic()
    load_wait = 0.0
    previous = held = ""
    ticket = None
    mine = math.inf  # a newcomer queues behind everyone already waiting
    with contextlib.ExitStack() as waiting:
        while True:
            with pool(agent) as (root, _, limit, busy, slots):
                line = queue(root, prefix)
                now = monotonic()
                if held == "load":
                    load_wait += now - last
                held = why = reason_to_wait(limit, sum(busy), agent)
                # An agent never starts on a busy machine: its cap holds only
                # while the load allows.
                if why == "load" and load_wait >= LOAD_TIMEOUT and not agent:
                    why = ""
                if not why and any(
                    n < mine and r != "quiet window" for n, _, r in line
                ):
                    why = "queue"
                elapsed = f"{now - started:.1f}s"
                if not why:
                    if ticket is not None:
                        os.unlink(ticket.name)
                        if held:
                            record(
                                "gate.force",
                                f"{kind}load {load_wait:.1f}s, waited {elapsed}",
                            )
                        else:
                            record("gate.resume", f"{kind}waited {elapsed}")
                    index = busy.index(False)
                    return os.fdopen(os.dup(slots[index].fileno()), "rb"), index
                if ticket is None:
                    mine = max((n for n, _, _ in line), default=-1) + 1
                    # Different PID namespaces may share the same state directory.
                    ticket = waiting.enter_context(
                        tempfile.NamedTemporaryFile(
                            dir=root,
                            prefix=f"{prefix}{mine}-{os.getpid()}-",
                            delete=False,
                        )
                    )
                    fcntl.flock(ticket, fcntl.LOCK_EX)
                if why != previous:
                    ticket.seek(0)
                    ticket.truncate()
                    ticket.write(why.encode())
                    ticket.flush()
                    record("gate.wait", f"{kind}{why}, waited {elapsed}")
                    say(f"waiting ({why})")
                previous, last = why, now
            sleep(1)


def hold_back(agent: bool, nested: bool = False) -> None:
    """Without the lock directory there are no slots to count, but every
    other limit still holds the job back. A nested job, on the enclosing
    gate's slot, waits only for its own project's quiet window."""
    kind = "agent, " if agent else ""
    started = monotonic()
    previous = ""
    while True:
        if nested:
            why = ""
            with contextlib.suppress(OSError):
                why = "quiet window" if quiet(time.strftime("%H:%M")) else ""
        else:
            tier = capacity()
            limit = agent_caps()[tier] if agent else tier
            why = reason_to_wait(limit, 0, agent)
        waited = monotonic() - started
        elapsed = f"{waited:.1f}s"
        # ponytail: counts the whole wait as load wait, unlike acquire().
        if why == "load" and not agent and waited >= LOAD_TIMEOUT:
            record("gate.force", f"load, waited {elapsed}")
            return
        if not why:
            if previous:
                record("gate.resume", f"{kind}waited {elapsed}")
            return
        if why != previous:
            record("gate.wait", f"{kind}{why}, waited {elapsed}")
            say(f"waiting ({why})")
            previous = why
        sleep(1)


def enclosing(agent: bool) -> bool:
    """Whether a gate this job runs inside still runs. Its marker stays locked
    while it does, so a process the command left running queues again. Any job
    runs on a heavy command's slot; only an agent runs on an agent's."""
    name = os.environ.get(ACTIVE, "")
    kinds = r"(agent-)?active" if agent else "active"
    if not re.fullmatch(rf"{kinds}-\w+", name):
        return False
    path = heavy_dir() / name
    with contextlib.suppress(OSError):
        if path.is_file():
            with lock_file(path) as marker:
                if not try_lock(marker):
                    return True
                path.unlink()  # left by a gate that was killed
    return False


def prctl(option: int, value: int) -> None:
    """ponytail: Linux only; elsewhere these protections are missing."""
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError, AttributeError):
            ctypes.CDLL(None, use_errno=True).prctl(option, value)


def start(gate: int) -> None:
    """In the command before it starts: its own process group, so signals and
    pauses reach its workers too, and death with the gate, even by SIGKILL."""
    os.setpgid(0, 0)
    prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    if sys.platform.startswith("linux") and os.getppid() != gate:
        os.kill(os.getpid(), signal.SIGKILL)  # the gate died before prctl


def signal_group(group: int, number: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, number)


def alive(group: int) -> bool:
    """Whether a process of the group still runs. A zombie does not: the
    keeper cannot reap the command, its sibling, and an init may never."""
    try:
        os.killpg(group, 0)
    except (ProcessLookupError, PermissionError):
        return False
    proc = Path("/proc")
    if not (proc / "self" / "stat").is_file():
        return True  # ponytail: without /proc a zombie holds on until reaped
    for path in proc.glob("[0-9]*/stat"):
        with contextlib.suppress(OSError, ValueError):
            fields = path.read_text().rpartition(")")[2].split()
            if len(fields) > 2 and int(fields[2]) == group and fields[0] not in "ZX":
                return True
    return False


def drain(group: int) -> None:
    """Wait until every process of the command's group has ended, killing
    what is left after KILL_AFTER: a worker may ignore the signal."""
    until = monotonic() + KILL_AFTER
    while True:
        # Workers orphaned by the command are the gate's to reap.
        with contextlib.suppress(ChildProcessError):
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        if not alive(group):
            return
        if monotonic() >= until:
            signal_group(group, signal.SIGKILL)
        time.sleep(0.1)


def reap(keep: set[int]) -> None:
    """Reap the orphans that have exited, leaving the status of the pids in
    keep to their own wait. Orphans come only with the subreaper (Linux), so
    a Python without waitid has none to reap."""
    if not hasattr(os, "waitid"):
        return
    while True:
        try:
            found = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return
        if found is None or found.si_pid in keep:
            return  # a kept pid that has exited is waited for next anyway
        with contextlib.suppress(ChildProcessError):
            os.waitpid(found.si_pid, 0)


def keeper(group: int, marker: str | None) -> tuple[int, int]:
    """Fork a process that outlives a killed gate.

    It shares the gate's slot and marker locks. When the gate dies without
    writing to the pipe, it kills the command's group and keeps both locks until
    the group is gone. Returns its pid and the pipe's write end.
    """
    read, write = os.pipe()
    pid = os.fork()
    if pid:
        os.close(read)
        return pid, write
    try:
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, signal.SIG_IGN)
        os.setpgid(0, 0)  # a kill of the gate's group must not reach it
        os.close(write)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):  # keep no pipe of the caller open
            os.dup2(null, fd)
        if not os.read(read, 1):
            signal_group(group, signal.SIGKILL)
            drain(group)
            if marker:
                with contextlib.suppress(OSError):
                    os.unlink(marker)
    finally:
        os._exit(0)


def over_limit(slot: int) -> bool:
    """Whether a lowered limit leaves out this slot. Lower slots go first."""
    with contextlib.suppress(OSError), pool() as (_, _, limit, busy, _):
        return sum(busy[:slot]) >= limit
    return False


def run(
    command: list[str], env: dict[str, str], slot: int | None, marker: str | None
) -> int:
    """Run the command as a child, so the slot stays with the gate.

    The command cannot drop it by closing descriptors, and nothing it leaves
    running in another session keeps it. Signals go on to the command's
    process group, and a cancelled job keeps its slot until its last worker
    ends. A heavy job that a lowered limit leaves out pauses after GRACE and
    continues once it fits again. Returns the command's exit status, negative
    for a signal.
    """
    gate = os.getpid()
    prctl(36, 1)  # PR_SET_CHILD_SUBREAPER: the command's orphans stay ours
    try:
        # Popen restores SIGPIPE, which Python ignores, before the command starts.
        child = subprocess.Popen(command, env=env, preexec_fn=lambda: start(gate))
    except OSError as exc:
        say(str(exc.strerror))
        return 127 if isinstance(exc, FileNotFoundError) else 126
    group = child.pid
    pid, goodbye = keeper(group, marker)
    paused = cancelled = False

    def forward(number: int, _: object) -> None:
        nonlocal cancelled
        cancelled = True
        signal_group(group, number)
        if paused:
            signal_group(group, signal.SIGCONT)

    handlers = {
        number: signal.signal(number, forward)
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    }
    try:
        since = None
        while True:
            with contextlib.suppress(subprocess.TimeoutExpired):
                code = child.wait(timeout=POLL)
                break
            reap({group, pid})  # exited orphans, not the command or the keeper
            if slot is None or cancelled:
                continue
            now = monotonic()
            if not over_limit(slot):
                since = None
            elif since is None:
                since = now
            if (since is not None and now - since >= GRACE) != paused:
                paused = not paused
                signal_group(group, signal.SIGSTOP if paused else signal.SIGCONT)
                if paused:
                    record(
                        "gate.pause", f"slot {slot}, over the limit {now - since:.1f}s"
                    )
                    say("paused (over the limit)")
                else:
                    record("gate.continue", f"slot {slot}")
                    say("continued")
        if code < 0 and not cancelled:
            # Killed directly: its workers go too, before the slot is free.
            signal_group(group, signal.SIGTERM)
            signal_group(group, signal.SIGCONT)
        if cancelled or code < 0:
            drain(group)
        return code
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
        with contextlib.suppress(OSError):
            os.write(goodbye, b"x")
        os.close(goodbye)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)


def pass_through(command: list[str]) -> int:
    """Become the command: it runs on the enclosing gate's slot and in its
    process group, so a pause reaches it too."""
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        os.execvp(command[0], command)
    except OSError as exc:
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
        say(str(exc.strerror))
        return 127 if isinstance(exc, FileNotFoundError) else 126


def main(argv: list[str]) -> int:
    if argv == ["status"]:
        print(status())
        return 0
    if len(argv) < 2 or argv[0] != "--":
        print("usage: heavy_gate.py -- COMMAND [ARG ...] | status", file=sys.stderr)
        return 2
    agent = os.path.basename(argv[1]) in AGENTS
    if enclosing(agent):
        hold_back(agent, nested=True)
        return pass_through(argv[1:])
    env = dict(os.environ)
    # A heavy command inside an agent takes a heavy slot of its own.
    env.pop(ACTIVE, None)
    slot = marker = None
    with contextlib.ExitStack() as locks:
        try:
            file, index = acquire(agent)
            locks.enter_context(file)
            # Nested gates run on this slot while this gate holds the marker.
            held = locks.enter_context(
                tempfile.NamedTemporaryFile(
                    dir=heavy_dir(), prefix="agent-active-" if agent else "active-"
                )
            )
            fcntl.flock(held, fcntl.LOCK_EX)
            marker = held.name
            env[ACTIVE] = os.path.basename(marker)
            if not agent and os.environ.get("PIPELINEKIT_HEAVY_PAUSE") != "0":
                slot = index
        except (TimeoutError, ValueError) as exc:
            # Contention must never enter the sandbox fallback below.
            say(str(exc))
            return 1
        except OSError:
            record("gate.bypass", "lock directory unavailable")
            hold_back(agent)
        with contextlib.suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, 0, 19)
        code = run(argv[1:], env, slot, marker)
    if code < 0:
        # Only now that the slot and the marker are released.
        with contextlib.suppress(OSError, ValueError):
            signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
