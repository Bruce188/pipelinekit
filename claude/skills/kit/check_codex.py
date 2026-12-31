"""The Codex section of check.py: can the judge loop build on Astra here.

Reads the judge-loop skill's astra_status.py, next to this skill in the repo
and in the install. Only informs, except for an AGENTS.md that no longer
matches its CLAUDE.md (or outlives it) and the marker of a killed Codex run
whose git hooks were not checked, which are warnings. Never a failure: Opus
works without Codex. With --no-remote (the installer's check) Codex is not
asked: no codex login status, no bwrap probe.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import time

ROLES = "planner, builder and fixer"
SCOPE = (
    "Codex can read the system folders (/usr, /etc, /var, /opt) and your "
    "home's dot folders, and sends what it reads, ~/.claude/CLAUDE.md "
    "included, to OpenAI; other folders, home's dot files, ~/.claude and the "
    "never-stage secrets are hidden"
)
ASTRA = "python3 ~/.claude/skills/judge-loop/astra.py"
FIX = f"{ASTRA} agents-md"


def _load():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "judge-loop",
        "astra_status.py",
    )
    try:
        spec = importlib.util.spec_from_file_location("kit_astra", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except (Exception, SystemExit):  # a broken file must not end the check
        return None


astra = _load()


def _toplevel() -> str:
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def check_codex(c) -> None:
    if astra is None:
        if not c.quick:
            c.add(
                "codex",
                "info",
                f"judge-loop's astra_status.py is missing: {ROLES} run on Opus",
            )
        return
    top = _toplevel()
    if top and astra.markers(top):  # in the quick check too: it is a listing
        c.add(
            "codex",
            "warn",
            "a Codex run in this worktree was stopped before its git hook check; "
            "commit nothing here before it runs",
            f"{ASTRA} status --worktree {top}",
        )
    if c.quick:
        return
    if c.remote:
        st = astra.status(top or None)  # the project's checks too, as `run` does
    else:  # the installer's check: no codex login call, no bwrap probe
        codex = astra.find_codex(astra.safe_path(top or None))
        st = {
            "kind": "skipped",
            "codex": codex,
            **astra.cached_usage(),
            **astra.limit_setting(top or None, None),
        }
    if st["kind"] == "skipped":
        c.add(
            "codex", "info", "Codex not asked (--no-remote); /kit says if it can build"
        )
    elif st["available"]:
        c.add(
            "codex",
            "info",
            f"Codex available: {ROLES} run on {astra.MODEL_NAME} "
            "through Codex; judges stay on Claude",
        )
        c.add("codex", "info", SCOPE)
    elif st["kind"] == "protect":
        c.add("codex", "info", f"this machine stays on Opus: {st['reason']}")
    elif astra.should_wait(st):
        c.add(
            "codex",
            "info",
            f"Codex unavailable: {st['reason']}; {ROLES} wait for the reset",
        )
    else:
        c.add(
            "codex", "info", f"Codex unavailable: {st['reason']}; {ROLES} run on Opus"
        )
    if st.get("usage"):
        c.add("codex", "info", f"Codex usage: {st['usage']}")
    until = st.get("until", 0)
    if st["kind"] != "limit" and until > time.time():
        c.add(
            "codex", "info", f"Codex limit: usage window used up {astra.limit_time(st)}"
        )
    elif until and until <= time.time():
        label = "retry time passed" if st.get("estimated") else "last reached, cleared"
        c.add(
            "codex",
            "info",
            f"Codex limit: {label} {astra.limit_stamp(st)}",
        )
    if st.get("settings"):
        c.add("codex", "info", f"Codex settings: {st['settings']}")
    if st.get("setting_note"):
        c.add("codex", "info", st["setting_note"])
    for line in astra.waiting_lines(st):
        c.add("codex", "info", line)
    if st.get("setup"):
        c.add("codex", "info", f"the last run here fell back to Opus: {st['setup']}")
    pairs = [
        (*astra.global_pair(), "~/.codex/AGENTS.md", "~/.claude/CLAUDE.md", " --global")
    ]
    if top:
        pairs.insert(
            0,
            (
                os.path.join(top, "CLAUDE.md"),
                os.path.join(top, "AGENTS.md"),
                "AGENTS.md",
                "CLAUDE.md in this project",
                f" --dir {top}",
            ),
        )
    for src, dst, shown, source, flag in pairs:
        code, word = astra.agents_md(src, dst, check=True)
        if code == 1 and word.startswith("generated from"):  # CLAUDE.md is gone
            c.add(
                "codex",
                "warn",
                f"{shown} is left from a {source} that is gone",
                FIX + flag,
            )
        elif code == 1 and os.path.exists(dst):
            c.add("codex", "warn", f"{shown} differs from {source}", FIX + flag)
        elif code == 1 and st["codex"]:
            c.add("codex", "info", f"no {shown} yet; the next Astra run writes it")
        elif code == 2 and st["codex"]:
            c.add(
                "codex", "info", f"{shown} is hand-written, not generated from {source}"
            )
