"""Finds the command text that a command runs, for bash-guard.py: the text of
`bash -c`, `eval`, `su -c`, `script -c`, `find -exec` and `parallel`, and what
git runs itself for `git rebase --exec`, `git bisect run` and `git submodule
foreach`. shellwords.py, in the same directory, does the reading. Stdlib only.
"""

from __future__ import annotations

import itertools
import os
import shlex
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from shellwords import (  # noqa: E402
    SHELLS,
    SU,
    Command,
    ParseError,
    expand,
    name_of,
    pick,
    pipelines,
    rejoin,
)

SU_VALUE = "command session-command user group supp-group shell whitelist-environment"
SU_LONG = SU_VALUE.split() + ["login", "preserve-environment", "pty", "fast"]


def su_command(argv: list[str]) -> str | None:
    """The command su or runuser runs, or None for a login shell."""
    pos: list[str] = []
    user, i = False, 1
    while i < len(argv):
        w = argv[i]
        i += 1
        if w == "--":
            pos += argv[i:]
            break
        if w.startswith("--"):
            key, eq, val = w[2:].partition("=")
            key = pick(key, SU_LONG)
            if key in SU_VALUE.split() and not eq and i < len(argv):
                val, i = argv[i], i + 1
            if key in ("command", "session-command"):
                return val
            user = user or key == "user"
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 2):
                if ch in "cgGswu":
                    val = w[k:]
                    if not val and i < len(argv):
                        val, i = argv[i], i + 1
                    if ch == "c":
                        return val
                    user = user or ch == "u"
                    break
        else:
            pos.append(w)
    return shlex.join(pos) if name_of(argv) == "runuser" and user and pos else None


# The options of script that take a value, by long name, and their letter.
SCRIPT_ARGS = {
    "command": "c",
    "echo": "E",
    "log-in": "I",
    "log-out": "O",
    "log-io": "B",
    "log-timing": "T",
    "logging-format": "m",
    "output-limit": "o",
}
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}


def script_command(args: list[str]) -> str | None:
    """The text script -c runs, or None. script takes its options anywhere."""
    i = 0
    while i < len(args):
        w = args[i]
        i += 1
        if w == "--":
            break
        if w.startswith("--"):
            key, eq, val = w[2:].partition("=")
            ch = SCRIPT_ARGS.get(pick(key, list(SCRIPT_ARGS)), "")
            if ch and not eq:
                val, i = (args[i] if i < len(args) else ""), i + 1
            if ch == "c":
                return val
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 2):
                if ch == "t":  # -t[file]: the rest is its file
                    break
                if ch in SCRIPT_ARGS.values():
                    val = w[k:]
                    if not val:
                        val, i = (args[i] if i < len(args) else ""), i + 1
                    if ch == "c":
                        return val
                    break
    return None


def find_commands(args: list[str]) -> list[list[str]]:
    """The commands of find's -exec, -execdir, -ok and -okdir."""
    out: list[list[str]] = []
    cur: list[str] | None = None
    for w in args:
        if cur is None:
            cur = [] if w in FIND_EXEC else None
        elif w in (";", "+"):
            out.append(cur)
            cur = None
        else:
            cur.append(w)
    return [c for c in out + [cur or []] if c]


# The options of GNU parallel that take a value in the next word.
PARALLEL_SHORT = "aCdEIjJLnNPsSU"
PARALLEL_LONG = (
    "arg-file arg-file-sep arg-sep basefile bf block block-size colsep delay "
    "delimiter env group-by halt halt-on-error header jobs joblog limit load "
    "max-args max-chars max-lines max-procs max-replace-args memfree memsuspend "
    "nice procs profile recend recstart results retries return rpl shard "
    "sshdelay sshlogin sshloginfile slf tagstring tempdir timeout tmpdir "
    "transferfile trc trim wd workdir"
)


def parallel_commands(args: list[str]) -> list[str]:
    """What GNU parallel may run, each text in a shell. Its options are many,
    so each word that is not an option, up to the first :::, is taken as a
    possible start of the command. Without a command, the arguments after :::
    are the commands."""
    end = next((k for k, w in enumerate(args) if w.startswith(":::")), len(args))
    start = 0
    while start < end and args[start][:1] == "-":
        w = args[start]
        start += 1
        if w == "--":
            break
        if w.startswith("--"):
            takes = w[2:] in PARALLEL_LONG.split()
        else:
            at = next((k for k, ch in enumerate(w) if ch in PARALLEL_SHORT), 0)
            takes = 0 < at == len(w) - 1
        start += takes
    if start >= end:
        sources: list[list[str]] = []
        for w in args[end:]:
            if w.startswith(":::"):
                sources += [[]] if w in (":::", ":::+") else []  # :::: names files
                names = w not in (":::", ":::+")
            elif not names:
                sources[-1].append(w)
        every = itertools.product(*sources) if sources else ()
        return [" ".join(words) for words in itertools.islice(every, 256)]
    return [" ".join(args[k:end]) for k in range(end) if not args[k].startswith("-")]


def inner_command(argv: list[str]) -> str | None:
    """The command text that eval, su, script -c, find -exec, parallel or a
    shell's -c runs, or None."""
    name = name_of(argv)
    if name == "eval":
        return " ".join(argv[2:] if argv[1:2] == ["--"] else argv[1:])
    if name in SU:
        return su_command(argv)
    if name == "script":
        return script_command(argv[1:])
    if name == "find":
        return "\n".join(rejoin(c) for c in find_commands(argv[1:])) or None
    if name == "parallel":
        return "\n".join(parallel_commands(argv[1:])) or None
    if name not in SHELLS:
        return None
    run = keyword = False
    word = None
    i = 1
    while i < len(argv):
        w = argv[i]
        i += 1
        if w in ("-", "--"):
            word = argv[i] if i < len(argv) else None
            break
        if w.startswith("--"):
            key, eq, val = w.partition("=")
            if key == "--command" and name == "fish":
                return val if eq else (argv[i] if i < len(argv) else None)
            i += key in ("--rcfile", "--init-file") and not eq
        elif w[:1] in "-+" and len(w) > 1:
            for ch in w[1:]:
                run = run or ch == "c"
                keyword = keyword or (ch == "k" and w[0] == "-")
                if ch in "oO":
                    keyword = keyword or argv[i : i + 1] == ["keyword"]
                    i += 1
        else:
            word = w
            break
    return ("set -k\n" if keyword else "") + word if run and word else None


def runs(argv: list[str], names: set[str], cwd: str, depth: int = 0) -> bool:
    """Whether argv runs one of `names`, itself or in the text a shell, eval
    or su runs."""
    if name_of(argv) in names:
        return True
    inner = inner_command(argv)
    if inner is None or depth > 4:
        return False
    try:
        pipes = pipelines(inner)
    except ParseError:
        return False
    return any(
        runs(Command(expand(s, cwd)).argv, names, cwd, depth + 1)
        for p in pipes
        for s in p
    )


def rebase_execs(args: list[str]) -> list[str]:
    """The commands git rebase -x/--exec runs."""
    out: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if a.startswith("--"):
            key, eq, val = a[2:].partition("=")
            is_exec = len(key) > 1 and "exec".startswith(key)
            if not eq and (is_exec or key in ("onto", "strategy", "strategy-option")):
                val, i = (args[i] if i < len(args) else ""), i + 1
            if is_exec:
                out.append(val)
        elif a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:], 2):
                if ch == "S":  # -S[keyid]: the rest is its key id
                    break
                if ch in "sXCx":
                    val = a[k:]
                    if not val:
                        val, i = (args[i] if i < len(args) else ""), i + 1
                    if ch == "x":
                        out.append(val)
                    break
    return out


def run_by_git(sub: str, args: list[str]) -> list[str]:
    """The commands that git rebase --exec, git bisect run and git submodule
    foreach run."""
    if sub == "rebase":
        return rebase_execs(args)
    if sub == "bisect":
        args = [a for k, a in enumerate(args) if (k, a) != (1, "--")]
        return [rejoin(args[1:])] if args[:1] == ["run"] else []
    words = [k for k, a in enumerate(args) if a[:1] != "-"]
    if not words or args[words[0]] != "foreach":
        return []
    args = args[words[0] + 1 :]
    while args and args[0][:1] == "-":
        args = args[1:]
    # The first word is shell text; the others are its arguments.
    return [f"{args[0]} {rejoin(args[1:])}"] if args else []
