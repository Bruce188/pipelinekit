"""Reads a bash command line the way bash does, and the options of git
commands the way git does, for bash-guard.py.

pipelines() takes the quotes, escapes, comments, here-documents and brace
lists apart and splits the line into pipelines of argv lists; the commands
inside substitutions (`$(...)`, backticks, `<(...)`, `$((...))`) and inside
unquoted here-document bodies come back as extra pipelines. Command() takes
the assignments and wrappers (sudo, env, timeout, ...) off the front of an
argv, and inner_command() gives the text that `bash -c`, `eval`, `su -c` and
the like run. A word the shell may still replace with file names comes back
as a Glob; expand() reads it against the files that are there. A line that
cannot be read raises ParseError.

Stdlib only. bash-guard.py imports it from the same directory.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
import sys

# The characters the shell reads specially. prepare() swaps each one that is
# quoted or escaped for a private-use character, so that the word split keeps
# it inside its word and sees only the unquoted ones; UNMASK swaps them back.
MASKED = "();<>|&\n'\" \t\r#\\*?[{@!+,}.$"
MASK = {c: chr(0xE000 + n) for n, c in enumerate(MASKED)}
QUOTE = "\ue0ff"  # marks a quoted string, so that '' stays an (empty) word
DYN = "\ue0fe"  # marks where the shell expands: $NAME, ${...}, $(...), `...`
UNMASK = {ord(v): k for k, v in MASK.items()} | {ord(QUOTE): None, ord(DYN): None}
PRIVATE = re.compile("[\ue000-\ue0ff]")
PUNCT = set("();<>|&\n")
SEPS = set(";&|\n()")
WORD_END = set(" \t\r\n;&|()<>")
# A file descriptor touches its redirect. <(...) and >(...) are substitutions.
IO_NUMBER = re.compile(r"[0-9]+(?=[<>](?!\())")
# A word the shell may still replace with file names: an unquoted wildcard,
# bracket expression or extglob. `$*`, `$?` and a lone `[` are not.
GLOBBED = re.compile(r"(?<!\$)[*?]|\[.*\]|(?<!\$)[@!+]" + MASK["("])
WILD = re.compile(r"(?<!\$)[*?]|\[.*\]")
EXPANDS = re.compile(r"[A-Za-z0-9_{@*#?$!-]")  # what may follow a $ that expands
ANSI = re.compile(
    r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|.)",
    re.S,
)
ANSI_CHARS = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
}
# The delimiter word after << or <<-.
DELIM = re.compile(r"<<(-?)[ \t]*((?:[^\s;&|()<>'\"\\]|\\.|'[^']*'|\"[^\"]*\")+)")
SEQ = re.compile(
    r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?|([a-zA-Z])\.\.([a-zA-Z])(?:\.\.(-?\d+))?"
)
PRIVATE_MSG = "the command holds a private-use character, so it cannot be checked"
PRIVATE_STEP = "take that character out and run the command again."
UNCLOSED = "could not parse the command (No closing quotation)"
BRACE_MSG = "a brace list makes too many words to check"
BRACE_STEP = "write the words out instead of a long {a,b} list."


class ParseError(ValueError):
    """A command line that cannot be read; `step` is what to do instead."""

    def __init__(self, reason: str, step: str = "") -> None:
        super().__init__(reason)
        self.step = step


class Glob(str):
    """A word with an unquoted wildcard: the shell may replace it with file
    names. `raw` keeps the quoted characters masked."""

    raw = ""
    at = -1

    def __new__(cls, raw: str) -> Glob:
        word = super().__new__(cls, raw.translate(UNMASK))
        word.raw = raw
        return word


class Expands(str):
    """A word the shell expands at run time ($NAME, ${...}, $(...), `...`,
    quoted or not): `at` is where the first expansion starts."""

    at = 0


def runtime(word: str) -> int:
    """Where in `word` the first run-time expansion starts, or -1."""
    return getattr(word, "at", -1)


def word_of(w: str) -> str:
    """The word that the masked token text `w` makes."""
    word = Glob(w) if GLOBBED.search(w) else w.translate(UNMASK)
    if DYN in w:
        word = word if isinstance(word, Glob) else Expands(word)
        word.at = len(w[: w.index(DYN)].translate(UNMASK))
    return word


def rejoin(words: list[str]) -> str:
    """Command text that the shell reads back as `words`; a word expanded at
    run time is left as written, so that it still is."""
    return " ".join(w if runtime(w) >= 0 else shlex.quote(w) for w in words)


class Match(str):
    """A file name the shell puts in place of a wildcard; `pattern` is the
    word as written."""

    pattern = ""


def tokenize(cmd: str) -> list[str]:
    lex = shlex.shlex(cmd, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""  # prepare() has dropped what the shell reads as comments
    return list(lex)


def masked(text: str) -> str:
    return "".join(MASK.get(ch, ch) for ch in text)


def heredoc(cmd: str, i: int, pending: list[tuple[str, bool, bool]]) -> None:
    """Note the here-document whose << is at cmd[i]: its delimiter, whether
    the delimiter is quoted (the body is then plain text) and whether it is
    <<- (tabs before the closing delimiter are ignored)."""
    m = DELIM.match(cmd, i)
    if m:
        delim = re.sub(r"\\(.)|['\"]", r"\1", m[2])
        pending.append((delim, delim != m[2], bool(m[1])))


def bodies(
    cmd: str, i: int, pending: list[tuple[str, bool, bool]], subs: list[str] | None
) -> int:
    """Read the bodies of the pending here-documents from the line after the
    newline at cmd[i]. The substitutions in an unquoted body go to `subs`.
    Returns the index of the newline that ends the last delimiter line."""
    for delim, quoted, dash in pending:
        lines = []
        while i < len(cmd):
            end = cmd.find("\n", i + 1)
            end = len(cmd) if end < 0 else end
            line, i = cmd[i + 1 : end], end
            if (line.lstrip("\t") if dash else line) == delim:
                break
            lines.append(line)
        if not quoted and subs is not None:
            subs += prepare("\n".join(lines), here=True)[1]
    pending.clear()
    return i


def closing(cmd: str, i: int, pair: str = "()") -> int:
    """Index of the bracket that closes the one just before cmd[i], or len(cmd)."""
    depth, quote = 1, ""
    pending: list[tuple[str, bool, bool]] = []
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if c == quote[-1] else quote
        elif c == "$" and cmd[i + 1 : i + 2] == "'":
            quote, i = "$'", i + 1
        elif c in "'\"`":
            quote = c
        elif cmd.startswith("<<<", i):
            i += 2
        elif cmd.startswith("<<", i):
            heredoc(cmd, i, pending)
            i += 1
        elif c == "\n" and pending:
            i = bodies(cmd, i, pending, None)
            continue
        elif c == pair[0]:
            depth += 1
        elif c == pair[1]:
            depth -= 1
            if not depth:
                return i
        i += 1
    return len(cmd)


def ansi_c(body: str) -> str:
    """The text of a $'...' string; bash ends it at a NUL."""

    def one(m: re.Match[str]) -> str:
        e = m.group(1)
        if e[0] in "xuU" and len(e) > 1:
            return chr(min(int(e[1:], 16), 0x10FFFF))
        if e[0] in "01234567":
            return chr(int(e, 8) & 0xFF)
        if e[0] == "c" and len(e) == 2:
            return chr(ord(e[1]) & 0x1F)
        return ANSI_CHARS.get(e, e if e in "'\"\\?" else "\\" + e)

    text = ANSI.sub(one, body).split("\0", 1)[0]
    if PRIVATE.search(text):
        raise ParseError(PRIVATE_MSG, PRIVATE_STEP)
    return text


def single(cmd: str, i: int, out: list[str]) -> int:
    """Read the '...' or $'...' string at cmd[i]; return the index after it."""
    ansi = cmd[i] == "$"
    start = end = i + 2 if ansi else i + 1
    while end < len(cmd) and cmd[end] != "'":
        end += 2 if ansi and cmd[end] == "\\" else 1
    if end >= len(cmd):
        raise ParseError(UNCLOSED)
    body = ansi_c(cmd[start:end]) if ansi else cmd[start:end]
    out.append(QUOTE + masked(body))
    return end + 1


def prepare(
    cmd: str, here: bool = False, offsets: list[int] | None = None
) -> tuple[str, list[str]]:
    """Read quotes, escapes, comments and here-documents as the shell does.
    Returns the text for tokenize(), with what was quoted masked, and the
    commands inside the substitutions ($(...), `...`, <(...), >(...), $[...])
    and extglobs. `here` reads an unquoted here-document body."""
    out: list[str] = []
    subs: list[str] = []
    pending: list[tuple[str, bool, bool]] = []
    comment = None
    dq = here
    i, n = 0, len(cmd)
    while i < n:
        start, before = i, len(out)
        c, nxt = cmd[i], cmd[i + 1 : i + 2]
        if c == "\\":
            if dq and nxt not in ("$", "`", '"', "\\", "\n"):
                out.append(MASK[c])
                if offsets is not None:
                    offsets.append(i)
                i += 1
                continue
            if nxt != "\n":  # a line continuation is dropped
                out.append(MASK.get(nxt, nxt) if nxt else MASK[c])
            i += 2
        elif c == '"' and not here:
            dq = not dq
            out.append(QUOTE)
            i += 1
        elif not dq and (c == "'" or (c == "$" and nxt == "'")):
            i = single(cmd, i, out)
        elif not dq and c == "$" and nxt == '"':
            i += 1  # $"..." is read as a plain "..." string
        elif (c == "$" and nxt in ("(", "[")) or (not dq and c in "<>" and nxt == "("):
            end = closing(cmd, i + 2, "[]" if nxt == "[" else "()")
            inner = cmd[i + 2 : end]
            if nxt == "[" or (c == "$" and inner.startswith("(")):
                inner = f"(({inner}))" if nxt == "[" else f"({inner})"
            subs.append(inner)
            out.append(DYN + masked(cmd[i : end + 1]))
            i = end + 1
        elif c == "`":
            end = i + 1
            while end < n and cmd[end] != "`":
                end += 2 if cmd[end] == "\\" else 1
            subs.append(re.sub(r"\\([\\`$])", r"\1", cmd[i + 1 : end]))
            out.append(DYN + masked(cmd[i : end + 1]))
            i = end + 1
        elif not dq and c == "#" and (not out or out[-1][-1:] in WORD_END):
            comment = i
            end = cmd.find("\n", i)
            i = n if end < 0 else end
        elif (
            not dq
            and (not out or out[-1][-1:] in WORD_END)
            and (fd := IO_NUMBER.match(cmd, i))
        ):
            out.append(" ")  # keep adjacent operators separate for shlex
            i = fd.end()
        elif not dq and c == "(" and out and out[-1] in ("@", "!", "+", "*", "?"):
            end = closing(cmd, i + 1)  # an extglob such as @(...)
            subs.append(cmd[i + 1 : end])
            out.append(masked(cmd[i : end + 1]))
            i = end + 1
        elif not dq and cmd.startswith("<<", i):
            here_string = cmd.startswith("<<<", i)
            if not here_string:
                heredoc(cmd, i, pending)
            out.append(cmd[i : i + 2 + here_string])
            i += 2 + here_string
        elif not dq and c == "\n" and pending:
            out.append(c)
            i = bodies(cmd, i, pending, subs)
        else:
            if c == "$" and EXPANDS.match(nxt):
                out.append(DYN)
            out.append(MASK.get(c, c) if dq else c)
            i += 1
        if offsets is not None and len(out) > before:
            # End the source segment before a trailing shell comment.
            for piece in out[before:]:
                offsets.extend([start if comment is None else comment] * len(piece))
            comment = None
    if dq and not here:
        raise ParseError(UNCLOSED)
    if offsets is not None:
        offsets.append(n if comment is None else comment)
    return "".join(out), subs


def sequence(body: str) -> list[str] | None:
    """The words of a brace sequence such as 1..5 or a..e, or None."""
    m = SEQ.fullmatch(body)
    if not m:
        return None
    num = m[1] is not None
    a, b = (int(m[1]), int(m[2])) if num else (ord(m[4]), ord(m[5]))
    step = abs(int(m[3] or m[6] or 1)) or 1
    if abs(b - a) // step > 256:
        raise ParseError(BRACE_MSG, BRACE_STEP)
    width = max(len(m[1]), len(m[2])) if num and "0" in (m[1][:1], m[2][:1]) else 0
    vals = range(a, b + (1 if b >= a else -1), step if b >= a else -step)
    return [str(v).zfill(width) if num else chr(v) for v in vals]


def braces(word: str, budget: list[int]) -> list[str]:
    """The words a brace list such as {a,b} or {1..3} in `word` makes."""
    start = 0
    while (i := word.find("{", start)) >= 0:
        end = closing(word, i + 1, "{}")
        if end >= len(word) or word[i - 1 : i] == "$":
            start = i + 1 if end >= len(word) else end + 1
            continue
        body, depth, last, alts = word[i + 1 : end], 0, 0, []
        for k, ch in enumerate(body):
            depth += (ch == "{") - (ch == "}")
            if ch == "," and not depth:
                alts.append(body[last:k])
                last = k + 1
        alts = alts + [body[last:]] if alts else sequence(body) or []
        if not alts:
            start = i + 1
            continue
        budget[0] -= len(alts)
        if budget[0] < 0:
            raise ParseError(BRACE_MSG, BRACE_STEP)
        rest = word[:i], word[end + 1 :]
        return [w for alt in alts for w in braces(rest[0] + alt + rest[1], budget)]
    return [word]


class Segment(list):
    """Original word positions for Bash rules that include shell syntax."""

    def __init__(self, source: str):
        super().__init__()
        self.source = source
        self.starts: list[int] = []
        self.end = len(source)

    def tail(self, index: int) -> str:
        return self.source[self.starts[index] : self.end].rstrip()


def pipelines(cmd: str) -> list[list[list[str]]]:
    """Split a command line into pipelines of segments (argv lists). The
    commands inside substitutions and here-documents come back as extra
    pipelines. Raises ParseError if the text can't be read."""
    if PRIVATE.search(cmd):
        raise ParseError(PRIVATE_MSG, PRIVATE_STEP)
    offsets: list[int] = []
    text, subs = prepare(cmd, offsets=offsets)
    pos = 0
    try:
        toks = tokenize(text)
    except ValueError as exc:
        raise ParseError(f"could not parse the command ({exc})") from None
    out: list[list[list[str]]] = []
    pipe: list[list[str]] = []
    seg = Segment(cmd)
    skip = False
    budget = [256]
    for t in toks:
        start = text.index(t, pos)
        pos = start + len(t)
        ops = bool(t) and set(t) <= PUNCT
        if ops and ("(" in t or ")" in t or set(t) <= SEPS):
            skip = False
            if seg:
                seg.end = offsets[start]
                pipe.append(seg)
                seg = Segment(cmd)
            if t.lstrip(")") not in ("|", "|&") and pipe:
                out.append(pipe)
                pipe = []
            if t == "((":
                seg.append(t)  # an arithmetic command
                seg.starts.append(offsets[start])
        elif ops:  # a redirection: drop it and its target
            skip = True
        elif skip:
            skip = False
        else:
            for w in braces(t, budget):
                if w:  # an unquoted word a brace list leaves empty is dropped
                    seg.append(word_of(w))
                    seg.starts.append(offsets[start])
    if seg:
        seg.end = offsets[-1]
        pipe.append(seg)
    if pipe:
        out.append(pipe)
    return out + [p for sub in subs for p in pipelines(sub)]


def split_words(text: str) -> list[str]:
    """The words of a git alias or `env -S` string, split as they are."""
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise ParseError(f"could not parse the command ({exc})") from None


# ---------------------------------------------------------------- commands

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
SU = {"su", "runuser"}
WRAPPERS = {
    "sudo",
    "doas",
    "pkexec",
    "command",
    "builtin",
    "nohup",
    "time",
    "nice",
    "ionice",
    "exec",
    "noglob",
    "stdbuf",
    "timeout",
    "env",
    "xargs",
    "setsid",
    "flock",
    "chroot",
    "taskset",
    "chrt",
    "unbuffer",
    "strace",
    "ltrace",
    "watch",
}
# The options of each wrapper that take a value: the short letters, then the
# long names. A long name may be cut to any prefix the program accepts.
WRAPPER_ARGS = {
    "sudo": (
        "aCcDgpRrTtUu",
        "close-from login-class chdir group host prompt chroot role type "
        "command-timeout other-user user",
    ),
    "doas": ("uC", ""),
    "pkexec": ("", "user"),
    "env": ("uCSP", "unset chdir split-string ignore-environment"),
    "nice": ("n", "adjustment"),
    "timeout": ("sk", "signal kill-after"),
    "stdbuf": ("ioe", "input output error"),
    "xargs": (
        "aEdILnPs",
        "arg-file delimiter max-args max-procs max-chars process-slot-var",
    ),
    "exec": ("a", ""),
    "time": ("fo", "format output"),
    "ionice": ("cnpPu", "class classdata pid pgid uid"),
    "flock": ("wE", "timeout wait conflict-exit-code"),
    "chroot": ("", "userspec groups"),
    "chrt": ("TPD", "sched-runtime sched-period sched-deadline"),
    "strace": (
        "abeEoOpPsSuUXI",
        "columns detach-on env output attach trace trace-path string-limit user "
        "const-print-style interruptible signal abbrev verbose raw read write "
        "fault inject status argv0",
    ),
    "ltrace": ("aADeFlnopsuwx", "align library output indent config"),
    "watch": ("nq", "interval equexit"),
}
# The words a wrapper reads before the command: timeout's DURATION, flock's
# lock file, chroot's NEWROOT, taskset's mask and chrt's priority.
WRAPPER_POSITIONAL = {"timeout": 1, "flock": 1, "chroot": 1, "taskset": 1, "chrt": 1}
ASSIGN = re.compile(r"[A-Za-z_]\w*(\[[^]]*\])?\+?=")
KEYWORDS = {"{", "}", "!", "if", "then", "else", "elif", "do", "while", "until"}
KEYWORDS |= {"fi", "done", "esac"}
SU_VALUE = "command session-command user group supp-group shell whitelist-environment"
SU_LONG = SU_VALUE.split() + ["login", "preserve-environment", "pty", "fast"]


def pick(key: str, names: list[str] | tuple[str, ...]) -> str:
    """The long option `key` (with or without its --) names, as getopt reads
    it: the exact name, else the first name it is a prefix of, else ""."""
    key = key.removeprefix("--")
    if key in names:
        return key
    return next((n for n in names if n.startswith(key)), "") if key else ""


def name_of(argv: list[str]) -> str:
    return os.path.basename(argv[0]) if argv else ""


class Command:
    """One segment taken apart: the assignments in front of the command and
    in env or sudo (`prefix`), what env unsets or clears, the wrappers it runs
    under, the directory env -C or sudo -D moves to, and the argv that runs."""

    def __init__(self, seg: list[str]) -> None:
        self.prefix: list[str] = []
        self.unset: list[str] = []
        self.wrappers: list[str] = []
        self.ambiguous = False
        self.cleared = False
        self.chdir = ""
        self.direct = False  # watch -x: the words are run as they are
        words, i = list(seg), 0
        while i < len(words):
            w = words[i]
            if w in KEYWORDS:
                i += 1
            elif w == "function":
                i += 2
            elif w == "coproc":
                i += 2 if words[i + 2 : i + 3] == ["{"] else 1
            elif ASSIGN.match(w):
                self.prefix.append(w)
                i += 1
            elif os.path.basename(w) in WRAPPERS:
                self.wrappers.append(os.path.basename(w))
                i = self.options(words, i + 1)
            else:
                break
        self.argv = words[i:]

    def options(self, words: list[str], i: int) -> int:
        """Read the options of the wrapper just named; return the index of
        the command it runs."""
        name = self.wrappers[-1]
        short, names = WRAPPER_ARGS.get(name, ("", ""))
        long = names.split()
        skip = WRAPPER_POSITIONAL.get(name, 0)
        while i < len(words):
            w = words[i]
            if w == "--":
                return self.command(name, words, i + 1 + skip)
            if name in ("env", "sudo") and ASSIGN.match(w):
                self.prefix.append(w)
            elif name == "env" and w == "-":
                self.cleared = True
            elif not w.startswith("-") or w == "-":
                if not skip:
                    return self.command(name, words, i)
                skip -= 1
                if name == "flock" and words[i + 1 : i + 2] in (["-c"], ["--command"]):
                    words[i + 1 : i + 2] = ["sh", "-c"]  # flock runs it with sh -c
                    return i + 1
            elif w.startswith("--"):
                key, eq, val = w[2:].partition("=")
                if name == "watch" and len(key) > 1 and "exec".startswith(key):
                    self.direct = True
                key = pick(key, long)
                if name == "nice" and not key:
                    self.ambiguous = True
                if key and key != "ignore-environment" and not eq:
                    val = words[i + 1] if i + 1 < len(words) else ""
                    i += 1
                self.effect(name, key, val, words, i + 1)
            else:
                for k, ch in enumerate(w[1:], 2):
                    if name == "env" and ch == "i":
                        self.cleared = True
                    self.direct = self.direct or (name, ch) == ("watch", "x")
                    if ch in short:
                        val = w[k:]
                        if not val:
                            val = words[i + 1] if i + 1 < len(words) else ""
                            i += 1
                        self.effect(name, ch, val, words, i + 1)
                        break
            i += 1
        return i

    def command(self, name: str, words: list[str], i: int) -> int:
        """Index of the command the wrapper runs. watch, unless -x, joins the
        words and runs them with sh -c."""
        if name == "watch" and not self.direct and i < len(words):
            words[i:] = ["sh", "-c", " ".join(words[i:])]
        return i

    def effect(self, name: str, key: str, val: str, words: list[str], at: int) -> None:
        if name == "env" and key in ("u", "unset"):
            self.unset.append(val)
        elif name == "env" and key == "ignore-environment":
            self.cleared = True
        elif (name, key) in (
            ("env", "C"),
            ("env", "chdir"),
            ("sudo", "D"),
            ("sudo", "chdir"),
        ):
            self.chdir = val
        elif name == "env" and key in ("S", "split-string"):
            words[at:at] = split_words(val)
        elif name == "strace" and key in ("E", "env"):
            (self.prefix if "=" in val else self.unset).append(val)


def strip_wrappers(seg: list[str]) -> list[str]:
    return Command(seg).argv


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


def parallel_commands(args: list[str]) -> list[str]:
    """What GNU parallel may run: its options are many, so each word that is
    not an option, up to the first :::, is taken as a possible start of the
    command, which parallel runs in a shell."""
    end = next((k for k, w in enumerate(args) if w.startswith(":::")), len(args))
    return [" ".join(args[k:end]) for k in range(end) if not args[k].startswith("-")]


def inner_command(argv: list[str]) -> str | None:
    """The command text that eval, su, script -c, find -exec, parallel or a
    shell's -c runs, or None."""
    name = name_of(argv)
    if name == "eval":
        return " ".join(argv[1:])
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
    i = 1
    while i < len(argv):
        w = argv[i]
        i += 1
        if w in ("-", "--"):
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
            return ("set -k\n" if keyword else "") + w if run else None
    return None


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


def expand(seg: list[str], cwd: str) -> list[str]:
    """seg with each wildcard replaced by the file names it matches, sorted,
    as the shell does; a wildcard that matches nothing stays as it is."""
    out: list[str] = []
    for w in seg:
        if not (isinstance(w, Glob) and WILD.search(w.raw)):
            out.append(w)
            continue
        pat = "".join(
            glob.escape(ch.translate(UNMASK)) if PRIVATE.match(ch) else ch
            for ch in w.raw
        )
        pat = os.path.expanduser(pat) if pat.startswith("~") else pat
        # Python 3.9 lacks glob's root_dir. Keep the shell's relative spelling.
        if sys.version_info >= (3, 10):  # noqa: UP036 - hooks support 3.9
            hits = sorted(glob.glob(pat, root_dir=cwd or None))
        elif cwd and not os.path.isabs(pat):
            prefix = os.path.join(cwd, "")
            hits = sorted(
                h[len(prefix) :] for h in glob.glob(glob.escape(prefix) + pat)
            )
        else:
            hits = sorted(glob.glob(pat))
        for h in hits:
            m = Match(h)
            m.pattern = str(w)
            out.append(m)
        if not hits:
            out.append(w)
    return out


# Builtins that set (or unset) the variables they name, and the short options
# of each that take a value.
SETTERS = {
    "export": "",
    "declare": "",
    "typeset": "",
    "local": "",
    "readonly": "",
    "unset": "",
    "read": "adinNptu",
    "mapfile": "dnOsuCc",
    "readarray": "dnOsuCc",
}


def var_name(word: str) -> str:
    """The variable an assignment such as NAME=v, NAME+=v or NAME[1]=v sets."""
    return re.match(r"[^=+\[]*", word).group()


def names_set(argv: list[str]) -> list[str]:
    """The variables a builtin such as export, read, for or printf -v sets.
    For declare -n, the variable a name refers to counts as well."""
    name, args = name_of(argv), argv[1:]
    if name == "printf":
        for k, a in enumerate(args):
            if a == "-v":
                return args[k + 1 : k + 2]
            if a.startswith("-v"):
                return [a[2:]]
            if a == "--" or not a.startswith("-"):
                break
        return []
    if name in ("for", "select"):
        return args[:1]
    if name == "getopts":
        return args[1:2]
    if name not in SETTERS:
        return []
    takes, out, i = SETTERS[name], [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            out += args[i:]
            break
        if len(a) > 1 and a[0] in "-+":
            for k, ch in enumerate(a[1:], 2):
                if ch in takes:
                    val = a[k:]
                    if not val and i < len(args):
                        val, i = args[i], i + 1
                    if ch == "a":
                        out.append(val)
                    break
        else:
            out.append(a)
    names = [var_name(w) for w in out]
    nameref = any(a[:1] == "-" and "n" in a for a in args)
    if nameref and name in ("declare", "typeset", "local"):
        names += [w.partition("=")[2] for w in out if "=" in w]
    return names


# ---------------------------------------------------------------- git
# How git reads the options of the commands bash-guard.py checks: the long
# names of each, for pick(), as git takes any prefix of one.


def skips_hooks(args: list[str]) -> bool:
    """Whether the options hold --no-verify, or a prefix of it git takes."""
    for a in args:
        if a == "--":
            return False
        key = a.partition("=")[0]
        if len(key) > 5 and "--no-verify".startswith(key):
            return True
    return False


# Builtins, which no alias can stand in for: these need no alias lookup.
GIT_COMMON = set(
    [
        "add",
        "am",
        "apply",
        "bisect",
        "blame",
        "branch",
        "checkout",
        "cherry-pick",
        "clean",
        "clone",
        "commit",
        "config",
        "describe",
        "diff",
        "fetch",
        "format-patch",
        "grep",
        "init",
        "log",
        "ls-files",
        "merge",
        "notes",
        "pull",
        "push",
        "rebase",
        "reflog",
        "remote",
        "reset",
        "restore",
        "revert",
        "rev-parse",
        "shortlog",
        "show",
        "stage",
        "stash",
        "status",
        "submodule",
        "switch",
        "tag",
        "worktree",
    ]
)

# Long options of git add, in the order a prefix of one is read as.
ADD_LONG = [
    "all",
    "update",
    "no-ignore-removal",
    "ignore-removal",
    "no-all",
    "pathspec-from-file",
    "pathspec-file-nul",
    "force",
    "dry-run",
    "verbose",
    "interactive",
    "patch",
    "edit",
    "intent-to-add",
    "refresh",
    "ignore-errors",
    "ignore-missing",
    "renormalize",
    "chmod",
    "sparse",
    "no-warn-embedded-repo",
]
ADD_SAFE = {"--all", "--update", "--force", "--no-ignore-removal", "--sparse"}

# Long options of git commit; "all" first, as a prefix such as --al reads it.
COMMIT_LONG = [
    "all",
    "allow-empty",
    "allow-empty-message",
    "amend",
    "author",
    "branch",
    "cleanup",
    "date",
    "dry-run",
    "edit",
    "file",
    "fixup",
    "gpg-sign",
    "include",
    "interactive",
    "long",
    "message",
    "no-edit",
    "no-gpg-sign",
    "no-post-rewrite",
    "no-status",
    "null",
    "only",
    "patch",
    "pathspec-file-nul",
    "pathspec-from-file",
    "porcelain",
    "quiet",
    "reedit-message",
    "reset-author",
    "reuse-message",
    "short",
    "signoff",
    "squash",
    "status",
    "template",
    "trailer",
    "untracked-files",
    "verbose",
    "verify",
]
COMMIT_VALUE = set(
    [
        "message",
        "file",
        "reuse-message",
        "reedit-message",
        "template",
        "author",
        "date",
        "fixup",
        "squash",
        "trailer",
        "cleanup",
        "pathspec-from-file",
    ]
)
COMMIT_WITH_ARG = set("mFcCt")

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

# git config's subcommands (git 2.46 and later), and its long options in the
# order a prefix of one is read as.
CONFIG_MODES = [
    "get",
    "list",
    "set",
    "unset",
    "edit",
    "rename-section",
    "remove-section",
]
CONFIG_LONG = [
    "get",
    "get-all",
    "get-regexp",
    "get-urlmatch",
    "get-color",
    "get-colorbool",
    "list",
    "unset",
    "unset-all",
    "add",
    "replace-all",
    "rename-section",
    "remove-section",
    "edit",
    "global",
    "system",
    "local",
    "worktree",
    "file",
    "blob",
    "type",
    "default",
    "comment",
    "value",
    "url",
    "fixed-value",
    "bool",
    "int",
    "bool-or-int",
    "bool-or-str",
    "path",
    "expiry-date",
    "null",
    "name-only",
    "includes",
    "no-includes",
    "show-origin",
    "show-scope",
    "all",
]
CONFIG_READS = set(
    [
        "get",
        "get-all",
        "get-regexp",
        "get-urlmatch",
        "get-color",
        "get-colorbool",
        "list",
    ]
)
CONFIG_WRITES = {"unset", "unset-all", "add", "replace-all", "remove-section"}
CONFIG_VALUE = {"file", "blob", "type", "default", "comment", "value", "url"}
CONFIG_SHORT = {"e": "edit", "l": "list", "z": "null", "f": "file"}

# Long options of git push; "all" first, as a prefix such as --al reads it.
PUSH_LONG = [
    "all",
    "branches",
    "mirror",
    "atomic",
    "delete",
    "dry-run",
    "exec",
    "follow-tags",
    "force",
    "force-if-includes",
    "force-with-lease",
    "ipv4",
    "ipv6",
    "no-atomic",
    "no-force-with-lease",
    "no-recurse-submodules",
    "no-signed",
    "no-thin",
    "no-verify",
    "porcelain",
    "progress",
    "prune",
    "push-option",
    "quiet",
    "receive-pack",
    "recurse-submodules",
    "repo",
    "set-upstream",
    "signed",
    "tags",
    "thin",
    "verbose",
    "verify",
]
PUSH_VALUE = {"repo", "push-option", "receive-pack", "exec", "recurse-submodules"}

# The git commands that run hooks or push, and the options of each that must
# have a value (short letters, long names written out in full). A word known
# only at run time may be such a value; anywhere else it could be --no-verify
# or a refspec. The value of push --repo is the remote, and that of rebase
# --exec is a command: neither is listed.
RUNTIME_VALUES = {
    "commit": (
        "mFcCt",
        "message file reuse-message reedit-message template author date fixup "
        "squash trailer cleanup",
    ),
    "merge": ("mFsX", "message file strategy strategy-option into-name cleanup"),
    "pull": ("sX", "strategy strategy-option depth upload-pack"),
    "rebase": ("sX", "onto strategy strategy-option whitespace"),
    "am": ("", "patch-format directory exclude include whitespace resolvemsg"),
    "cherry-pick": ("mX", "mainline strategy strategy-option cleanup"),
    "revert": ("mX", "mainline strategy strategy-option cleanup"),
    "push": ("o", "push-option receive-pack exec recurse-submodules"),
}


def runtime_arg(sub: str, args: list[str]) -> str | None:
    """The first argument of git `sub` known only at run time that is not
    the value of an option listed in RUNTIME_VALUES, or None."""
    short, names = RUNTIME_VALUES[sub]
    long = names.split()
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        at = runtime(a)
        if at < 0:
            if a == "--":
                return next((w for w in args[i:] if runtime(w) >= 0), None)
            if (a[:2] == "--" and a[2:] in long) or (
                len(a) == 2 and a[0] == "-" and a[1] in short
            ):
                i += 1  # the option's value, whatever it is
            continue
        if a[:2] == "--" and "=" in a[:at] and a[2:].partition("=")[0] in long:
            continue
        if a[:1] == "-" and a[1:2] in short and at >= 2:
            continue
        return a
    return None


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


INTERP = re.compile(r"^(python3?(\.\d+)?|perl|ruby|node)$")
STDIN_PATH = re.compile(r"^/(dev/stdin|dev/fd/\d+|proc/self/fd/\d+)$")


def reads_stdin_code(argv: list[str]) -> bool:
    """Whether a shell or interpreter reads its code from stdin."""
    name = name_of(argv)
    if name in SHELLS:
        for a in argv[1:]:
            if a == "-c":
                return False
            if a in ("-s", "--"):
                return True
            if not a.startswith("-"):
                return False
        return True
    if INTERP.match(name):
        for a in argv[1:]:
            if a in ("-c", "-e", "-m", "-E", "--eval", "-p"):
                return False
            if a == "-":
                return True
            if not a.startswith("-"):
                return False
        return True
    return name == "source" or name == "."


def info_only(argv: list[str]) -> bool:
    """Does a shell or interpreter only print its version or help? Only
    fed_code() reads it: the fetch group still counts `| bash --version`."""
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
    """Does xargs run the command, giving it file names, not code?"""
    return any(os.path.basename(str(w)) == "xargs" for w in seg[: len(seg) - len(argv)])
