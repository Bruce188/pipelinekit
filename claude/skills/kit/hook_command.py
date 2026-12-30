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
from pathlib import Path

import check_runs

INTERPRETER = re.compile(r"python3?(\.\d+)?|bash|sh|env")
# What comes between an interpreter and the script: options, env's NAME=value.
BEFORE_SCRIPT = re.compile(r"-.*|[A-Za-z_][A-Za-z0-9_]*=.*")
# Options that take the next word as their value.
VALUE = {"env": {"-u", "-C"}, "python": {"-W", "-X"}, "bash": {"-o", "-O"}}
VALUE["sh"] = {"-o"}
# Options whose next word is a command line of its own: bash -c, sh -lc, env -S.
COMMAND = {"bash": re.compile(r"-[A-Za-z]*c[A-Za-z]*"), "env": re.compile(r"-S")}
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
        found = list(lexer)
    except ValueError:
        return [w.strip("'\"") for w in text.split()]
    for i, w in enumerate(found):
        if OPERATOR.fullmatch(w):
            return found[:i]
    return found


def split(command: str) -> tuple[str, list[str]]:
    """(the file the command runs, the words after it in its first part)."""
    found = words(command)
    if not found:
        return "", []
    kind, value, inner = "", False, False
    for i, w in enumerate(found):
        name = os.path.basename(w)
        if value:
            value = False
        elif INTERPRETER.fullmatch(name) and (i == 0 or kind):
            kind = name.rstrip("0123456789.")
        elif not kind:
            break
        elif BEFORE_SCRIPT.fullmatch(w):
            value = w in VALUE.get(kind, ())
            inner = inner or bool(kind in COMMAND and COMMAND[kind].fullmatch(w))
        elif inner:
            return split(w)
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
    hooks: object, hooks_dir: str, names: tuple[str, ...], *, require_type: bool = False
) -> list[tuple[str, str, int]]:
    """(event, hook, times) for each kit hook that runs more than once on one call.

    A kit hook is a file in hooks_dir with one of the names. Two entries count
    as the same when they give it the same arguments and condition, whatever
    starts it. They run on the same call when their groups' matchers meet:
    `Bash` and `Edit` never do, `Edit|Write` and `Write` do, and no matcher,
    `*` or `.*` meets every other.
    """
    seen: dict[tuple[str, str, str], list[frozenset[str] | None]] = {}
    where = {os.path.normpath(hooks_dir)}
    try:
        where.add(str(Path(hooks_dir).resolve(strict=True)))
    except FileNotFoundError:
        if require_type:  # standalone records need no installed hooks
            raise
    for event, groups in hooks.items() if isinstance(hooks, dict) else ():
        for g in groups if isinstance(groups, list) else ():
            entries = g.get("hooks") if isinstance(g, dict) else None
            for h in entries if isinstance(entries, list) else ():
                # Standalone callers may supply command-only records. Live
                # settings must explicitly declare a command hook.
                if not require_type and isinstance(h, dict) and "type" not in h:
                    h = dict(h, type="command")
                call = check_runs.invocation(h, str(event), g.get("matcher"))
                if not call or not call.runs:
                    continue
                folder, name = os.path.split(call.script)
                if folder not in where or name not in names:
                    continue
                how = json.dumps([call.args, call.condition], default=str)
                key = (call.event, name, how)
                seen.setdefault(key, []).append(matched(call.matcher))
    counted = [(event, name, times_run(m)) for (event, name, _), m in seen.items()]
    return [(event, name, n) for event, name, n in counted if n > 1]


def object_spans(text: str):
    """JSON object boundaries in decoder order, ignoring braces inside strings."""
    stack = []
    for token in re.finditer(r'"(?:[^"\\]|\\.)*"|[{}]', text):
        if token[0] == "{":
            stack.append(token.start())
        elif token[0] == "}":
            yield stack.pop(), token.end()


def read_settings(text: str) -> tuple[dict, dict]:
    """Record the source of each object so retained hooks can round-trip."""
    spans = iter(object_spans(text))
    originals = {}

    def record(obj):
        start, end = next(spans)
        originals[id(obj)] = text[start:end]
        return obj

    return json.loads(text, object_hook=record), originals


def render_settings(data: dict, preserved: dict) -> str:
    """Splice retained hook objects back into the freshly indented settings."""
    rendered = json.dumps(data, indent=2)
    if not preserved:
        return rendered

    def objects(value):
        if isinstance(value, (list, dict)):
            for child in value.values() if isinstance(value, dict) else value:
                yield from objects(child)
            if isinstance(value, dict):
                yield value

    parts = []
    last = 0
    spans = iter(object_spans(rendered))
    for obj in objects(data):
        start, end = next(spans)
        if id(obj) in preserved:
            parts.extend([rendered[last:start], preserved[id(obj)]])
            last = end
    return "".join([*parts, rendered[last:]])


def malformed_kit_hooks(data: dict, folder: str, names) -> set[int]:
    """Only replace malformed arguments when the executable is unambiguous."""
    hooks = data.get("hooks") if isinstance(data, dict) else None
    scripts = {os.path.normpath(os.path.join(folder, n)) for n in names}
    replace = set()
    for event, groups in hooks.items() if isinstance(hooks, dict) else ():
        for group, g in enumerate(groups if isinstance(groups, list) else (), 1):
            entries = g.get("hooks") if isinstance(g, dict) else None
            for index, h in enumerate(entries if isinstance(entries, list) else (), 1):
                if not isinstance(h, dict) or not re.search(
                    r"[\ud800-\udfff]", json.dumps(h, ensure_ascii=False)
                ):
                    continue

                # Never drop a character to make a script path match. Keep a
                # marker in the parsed word and never execute the result.
                def marked(value):
                    if isinstance(value, str):
                        return re.sub(r"[\ud800-\udfff]", "\ufffd", value)
                    return value

                probe = dict(h, command=marked(h.get("command")))
                if isinstance(h.get("args"), list):
                    probe["args"] = [marked(a) for a in h["args"]]
                call = check_runs.invocation(probe)
                if (
                    call
                    and call.runs
                    and not call.around
                    and call.script in scripts
                    and (
                        not check_runs.invalid_unicode(h)
                        or any("\ufffd" in arg for arg in call.args)
                    )
                ):
                    replace.add(id(h))
                    continue
                raise SystemExit(
                    f"[install][error] settings.json: {ascii(event)} group {group}, "
                    f"entry {index} contains invalid Unicode. Replace the lone "
                    "surrogate to fix it, then rerun the installer."
                )
    return replace
