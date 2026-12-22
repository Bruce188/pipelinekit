"""The green base check of the last build round: `ship.py green` must pass."""

from __future__ import annotations

import re
import subprocess
import sys

import loop_state

RUN_AGAIN = re.compile(r"gh workflow run \S+ --ref \S+")
STATE_WORD = re.compile(r"^(?:green:\s*)?(?:FAIL|wait|ok|-):\s*")
TIMEOUT = 120
RED, UNKNOWN = 1, 2


def ship_py():
    return loop_state.skill_dir().parent / "ship" / "ship.py"


def ci_green(base):
    """(0, "") when CI is green on the base and the head; else (RED, why), or
    (UNKNOWN, why) when ship.py could not ask (gh missing, not logged in)."""
    path = ship_py()
    if not path.is_file():
        return UNKNOWN, "ship.py is missing: install the kit again"
    cmd = [sys.executable, str(path), "green"] + (["--base", base] if base else [])
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired:
        return UNKNOWN, f"ship.py green gave no answer in {TIMEOUT} s"
    except OSError as exc:
        return UNKNOWN, f"ship.py green could not start: {exc}"
    if proc.returncode == 0:
        return 0, ""
    lines = [x.strip() for x in (proc.stdout + proc.stderr).splitlines() if x.strip()]
    first = next((x for x in lines if x.startswith("green: ")), None)
    reason = first or (lines[-1] if lines else f"exit {proc.returncode}")
    return (RED if proc.returncode == RED else UNKNOWN), STATE_WORD.sub("", reason)


def next_step(reason):
    """What to run before `loop.py round` again while CI is red or running."""
    m = RUN_AGAIN.search(reason)
    if m:
        return m.group(0)
    if "still running" in reason:
        return "wait for CI to finish"
    return "fix what keeps CI red"


def refusal(base):
    """ "" when the last round may close, else the refusal of `loop.py round`."""
    code, reason = ci_green(base)
    if not code:
        return ""
    if code == RED:
        return (
            f"Refused: CI is not green: {reason}. "
            f"Next: {next_step(reason)}, then loop.py round."
        )
    where = f"on {base}" if base else "on the base branch"
    return (
        f"Refused: CI could not be checked: {reason}. "
        "Next: make gh answer (gh auth status), then loop.py round again; "
        "where CI cannot be asked from this machine, commit `Green base: off` "
        f"to CLAUDE.md {where}."
    )
