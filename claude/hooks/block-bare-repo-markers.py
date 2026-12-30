#!/usr/bin/env python3
"""PreToolUse hook for Write and Edit: bare git repos and loop stop reports.

Git treats a directory holding HEAD plus objects/ and refs/ as a bare
repository, and runs its `config` (core.fsmonitor and friends) on the next
git command there. A file planted at the working-directory root, or one level
down, is the known sandbox-escape pattern.

Blocks a repository marker when, after the write, a directory at depth 0 or 1 below
cwd would hold HEAD together with config, objects or refs. A lone `config`
(src/config, app/config) or a lone HEAD is allowed. Paths inside a real .git
directory are allowed.

Exit 0 = allow, exit 2 + stderr = block. A block is written to the kit's event
log (kitlog.py) under the rule id `bare-repo.marker` or `loop.report`, and its
message ends with a `Next:` line that names the step to take.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

# With PYTHONSAFEPATH set, Python leaves this folder out of sys.path.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

MARKERS = ("HEAD", "config", "objects", "refs")
REPORTS = ("stop-report.md", "closing-report.md", "stop.md", "report.md")
MARKER_STEP = (
    "write the file in another directory; if a bare repository belongs here, "
    "ask the user to make it."
)
REPORT_STEP = (
    "run loop.py finish, then write the report again with every follow-up "
    "issue number in it."
)
CHECK_STEP = "run /kit to see what is broken, then make the write again."


def check(path: str, cwd: str) -> str | None:
    target = os.path.normpath(os.path.join(cwd, path))
    rel = os.path.relpath(target, cwd)
    parts = rel.split(os.sep)
    if parts[0] == ".." or ".git" in parts:
        return None
    # The directory that would become the bare repo, and the marker written into it.
    for depth in (0, 1):
        if len(parts) > depth and parts[depth] in MARKERS:
            repo_dir = os.path.join(cwd, *parts[:depth])
            present = {m for m in MARKERS if os.path.exists(os.path.join(repo_dir, m))}
            present.add(parts[depth])
            if "HEAD" in present and len(present) >= 2:
                where = os.path.relpath(repo_dir, cwd)
                return (
                    f"writing {rel} leaves '{where}' with {sorted(present)}: "
                    "git would treat it as a bare repository and run its config"
                )
    return None


def check_report(path: str, cwd: str, tool_input: dict) -> tuple[str, str] | None:
    """Only import the installed helper for reports inside a judge loop."""
    target = Path(os.path.abspath(os.path.join(cwd, path)))
    if (
        target.parts[-5:-3] != ("docs", "loops")
        or target.parent.name not in ("plan", "build")
        or target.name not in REPORTS
    ):
        return None
    sys.dont_write_bytecode = True
    helper = Path(__file__).resolve().parents[1] / "skills" / "judge-loop"
    sys.path.insert(0, str(helper))
    try:
        if not (helper / "loop.py").is_file():
            return "cannot check the loop report (loop.py is missing)", CHECK_STEP
        if not (target.parent / "state.json").is_file():
            return (
                "cannot check the loop report (state.json is missing or unreadable)",
                "restore state.json for this loop, then retry the write.",
            )
        from loop_issues import report_allowed

        if report_allowed(target, tool_input):
            return None
    except ImportError:
        return "cannot check the loop report (helper is missing or broken)", CHECK_STEP
    except Exception:
        return (
            "cannot check the loop report (check state.json and the report)",
            REPORT_STEP,
        )
    return (
        "run loop.py finish and keep every follow-up issue number in the report",
        REPORT_STEP,
    )


def record(kind: str, rule: str, reason: str, data: object = None) -> None:
    """One line in the kit's event log. A missing or failing log changes nothing."""
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import kitlog

        kitlog.log("block-bare-repo-markers", kind, rule, reason, data)
    except Exception:
        pass


def utf8_io() -> None:
    """Claude Code sends and reads UTF-8, whatever the locale or
    PYTHONIOENCODING would make of these streams."""
    for stream, errors in (
        (sys.stdin, "strict"),
        (sys.stdout, "strict"),
        (sys.stderr, "backslashreplace"),
    ):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8", errors=errors)  # None: no stream


def main() -> int:
    utf8_io()
    try:
        data = json.load(sys.stdin)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        record("error", "input.invalid", "invalid hook input")
        print(
            "BLOCKED: block-bare-repo-markers got invalid hook input"
            f" [input.invalid]\nNext: {CHECK_STEP}",
            file=sys.stderr,
        )
        return 2
    tool_input = data.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    path = tool_input.get("file_path") or tool_input.get("path") or ""
    if not path:
        return 0
    try:
        cwd = str(data.get("cwd") or os.getcwd())
        rule = "bare-repo.marker"
        step = MARKER_STEP
        reason = check(str(path), cwd)
        if not reason:
            rule = "loop.report"
            report = check_report(str(path), cwd, tool_input)
            if report:
                reason, step = report
    except Exception as exc:  # a bug here refuses the write, it does not crash
        name = type(exc).__name__
        record(
            "error", "internal.crash", f"block-bare-repo-markers failed ({name})", data
        )
        print(
            f"BLOCKED: block-bare-repo-markers failed ({name}); the write was not"
            f" checked [internal.crash]\nNext: {CHECK_STEP}",
            file=sys.stderr,
        )
        return 2
    if reason:
        record("block", rule, reason, data)
        print(f"BLOCKED: {reason} [{rule}]\nNext: {step}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
