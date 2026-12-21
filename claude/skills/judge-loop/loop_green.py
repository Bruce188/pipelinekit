"""The green base check of the last build round: `ship.py green` must pass."""

from __future__ import annotations

import re
import subprocess
import sys

import loop_state

RUN_AGAIN = re.compile(r"gh workflow run \S+ --ref \S+")
TIMEOUT = 120


def ship_py():
    return loop_state.skill_dir().parent / "ship" / "ship.py"


def ci_green(base):
    """ "" when CI is green on the base and the head, else why not."""
    path = ship_py()
    if not path.is_file():
        return "ship.py is missing: install the kit again"
    cmd = [sys.executable, str(path), "green"] + (["--base", base] if base else [])
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired:
        return f"ship.py green gave no answer in {TIMEOUT} s"
    except OSError as exc:
        return f"ship.py green could not start: {exc}"
    if proc.returncode == 0:
        return ""
    lines = [x.strip() for x in (proc.stdout + proc.stderr).splitlines() if x.strip()]
    first = next((x for x in lines if x.startswith("green: ")), None)
    reason = first or (lines[-1] if lines else f"exit {proc.returncode}")
    return reason.removeprefix("green: ")


def next_step(reason):
    """What to run before `loop.py round` again."""
    m = RUN_AGAIN.search(reason)
    if m:
        return m.group(0)
    if "still running" in reason:
        return "wait for CI to finish"
    return "fix what keeps CI red"
