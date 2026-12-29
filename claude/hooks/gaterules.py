"""Read Claude Code's Bash deny and ask rules for heavy_gate.py."""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

MANAGED = (
    "/Library/Application Support/ClaudeCode"
    if sys.platform == "darwin"
    else "/etc/claude-code"
)
RULE_FLAGS = ("--settings", "--disallowedTools", "--disallowed-tools")


def add_rules(found: dict[str, list[str]], data: dict) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("permissions", {}), dict):
        raise ValueError("invalid settings")
    for kind, rules in found.items():
        entries = data.get("permissions", {}).get(kind, [])
        if not isinstance(entries, list) or not all(
            isinstance(r, str) for r in entries
        ):
            raise ValueError("invalid permissions")
        for entry in entries:
            if entry.strip().startswith("Bash(") and not entry.strip().endswith(")"):
                raise ValueError("invalid Bash rule")
        rules.extend(entries)


def settings(path: Path) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with open(fd, encoding="utf-8-sig") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("settings must be a regular file")
        return json.load(file)


def process(pid: int) -> tuple[int, list[str], bool, str]:
    """A process's parent, command line, whether its words are known apart
    (/proc) or only joined by spaces (ps), and working directory."""
    if not os.path.isdir("/proc/self"):
        out = subprocess.run(
            ["ps", "-o", "ppid=", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.split(None, 1)
        return int(out[0]), out[1].split(), False, ""
    with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
        ppid = int(f.read().rpartition(")")[2].split()[1])
    with open(f"/proc/{pid}/cmdline", "rb") as f:
        argv = os.fsdecode(f.read().rstrip(b"\0")).split("\0")
    return ppid, argv, True, os.readlink(f"/proc/{pid}/cwd")


def session_rules() -> dict[str, list[str]] | None:
    """The deny and ask rules the Claude Code process running this hook, the
    nearest `claude` above it, was started with (--settings, --disallowedTools).
    None when there is no such process or its rules cannot be read."""
    pid = os.getppid()
    try:
        for _ in range(64):
            ppid, argv, exact, cwd = process(pid)
            if any(
                os.path.basename(a) == "claude"
                or ("claude" in a and a.endswith("cli.js"))
                for a in argv[:2]
            ):
                break
            pid = ppid
        else:
            return None
    except (OSError, ValueError, LookupError, subprocess.SubprocessError):
        return None
    found: dict[str, list[str]] = {"deny": [], "ask": []}
    for i, word in enumerate(argv):
        flag, eq, value = word.partition("=")
        if flag not in RULE_FLAGS:
            continue
        if not exact:  # a rule or path with a space cannot be told apart
            return None
        values = (
            [value]
            if eq
            else list(
                itertools.takewhile(lambda v: not v.startswith("-"), argv[i + 1 :])
            )
        )
        if flag != "--settings":
            if not values:
                return None
            for v in values:
                pattern = r"[^\s,()]+(?:\([^)]*\))?"
                if not re.fullmatch(rf"{pattern}(?:[\s,]+{pattern})*", v):
                    return None
                found["deny"] += re.findall(pattern, v)
            continue
        value = values[0] if values else ""
        try:
            if value.lstrip().startswith("{"):
                add_rules(found, json.loads(value))
            else:
                add_rules(found, settings(Path(cwd) / value))
        except (OSError, ValueError, RecursionError):
            return None  # Claude Code would not have started without it
    return found


def user_rules(cwd: str) -> dict[str, list[str]] | None:
    """Missing optional settings contribute nothing. Unreadable ones refuse."""
    found = session_rules()
    if found is None:
        return None
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd) / ".claude"
    managed = Path(MANAGED)
    home = Path(os.environ.get("CLAUDE_HOME") or Path.home() / ".claude")
    paths = [managed / "managed-settings.json", home / "settings.json"]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        paths.append(Path(os.environ["CLAUDE_CONFIG_DIR"]) / "settings.json")
    paths.extend([project / "settings.json", project / "settings.local.json"])
    try:
        with contextlib.suppress(FileNotFoundError):
            paths.extend(
                p
                for p in (managed / "managed-settings.d").iterdir()
                if p.suffix == ".json"
            )
        for path in paths:
            try:
                add_rules(found, settings(path))
            except FileNotFoundError:
                if path.is_symlink():
                    return None
    except (OSError, ValueError, RecursionError):
        return None
    return found


def rule_matches(rule: str, command: str) -> bool:
    """Claude Code's Bash rule syntax: `Bash` or `Bash(*)` for any command,
    `*` for any text, a trailing ` *` or legacy `:*` also for no arguments,
    else the exact command."""
    found = re.fullmatch(r"Bash(?:\((.*)\))?", rule.strip(), re.S)
    if not found:
        return False
    pattern = (found.group(1) or "*").strip()
    if pattern.endswith(":*"):
        pattern = pattern[:-2] + " *"
    if pattern.endswith(" *") and command == pattern[:-2]:
        return True
    regex = ".*".join(map(re.escape, pattern.split("*")))
    return re.fullmatch(regex, command, re.S) is not None
