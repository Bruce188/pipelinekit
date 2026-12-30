"""`check.py --cloud`: can this session judge and test a branch, and send the
records to the machine that merges?

Run after the kit was installed in a cloud session, in the checkout it works
on, before anything is judged. Each line that fails names what would stop
`ship.py export` later. Nothing is written or pushed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys

from check_base import git_value, run

SECTION = "cloud"
NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
HELPERS = ("ship/ship.py", "judge-loop/loop.py")
AGENTS_NOTE = (
    "agents load when a session starts: when this session's agent list does not "
    "show kit-judge, start the judge loop with --agents fallback"
)


def check_repository(c) -> bool:
    if not git_value("rev-parse", "--show-toplevel"):
        c.add(SECTION, "fail", "no git repository here", "cd into the checkout first")
        return False
    if not git_value("config", "--get", "remote.origin.url"):
        c.add(
            SECTION,
            "fail",
            "the checkout has no remote origin to send records to",
            "git remote add origin <repository-url>",
        )
        return False
    shallow = git_value("rev-parse", "--is-shallow-repository")
    if shallow == "true":
        c.add(
            SECTION,
            "fail",
            "the checkout is shallow: commits cannot be compared with the base",
            "git fetch --unshallow origin",
        )
    elif shallow != "false":
        c.add(
            SECTION,
            "fail",
            "cannot verify the checkout history",
            "run git rev-parse --is-shallow-repository and resolve the error",
        )
    else:
        c.add(SECTION, "pass", "the checkout has its whole history")
    return True


def check_github(c) -> None:
    """gh answers over REST, which is all a cloud session has, and may write."""
    if not shutil.which("gh"):
        c.add(
            SECTION,
            "fail",
            "gh is not installed: no gate can be read here",
            "install GitHub CLI and run gh auth login",
        )
        return
    rc, out, _ = run(["gh", "api", "repos/{owner}/{repo}"], timeout=20)
    try:
        data = json.loads(out) if rc == 0 else None
    except ValueError:
        data = None
    name = data.get("full_name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not NAME.fullmatch(name):
        c.add(
            SECTION,
            "fail",
            "gh api does not answer about this repository",
            "gh api repos/OWNER/NAME to see why; the session needs access to it",
        )
        return
    can = data.get("permissions")
    if not (isinstance(can, dict) and can.get("push") is True):
        c.add(
            SECTION,
            "fail",
            f"this session's GitHub account cannot write to {name}: its records "
            "would be refused",
            "use a GitHub account with write access to this repository",
        )
        return
    c.add(SECTION, "pass", f"gh api answers about {name}, with write access")


def check_helpers(c) -> None:
    for rel in HELPERS:
        path = c.path(f"skills/{rel}")
        rc, _, _ = run([sys.executable, path, "--help"], timeout=20)
        if rc == 0:
            c.add(SECTION, "pass", f"{rel} starts")
        else:
            c.add(SECTION, "fail", f"{rel} does not start", "run the installer again")


def check_cloud(c) -> None:
    remote = os.environ.get("CLAUDE_CODE_REMOTE", "").lower() == "true"
    where = "a cloud session" if remote else "not a cloud session, checked anyway"
    c.add(SECTION, "info", where)
    if check_repository(c):
        check_github(c)
    check_helpers(c)
    c.add(SECTION, "info", AGENTS_NOTE)
