"""Ordered failure rules. Only fixed labels and aggregate counts leave the scan."""

import re
from collections import Counter, defaultdict

from garden_common import plural

# Order is significant. In particular a test summary can quote any OS error.
RULES = {
    "hook": (
        "Blocked by a hook",
        "Document the permitted operation suggested by the hook.",
        r"pretooluse.{0,128}hook|(?:blocked|denied) by (?:a )?hook|hook (?:blocked|"
        r"denied)|<tool_use_error>blocked:|\[[\w-]+\.[\w.-]+\]\s*next:",
    ),
    "permission": (
        "Refused by permission mode or user",
        "Request approval or choose an operation the current mode permits.",
        r"requires approval|permission mode|user (?:denied|refused|rejected|"
        r"doesn't want to proceed)|permission to use .{1,100} (?:was |has been "
        r")?denied|not allowed to use",
    ),
    "cut-off": (
        "Call cut off",
        "Check partial results and split long work into resumable steps.",
        r"^cancelled\b|^canceled\b|session ended|command was cut off|"
        r"(?:call|request|tool use|operation|agent) (?:was "
        r")?(?:interrupt|cancel|stopped|killed)|cancelled by user|canceled by user",
    ),
    "check": (
        "Test or check failed",
        None,
        r"\b[1-9]\d* failed\b|failed \S{1,300}::|tests? failed|failures?=\d|found "
        r"[1-9]\d* errors?\b|would reformat:|\b[1-9]\d* problems? \(\d+ errors?|"
        r"assertionerror|test suite failed",
    ),
    "program": (
        "Program missing",
        "Install the missing program and check the session's PATH.",
        r"command not found|exit code 127\b|not recognized as (?:the name of a "
        r"cmdlet|an internal or external command)|executable file not found|no "
        r"module named",
    ),
    "shell": (
        "Wrong shell syntax",
        "Use the project's shell or run Linux commands inside Linux.",
        r"parsererror|syntax error (?:near unexpected token|unexpected|at line)|"
        r"bad substitution|unexpected eof while looking",
    ),
    "large": (
        "File too large to read",
        "Read large files in parts using offsets and limits.",
        r"exceeds (?:the )?maximum allowed tokens|file (?:is )?too large|file size "
        r".{0,80}exceeds",
    ),
    "unread": (
        "File changed or not read before edit",
        "Read the current file immediately before editing it.",
        r"file has not been read|file has been modified|file (?:has )?changed "
        r"since|read the file (?:first|before)",
    ),
    "edit": (
        "Edit text not found",
        "Copy a unique passage with surrounding context from the current file.",
        r"string to replace not found|found \d+ matches of the string to replace|"
        r"old_string .{0,40}not found",
    ),
    "timeout": (
        "Time limit",
        "Split the slow step or set a realistic timeout.",
        r"timed out|(?<![\w./-])timeout(?:error|expired|exception)?(?![\w/-]|\.\w)|"
        r"time limit|deadline exceeded|exit code 124\b",
    ),
    "network": (
        "Network or GitHub",
        "Check connectivity, GitHub sign-in and rate limits before retrying.",
        r"(?<![\w./'\"-])github\b(?!['\"/]|\.\w)|(?://|\s)github\.com|"
        r"api\.github\.com|graphql:|gh: |http [45]\d\d|"
        r"could not resolve|connection (?:reset|refused|failed)|"
        r"network (?:error|is unreachable)|rate limit|econnreset|"
        r"enotfound",
    ),
    "git": (
        "Git state",
        "Check the branch and working tree and resolve outstanding conflicts.",
        r"not a git repository|pathspec|non-fast-forward|merge conflict|unmerged "
        r"files|would be overwritten|index\.lock|bad revision|unknown revision|"
        r"nothing to commit|detached head",
    ),
    "path": (
        "Path missing",
        "Name the working folder and file locations in the project instructions.",
        r"no such file or directory|file (?:not found|does not exist)|cannot find "
        r"(?:the )?path|enoent|not a directory|path .{0,80}does not exist",
    ),
    "access": (
        "Access refused",
        "Check file ownership and use a location with the required access.",
        r"permission denied|access (?:is )?denied|operation not permitted|"
        r"read-only file system|eacces|eperm",
    ),
    "input": (
        "Wrong tool input",
        "Check required parameters and types against the tool schema.",
        r"inputvalidationerror|invalid (?:tool )?(?:input|parameter|argument)|"
        r"required parameter|missing required|validation error|unexpected parameter",
    ),
    "unknown": (
        "Unknown",
        "Inspect a failure locally before retrying the operation.",
        r"",
    ),
}
PATTERNS = {key: re.compile(rule[2]) for key, rule in RULES.items()}
CHECK_COMMAND = re.compile(
    r"^\s*(?:(?:uv run|python3? -m|npx)\s+)*(?:pytest|unittest|ruff|eslint|mypy|flake8|"
    r"(?:npm|pnpm|yarn) (?:run )?(?:test|lint)|(?:go|cargo|dotnet|make) test)\b"
)


def runs_check(args):
    command = args.get("command") if isinstance(args, dict) else None
    return isinstance(command, str) and bool(CHECK_COMMAND.match(command))


def classify(text, check=False, interrupted=False):
    # Bound matching work even for megabyte diagnostics, keeping suite summaries.
    sample = (text[:4096] + "\n" + text[-4096:] if len(text) > 8192 else text).lower()
    for key, pattern in PATTERNS.items():
        if key == "cut-off" and interrupted:
            return key
        if key == "unknown" and check:
            return "check"
        if pattern.search(sample):
            return key


class Failures:
    def __init__(self):
        self.tools = defaultdict(Counter)
        self.sessions = defaultdict(set)

    def add(self, cause, tool, session):
        self.tools[cause][tool] += 1
        self.sessions[cause].add(session)

    def summary(self, calls):
        return {
            key: {
                "count": sum(tools.values()),
                "tool": tools.most_common(1)[0][0],
                "sessions": len(self.sessions[key]),
                "per_1000": round(sum(tools.values()) * 1000 / calls, 2),
            }
            for key, tools in self.tools.items()
        }


def compare(s, saved):
    if not s["calls"] or not isinstance(saved, dict):
        return
    total = saved.get("calls")
    counts = saved.get("counts")
    if type(total) is not int or total <= 0 or not isinstance(counts, dict):
        return
    for key in RULES:
        old = counts.get(key, 0)
        if type(old) is not int or not 0 <= old <= total:
            continue
        if old or key in s["causes"]:
            row = s["causes"].setdefault(
                key, {"count": 0, "tool": None, "sessions": 0, "per_1000": 0}
            )
            diff = row["count"] * total - old * s["calls"]
            row["previous_per_1000"] = round(old * 1000 / total, 2)
            row["trend"] = "up" if diff > 0 else "down" if diff < 0 else "unchanged"


def evidence(row):
    tool = f", most often {row['tool']}" if row["tool"] else ""
    trend = ""
    if "trend" in row:
        trend = f" ({row['trend']} from {row['previous_per_1000']:g})"
    return (
        f"{row['count']} in {plural(row['sessions'], 'session')}{tool}, "
        f"{row['per_1000']:g} per 1,000 calls{trend}"
    )
