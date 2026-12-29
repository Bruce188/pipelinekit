"""Which file a hook command in settings.json runs.

A command can start its script through an interpreter, as in
`python3 ~/.claude/hooks/session-check.py`. check.py and the installer both
need the script then: the installer to replace the kit's entries instead of
adding a second one, check.py to find a file that is missing, the kit's
SessionStart entry and a kit hook that is wired to run twice on one call. The
command is read the way a shell reads it, so quotes and what follows a `;`,
`&&` or `|` are not part of the script, and the command string of `bash -c`
or `env -S` is read as a command of its own. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import shlex

INTERPRETER = re.compile(r"python3?(\.\d+)?|bash|sh|env")
# What comes between an interpreter and the script: options, env's NAME=value.
BEFORE_SCRIPT = re.compile(r"-.*|[A-Za-z_][A-Za-z0-9_]*=.*")
# Options that take the next word as their value.
VALUE = {"env": {"-u", "-C"}, "python": {"-W", "-X"}, "bash": {"-o", "-O"}}
VALUE["sh"] = {"-o"}
# Options whose next word is a command line of its own: bash -c, sh -lc, env -S.
COMMAND = {
    "bash": re.compile(r"-[A-Za-z]*c[A-Za-z]*"),
    "env": re.compile(r"-S|--split-string"),
}
COMMAND["sh"] = COMMAND["bash"]
# A group matcher that takes every call: every tool, or every SessionStart source.
EVERY = ("", "*", ".*")
# What a shell takes as the end of one command.
OPERATOR = re.compile(r"[();<>|&]+")


def words(command: str) -> list[str]:
    """The words of the command's first part, quotes removed, as a shell splits them.

    Any kind of space separates words. A command a shell cannot split (an open
    quote) is split at spaces.
    """
    text = "".join(" " if ch.isspace() else ch for ch in command)
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        # shlex also starts comments in the middle of a word. Check the
        # original text before each word so quoted hashes stay literal.
        lexer.commenters = ""
        found = []
        while True:
            start = lexer.instream.tell()
            while start < len(text) and text[start] == " ":
                start += 1
            if text.startswith("#", start):
                break
            w = lexer.get_token()
            if w is None or OPERATOR.fullmatch(w):
                break
            found.append(w)
    except ValueError:
        return [w.strip("'\"") for w in text.split()]
    return found


def split(command: str) -> tuple[str, list[str]]:
    """(the file the command runs, the words after it in its first part)."""
    found = words(command)
    while found and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", found[0]):
        found.pop(0)
    if not found:
        return "", []
    kind, value, inner = "", False, False
    for i, w in enumerate(found):
        name = os.path.basename(w)
        if value:
            value = False
        elif inner and not w.startswith("-"):
            return split(w)
        elif kind == "env" and re.match(r"(-S|--split-string=).+", w):
            return split(w[2:] if w.startswith("-S") else w.partition("=")[2])
        elif INTERPRETER.fullmatch(name) and (i == 0 or kind):
            kind = name.rstrip("0123456789.")
        elif not kind:
            break
        elif BEFORE_SCRIPT.fullmatch(w):
            value = w in VALUE.get(kind, ()) or (
                kind in ("bash", "sh") and bool(re.fullmatch(r"-[A-Za-z]+[oO]", w))
            )
            inner = inner or bool(kind in COMMAND and COMMAND[kind].fullmatch(w))
        else:
            return w, found[i + 1 :]
    return found[0], found[1:]


def program(command: str) -> str:
    """The file the command runs: its first word, or the script an interpreter gets."""
    return split(command)[0]


def entry(hook: object) -> tuple[str, list[str]]:
    """split() for a settings.json hook entry.

    With "args" Claude Code starts the command itself, spaces and all, without
    a shell (exec form): the command is the file, whole.
    """
    command = hook.get("command") if isinstance(hook, dict) else None
    if not isinstance(command, str):
        return "", []
    return (command, []) if "args" in hook else split(command)


def expand(path: str) -> str:
    """The path with ~, $HOME and ${HOME} filled in."""
    home = os.path.expanduser("~")
    return os.path.expanduser(path).replace("${HOME}", home).replace("$HOME", home)


def matched(matcher: object) -> frozenset[str] | None:
    """The names a group's matcher takes, split at `|`; None for every call.

    A matcher that is a regular expression other than `.*` is taken as one
    name, so two groups count as meeting only when they surely do.
    """
    text = matcher.strip() if isinstance(matcher, str) else ""
    if text in EVERY:
        return None
    return frozenset(part.strip() for part in text.split("|"))


def times_run(matchers: list[frozenset[str] | None]) -> int:
    """How many of these groups one call matches, at most."""
    named = [m for m in matchers if m is not None]
    most = max((sum(n in m for m in named) for n in set().union(*named)), default=0)
    return matchers.count(None) + most


def wired_twice(
    hooks: object, hooks_dir: str, names: tuple[str, ...]
) -> list[tuple[str, str, int]]:
    """(event, hook, times) for each kit hook that runs more than once on one call.

    A kit hook is a file in hooks_dir with one of the names. Two entries count
    as the same when they give it the same arguments and condition, whatever
    starts it. They run on the same call when their groups' matchers meet:
    `Bash` and `Edit` never do, `Edit|Write` and `Write` do, and no matcher,
    `*` or `.*` meets every other.
    """
    seen: dict[tuple[str, str, str], list[frozenset[str] | None]] = {}
    where = os.path.normpath(hooks_dir)
    for event, groups in hooks.items() if isinstance(hooks, dict) else ():
        for g in groups if isinstance(groups, list) else ():
            entries = g.get("hooks") if isinstance(g, dict) else None
            for h in entries if isinstance(entries, list) else ():
                script, rest = entry(h)
                script = os.path.normpath(expand(script)) if script else ""
                name = os.path.basename(script)
                if os.path.dirname(script) != where or name not in names:
                    continue
                args = h.get("args") if isinstance(h.get("args"), list) else []
                how = json.dumps([rest, args, h.get("if")], default=str)
                key = (str(event), name, how)
                seen.setdefault(key, []).append(matched(g.get("matcher")))
    counted = [(event, name, times_run(m)) for (event, name, _), m in seen.items()]
    return [(event, name, n) for event, name, n in counted if n > 1]
