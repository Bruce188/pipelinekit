"""The wait group of bash-guard.py: warns about a waiting loop, refuses nothing.

A waiting loop is a `while`/`until` loop that sleeps, spins idle on a command or
breaks out of `while true`/`until false`, or a `for` loop that sleeps and breaks.
Leaving by `exit` or `return` counts as breaking; a `for` loop that sleeps but
never breaks (a counted batch) gets no note. The note names the foreground
alternative. Each `if` entry passes its keyword (`wait sleep`, `wait while`, ...)
and warns only about a loop it owns: the first of those words that starts a
command of the line, `sleep` when none does. So a line gets one note. bash-guard.py
imports polls() and WAIT_NOTE from here; without this file it gives no note
and still decides every other group. Stdlib only.
"""

from __future__ import annotations

import os
import re
import shlex
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from shellrun import inner_command  # noqa: E402
from shellwords import (  # noqa: E402
    SHELLS,
    name_of,
    reads_stdin_code,
    strip_wrappers,
)

SEPARATORS = {";", "&", "&&", "|", "||", "|&", "\n", "(", ")", ";;"}
SUBST = re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)|`([^`]*)`")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2(?=\s|$)", re.S)


def tokenize(cmd: str) -> list[str]:
    """Words and operators; a `#` starts a comment, as the shell reads it."""
    lex = shlex.shlex(cmd, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    return list(lex)


# A waiting loop: a `while`/`until` loop that sleeps, spins idle on a command or
# breaks out of `while true`/`until false`, or a `for` loop that sleeps and breaks.
EXITS = {"break", "exit", "return"}
LOOP_KEYWORDS = {"if", "then", "elif", "else", "fi", "{", "}", "!"}
IDLE = {":", "true", "echo", "printf"}
FOREVER = {"while": {"true", ":"}, "until": {"false"}}
WAIT_ENTRIES = ("sleep", "while", "until", "for")
MASK = str.maketrans("$`", "\x01\x02")
UNMASK = str.maketrans("\x01\x02", "$`")
WAIT_NOTE = (
    "Warning only, the command runs. This command is a waiting loop (a sleep"
    " or polling loop), which holds the tool call or spends a call on every"
    " check. The foreground alternative: run the long command itself (the test"
    " suite, the build, `gh run watch`) in the foreground with a timeout of at"
    " most 10 minutes (600000 ms). If it needs longer, run the same blocking"
    " command again rather than sleeping. [wait.poll-loop]"
)


def mask_single_quoted(cmd: str) -> str:
    """Hide `$` and backticks inside single quotes, where nothing is substituted."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if quote == "'":
            quote = "" if c == "'" else quote
            out.append(c.translate(MASK))
        elif c == "\\":
            out.append(cmd[i : i + 2])
            i += 1
        else:
            if c == '"' or (c == "'" and not quote):
                quote = "" if quote else c
            out.append(c)
        i += 1
    return "".join(out)


def segments(
    cmd: str, bodies: list[tuple[str, bool]]
) -> list[tuple[list[str], list[str], list[str], str]]:
    """The simple commands of a line in order, keywords kept, redirects dropped.

    Each comes with the text a heredoc or here-string feeds to its stdin, and
    the bodies of its unquoted heredocs, whose substitutions this shell runs.
    `bodies` holds the heredocs of the outer lines, whose markers a
    substitution keeps; this line's heredocs are added to it.
    """

    def keep(m: re.Match) -> str:
        head, _, rest = m.group(0).partition("\n")
        bodies.append((rest.rsplit("\n", 1)[0], m.group(1) == ""))
        tail = head[re.match(r"<<-?\s*(['\"]?)\w+\1", head).end() :]
        return f"<<\x03{len(bodies) - 1}{tail}\n"

    out = []
    seg: list[str] = []
    fed: list[str] = []
    expanded: list[str] = []
    before = ""
    redirect = ""
    for t in tokenize(mask_single_quoted(HEREDOC.sub(keep, cmd))):
        if redirect == "<<<":
            fed.append(t)
        elif redirect == "<<" and re.fullmatch("\x03\\d+", t):
            body, unquoted = bodies[int(t[1:])]
            fed.append(body)
            expanded += [body] if unquoted else []
        if redirect:
            redirect = ""
        elif t in SEPARATORS or (set(t) <= set(";&|\n()") and t):
            if seg:
                out.append((seg, fed, expanded, before))
            before = t
            seg, fed, expanded = [], [], []
        elif set(t) <= set("<>&") and t:
            redirect = t
        else:
            seg.append(t)
    return out + [(seg, fed, expanded, before)] if seg else out


def waits(kind: str, cond: list[str], body: list[str]) -> bool:
    """Whether a loop is a waiting loop (see above); `while read` loops do work."""
    if kind == "for":
        return "sleep" in body and bool(EXITS & set(body))
    if "read" in cond:
        return False
    if "sleep" in cond + body:
        return True
    if cond and set(cond) <= FOREVER[kind]:
        return bool(EXITS & set(body)) and "read" not in body
    return set(body) <= IDLE and bool(set(cond) - {"true", "false", ":"})


def poll_loop(cmd: str, depth: int = 0, outer: tuple = ()) -> str:
    """The keyword (sleep, while, until, for) that stands for the first
    waiting loop of the line, or "".

    The loop may sit in text the line hands to a shell: `sh -c`, `eval`, a
    heredoc or here-string fed to a shell's stdin, or a substitution outside
    single quotes (an unquoted heredoc body included). The keyword is the first
    of `sleep`, `while`, `until` and `for` that starts a command of the line
    itself, in reading order, and `sleep` when none does. Each open loop is a
    frame [kind, part, {part: command names}]; `do` moves from the condition
    (or a for head) to the body, `done` judges it, and its exits stay with it.
    """
    if depth > 5:
        return ""
    frames: list[list] = []
    first = ""
    found = False
    bodies = list(outer)
    for seg, fed, expanded, before in segments(cmd, bodies):
        if found and first:
            return first
        inner = [
            m.group(1) or m.group(2) or ""
            for t in seg + expanded
            for m in SUBST.finditer(t)
        ]
        while seg:
            word = seg[0]
            if depth == 0 and not first and word in WAIT_ENTRIES:
                first = word
            if word in ("while", "until"):
                frames.append([word, "cond", {"cond": [], "head": [], "body": []}])
            elif word in ("for", "select"):
                frames.append(["for", "head", {"cond": [], "head": [], "body": []}])
                seg = []
                break
            elif word == "do" and frames:
                frames[-1][1] = "body"
            elif word in ("if", "case") and frames:
                frames[-1][2]["conditional"] = True
                if word == "case":
                    break
            elif word == "done" and frames:
                kind, _, parts = frames.pop()
                if not parts.get("once"):
                    found = found or waits(kind, parts["cond"], parts["body"])
                if frames:
                    names = [n for n in parts["cond"] + parts["body"] if n not in EXITS]
                    frames[-1][2][frames[-1][1]] += names
            elif word not in LOOP_KEYWORDS:
                break
            seg = seg[1:]
        argv = strip_wrappers(seg)
        name = name_of(argv)
        if name and frames:
            kind, part, parts = frames[-1]
            # A standalone break ends the first turn. Keep conditional exits
            # such as "test ... && break" and breaks inside an if or case.
            if (
                kind != "for"
                and part == "body"
                and seg == ["break"]
                and before in (";", "\n")
                and not parts.get("conditional")
                and "continue" not in parts["body"]
            ):
                parts["once"] = True
            parts[part].append(name)
        given = inner_command(argv)  # eval, sh -c, find -exec, ...
        if given:
            inner.append(given)
        elif name in SHELLS and reads_stdin_code(argv):
            inner += fed
        if not found and any(
            poll_loop(text.translate(UNMASK), depth + 1, tuple(bodies))
            for text in inner
        ):
            found = True
    return (first or "sleep") if found else ""


def polls(cmd: str) -> str:
    """poll_loop that never fails: a line it cannot read gets no warning."""
    try:
        return poll_loop(cmd)
    except Exception:
        return ""
