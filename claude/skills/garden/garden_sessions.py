"""Measure local Claude Code sessions. Only fixed labels and numbers leave here."""

from __future__ import annotations

import json
import os
import re
import stat
from collections import Counter
from datetime import timedelta
from pathlib import Path
from time import monotonic

from garden_causes import Failures, classify, runs_check
from garden_common import git, plural
from garden_friction import when

DAYS = 30
SECONDS = 3
MAX_ENTRIES = 10000
MAX_FILES = 256
MAX_BYTES = 64 * 1024 * 1024
MAX_LINE = 1024 * 1024
TOOLS = {
    "Bash": "shell",
    "Read": "file read",
    "Write": "file write",
    "Edit": "file edit",
    "MultiEdit": "file edit",
    "Glob": "file search",
    "Grep": "text search",
    "Task": "agent",
    "Agent": "agent",
    "WebFetch": "web request",
    "WebSearch": "web search",
    "TaskOutput": "task output",
    "BashOutput": "shell output",
    "Sleep": "wait",
    "Wait": "wait",
}
# Bound the lookahead for --watch even on very long, repetitive command lines.
WAIT = re.compile(
    r"(?:^|[;&|\n(])[ \t]*(?:do[ \t]+)?"
    r"(?:(?:/usr)?/bin/)?(?:sleep|wait|watch|gh\s+run\s+watch|"
    r"gh\s+pr\s+checks\b[^\n;&|]{0,512}--watch)(?=$|[\s;&|)<>])"
)


def waiting(name, args):
    if name in ("TaskOutput", "BashOutput", "Sleep", "Wait"):
        return True
    command = args.get("command") if isinstance(args, dict) else None
    return (
        name == "Bash" and isinstance(command, str) and WAIT.search(command) is not None
    )


def has_result(content):
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        return any(
            has_result(part.get("text"))
            if isinstance(part, dict) and part.get("type") == "text"
            else bool(part)
            for part in content
        )
    return bool(content)


def error_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part["text"]
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


class History:
    """One budget across discovery and reading, one pending-call table per file."""

    def __init__(self, now):
        self.deadline = monotonic() + SECONDS
        self.now = now
        self.since = now - timedelta(days=DAYS)
        self.entries = self.bytes = self.unreadable = self.broken = self.oversized = 0
        self.limited = False
        self.errors = Counter()
        self.failures = Failures()
        self.slowest = []
        self.stats = {
            "files": 0,
            "calls": 0,
            "failed": 0,
            "causes": {},
            "slowest": [],
            "repeated_errors": [],
            "hook_blocks": 0,
            "stopped_agents": 0,
            "missing_results": 0,
            "wait_calls": 0,
            "wait_seconds": 0,
            "notes": [],
        }

    def check_time(self):
        if monotonic() >= self.deadline:
            raise TimeoutError

    def folders(self, project):
        roots = {str(project.root), str(project.cwd)}
        if project.in_git:
            rc, out = git(
                project.root, "worktree", "list", "--porcelain", "-z", timeout=SECONDS
            )
            if rc:
                self.stats["notes"].append("worktree list unavailable")
            for field in out.split("\0"):
                self.check_time()
                if field.startswith("worktree "):
                    roots.add(field.removeprefix("worktree "))
        self.roots = roots
        self.prefixes = tuple(root.rstrip(os.sep) + os.sep for root in roots)
        base = Path.home() / ".claude" / "projects"
        # Claude replaces punctuation (including path separators) with dashes.
        return sorted({base / re.sub("[^a-zA-Z0-9]", "-", root) for root in roots})

    def candidates(self, folder, nested=False):
        self.check_time()
        try:
            if folder.is_symlink():
                self.unreadable += 1
                return
            with os.scandir(folder) as entries:
                for entry in entries:
                    self.check_time()
                    self.entries += 1
                    if self.entries > MAX_ENTRIES:
                        self.limited = True
                        return
                    if not nested and entry.is_dir(follow_symlinks=False):
                        yield from self.candidates(Path(entry.path) / "subagents", True)
                    elif entry.name.endswith(".jsonl"):
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except OSError:
                            self.unreadable += 1
                            continue
                        if not stat.S_ISREG(info.st_mode):
                            self.unreadable += 1
                        elif info.st_mtime >= self.since.timestamp():
                            yield info.st_mtime, entry.path
        except TimeoutError:
            raise
        except FileNotFoundError:
            pass
        except OSError:
            self.unreadable += 1

    def read(self, path):
        pending = {}
        self.session = path
        counted = skipping = False
        try:
            with open(path, "rb") as stream:
                while True:
                    self.check_time()
                    line = stream.readline(min(MAX_LINE, MAX_BYTES - self.bytes) + 1)
                    if not line:
                        break
                    self.bytes += len(line)
                    if self.bytes > MAX_BYTES:
                        raise TimeoutError
                    if skipping or len(line) > MAX_LINE:
                        if not skipping:
                            self.oversized += 1
                        skipping = not line.endswith(b"\n")
                        continue
                    try:
                        row = json.loads(line.decode("utf-8"))
                        if self.event(row, pending) and not counted:
                            self.stats["files"] += 1
                            counted = True
                    except (ValueError, RecursionError):
                        self.broken += 1
        except TimeoutError:
            raise
        except OSError:
            self.unreadable += 1
            return
        # A line lost after the call may have held its result.
        self.stats["missing_results"] += sum(
            name in ("Task", "Agent") and lost == self.oversized + self.broken
            for name, _, _, lost, _ in pending.values()
        )

    def event(self, row, pending):
        """Process a message and say whether it belongs to this project and window."""
        if not isinstance(row, dict) or not isinstance(row.get("type"), str):
            raise ValueError
        if row.get("type") not in ("assistant", "user"):
            return False
        at = when(row.get("timestamp"))
        message = row.get("message")
        if at is None or not isinstance(message, dict):
            raise ValueError
        if not self.since <= at <= self.now:
            return False
        # Distinct project paths can have the same encoded directory name.
        cwd = row.get("cwd")
        if cwd is not None:
            if not isinstance(cwd, str):
                raise ValueError
            cwd = os.path.normpath(cwd)
            if cwd not in self.roots and not cwd.startswith(self.prefixes):
                return False
        content = message.get("content")
        if isinstance(content, str):
            return True
        if not isinstance(content, list):
            raise ValueError
        # Several malformed blocks can belong to the same JSONL line.
        broken = self.broken + 1
        for block in content:
            self.check_time()
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                self.broken = broken
                continue
            if block.get("type") == "tool_use" and row["type"] == "assistant":
                key, name = block.get("id"), block.get("name")
                if (
                    not isinstance(key, str)
                    or not key
                    or not isinstance(name, str)
                    or not name
                ):
                    self.broken = broken
                    continue
                pending[key] = (
                    name,
                    at,
                    waiting(name, block.get("input")),
                    self.oversized + self.broken,
                    name == "Bash" and runs_check(block.get("input")),
                )
            elif block.get("type") == "tool_result" and row["type"] == "user":
                key = block.get("tool_use_id")
                if not isinstance(key, str) or not key:
                    self.broken = broken
                elif key in pending:
                    session = row.get("sessionId")
                    self.result(
                        pending.pop(key),
                        at,
                        block,
                        row.get("toolUseResult"),
                        session
                        if isinstance(session, str) and session
                        else self.session,
                    )
        return True

    def result(self, call, end, block, detail, session):
        self.stats["calls"] += 1
        name, start, wait, _, check = call
        label = TOOLS.get(name, "other")
        elapsed = (end - start).total_seconds()
        if elapsed >= 0:
            self.slowest = sorted([*self.slowest, (elapsed, label)], reverse=True)[:3]
            if wait:
                self.stats["wait_calls"] += 1
                self.stats["wait_seconds"] += elapsed
        detail = detail if isinstance(detail, dict) else {}
        status = detail.get("status")
        failed = block.get("is_error") is True
        if (
            name == "TaskStop"
            and not failed
            and detail.get("task_type") == "local_agent"
        ):
            self.stats["stopped_agents"] += 1
        interrupted = detail.get("interrupted") is True or status in (
            "stopped",
            "interrupted",
            "killed",
            "cancelled",
            "canceled",
        )
        content = block.get("content")
        if failed or interrupted:
            text = error_text(content).strip()
            cause = classify(text, check, interrupted)
            self.stats["failed"] += 1
            self.failures.add(cause, label, session)
            if cause == "hook":
                self.stats["hook_blocks"] += 1
                return
        if interrupted and label == "agent":
            self.stats["stopped_agents"] += 1
            return
        if not failed:
            if (
                label == "agent"
                and status != "async_launched"
                and not has_result(detail.get("content", content))
            ):
                self.stats["missing_results"] += 1
            return
        lower = text.lower()
        if label == "agent" and any(
            word in lower for word in ("interrupt", "stopped", "killed", "cancel")
        ):
            self.stats["stopped_agents"] += 1
        elif label == "agent" and (
            not text or "no result" in lower or "without a result" in lower
        ):
            self.stats["missing_results"] += 1
        elif text:
            # Compare exact errors across files without keeping messages or
            # exporting even a fingerprint of a private tool name or error.
            self.errors[label, hash((name, text))] += 1

    def scan(self, project):
        notes = self.stats["notes"]
        if os.environ.get("PIPELINEKIT_GARDEN_SESSIONS") == "0":
            notes.append("session history disabled")
            return self.stats
        try:
            files = []
            for folder in self.folders(project):
                files.extend(self.candidates(folder))
                if self.limited:
                    break
            for index, (_, path) in enumerate(sorted(files, reverse=True)):
                self.check_time()
                if index >= MAX_FILES:
                    self.limited = True
                    break
                self.read(path)
        except TimeoutError:
            self.limited = True
        if self.limited:
            notes.append("session scan limit reached, files or parts of files left out")
        if self.oversized:
            notes.append(plural(self.oversized, "oversized line") + " left out")
        if self.unreadable:
            notes.append(
                plural(
                    self.unreadable,
                    "unreadable file or folder",
                    "unreadable files or folders",
                )
            )
        if self.broken:
            notes.append(plural(self.broken, "broken line"))
        if not self.stats["files"] and not notes:
            notes.append(f"no session transcripts in the last {DAYS} days")
        self.stats["causes"] = self.failures.summary(self.stats["calls"])
        self.stats["slowest"] = [
            {"tool": label, "seconds": seconds} for seconds, label in self.slowest
        ]
        self.stats["repeated_errors"] = [
            {"tool": label, "count": n}
            for (label, _), n in self.errors.most_common(3)
            if n > 1
        ]
        self.stats["wait_seconds"] = round(self.stats["wait_seconds"], 3)
        return self.stats


def scan_sessions(project, now):
    return History(now).scan(project)
