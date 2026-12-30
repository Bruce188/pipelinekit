"""Whether an edited settings.json entry still runs the kit's hook script.

Part of the self-check (check.py). An entry that differs from the one the
installer wrote is read the way Claude Code starts it: with "args" as one
program and its arguments, without as a line `sh` reads. It counts only when
that surely starts the kit's script with the kit's arguments: directly or
through python3, env, exec, command, nohup or `bash -c`, after NAME=value or a
`cd` to a full path. Anything this cannot read (a condition, another program, a
variable set on the way) counts as not running it, so a guard that may be off
stays a problem. Only fixed platform checks run, never the hook. Stdlib only.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
from typing import NamedTuple

PYTHON = re.compile(r"python(3(\.\d+)?)?")
# NAME=value before a program. Not HOME and PATH: a command after it would find
# another ~ and other programs than the ones looked up here.
ASSIGN = re.compile(r"(?!(?:HOME|PATH)=)[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)
VARIABLE = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})")
OPERATOR = re.compile(r"&&|\|\||;;|>>|>&|>\||<&|<>|<<|[;&|<>()\n]")
# Options of python3 that still run the script after them. Not -I and -P: the
# hooks load modules from their own folder, which both leave out.
PYTHON_FLAGS = re.compile(r"-[bBdEOqsSuv]+|-[WX].+")
SHELL_COMMAND = re.compile(r"-[elux]*c")
# Programs that start another one, next to python3.
WRAPPERS = ("timeout", "nice", "nohup", "time", "env", "bash", "sh")
MAX_COMMAND = 4096  # characters; a longer command is not read
MAX_DEPTH = 5  # programs that start another: env, exec, bash -c
# Stands for what only the shell can fill in; no path and no argument holds it.
UNKNOWN = "\0"


def lookup(match: re.Match, quoted: bool) -> str:
    """A variable's value; UNKNOWN when the shell would split or match it."""
    name = match[1] or match[2]
    value = os.path.expanduser("~") if name == "HOME" else os.environ.get(name, "")
    return value if quoted or not re.search(r"[\s*?\[]", value) else UNKNOWN


def tokens(line: str) -> list[tuple[str, str]] | None:
    """(kind, text) of each word and operator, filled in as `sh` does it.

    None for a line with an open quote.
    """
    out: list[tuple[str, str]] = []
    word: str | None = None
    quote, i = "", 0
    while i < len(line):
        ch, rest = line[i], line[i:]
        if quote == "'":
            if ch == "'":
                quote = ""
            else:
                word = (word or "") + ch
        elif ch == "\\" and (not quote or rest[1:2] in ("$", "`", '"', "\\", "\n")):
            if rest[1:2] != "\n":
                word = (word or "") + rest[1:2]
            i += 1
        elif ch in ("$", "`"):
            found = VARIABLE.match(rest)
            word = (word or "") + (lookup(found, bool(quote)) if found else UNKNOWN)
            i += len(found[0]) - 1 if found else 0
        elif ch == '"' or (ch == "'" and not quote):
            quote = "" if quote else ch
            word = word or ""
        elif quote:
            word = (word or "") + ch
        elif ch in " \t" or OPERATOR.match(rest):
            found = OPERATOR.match(rest)
            # the 2 of 2>file belongs to the operator
            number = found and ch in "<>" and (word or "").isdigit()
            if word is not None and not number:
                out.append(("word", word))
            word = None
            if found:
                out.append(("op", found[0]))
                i += len(found[0]) - 1
        elif ch == "#" and word is None:  # a comment ends with the line
            i += len(rest.split("\n", 1)[0]) - 1
        elif ch == "~" and word is None:
            home = re.match(r"~(?=[/\s;&|<>()]|$)", rest)
            word = os.path.expanduser("~") if home else UNKNOWN
        else:
            word = (word or "") + (UNKNOWN if ch in "*?[" else ch)
        i += 1
    if quote:
        return None
    return out + ([("word", word)] if word is not None else [])


def commands(line: str) -> list[tuple[list[str], bool, str]]:
    """(words, has a redirection, the operator after it) of each command."""
    out: list[tuple[list[str], bool, str]] = []
    words: list[str] = []
    moved = target = False
    for kind, text in [*(tokens(line) or []), ("op", "")]:
        if target and kind != "word":
            return []  # missing redirection target
        if kind == "word":
            if not target:
                words.append(text)
            target = False
        elif text[:1] in ("<", ">") and text:
            moved = target = True
        else:
            if words or moved or text not in ("", "\n"):
                out.append((words, moved, text))
            words, moved, target = [], False, False
    return out


class Started(NamedTuple):
    """What a command starts."""

    script: str
    args: list[str]
    folder: str = ""  # the one a `cd` or `env -C` went to
    assignments: tuple[str, ...] = ()
    limit: float = float("inf")
    reason: str = ""
    blocked: bool = False
    around: bool = False  # a redirection or another command around it


def accessible(folder: str) -> bool:
    """A directory the hook process can enter without relying on its cwd."""
    return (
        UNKNOWN not in folder
        and os.path.isabs(folder)
        and os.path.isdir(folder)
        and os.access(folder, os.X_OK)
    )


def of_line(line: str, depth: int, shell: str = "sh") -> Started | None:
    """What a line for `sh` starts; None when this cannot tell."""
    if len(line) > MAX_COMMAND:
        return None
    group = re.fullmatch(r"[ \t]*\{[ \t]+(.+);[ \t]+\}[ \t]*", line)
    parts, folder = commands(line), ""
    blocked = False
    if len(parts) == 2 and parts[0] == ([], False, "(") and parts[1][2] == ")":
        words, moved, _ = parts[1]
        parts = [(words, moved, "")]
    if any(op in ("(", ")") for _, _, op in parts):
        return None
    if parts and parts[-1][2] in ("&&", "||", "|"):
        return None  # incomplete command
    if group:
        # Require literal reserved words and a real terminating semicolon.
        if len(parts) != 2 or parts[-1] != (["}"], False, "") or parts[0][2] != ";":
            return None
        parts = commands(group[1])
    for i, (words, moved, after) in enumerate(parts):
        if words == ["true"] and after == "&&" and not moved:
            continue
        go = words[:1] == ["cd"] and len(words) == 2 and not moved
        if (
            go
            and after in ("&&", ";", "\n")
            and os.path.isabs(words[1])
            and UNKNOWN not in words[1]
        ):
            if accessible(words[1]):
                folder = words[1]
            elif after == "&&":
                blocked = True
                folder = words[1]
            continue
        if words[:1] == ["time"] and (
            shell == "bash" or supports(["sh", "-c", "command -v time"])
        ):
            found = through("time", words[1:], depth)
        else:
            found = of_words(words, depth, in_shell=True)
        if found is None:
            return None
        more = moved or after not in ("", ";", "\n") or i + 1 < len(parts)
        return found._replace(
            blocked=blocked or found.blocked,
            folder=found.folder or folder,
            around=found.around or more,
        )
    return None


def of_words(words: list[str], depth: int, in_shell: bool) -> Started | None:
    """What a program and its arguments start; None when this cannot tell."""
    words = list(words)
    bindings = []
    while in_shell and words and ASSIGN.fullmatch(words[0]):
        bindings.append(words.pop(0))
    found = program(words, depth, in_shell)
    return found and found._replace(assignments=tuple(bindings) + found.assignments)


DURATION = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[smhd]?")
SIGNALS = {sig.name.removeprefix("SIG") for sig in signal.Signals}


def timeout_command(rest: list[str], depth: int) -> Started | None:
    """Carry the shortest nonzero deadline through nested wrappers."""
    while rest and rest[0].startswith("-"):
        flag, rest = rest[0], rest[1:]
        if flag == "--":
            break
        if flag in ("--foreground", "--preserve-status", "-v", "--verbose"):
            continue
        option = re.fullmatch(r"(-[ks]|--kill-after=?|--signal=?)(.*)", flag)
        if not option:
            return None
        key, value = option.groups()
        if key.startswith("--") and bool(value) != key.endswith("="):
            return None
        if not value and rest:
            value, rest = rest[0], rest[1:]
        if key.startswith(("-k", "--kill")):
            if not DURATION.fullmatch(value):
                return None
        elif value.upper().removeprefix("SIG") not in SIGNALS and not (
            re.fullmatch(r"[0-9]{1,2}", value) and int(value) < signal.NSIG
        ):
            return None
    if not rest or not DURATION.fullmatch(rest[0]):
        return None
    duration = rest[0]
    scale = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    seconds = float(duration.rstrip("smhd")) * scale.get(duration[-1], 1)
    found = of_words(rest[1:], depth + 1, in_shell=False)
    if found and seconds:
        return found._replace(limit=min(seconds, found.limit))
    return found


def wrapper(name: str, rest: list[str]) -> list[str]:
    if name == "nice":
        if (
            rest[:1] == ["-n"]
            and len(rest) > 1
            and re.fullmatch(r"[+-]?[0-9]+", rest[1])
        ):
            rest = rest[2:]
        elif rest and re.fullmatch(r"(?:--adjustment=|-n|-)[+-]?[0-9]+", rest[0]):
            rest = rest[1:]
    if name in ("time", "command") and rest[:1] == ["-p"]:
        rest = rest[1:]
    if rest[:1] == ["--"]:
        return rest[1:]
    return [] if rest and rest[0].startswith("-") else rest


def supports(argv: list[str]) -> bool:
    """Probe only fixed arguments, never a program path or command from settings."""
    try:
        subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=1,
            check=True,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def program(words: list[str], depth: int, in_shell: bool) -> Started | None:
    """What these words start; blocked when a wrapper is not installed here."""
    if not words or UNKNOWN in words[0] or depth > MAX_DEPTH:
        return None
    first, rest = words[0], words[1:]
    name = os.path.basename(first)
    if in_shell and first in ("exec", "command"):
        return of_words(wrapper(name, rest), depth + 1, in_shell=False)
    if name not in WRAPPERS and not PYTHON.fullmatch(name):
        # A name without a slash is looked up on PATH, where no kit hook is.
        return Started(first, rest) if "/" in first else None
    found = through(name, rest, depth)
    # macOS has no timeout. The entry is still read, so that the installer can
    # tell it is the kit's and replace it, but it starts nothing.
    if found and not shutil.which(first):
        return found._replace(blocked=True)
    if (
        found
        and name == "nice"
        and rest
        and rest[0].startswith("--adjustment=")
        and (
            shutil.which(first) != shutil.which("nice")
            or not supports(["nice", "--adjustment=5", "/usr/bin/true"])
        )
    ):
        return found._replace(reason="cannot verify nice --adjustment support")
    return found


def through(name: str, rest: list[str], depth: int) -> Started | None:
    """What a known wrapper with these arguments starts, installed or not."""
    if name == "timeout":
        return timeout_command(rest, depth)
    if name in ("nice", "nohup", "time"):
        return of_words(wrapper(name, rest), depth + 1, in_shell=False)
    if name == "env":
        return of_env(rest, depth)
    if name in ("bash", "sh"):
        if len(rest) > 1 and SHELL_COMMAND.fullmatch(rest[0]):
            return of_line(rest[1], depth + 1, name)
        return None  # a kit hook is a Python file
    while rest and rest[0].startswith("-"):
        if rest[0] == "--":
            rest = rest[1:]
            break
        if rest[0] in ("-W", "-X"):
            rest = rest[2:]
        elif PYTHON_FLAGS.fullmatch(rest[0]):
            rest = rest[1:]
        else:
            return None  # -c, -m, -V, -: not the script
    return Started(rest[0], rest[1:]) if rest else None


def of_env(rest: list[str], depth: int) -> Started | None:
    """What `env` with these arguments starts."""
    folder = ""
    bindings = []
    options = True
    while rest and ((options and rest[0].startswith("-")) or ASSIGN.fullmatch(rest[0])):
        if rest[0] == "--":
            options = False
            rest = rest[1:]
            continue
        if rest[0] == "-C" and len(rest) > 1:
            if folder or not os.path.isabs(rest[1]) or UNKNOWN in rest[1]:
                return None
            folder, rest = rest[1], rest[2:]
        elif rest[0] == "-u" and len(rest) > 1 and rest[1] not in ("HOME", "PATH"):
            bindings.append(rest[1] + "=")
            rest = rest[2:]
        elif rest[0] == "-S" and len(rest) > 1:
            try:
                rest = shlex.split(rest[1]) + rest[2:]
            except ValueError:
                return None
        elif ASSIGN.fullmatch(rest[0]):
            bindings.append(rest[0])
            rest = rest[1:]
        else:
            return None
    found = of_words(rest, depth + 1, in_shell=False)
    return found and found._replace(
        blocked=found.blocked or bool(folder and not accessible(folder)),
        folder=found.folder or folder,
        assignments=tuple(bindings) + found.assignments,
    )


def invalid_unicode(hook: dict) -> bool:
    """JSON permits lone surrogate escapes that cannot form a command."""
    args = hook.get("args")
    values = [hook.get("command"), *(args if isinstance(args, list) else [])]
    return any(isinstance(v, str) and re.search(r"[\ud800-\udfff]", v) for v in values)


def start(hook: dict) -> Started | None:
    command, given = hook.get("command"), hook.get("args")
    if not isinstance(command, str) or UNKNOWN in command or invalid_unicode(hook):
        return None
    if "args" in hook:
        if not isinstance(given, list) or not all(
            isinstance(a, str) and UNKNOWN not in a for a in given
        ):
            return None
        return of_words([command, *given], 0, in_shell=False)
    if hook.get("shell", "bash") == "bash":
        return of_line(command, 0)
    return None


SWITCHES = {
    "PIPELINEKIT_SESSION_CHECK": ("0", "the session-start check"),
    "PIPELINEKIT_OPEN_WORK": ("0", "the open work reminder"),
    "PIPELINEKIT_GARDEN": ("0", "the garden reminder"),
    "PIPELINEKIT_LOG": ("0", "event logging"),
    "PIPELINEKIT_ALLOW_SECRET": ("1", "secret scan enforcement"),
    "ALLOW_MAIN_PUSH": ("1", "direct push protection"),
    "ALLOW_PR_MERGE_PUSH": ("1", "merge push protection"),
}


def switched_off(hook: dict) -> list[str]:
    found = start(hook)
    if not found:
        return []
    name = os.path.basename(found.script)
    keys = [] if name == "post-edit-format.py" else ["PIPELINEKIT_LOG"]
    if name == "session-check.py":
        keys += [
            "PIPELINEKIT_SESSION_CHECK",
            "PIPELINEKIT_OPEN_WORK",
            "PIPELINEKIT_GARDEN",
        ]
    values = dict(item.split("=", 1) for item in found.assignments)
    return [k + "=0" for k in keys if values.get(k) == "0"]


class Invocation(NamedTuple):
    event: str
    matcher: object
    condition: object
    script: str
    args: tuple[str, ...]
    runs: bool
    around: bool
    limit: float
    reason: str


def invocation(
    hook: object, event: str = "", matcher: object = ""
) -> Invocation | None:
    """Resolve shell and argv forms without executing any part of the command."""
    if not isinstance(hook, dict):
        return None
    found = start(hook)
    if found is None:
        return None
    path = os.path.join(found.folder, found.script)
    if (
        UNKNOWN in path
        or not os.path.isabs(path)
        or any(UNKNOWN in a for a in found.args)
    ):
        return None
    reason = found.reason
    values = dict(item.split("=", 1) for item in found.assignments)
    for key in ("PYTHONHOME", "PYTHONINSPECT"):
        if values.get(key):
            reason = f"{key} can prevent the guard from running"
    return Invocation(
        event,
        matcher,
        hook.get("if"),
        os.path.normpath(path),
        tuple(found.args),
        not reason and not found.blocked and hook.get("type") == "command",
        found.around,
        found.limit,
        reason,
    )


def runs(hook: object, script: str, args: list[str]) -> str:
    """Match an invocation, flagging extra commands that can change its answer."""
    found = invocation(hook)
    if not found or not found.runs or found.args != tuple(args):
        return ""
    if os.path.realpath(found.script) != os.path.realpath(script):
        return ""
    return "around" if found.around else "runs"


def same_matcher(one: object, other: object) -> bool:
    """True for the same names, in any order: `Edit|Write` is `Write|Edit`."""
    if not isinstance(one, str) or not isinstance(other, str):
        return one == other
    return set(one.split("|")) == set(other.split("|"))


def kept_args(hook: object, script: str, args: list[str]) -> bool:
    """True for an entry whose command would run the script in a shell, but
    that has "args", so Claude Code looks for a program of that whole name."""
    if not isinstance(hook, dict) or "args" not in hook:
        return False
    line = {k: v for k, v in hook.items() if k != "args"}
    return runs(line, script, args) == "runs"
