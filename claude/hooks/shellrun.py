"""Finds the command text that a command runs, for bash-guard.py: the text of
`bash -c`, `eval`, `trap`, `su -c`, `script -c`, `find -exec` and `parallel`,
the code the line writes to the stdin of a shell, what an alias stands for,
and what git runs itself for `git rebase --exec`, `git bisect run`, `git
submodule foreach`, `git difftool --extcmd` and the variables in GIT_RUNS. It
also reads the arguments of `git add` and `git update-index`, and writes text
and paths for the messages.

Text in which a runner puts arguments at run time comes back as a Filled, so
that the words it makes count as run-time arguments. shellwords.py, in the
same directory, does the reading. Stdlib only.
"""

from __future__ import annotations

import itertools
import os
import re
import shlex
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from shellwords import (  # noqa: E402
    ADD_LONG,
    ADDED,
    ASSIGN,
    BRACES,
    CONFIG_LONG,
    CONFIG_MODES,
    CONFIG_SHORT,
    CONFIG_VALUE,
    INTERP,
    NAME_OPTION,
    SETTERS,
    SHELLS,
    SU,
    Command,
    Filled,
    ParseError,
    Quoted,
    closing,
    expand,
    fill,
    joined,
    name_of,
    names_set,
    pick,
    pipelines,
    reads_stdin_code,
    rejoin,
    runtime,
    shown_by,
    var_name,
)

CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def shown(text: str) -> str:
    """`text` on one printable line."""
    return CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def as_word(path: str) -> str:
    """`path` as one word of a bash command, on one line."""
    if not CONTROL.search(path):
        return shlex.quote(path)
    return "$'" + shown(path.replace("\\", "\\\\").replace("'", "\\'")) + "'"


SU_VALUE = "command session-command user group supp-group shell whitelist-environment"
SU_LONG = SU_VALUE.split() + ["login", "preserve-environment", "pty", "fast"]


def su_command(argv: list[str]) -> str | None:
    """The command su or runuser runs, or None for a login shell."""
    pos: list[str] = []
    command = None
    shell = "sh"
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
                command = val
            if key == "shell":
                shell = val
            user = user or key == "user"
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 2):
                if ch in "cgGswu":
                    val = w[k:]
                    if not val and i < len(argv):
                        val, i = argv[i], i + 1
                    if ch == "c":
                        command = val
                    if ch == "s":
                        shell = val
                    user = user or ch == "u"
                    break
        else:
            pos.append(w)
    if user and name_of(argv) == "runuser":
        return rejoin(pos) if pos else None
    if command is not None:
        return command
    # After the login name, su passes the remaining operands to the shell.
    return shell_code([shell, *pos[2 if pos[:1] == ["-"] else 1 :]], "")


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
    command = None
    file_end = 0
    i = 0
    while i < len(args):
        w = args[i]
        i += 1
        if w == "--":
            if command is not None:
                return command
            if len(args) == i + 1:
                return args[i]
            # util-linux puts the command after --, BSD may put the log first.
            choices = [rejoin(args[i:])]
            if not file_end and i + 1 < len(args):
                choices.append(rejoin(args[i + 1 :]))
            return joined(choices, "\n") or None
        if w.startswith("--"):
            key, eq, val = w[2:].partition("=")
            ch = SCRIPT_ARGS.get(pick(key, list(SCRIPT_ARGS)), "")
            if ch and not eq:
                val, i = (args[i] if i < len(args) else ""), i + 1
            if ch == "c":
                command = val
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 2):
                if ch == "t":  # -t[file] on Linux, -t seconds on BSD
                    if k == len(w) and i < len(args) and args[i].isdigit():
                        i += 1
                    break
                if ch in SCRIPT_ARGS.values():
                    val = w[k:]
                    if not val:
                        val, i = (args[i] if i < len(args) else ""), i + 1
                    if ch == "c":
                        command = val
                    break
        elif not file_end:
            file_end = i
    # BSD script takes a filename followed by the command and its argv.
    if command is None and file_end:
        return rejoin(args[file_end:]) or None
    return command


def find_commands(args: list[str]) -> list[list[str]]:
    """The commands of find's -exec, -execdir, -ok and -okdir. A {} is known
    only at run time, and one before a + stands for more than one name."""
    out: list[list[str]] = []
    cur: list[str] | None = None
    for w in args:
        if cur is None:
            cur = [] if w in FIND_EXEC else None
        elif w in (";", "+"):
            out.append(cur + [ADDED] * (w == "+" and cur[-1:] == ["{}"]))
            cur = None
        else:
            cur.append(fill(w, BRACES))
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
# What it replaces with an argument: {}, {.}, {/}, {//}, {/.}, {#}, {%}, {1}...
PARALLEL_FILL = r"\{(?:\d*(?:\.|/\.|//?)?|[#%]|=.*?=)\}"


def parallel_commands(args: list[str], fed: str) -> list[str]:
    """What GNU parallel may run, each text in a shell. Its options are many,
    so each word that is not an option, up to the first :::, is taken as a
    possible start of the command. Without a command, the arguments after :::
    or the lines on stdin are the commands."""
    end = next((k for k, w in enumerate(args) if w.startswith(":::")), len(args))
    start, sure, adds, repl = 0, True, True, PARALLEL_FILL
    while start < end and args[start][:1] == "-":
        w = args[start]
        start += 1
        if w == "--":
            break
        if w.startswith("--"):
            takes = bool(pick(w, PARALLEL_LONG.split()))
            sure = sure and (takes or "=" in w)
            adds = adds and w not in ("--pipe", "--spreadstdin", "--pipe-part")
        else:
            at = next((k for k, ch in enumerate(w) if ch in PARALLEL_SHORT), 0)
            takes = 0 < at == len(w) - 1
            val = args[start] if takes and start < end else w[at + 1 :]
            if at and w[at] == "I" and val:
                repl += "|" + re.escape(val)
            adds = adds and not (at and w[at] in "nN" and val == "0")
        start += takes
    if start >= end:
        if end == len(args):
            return [fed] if fed else []
        sources: list[list[str]] = []
        for w in args[end:]:
            if w.startswith(":::"):
                sources += [[]] if w in (":::", ":::+") else []  # :::: names files
                names = w not in (":::", ":::+")
            elif not names:
                sources[-1].append(w)
        every = itertools.product(*sources) if sources else ()
        return [joined(words) for words in itertools.islice(every, 256)]
    words = [fill(w, repl) for w in args[:end]]
    adds = adds and not any(re.search(repl, a) for a in args[start:end])
    out = []
    for k in range(end):
        if k != start and (words[k][:1] == "-" or re.match(repl, words[k])):
            continue
        more = [ADDED] if adds and (k == start or not sure) else []
        out.append(joined(words[k:] + more))
    return out


STDIN_FILE = re.compile(r"/dev/stdin|/dev/fd/\d+|/proc/self/fd/\d+")


def code_file(path: str, fed: str) -> str | None:
    """The code in a file that a shell or `source` reads, when the line itself
    writes it: stdin by name, or <(echo ...)."""
    if STDIN_FILE.fullmatch(path):
        return fed or None
    if path.startswith("<(") and runtime(path) == 0:
        return shown_by(path[2:-1]) or None
    return None


def fish_code(args: list[str], fed: str) -> str | None:
    """Fish runs every init-command and every command, including attached ones."""
    commands = []
    run = False
    i = 0
    while i < len(args):
        w = args[i]
        i += 1
        if w == "--":
            break
        if not w.startswith("-"):
            i -= 1
            break
        if w.startswith("--"):
            key, eq, val = w.partition("=")
            opt = pick(
                key,
                [
                    "command",
                    "init-command",
                    "debug",
                    "debug-output",
                    "features",
                    "profile",
                    "profile-startup",
                ],
            )
            takes = bool(opt and not eq)
        else:
            m = re.search("[cCdDfop]", w)
            if not m:
                continue
            opt, val = m[0], w[m.end() :]
            takes = not val
        if takes and i < len(args):
            val, i = args[i], i + 1
        if opt in ("command", "init-command", "c", "C"):
            commands.append(val)
            run = run or opt in ("command", "c")
    if not run:
        script = code_file(args[i], fed) if i < len(args) else fed
        if script:
            commands.append(script)
    return joined(commands, "\n") or None


def shell_code(argv: list[str], fed: str) -> str | None:
    """The code a shell runs: the text of -c, or what the line writes to its
    stdin when it names no script."""
    if name_of(argv) == "fish":
        return fish_code(argv[1:], fed)
    run = keyword = stdin = False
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
            i += key in ("--rcfile", "--init-file", "--emulate") and not eq
        elif w[:1] in "-+" and len(w) > 1:
            for k, ch in enumerate(w[1:], 2):
                run = run or ch == "c"
                stdin = stdin or ch == "s"
                keyword = keyword or (ch == "k" and w[0] == "-")
                if ch == "o" or (ch == "O" and name_of(argv) in ("bash", "rbash")):
                    if k < len(w) and name_of(argv) in ("zsh", "ksh"):
                        break
                    keyword = keyword or argv[i : i + 1] == ["keyword"]
                    i += 1
        else:
            word = w
            break
    if not run:
        word = fed if stdin or word is None else code_file(word, fed)
    return joined(["set -k", word], "\n") if word and keyword else word or None


def trap_command(args: list[str]) -> str | None:
    """The text trap runs on a signal, or None when it resets, ignores or
    lists signals. One word alone, or a number first, names signals."""
    if len(args) < 2 or args[0][:1] in ("", "-") or args[0].isdigit():
        return None
    return args[0]


def inner_command(argv: list[str]) -> str | None:
    """The command text that eval, trap, su, script -c, find -exec, parallel or a
    shell runs, or None. What the line writes to its stdin goes with it."""
    fed = getattr(argv, "fed", "")
    text = command_text(argv, fed)
    if text is None or not fed:
        return text
    out = Filled(text)
    out.repl, out.fed = getattr(text, "repl", ""), "" if text == fed else fed
    return out


def command_text(argv: list[str], fed: str) -> str | None:
    name = name_of(argv)
    args = argv[2:] if argv[1:2] == ["--"] else argv[1:]
    if name == "eval":
        return joined(args)
    if name == "trap":
        return trap_command(args)
    if name in ("source", "."):
        return code_file(args[0], fed) if args else None
    if name in SU or name == "script":  # without a command: a shell
        text = su_command(argv) if name in SU else script_command(argv[1:])
        return fed or None if text is None else text
    if name == "find":
        return joined([rejoin(c) for c in find_commands(argv[1:])], "\n") or None
    if name == "parallel":
        return joined(parallel_commands(argv[1:], fed), "\n") or None
    return shell_code(argv, fed) if name in SHELLS else None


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


def difftool_commands(args: list[str]) -> list[str]:
    """The commands git difftool -x/--extcmd runs. An option difftool does not
    know is one of git diff, with the rest of its word."""
    out: list[str] = []
    i = 0
    while i < len(args) and args[i] != "--":
        a = args[i]
        i += 1
        key, eq, val = a.partition("=")
        if a[:2] == "--":
            kind = next((k for k in ("extcmd", "tool") if k.startswith(key[2:])), "")
            takes = bool(kind) and not eq
        else:
            m = re.match(r"-[dgy]*([xt])", a)
            kind = {"x": "extcmd", "t": "tool"}[m[1]] if m else ""
            val = a[m.end() :] if m else ""
            takes = bool(kind) and not val
        if takes:
            val, i = (args[i] if i < len(args) else ""), i + 1
        if kind == "extcmd":
            out.append(val)
    return out


# The environment variables whose value git runs as a command.
GIT_RUNS = re.compile(
    r"(GIT_|GIT_SEQUENCE_)?EDITOR|VISUAL|(GIT_)?PAGER|GIT_EXTERNAL_DIFF"
    r"|GIT_SSH(_COMMAND)?|(GIT|SSH)_ASKPASS|GIT_PROXY_COMMAND"
)


def run_by_git(sub: str, args: list[str]) -> list[str]:
    """The commands that git rebase --exec, git bisect run, git submodule
    foreach and git difftool --extcmd run."""
    if sub == "rebase":
        return rebase_execs(args)
    if sub == "difftool":
        return difftool_commands(args)
    if sub == "bisect":
        args = [a for k, a in enumerate(args) if (k, a) != (1, "--")]
        return [rejoin(args[1:])] if args[:1] == ["run"] else []
    if sub != "submodule":
        return option_commands(sub, args)
    words = [k for k, a in enumerate(args) if a[:1] != "-"]
    if not words or args[words[0]] != "foreach":
        return []
    args = args[words[0] + 1 :]
    while args and args[0][:1] == "-":
        args = args[1:]
    # The first word is shell text; the others are its arguments.
    return [joined([args[0], rejoin(args[1:])])] if args else []


SHELL_ARGS = "<arguments>"


def with_args(
    text: str, argv: list[str], aliases: dict[str, str]
) -> list[list[list[str]]]:
    """The pipelines of the alias text `text`, called as `argv`: its arguments
    go behind the last command."""
    # A final blank makes the next argument eligible for alias expansion.
    i = 1
    while text.endswith((" ", "\t")) and i < len(argv) and argv[i] in aliases:
        if isinstance(argv[i], Quoted):
            break
        value = argv[i]
        seen = set()
        while first := re.match(r"[^ \t\n;&|()<>]+", value):
            key = first[0]
            if key in seen or key not in aliases:
                break
            seen.add(key)
            value = aliases[key] + value[first.end() :]
        text += value
        i += 1
    pipes = pipelines(joined([text, shlex.quote(SHELL_ARGS)]))
    for seg in (s for p in pipes for s in p if s[-1:] == [SHELL_ARGS]):
        seg[-1:] = argv[i:]
        seg.fed = seg.fed or getattr(argv, "fed", "")
    return pipes


def aliases_set(assigned: list[str], old: dict[str, str]) -> list[tuple[str, str]]:
    """The (name, text) of each shell alias that an assignment to an element
    of BASH_ALIASES sets; the name is "" when the line does not show it."""
    out = []
    for w in assigned:
        if var_name(w) == "BASH_ALIASES":
            end = ASSIGN.match(w).end()
            name = w[:end].partition("[")[2].rpartition("]")[0].strip("'\"")
            before = old.get(name, "") if w[end - 2] == "+" else ""
            out.append((name, before + w[end:]))
    return out


def keyword_mode(argv: list[str], on: bool) -> bool:
    """Whether `set -k` is on after `argv`, given whether it was before."""
    if name_of(argv) == "set":
        for k, a in enumerate(argv[1:], 2):
            if len(a) > 1 and a[0] in "-+":
                word = "o" in a and argv[k : k + 1] == ["keyword"]
                on = a[0] == "-" if "k" in a or word else on
    return on


# Long options of git update-index, "add" first.
UI_LONG = [
    "add",
    "again",
    "assume-unchanged",
    "cacheinfo",
    "chmod",
    "force-remove",
    "force-untracked-cache",
    "force-write-index",
    "fsmonitor",
    "fsmonitor-valid",
    "ignore-missing",
    "ignore-skip-worktree-entries",
    "ignore-submodules",
    "index-info",
    "index-version",
    "info-only",
    "no-assume-unchanged",
    "no-fsmonitor",
    "no-fsmonitor-valid",
    "no-ignore-skip-worktree-entries",
    "no-skip-worktree",
    "no-split-index",
    "no-untracked-cache",
    "really-refresh",
    "refresh",
    "remove",
    "replace",
    "skip-worktree",
    "split-index",
    "stdin",
    "test-untracked-cache",
    "unmerged",
    "unresolve",
    "untracked-cache",
    "verbose",
]
# After one of these, git update-index only sets a flag on (or drops) the
# paths that follow: their content is not staged.
UI_MARK = set(
    [
        "assume-unchanged",
        "no-assume-unchanged",
        "skip-worktree",
        "no-skip-worktree",
        "fsmonitor-valid",
        "no-fsmonitor-valid",
        "force-remove",
    ]
)


def add_words(args: list[str]) -> tuple[list[str], list[str]]:
    """The options, by their full names, and the pathspecs of git add."""
    flags: list[str] = []
    specs: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            return flags, specs + args[i:]
        if a.startswith("--"):
            key, eq, _ = a.partition("=")
            name = pick(key, ADD_LONG) or key[2:]
            i += name in ("chmod", "pathspec-from-file") and not eq
            flags.append(f"--{name}")
        else:
            (flags if a[:1] == "-" and len(a) > 1 else specs).append(a)
    return flags, specs


class IndexPaths:
    """What the arguments of git update-index name: the paths to stage, those
    of --cacheinfo (`named`, which are from the top), whether --add lets it
    stage new files, and the option that reads paths from stdin, if any."""

    def __init__(self, args: list[str]) -> None:
        self.paths: list[str] = []
        self.named: list[str] = []
        self.add = marked = False
        self.stdin = ""
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                self.paths += [] if marked else args[i + 1 :]
                break
            if a.startswith("--"):
                key, eq, val = a.partition("=")
                name = pick(key, UI_LONG)
                if name in ("stdin", "index-info"):
                    self.stdin = self.stdin or name
                self.add = self.add or name == "add"
                if name == "cacheinfo":
                    if not eq:
                        i += 1
                        val = args[i] if i < len(args) else ""
                    if "," in val:
                        self.named.append(val.split(",", 2)[-1])
                    else:  # MODE OBJECT PATH, or one word known at run time
                        self.named.append(args[i + 2] if i + 2 < len(args) else val)
                        i += 2
                elif name in ("chmod", "index-version") and not eq:
                    i += 1
                elif name in UI_MARK:
                    marked = True
            elif (a[:1] != "-" or a == "-") and not marked:
                self.paths.append(a)
            i += 1

    def unknown(self) -> str:
        """The first path to stage that is known only at run time, or ""."""
        paths = self.named + (self.paths if self.add else [])
        return next((p for p in paths if runtime(p) >= 0 or re.search("[$`]", p)), "")


STDIN_PATH = re.compile(r"^/(dev/stdin|dev/fd/\d+|proc/self/fd/\d+)$")


def info_only(argv: list[str]) -> bool:
    """Version or help only? The fetch group still counts `| bash --version`."""
    name = name_of(argv)
    info = {"--version", "--help"}
    if INTERP.match(name):
        info |= {"-V", "-h"} | ({"-v"} if name in ("node", "perl") else set())
    for a in argv[1:]:
        if a in info:
            return True
        if a in ("-c", "-e", "-m", "-E", "--eval", "-p", "-s", "--", "-"):
            return False
        if not a.startswith("-"):
            return False
    return False


def fed_code(argv: list[str]) -> bool:
    """Does the command run code it reads from stdin or /dev/fd/N?"""
    name = name_of(argv)
    if name in ("source", "."):
        return len(argv) < 2 or bool(STDIN_PATH.match(str(argv[1])))
    if (name in SHELLS or INTERP.match(name)) and any(
        STDIN_PATH.match(str(a)) for a in argv[1:]
    ):
        return True
    return reads_stdin_code(argv) and not info_only(argv)


def via_xargs(seg: list[str], argv: list[str]) -> bool:
    """Does xargs run it, giving it file names, not code?"""
    return any(os.path.basename(str(w)) == "xargs" for w in seg[: len(seg) - len(argv)])


def split_words(text: str) -> list[str]:
    """The words of a git alias."""
    try:
        return [fill(w, getattr(text, "repl", "")) for w in shlex.split(text)]
    except ValueError as exc:
        raise ParseError(f"could not parse the command ({exc})") from None


def written(words: list[str], git: list[str] | None) -> list[str]:
    """The texts of a segment that can end up in a file or name a variable:
    its words, unless it runs git (`git`: its argv), and what it reads from
    here-documents, unless that is git's own message (`git commit -F -`)."""
    if not git:
        return [*words.inputs, *words]
    return [] if {"commit", "tag", "merge", "notes"} & set(git) else [*words.inputs]


def env_split(text: str) -> list[str]:
    """GNU env -S quoting, escapes and unsplit variable substitutions."""
    from shellwords import ANSI_CHARS, Expands

    words = []
    word = quote = ""
    started = False
    at = -1
    i = 0
    while i <= len(text):
        c = text[i : i + 1]
        i += 1
        if not quote and not started and c == "#":
            break
        if c and c in "'\"" and quote in ("", c):
            quote = "" if quote else c
            started = True
            continue
        if c == "\\" and i < len(text) and (quote != "'" or text[i] in "'\\"):
            c = text[i]
            i += 1
            if c == "c":
                i = len(text) + 1
                c = ""
            elif c == "_":
                c = " " if quote else ""
            else:
                c = ANSI_CHARS.get(c, c)
        elif c == "$" and quote != "'" and text[i : i + 1] == "{":
            # Never read environment values into a refusal or the log.
            if at < 0:
                at = len(word)
        elif not quote and c.isspace():
            c = ""
        if c:
            word += c
            started = True
        elif started:
            if at >= 0:
                word = Expands(word)
                word.at = at
            words.append(fill(word, getattr(text, "repl", "")))
            word, started, at = "", False, -1
    if quote:
        raise ParseError("unclosed quote in env -S")
    return words


# An arithmetic assignment, as in (( HOME = 1 )) or let.
ARITH = re.compile(
    r"(?<![\w$])([A-Za-z_]\w*)(?=(?:\[[^]]*\])?\s*"
    r"(?:(?:[-+*/%&|^]|<<|>>)?=(?!=)|\+\+|--))|(?:\+\+|--)\s*([A-Za-z_]\w*)"
)
# The same with a name made at run time: (( $n = 1 )), let ${n}_PUSH=1.
MADE = r"(?:\$\w+\b|\$\{(?:[^{}]|\{[^{}]*\})*\}|\$\([^()]*\)|`[^`]*`)"
ARITH_MADE = re.compile(
    rf"(?<!\w)(\w*{MADE}(?:\w|{MADE})*)(?=(?:\[[^]]*\])?\s*"
    rf"(?:(?:[-+*/%&|^]|<<|>>)?=(?!=)|\+\+|--))|(?:\+\+|--)\s*(\w*{MADE})"
)
COMPARES = {"-eq", "-ne", "-lt", "-le", "-gt", "-ge"}
# ${HOME:=...} and ${HOME=...} set the variable when it is empty or unset.
DEFAULT_SET = re.compile(r"\$\{(\w+)(?:\[[^]]*\])?:?=")
# ${!n:=...} sets the variable that $n names.
DEFAULT_MADE = re.compile(r"\$\{!(\w+)(?:\[[^]]*\])?:?=")


def names_changed(words: list[str], cmd: Command, ctx: dict) -> list[str]:
    """Builtin targets, defaults and writes in arithmetic contexts, including
    expressions stored in variables earlier on this line."""
    argv = cmd.argv
    name = name_of(argv)
    out = names_set(argv) + list(cmd.sets)
    expressions = []
    integers = ctx.setdefault("integers", set())
    if name in ("declare", "local", "typeset"):
        for option in argv[1:]:
            if option[:1] not in ("-", "+") or option == "--":
                break
            if "i" in option:
                if option.startswith("-"):
                    integers.update(out)
                else:
                    integers.difference_update(out)
    if name in ("((", "let"):
        expressions.extend(argv[1:])
    if name == "[[":
        for i, op in enumerate(argv):
            if op in COMPARES:
                expressions.extend(argv[i - 1 : i + 2])
    targets = cmd.prefix.copy()
    if name in SETTERS or name in NAME_OPTION:
        targets += [w for w in argv[1:] if var_name(w) in out or w.startswith("-v")]
    if name == "[[":
        targets += [arg for i, arg in enumerate(argv) if argv[i - 1] == "-v"]
    for w in targets:
        if m := ASSIGN.match(w):
            value = w[m.end() :]
            if var_name(w) in integers:
                expressions.append(value)
            if value.startswith("("):
                expressions.extend(re.findall(r"(?:^|\s)\[([^]]*)\]\+?=", value[1:]))
        if sub := re.match(r"(?:-v)?\w+\[([^]]*)\]", w):
            expressions.append(sub[1])
    for w in words:
        if runtime(w) < 0:
            continue
        out.extend(m[1] for m in DEFAULT_SET.finditer(w))
        out.extend("$" + m[1] for m in DEFAULT_MADE.finditer(w))
        # Also evaluate here, before later commands can overwrite a reference.
        for expr in re.finditer(r"\$\(\((.*?)\)\)|\$\[([^]]*)\]", w, re.S):
            expressions.append(expr[1] or expr[2] or "")
        for m in re.finditer(
            r"\$\{[!#]?(?:\w+|[@*?#$!-])(\[[^]]*\])?(?::(?![-+=?])([^}]*))?", w
        ):
            expressions.extend(x for x in m.groups() if x)
    seen = set()
    while expressions:
        expr = expressions.pop()
        for sets in (ARITH, ARITH_MADE):
            out.extend(m[1] or m[2] for m in sets.finditer(expr))
        for ref in re.findall(r"\b[A-Za-z_]\w*", expr):
            if ref not in seen and ref in ctx["vars"]:
                seen.add(ref)
                expressions.append(ctx["vars"][ref])
    return out


def config_args(args: list[str]) -> tuple[str, set[str], list[str]]:
    mode = args[0] if args and args[0] in CONFIG_MODES else ""
    opts: set[str] = {mode} if mode else set()
    positional: list[str] = []
    i = 1 if mode else 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positional += args[i + 1 :]
            break
        if a.startswith("--"):
            key, eq, _ = a.partition("=")
            name = pick(key, CONFIG_LONG) or key[2:]
            opts.add(name)
            if name in CONFIG_VALUE and not eq:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:]):
                opts.add(CONFIG_SHORT.get(ch, ch))
                if ch == "f":
                    if j == len(a) - 2:
                        i += 1
                    break
        else:  # git reads no option after the first other word
            positional += args[i:]
            break
        i += 1
    return mode, opts, positional


# Git settings whose values are commands, including per-driver helpers.
CONFIG_COMMAND = re.compile(
    r"pager\..+|.+\.(?:editor|pager|askpass|.*command|gitproxy|fsmonitor|helper|"
    r"external|textconv|driver|cmd|program|difffilter|recentobjectshook|"
    r"uploadpack|receivepack|packobjectshook|update|process|clean|smudge)|"
    r"(?:browser|difftool|mergetool|man)\..+\.path"
)
PUSH_SETTING = re.compile(
    r"remote\..+\.(?:push|url|pushurl|mirror)|url\..+\.(?:push)?insteadof|"
    r"branch\..+\.pushremote|remote\.pushdefault|push\.default"
)


class Cases:
    """Track case headers and arms while read() consumes shell words.

    Pattern parentheses and pipes are data. Drop the pattern at its final
    parenthesis, keeping the substitutions already collected by read().
    """

    def __init__(self) -> None:
        self.stack: list[str] = []
        self.word = self.pattern = 0
        self.command = True
        self.name = False

    def boundary(self, out: list[str], cmd: str, i: int) -> bool:
        word = "".join(out[self.word :])
        c = cmd[i]
        state = self.stack[-1] if self.stack else ""
        if state == "pattern" and word == "esac" and self.word == self.pattern:
            self.stack.pop()
        elif state == "pattern":
            if c == ")":
                del out[self.pattern :]
                out.append("\n")
                self.word = len(out)
                self.stack[-1] = "body"
                self.command = True
                return True
            if not word and c.isspace() and self.pattern == self.word:
                self.pattern += 1
        elif state == "subject" and word:
            self.stack[-1] = "in"
        elif state == "in" and word == "in":
            self.stack[-1] = "pattern"
            self.pattern = len(out) + 1
        elif word and self.command:
            if self.name and word not in ("{", "case"):
                self.name = False
                self.word = len(out) + 1
                return False
            self.name = word in ("function", "coproc")
            if word == "case":
                self.stack.append("subject")
            elif state == "body" and word == "esac":
                self.stack.pop()
            self.command = self.name or word in (
                "!",
                "{",
                "if",
                "while",
                "until",
                "then",
                "do",
                "else",
                "elif",
                "time",
                "-p",
                "--",
            )
        if self.stack[-1:] == ["body"] and cmd.startswith((";;", ";&"), i):
            self.stack[-1] = "pattern"
            self.pattern = len(out) + (3 if cmd.startswith(";;&", i) else 2)
        if c in "();&|\n":
            self.name = False
            self.command = True
        self.word = len(out) + 1
        if (
            c == "("
            and self.stack[-1:] == ["pattern"]
            and self.pattern in (len(out), self.word)
        ):
            # The optional opening parenthesis is not a subshell.
            out.append(" ")
            return True
        return False


CONTINUATION = re.compile(r"(?:\\\n)+")


def splice(cmd: str, i: int) -> str:
    """Remove continuations before looking at a character and its lookahead.
    The caller consumes escapes, literal strings and comments in one step."""
    match = CONTINUATION.match(cmd, i)
    if match:
        cmd = cmd[:i] + cmd[match.end() :]
    if i < len(cmd) and cmd[i] in "$<>(;&|":
        match = CONTINUATION.match(cmd, i + 1)
        if match:
            cmd = cmd[: i + 1] + cmd[match.end() :]
    return cmd


def heredoc(cmd: str, i: int, pending: list, docs: list[str], out: list[str]) -> int:
    """Read the delimiter as one word, doing quote removal but no expansion."""
    from shellwords import (
        QUOTE,
        UNMASK,
        WORD_END,
        backtick_end,
        command_end,
        masked,
        single,
    )

    original = len(cmd)
    i += 2
    cmd = splice(cmd, i)
    dash = cmd.startswith("-", i)
    i += dash
    while i < len(cmd):
        cmd = splice(cmd, i)
        if cmd[i : i + 1] not in (" ", "\t"):
            break
        i += 1
    word = []
    quoted = dq = False
    while i < len(cmd):
        cmd = splice(cmd, i)
        if i >= len(cmd) or (not dq and cmd[i] in WORD_END):
            break
        c = cmd[i]
        if not dq and (cmd.startswith("$(", i) or c == "`"):
            end = backtick_end(cmd, i) if c == "`" else command_end(cmd, i + 2)
            word.append(cmd[i : end + 1])
            i = end + 1
            continue
        if not dq and (c == "'" or cmd.startswith("$'", i)):
            part = []
            i = single(cmd, i, part)
            word.append(part[0].translate(UNMASK))
            quoted = True
            continue
        if c == '"':
            quoted = True
            dq = not dq
        elif c == "\\" and i + 1 < len(cmd) and (not dq or cmd[i + 1] in '$`"\\'):
            quoted = True
            i += 1
            word.append(cmd[i])
        else:
            word.append(c)
        i += 1
    delim = "".join(word)
    pending.append((delim, quoted, dash, len(docs)))
    docs.append("")
    out.extend(["<<", QUOTE + masked(delim)])
    return i + original - len(cmd)


def bodies(
    cmd: str, i: int, pending: list, subs: list[str] | None, docs: list[str]
) -> int:
    """Read pending bodies in order, joining unquoted lines before comparing."""
    from shellwords import prepare

    original = len(cmd)
    for delim, quoted, dash, at in pending:
        lines = []
        while i < len(cmd):
            start = i + 1
            i = start
            while i < len(cmd) and cmd[i] != "\n":
                if not quoted and cmd[i] == "\\":
                    if cmd.startswith("\\\n", i):
                        cmd = splice(cmd, i)
                        continue
                    i += 1
                i += 1
            line = cmd[start:i]
            line = line.lstrip("\t") if dash else line
            if line == delim:
                break
            lines.append(line)
        else:
            # Bash can reprint command substitutions in delimiter words,
            # removing comments and normalizing whitespace before comparison.
            if "$(" in delim and re.search(r"\bgit\b", cmd):
                raise ParseError("could not identify the here-document delimiter")
        docs[at] = "\n".join(lines)
        if not quoted and subs is not None:
            subs += prepare(docs[at], here=True)[1]
            docs[at] = re.sub(r"\\([\\$`])", r"\1", docs[at])
    pending.clear()
    return i + original - len(cmd)


def repository_settings(sub: str, args: list[str]):
    """Yield clone config values, or None for a template directory.
    Submodule add/update and worktree add accept neither option."""
    values = "template separate-git-dir ref-format initial-branch object-format"
    if sub == "clone":
        values = (
            "config template jobs reference reference-if-able origin branch revision "
            "upload-pack depth shallow-since shallow-exclude separate-git-dir "
            "ref-format server-option filter bundle-uri"
        )
    words = iter(args)
    for word in words:
        if word == "--":
            break
        if word.startswith("--"):
            key, eq, value = word.partition("=")
            name = pick(key, values.split())
            if not name:
                continue
            offset = len(key) + 1 if eq else 0
        else:
            match = re.match(r"-[vqnls46]*([jcobu])", word)
            if not match:
                continue
            name = "config" if match[1] == "c" and sub == "clone" else ""
            offset = match.end() if match.end() < len(word) else 0
            value = word[offset:]
        if not offset:
            value = next(words, "")
        if name == "template":
            yield None
        elif name == "config":
            if runtime(word if offset else value) >= 0:
                raise ParseError(
                    "a clone setting known only at run time cannot be checked"
                )
            yield value


def functions(raw: str) -> dict[str, str]:
    """Bodies of named functions in either Bash syntax."""
    bodies = {}
    for m in re.finditer(
        r"(?<![\w.-])(?:function[ \t]+([\w.-]+)(?:[ \t]*\([ \t]*\))?"
        r"|([\w.-]+)[ \t]*\([ \t]*\))[ \t\n]*([{(])",
        raw,
    ):
        pair = "{}" if m[3] == "{" else "()"
        bodies[m[1] or m[2]] = raw[m.end() : closing(raw, m.end(), pair)]
    return bodies


def config_call(argv: list[str], ctx: dict, cwd: str) -> bool:
    """Follow calls that inherit a config assignment, stopping at cycles."""
    pending = [argv[0]]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        body = ctx["aliases"].get(name, ctx.get("functions", {}).get(name))
        if not body:
            continue
        for pipe in pipelines(body):
            for seg in pipe:
                call = Command(expand(seg, cwd)).argv
                if runs(call, {"git"}, cwd):
                    return True
                pending.extend(call[:1])
    return False


def dynamic_setter(names: list[str], gitrun: bool, ctx: dict) -> bool:
    """A computed target can assemble an override even without a git call."""
    return any(re.search(r"[$`{]", n) for n in names) and (
        gitrun or "ALLOW_" in ctx["raw"] or "PIPELINEKIT_" in ctx["raw"]
    )


def resolve_path(path: str, ctx: dict) -> str:
    return re.sub(
        r"\$(?:\{(\w+)\}|(\w+))", lambda m: ctx["vars"].get(m[1] or m[2], m[0]), path
    )


def command_context(cmd: Command, cwd: str, ctx: dict, inner: str = ""):
    """Apply wrapper directory and environment changes to this call only."""
    argv = cmd.argv
    shell = name_of(argv) in SHELLS
    local = ctx.copy() if shell or not inner else ctx
    if cmd.chdir:
        cwd = os.path.join(cwd, resolve_path(cmd.chdir, ctx))
    if "GIT_DIR" in cmd.unset:
        local.pop("git_dir", None)
    for w in cmd.prefix:
        if w.startswith("GIT_DIR="):
            local["git_dir"] = resolve_path(w[8:], ctx)
    if shell:
        local["vars"] = ctx["vars"].copy()
        local["arrays"] = {}
        local["loops"] = {}
        # The word after the -c script is $0. Only later words form "$@".
        if inner in argv[1:]:
            start = argv.index(inner, 1) + 2
            if start <= len(argv):
                local["arrays"]["@"] = argv[start:]
    return cwd, local


def directories(argv: list[str], cwd: str, stack: list, ctx: dict) -> str:
    """Follow Bash's logical directory, OLDPWD, and directory stack."""
    values = ctx["vars"]
    name = name_of(argv)
    args = [a for a in argv[1:] if a not in ("--", "-L", "-P")]
    if name == "popd" or (name == "pushd" and not args):
        dest = stack.pop() if stack else "$DIRSTACK"
    elif args == ["-"]:
        dest = values.get("OLDPWD", os.environ.get("OLDPWD", "$OLDPWD"))
    else:
        path = resolve_path(args[0], ctx) if args else os.path.expanduser("~")
        path = os.path.expanduser(path)
        dest = os.path.join(cwd, path)
        if path.split("/")[0] not in ("", ".", ".."):
            for base in values.get("CDPATH", os.environ.get("CDPATH", "")).split(":"):
                candidate = os.path.join(cwd, resolve_path(base, ctx), path)
                if "$" in base or os.path.isdir(candidate):
                    dest = candidate
                    break
    if name == "pushd":
        stack.append(cwd)
    values["OLDPWD"] = cwd
    return os.path.normpath(dest)


def shell_values(cmd: Command, assigned: list[str], cwd: str, ctx: dict) -> None:
    """Remember literal lists and builtin input for later argument expansion."""
    argv = cmd.argv
    name = name_of(argv)
    arrays = ctx.setdefault("arrays", {})
    values = ctx["vars"]
    for word in assigned:
        key, _, val = word.partition("=")
        if (
            not isinstance(word, Quoted)
            and val.startswith("(")
            and val.endswith(")")
            and key != "BASH_ALIASES"
        ):
            parts = pipelines(": " + val[1:-1])
            items = expand(parts[0][0][1:], cwd)
            if key.endswith("+"):
                arrays.setdefault(key[:-1], []).extend(items)
            else:
                arrays[key] = items
        if key == "GIT_DIR" and (not argv or name in SETTERS):
            ctx["git_dir"] = resolve_path(val, ctx)
        ctx.get("loops", {}).pop(key, None)
    if name == "set" and argv[1:2] == ["--"]:
        arrays["@"] = argv[2:]
    if name == "for" and argv[2:3] == ["in"]:
        ctx.setdefault("loops", {})[argv[1]] = argv[3:]
    if name == "read" and argv.fed:
        names = names_set(argv) or ["REPLY"]
        line = argv.fed.partition("\n")[0]
        if "-r" not in argv:
            line = re.sub(r"\\(.)", r"\1", line)
        ifs = values.get("IFS", " \t\n")
        for w in cmd.prefix:
            if w.startswith("IFS="):
                ifs = w[4:]
        if "-a" in argv:
            arrays[names[0]] = split_fields(line, ifs)
        else:
            fields = split_fields(line, ifs, len(names) - 1)
            for i, key in enumerate(names):
                values[key] = fields[i] if i < len(fields) else ""


def split_fields(value: str, ifs: str, limit: int = -1) -> list[str]:
    """IFS whitespace coalesces. Other separators can leave empty fields."""
    if not ifs:
        return [value] if value else []
    white = "".join(c for c in " \t\n" if c in ifs)
    other = "".join(c for c in ifs if c not in white)
    blanks = "[" + re.escape(white) + "]" if white else ""
    sep = "[" + re.escape(other) + "]" if other else ""
    if blanks and sep:
        sep = f"{blanks}*{sep}{blanks}*|{blanks}+"
    elif blanks:
        sep = blanks + "+"
    value = value.strip(white) if white else value
    if limit == 0:
        return [value]
    result = re.split(sep, value, maxsplit=max(limit, 0))
    return result[:-1] if result[-1] == "" else result


def git_fields(args: list[str], ctx: dict, cwd: str, checked: bool):
    """Check each iteration separately, without multiplying unrelated loops."""
    loops = ctx.get("loops", {})
    keys = {
        k
        for a in args
        if runtime(a) >= 0
        for k in re.findall(r"\$\{?(\w+)", a)
        if loops.get(k)
    }
    if not any(runtime(a) >= 0 for a in args):
        yield args
        return
    if not keys:
        yield fields_for_call(args, ctx, cwd, checked)
        return
    for i, words in enumerate(itertools.product(*(loops[k] for k in keys))):
        if i >= 256:
            raise ParseError("too many loop values to check")
        values = {**ctx["vars"], **{key: words[j] for j, key in enumerate(keys)}}
        yield fields_for_call(args, dict(ctx, vars=values), cwd, checked)


def fields_for_call(args: list[str], ctx: dict, cwd: str, checked: bool) -> list[str]:
    """Keep element boundaries for quoted lists. Split and glob bare fields."""
    from shellwords import DYN, MASK, QUOTE, UNMASK, masked, word_of

    values, arrays = ctx["vars"], ctx.get("arrays", {})
    ifs = values.get("IFS", " \t\n")
    left, right = MASK["{"], MASK["}"]
    ref = re.compile(
        rf"{DYN}([${MASK['$']}])({left}[^{right}]*{right}|\w+|[@*{MASK['@']}{MASK['*']}])"
    )
    out = []
    for arg in args:
        raw = getattr(arg, "raw", "")
        fields = [""]
        start = 0
        for match in ref.finditer(raw):
            quoted = match[1] != "$"
            key = match[2].translate(UNMASK).removeprefix("{").removesuffix("}")
            if not quoted and (key == "*" or key.endswith("[*]")):
                key = key.replace("*", "@")
            many = re.match(r"(@|\w+\[@\]|!\w+@)", key)
            if many:
                part = re.fullmatch(r"(@|\w+\[@\])(?::\s*(-?\d+)(?::(\d+))?)?", key)
                words = arrays.get(part[1].removesuffix("[@]")) if part else None
                if words is None and not checked:
                    continue
                if words is None:
                    raise ParseError(
                        "a git argument list known only at run time cannot be checked"
                    )
                if part[2]:
                    offset = int(part[2])
                    words = words[offset - (part[1] == "@" and offset > 0) :]
                    if part[3]:
                        words = words[: int(part[3])]
            elif quoted:
                continue
            elif index := re.fullmatch(r"(\w+)\[(-?\d+)\]", key):
                items = arrays.get(index[1], [])
                n = int(index[2])
                if not -len(items) <= n < len(items):
                    continue
                words = [items[n]]
            elif key in values and any(c in values[key] for c in ifs + "*?["):
                words = [values[key]]
            else:
                continue
            fields[-1] += raw[start : match.start()]
            start = match.end()
            if quoted:
                parts = [
                    QUOTE + masked(w) if runtime(w) < 0 else getattr(w, "raw", raw)
                    for w in words
                ]
            else:
                parts = [p or QUOTE for w in words for p in split_fields(w, ifs)]
            if parts:
                fields[-1] += parts[0]
                fields.extend(parts[1:])
        if not start:
            out.append(arg)
        else:
            fields[-1] += raw[start:]
            out.extend(expand([word_of(f) for f in fields if f], cwd))
    return out


def option_commands(sub: str, args: list[str]) -> list[str]:
    """Command-valued options. The grep pager takes only an attached value."""
    if sub == "grep":
        names, short = ["open-files-in-pager"], "O"
    elif sub == "filter-branch":
        names = [
            k + "-filter"
            for k in ["env", "tree", "index", "parent", "msg", "commit", "tag-name"]
        ] + ["setup"]
        short = ""
    elif sub in ("clone", "fetch", "ls-remote", "pull"):
        names, short = ["upload-pack"], "u"
    elif sub == "push":
        names, short = ["receive-pack", "exec"], ""
    else:
        return []
    out = []
    words = iter(args)
    for word in words:
        if word == "--":
            break
        if (sub == "push" and word in ("-o", "--push-option", "--repo")) or (
            sub == "grep" and word in ("-e", "-f", "--file")
        ):
            next(words, None)
            continue
        if word.startswith("--"):
            key, eq, value = word.partition("=")
            if len(key) < 4 or not pick(key, names):
                continue
            if not eq and sub != "grep":
                value = next(words, "")
        elif short and (m := re.match(r"-[vqnils46]*" + short, word)):
            value = word[m.end() :]
            if not value and sub != "grep":
                value = next(words, "")
        else:
            continue
        if value:
            out.append(value)
    return out
