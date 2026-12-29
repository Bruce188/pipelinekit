"""Reads a bash command line the way bash does, and the options of git
commands the way git does, for bash-guard.py.

pipelines() takes the quotes, escapes, comments, here-documents and brace
lists apart and splits the line into pipelines of argv lists; the commands
inside substitutions (`$(...)`, backticks, `<(...)`, `$((...))`) and inside
unquoted here-document bodies come back as extra pipelines. Each argv is a
Seg, which also holds what the line itself writes to that command's stdin.
Command() takes the assignments and wrappers (sudo, env, timeout, ...) off the
front of an argv. A word the shell may still replace with file names comes
back as a Glob; expand() reads it against the files that are there. A line
that cannot be read raises ParseError.

Stdlib only. bash-guard.py and shellrun.py, which reads the text that `bash
-c`, `eval`, `find -exec` and the like run, import it from the same directory.
"""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import shlex

# The characters the shell reads specially. prepare() swaps each one that is
# quoted or escaped for a private-use character, so that the word split keeps
# it inside its word and sees only the unquoted ones; UNMASK swaps them back.
MASKED = "();<>|&\n'\" \t\r#\\*?[{@!+,}.$"
MASK = {c: chr(0xE000 + n) for n, c in enumerate(MASKED)}
QUOTE = "\ue0ff"  # marks a quoted string, so that '' stays an (empty) word
DYN = "\ue0fe"  # marks where the shell expands: $NAME, ${...}, $(...), `...`
FD_VAR = "\ue0fd"  # marks the NAME of a {NAME}>file, which the shell sets
UNMASK = {ord(v): k for k, v in MASK.items()} | {ord(c): None for c in QUOTE + DYN}
PRIVATE = re.compile("[\ue000-\ue0ff]")
PUNCT = set("();<>|&\n")
SEPS = set(";&|\n()")
WORD_END = set(" \t\r\n;&|()<>")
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
# What may stand before a redirection: 2>x, {fd}>x, {fd[1]}>x.
DESCRIPTOR = re.compile(r"[0-9]+|\{(\w+)(?:\[[^]]*\])?\}")
# The operators: a run of those that end a command, or one redirection.
OPERATORS = re.compile(
    r"(?:&&|\|\||\|&|;;&|;;|;&|&(?!>)|[;|()\n])+|&>>?|<<<|<<|<>|[<>]&|>>|>\||[<>]"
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


class Filled(Expands):
    """A word or a command text in which xargs, find -exec or parallel puts an
    argument at run time: `repl` is the pattern of the placeholder. `fed`, on
    a text another command runs, is what the line writes to its stdin."""

    repl = ""
    fed = ""


class Seg(list):
    """The words of one command. `fed` is the text the line writes to its
    stdin: a here-document, a here-string, or what echo or printf pipes in.
    `sets` names the variables that its {NAME}>file redirections set."""

    fed = ""
    sets: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()


def runtime(word: str) -> int:
    """Where in `word` the first run-time expansion starts, or -1."""
    return getattr(word, "at", -1)


def fill(text: str, repl: str) -> str:
    """`text`, as a Filled when it holds a placeholder that `repl` matches."""
    hit = re.search(repl, text) if repl else None
    if not hit:
        return text
    word = Filled(text)
    word.repl = repl
    at = runtime(text)
    word.at = hit.start() if at < 0 else min(at, hit.start())
    return word


def joined(words: list[str], sep: str = " ") -> str:
    """The words as one text, a Filled when one of them is."""
    found = [w.repl for w in words if isinstance(w, Filled)]
    return fill(sep.join(words), "|".join(dict.fromkeys(found)))


BRACES = r"\{\}"
ADDED = fill("{}", BRACES)  # stands for an argument added at run time


def word_of(w: str) -> str:
    """The word that the masked token text `w` makes."""
    word = Glob(w) if GLOBBED.search(w) else w.translate(UNMASK)
    if DYN in w:
        word = word if isinstance(word, Glob) else Expands(word)
        word.at = len(w[: w.index(DYN)].translate(UNMASK))
    return word


def rejoin(words: list[str], quoted: bool = False) -> str:
    """Command text that the shell reads back as `words`; a word expanded at
    run time is left as written, so that it still is, unless `quoted`."""
    out = []
    for w in words:
        plain = quoted or runtime(w) < 0 or not re.search("[$`<>]", w)
        out.append(fill(shlex.quote(w), getattr(w, "repl", "")) if plain else w)
    return joined(out)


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


def heredoc(
    cmd: str, i: int, pending: list[tuple[str, bool, bool, int]], docs: list[str]
) -> None:
    """Note the here-document whose << is at cmd[i]: its delimiter, whether
    the delimiter is quoted (the body is then plain text), whether it is <<-
    (tabs before a line are ignored) and its place in `docs`, where the
    body goes."""
    m = DELIM.match(cmd, i)
    if m:
        delim = re.sub(r"\\(.)|['\"]", r"\1", m[2])
        pending.append((delim, delim != m[2], bool(m[1]), len(docs)))
    docs.append("")


def bodies(
    cmd: str,
    i: int,
    pending: list[tuple[str, bool, bool, int]],
    subs: list[str] | None,
    docs: list[str],
) -> int:
    """Read the bodies of the pending here-documents from the line after the
    newline at cmd[i] into `docs`. The substitutions in an unquoted body go to
    `subs`. Returns the index of the newline that ends the last delimiter
    line."""
    for delim, quoted, dash, at in pending:
        lines = []
        while i < len(cmd):
            end = cmd.find("\n", i + 1)
            end = len(cmd) if end < 0 else end
            line, i = cmd[i + 1 : end], end
            line = line.lstrip("\t") if dash else line
            if line == delim:
                break
            lines.append(line)
        docs[at] = "\n".join(lines)
        if not quoted and subs is not None:
            subs += prepare(docs[at], here=True)[1]
            docs[at] = re.sub(r"\\(?:\n|([\\$`]))", r"\1", docs[at])
    pending.clear()
    return i


def closing(cmd: str, i: int, pair: str = "()") -> int:
    """Index of the bracket that closes the one just before cmd[i], or len(cmd)."""
    depth, quote = 1, ""
    pending: list[tuple[str, bool, bool, int]] = []
    docs: list[str] = []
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
            heredoc(cmd, i, pending, docs)
            i += 1
        elif c == "\n" and pending:
            i = bodies(cmd, i, pending, None, docs)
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


def drop_descriptor(out: list[str]) -> None:
    """Take the file number (2>x) or variable ({fd}>x) glued to a redirection
    off the end of `out`; a quoted or escaped one is a word of its own. The
    variable is left behind as a marked word."""
    k = len(out)
    while k and out[k - 1][-1:] not in WORD_END:
        k -= 1
    m = DESCRIPTOR.fullmatch("".join(out[k:]))
    if m:
        out[k:] = [f" {FD_VAR}{m[1]} " if m[1] else " "]


def arithmetic(cmd: str, i: int) -> int:
    """Where the )) that ends the (( at cmd[i] is, or 0 when the (( opens two
    subshells."""
    end = closing(cmd, i + 2)
    return end if cmd.startswith("))", end) else 0


def prepare(cmd: str, here: bool = False) -> tuple[str, list[str], list[str]]:
    """Read quotes, escapes, comments and here-documents as the shell does.
    Returns the text for tokenize(), with what was quoted masked, the commands
    inside the substitutions ($(...), `...`, <(...), >(...), $[...]) and
    extglobs, and the body of each here-document. `here` reads an unquoted
    here-document body."""
    out: list[str] = []
    subs: list[str] = []
    docs: list[str] = []
    pending: list[tuple[str, bool, bool, int]] = []
    dq = here
    i, n = 0, len(cmd)
    while i < n:
        c, nxt = cmd[i], cmd[i + 1 : i + 2]
        if not dq and c in "<>" and nxt != "(":
            drop_descriptor(out)
        if c == "\\":
            if dq and nxt not in ("$", "`", '"', "\\", "\n"):
                out.append(MASK[c])
                i += 1
                continue
            if nxt != "\n":  # a line continuation is dropped
                out.append(QUOTE + MASK.get(nxt, nxt) if nxt else MASK[c])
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
        elif (
            not dq
            and c == "("
            and out
            and out[-1] == "="
            and re.search(r"(?:^|[\s;|&(])\w+\+?=$", cmd[:i])
            and (end := closing(cmd, i + 1)) < n
        ):
            subs += prepare(cmd[i + 1 : end])[1]
            out.append(masked(cmd[i : end + 1]))
            i = end + 1
        elif c == "$" and nxt == "{" and (end := closing(cmd, i + 2, "{}")) < n:
            # Offsets and subscripts may contain blanks and shell operators.
            subs += prepare(cmd[i + 2 : end], here=True)[1]
            out.append(DYN + masked(cmd[i : end + 1]))
            i = end + 1
        elif (
            not dq
            and c == "["
            and out
            and re.search(r"\w$", out[-1])
            and (end := closing(cmd, i + 1, "[]")) < n
            and cmd.startswith(("=", "+="), end + 1)
            and re.search(r"(?:^|[\s;|&(])[a-zA-Z_]\w*$", cmd[:i])
        ):
            subs += prepare(cmd[i + 1 : end], here=True)[1]
            out.append(masked(cmd[i : end + 1]))
            i = end + 1
        elif c == "`":
            end = i + 1
            while end < n and cmd[end] != "`":
                end += 2 if cmd[end] == "\\" else 1
            subs.append(re.sub(r"\\([\\`$])", r"\1", cmd[i + 1 : end]))
            out.append(DYN + masked(cmd[i : end + 1]))
            i = end + 1
        elif not dq and c == "#" and (not out or out[-1][-1:] in WORD_END):
            end = cmd.find("\n", i)
            i = n if end < 0 else end
        elif not dq and c == "(" and out and out[-1] in ("@", "!", "+", "*", "?"):
            end = closing(cmd, i + 1)  # an extglob such as @(...)
            subs.append(cmd[i + 1 : end])
            out.append(masked(cmd[i : end + 1]))
            i = end + 1
        elif not dq and c == nxt == "(" and (end := arithmetic(cmd, i)):
            # A command of its own, with one word: a << in it is no here-document.
            subs += prepare(cmd[i + 2 : end], here=True)[1]
            out.append(f"\n{masked('((')} {QUOTE}{masked(cmd[i + 2 : end])}\n")
            i = end + 2
        elif not dq and cmd.startswith("<<", i):
            here_string = cmd.startswith("<<<", i)
            if not here_string:
                heredoc(cmd, i, pending, docs)
            out.append(cmd[i : i + 2 + here_string])
            i += 2 + here_string
        elif not dq and c == "\n" and pending:
            out.append(c)
            i = bodies(cmd, i, pending, subs, docs)
        else:
            if c == "$" and EXPANDS.match(nxt):
                out.append(DYN)
            out.append(MASK.get(c, c) if dq else c)
            i += 1
    if dq and not here:
        raise ParseError(UNCLOSED)
    return "".join(out), subs, docs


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


def pipelines(cmd: str) -> list[list[list[str]]]:
    """Split a command line into pipelines of segments (argv lists). The
    commands inside substitutions and here-documents come back as extra
    pipelines. Raises ParseError if the text can't be read."""
    if PRIVATE.search(cmd):
        raise ParseError(PRIVATE_MSG, PRIVATE_STEP)
    text, subs, docs = prepare(cmd)
    try:
        toks = tokenize(text)
    except ValueError as exc:
        raise ParseError(f"could not parse the command ({exc})") from None
    repl = getattr(cmd, "repl", "")
    out: list[list[list[str]]] = []
    pipe: list[list[str]] = []
    seg = Seg()
    flow = Flow(getattr(cmd, "fed", ""))
    redirect = ""
    budget = [256]
    for tok in toks:
        ops = bool(tok) and set(tok) <= PUNCT
        for t in OPERATORS.findall(tok) if ops else [tok]:
            if (
                ops
                and t in ("&&", "||", "(", ")")
                and "[[" in seg
                and "]]" not in seg
                and all(w in KEYWORDS for w in seg[: seg.index("[[")])
            ):
                seg.append(t)
            elif ops and set(t) <= SEPS:
                redirect = ""
                if seg.sets and not seg:
                    seg.append(":")  # {NAME}>file alone sets it as well
                flow.end(seg, t)
                if seg.inputs and not seg:
                    seg.append(":")
                if seg:
                    pipe.append(seg)
                seg = Seg()
                if t.lstrip(")") not in ("|", "|&") and pipe:
                    out.append(pipe)
                    pipe = []
            elif ops:  # a redirection: drop it and its target
                redirect = t
                if t == "<<":
                    seg.fed = fill(docs.pop(0), repl) if docs else ""
                    seg.inputs += (seg.fed,)
            elif t[:1] == FD_VAR:
                seg.sets += (t[1:],)
            elif redirect:
                if redirect == "<<<":
                    seg.fed = fill(t.translate(UNMASK), repl)
                    seg.inputs += (seg.fed,)
                elif redirect == "<" and t.startswith(DYN + MASK["<"]):
                    seg.fed = shown_by(t.translate(UNMASK)[2:-1])
                redirect = ""
            else:
                for w in braces(t, budget):
                    if w:  # an unquoted word a brace list leaves empty is dropped
                        seg.append(fill(word_of(w), repl))
    if seg.sets and not seg:
        seg.append(":")
    flow.end(seg, "")
    if seg.inputs and not seg:
        seg.append(":")
    if seg:
        pipe.append(seg)
    if pipe:
        out.append(pipe)
    return out + [p for sub in subs for p in pipelines(fill(sub, repl))]


def split_words(text: str) -> list[str]:
    """The words of a git alias."""
    try:
        return [fill(w, getattr(text, "repl", "")) for w in shlex.split(text)]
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
        "aCcDghpRrTtUu",
        "close-from login-class chdir group host prompt chroot role type "
        "command-timeout other-user user",
    ),
    "doas": ("uC", ""),
    "pkexec": ("", "user"),
    "env": ("auCSP", "argv0 unset chdir split-string ignore-environment"),
    "nice": ("n", "adjustment"),
    "timeout": ("sk", "signal kill-after"),
    "stdbuf": ("ioe", "input output error"),
    "xargs": (
        "aEdIJLnPRsS",
        "arg-file delimiter max-args max-lines max-procs "
        "max-chars process-slot-var replace",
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
        "fault inject status argv0 trace-fds decode-pids kvm stack-trace-frame-limit "
        "summary-syscall-overhead summary-sort-by summary-columns syscall-limit "
        "summary stack-trace",
    ),
    "ltrace": (
        "aADeFlnopsuwx",
        "align library output indent config debug where",
    ),
    "watch": ("nq", "interval equexit"),
}
# The words a wrapper reads before the command: timeout's DURATION, flock's
# lock file, chroot's NEWROOT, taskset's mask and chrt's priority.
WRAPPER_POSITIONAL = {"timeout": 1, "flock": 1, "chroot": 1, "taskset": 1, "chrt": 1}
ASSIGN = re.compile(r"[A-Za-z_]\w*(\[(?:[^\[\]]|\[[^]]*\])*\])?\+?=")
KEYWORDS = {"{", "}", "!", "if", "then", "else", "elif", "do", "while", "until"}
KEYWORDS |= {"fi", "done", "esac"}
OPENERS = {"{", "if", "while", "until", "for", "select", "case"}
COMPOUND = OPENERS | {"[["}


def pick(key: str, names: list[str] | tuple[str, ...]) -> str:
    """The long option `key` (with or without its --) names, as getopt reads
    it: the exact name, else the first name it is a prefix of, else ""."""
    key = key.removeprefix("--")
    if key in names:
        return key
    return next((n for n in names if n.startswith(key)), "") if key else ""


def name_of(argv: list[str]) -> str:
    return os.path.basename(argv[0]) if argv else ""


def as_git(argv: list[str]) -> list[str]:
    """`argv`, with a program of git's exec path that has a rule here, such as
    /usr/lib/git-core/git-push, written as `git push`."""
    name = name_of(argv)
    if name[:4] != "git-" or name[4:] not in GIT_RULED or isinstance(argv[0], Glob):
        return argv
    return argv if runtime(argv[0]) >= 0 else ["git", name[4:], *argv[1:]]


class Command:
    """One segment taken apart: the assignments in front of the command and
    in env or sudo (`prefix`), what env unsets or clears, the wrappers it runs
    under, the directory env -C or sudo -D moves to, and the argv that runs."""

    def __init__(self, seg: list[str]) -> None:
        self.prefix: list[str] = []
        self.unset: list[str] = []
        self.wrappers: list[str] = []
        self.cleared = False
        self.chdir = ""
        self.direct = False  # watch -x: the words are run as they are
        self.repl = ""  # xargs -I: the pattern of the word it replaces
        self.added = 2  # how many words xargs adds: one (-n 1), or two for more
        self.shell = False  # sudo -s or -i: a shell runs what follows
        self.sets = getattr(seg, "sets", ())  # by coproc NAME or {NAME}>file
        words, i = list(seg), 0
        while i < len(words):
            w = words[i]
            if w in KEYWORDS:
                i += 1
            elif w == "function":
                i += 2
            elif w == "coproc":
                group = words[i + 2 : i + 3]  # a NAME stands only before one
                if not group or group[0] in COMPOUND:
                    self.sets += tuple(words[i + 1 : i + 2])
                i += 2 if group and group[0] in COMPOUND else 1
            elif ASSIGN.match(w):
                self.prefix.append(w)
                i += 1
            elif os.path.basename(w) in WRAPPERS:
                self.wrappers.append(os.path.basename(w))
                i = self.options(words, i + 1)
            else:
                break
        self.argv = Seg(as_git(words[i:]) or ["sh"] * self.shell)
        self.argv.fed = getattr(seg, "fed", "")

    def options(self, words: list[str], i: int) -> int:
        """Read the options of the wrapper just named; return the index of
        the command it runs."""
        name = self.wrappers[-1]
        short, names = WRAPPER_ARGS.get(name, ("", ""))
        long = names.split()
        skip = WRAPPER_POSITIONAL.get(name, 0)
        while i < len(words):
            w = words[i]
            if name == "flock" and not skip and w in ("-c", "--command"):
                words[i : i + 1] = ["sh", "-c"]
                return i
            if w == "--":
                i += 1 + skip
                skip = 0
                if name != "flock" and not (
                    name == "env" and words[i : i + 1] == ["-"]
                ):
                    return self.command(name, words, i)
                continue
            if name in ("env", "sudo") and ASSIGN.match(w):
                self.prefix.append(w)
            elif name == "env" and w == "-":
                self.cleared = True
            elif not w.startswith("-") or w == "-":
                if not skip:
                    return self.command(name, words, i)
                skip -= 1
            elif w.startswith("--"):
                key, eq, val = w[2:].partition("=")
                if name == "watch" and len(key) > 1 and "exec".startswith(key):
                    self.direct = True
                if name == "sudo" and key in ("shell", "login"):
                    self.shell = True
                key = pick(key, long)
                if (
                    key
                    and key
                    not in ("ignore-environment", "replace", "summary", "stack-trace")
                    and not eq
                ):
                    val = words[i + 1] if i + 1 < len(words) else ""
                    i += 1
                self.effect(name, key, val, words, i + 1)
            else:
                for k, ch in enumerate(w[1:], 2):
                    if (name, ch) in (("env", "i"), ("exec", "c")):
                        self.cleared = True
                    self.direct = self.direct or (name, ch) == ("watch", "x")
                    self.shell = self.shell or (ch in "si" and name in ("sudo", "doas"))
                    if name == "xargs" and ch in "iel":  # -i[R]: the rest is its value
                        self.effect(name, ch, w[k:], words, i + 1)
                        break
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
        words and runs them with sh -c. xargs adds words, or puts them in
        place of the one -I names."""
        if name == "watch" and not self.direct and i < len(words):
            words[i:] = ["sh", "-c", joined(words[i:])]
        elif name == "xargs" and self.repl:
            words[i:] = [fill(w, self.repl) for w in words[i:]]
        elif name == "xargs" and i < len(words):
            words += [ADDED] * self.added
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
            from shellrun import env_split

            words[at:at] = env_split(val)
        elif name == "strace" and key in ("E", "env"):
            (self.prefix if "=" in val else self.unset).append(val)
        elif name == "xargs" and key in ("I", "i", "J", "replace"):
            self.repl = re.escape(val or "{}")
        elif name == "xargs" and key in ("n", "max-args"):
            self.added = 1 if val == "1" else 2


def strip_wrappers(seg: list[str]) -> list[str]:
    return Command(seg).argv


ESCAPE = re.compile(
    r"\\(?:0?[0-7]{1,3}|x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}"
    r"|[abefnrtv\\])"
)
FORMAT = re.compile(r"(%(?:%|[-+ #0]*[\d*]*(?:\.[\d*]*)?(?:\([^)]*\))?[a-zA-Z]))")


def unescape(text: str) -> str:
    """`text` with the escapes of echo -e and printf read."""
    return ESCAPE.sub(lambda m: ansi_c(re.sub(r"^\\0(?=.)", r"\\", m[0])), text)


def printed(args: list[str]) -> str:
    """What printf writes for `args`, without the padding."""
    args = args[1:] if args[:1] == ["--"] else args
    if not args or args[0].startswith("-v"):
        return ""
    parts, rest, out = FORMAT.split(unescape(args[0])), list(args[1:]), []
    while True:
        for k, part in enumerate(parts):
            if k % 2 and part != "%%":
                val = rest.pop(0) if rest else ""
                val = unescape(val) if part[-1] == "b" else val
                cut = re.search(r"\.(\d+)[sb]$", part)
                out.append(
                    val[: int(cut[1]) if cut else 1 if part[-1] == "c" else None]
                )
            else:
                out.append("%" if k % 2 else part)
        if not rest or not any(p != "%%" for p in parts[1::2]):
            return "".join(out)


def written(seg: list[str]) -> str:
    """What a command of the line writes to stdout, as far as the line itself
    says it: the text of echo or printf, or what cat or tee passes on."""
    argv = Command(seg).argv
    name, args = name_of(argv), argv[1:]
    if name == "echo":
        while args and re.fullmatch("-[neE]+", args[0]):
            args = args[1:]
        text = " ".join(args)
        # Shells differ in whether echo reads escapes without -e.
        read = unescape(text)
        text = text if read == text else f"{text}\n{read}"
    elif name == "printf":
        text = printed(args)
    elif name == "tee" or (
        name == "cat" and all(a[:1] == "-" or a == "/dev/stdin" for a in args)
    ):
        return argv.fed
    else:
        return ""
    return fill(text, getattr(joined(args), "repl", ""))


def shown_by(text: str) -> str:
    """What the command text inside <(...) writes, as written() reads it."""
    return joined([written(p[-1]) for p in pipelines(text)], "\n")


CLOSERS = {"}", "fi", "done", "esac"}


class Flow:
    """Follows the stdin of the commands of one line, through its pipes and
    its groups (`(...)`, `{ ...; }`, if, loops), and sets Seg.fed."""

    def __init__(self, fed: str) -> None:
        self.fed = fed  # the stdin of the line itself
        self.segs: list[Seg] = []
        self.groups: list[tuple[str, int, str]] = []  # opener, first seg, stdin
        self.piped: str | None = None  # what the pipe before this command holds
        self.closed = -1  # the first seg of the group that has just ended

    def stdin(self) -> str:
        if self.piped is not None:
            return self.piped
        return self.groups[-1][2] if self.groups else self.fed

    def open(self, kind: str) -> None:
        self.groups.append((kind, len(self.segs), self.stdin()))
        self.piped = None

    def close(self, paren: bool) -> None:
        if self.groups and (self.groups[-1][0] == "(") == paren:
            self.closed = self.groups.pop()[1]

    def end(self, seg: Seg, op: str) -> None:
        """`seg` has ended, at the run of operators `op`."""
        fed = seg.fed
        if seg:
            self.closed = -1
            for w in seg:
                if w in OPENERS:
                    self.open(w)
                elif w in CLOSERS:
                    self.close(False)
                elif w not in KEYWORDS:
                    break
            seg.fed = fed or self.stdin()
            self.piped = None
            self.segs.append(seg)
        if fed and self.closed >= 0:  # `{ ...; } <<EOF`: the group reads it
            for s in self.segs[self.closed :]:
                s.fed = s.fed or fed
        for o in re.findall(r"\|\||\|&?|.", op, re.S):
            if o == "(":
                self.open(o)
            elif o == ")":
                self.close(True)
            elif o in ("|", "|&"):
                last = self.segs[self.closed if self.closed >= 0 else -1 :]
                self.piped = joined([w for s in last if (w := written(s))], "\n")
            elif o != "\n" or self.piped is None:  # a pipe goes on after a newline
                self.piped, self.closed = None, -1


def expand(seg: list[str], cwd: str) -> list[str]:
    """seg with each wildcard replaced by the file names it matches, sorted,
    as the shell does; a wildcard that matches nothing stays as it is."""
    out = Seg()
    out.inputs = getattr(seg, "inputs", ())
    out.fed, out.sets = getattr(seg, "fed", ""), getattr(seg, "sets", ())
    for w in seg:
        if not (isinstance(w, Glob) and WILD.search(w.raw)):
            out.append(w)
            continue
        pat = "".join(
            glob.escape(ch.translate(UNMASK)) if PRIVATE.match(ch) else ch
            for ch in w.raw
        )
        pat = os.path.expanduser(pat) if pat.startswith("~") else pat
        # glob's root_dir= needs Python 3.10.
        root = "" if os.path.isabs(pat) else os.path.join(cwd, "")
        hits = sorted(h[len(root) :] for h in glob.glob(glob.escape(root) + pat))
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

# Builtins that set the variable one option names: that option, then the others
# that take a value.
NAME_OPTION = {"printf": "v", "wait": "p", "compgen": "VAGWPSFCXo"}


def var_name(word: str) -> str:
    """The variable an assignment such as NAME=v, NAME+=v or NAME[1]=v sets."""
    return re.match(r"[^=+\[]*", word).group()


def names_set(argv: list[str]) -> list[str]:
    """The variables a builtin such as export, read, for or printf -v sets.
    For declare -n, the variable a name refers to counts as well."""
    name, args = name_of(argv), argv[1:]
    if name in NAME_OPTION:
        names, takes = [], NAME_OPTION[name]
        while args and args[0][:1] == "-" and args[0] != "--":
            a, args = args[0], args[1:]
            k = next((k for k, ch in enumerate(a) if ch in takes), 0)
            if k and k == len(a) - 1:
                a, args = a + "".join(args[:1]), args[1:]
            if k and a[k] == takes[0]:
                names.append(var_name(a[k + 1 :]))
        return names
    if name in ("for", "select"):
        return args[:1]
    if name == "getopts":
        return args[2:3] if args[:1] == ["--"] else args[1:2]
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


NO_VERIFY = ["-n", *("--no-verify"[:n] for n in range(6, 12))]
BRACKET = re.compile(r"\[[!^]?\]?[^\]]*\]")


def may_be_option(word: Glob) -> bool:
    """Whether the shell may put an option in place of `word`: it starts with a
    dash, or with a bracket expression or extglob that can match one, or it is
    a wildcard that fits --no-verify. A lone * stands for file names."""
    raw = word.raw.replace(QUOTE, "").replace("[^", "[!")
    if word[:1] == "-" or raw[1:2] == MASK["("]:
        return True
    first = BRACKET.match(raw)
    if first:
        return "[:" in raw or fnmatch.fnmatchcase("-", first.group())
    if raw[:1] not in ("*", "?") or not raw.strip("*"):
        return False
    return any(fnmatch.fnmatchcase(o, raw.translate(UNMASK)) for o in NO_VERIFY)


def globbed_option(argv: list[str], sub: str, args: list[str]) -> bool:
    """Whether a wildcard stands in git's own options, in an option of the
    subcommand or in an argument of git push, where the files it matches now
    may not be those it matches when the command runs."""
    if sub == "push" and any(isinstance(a, (Glob, Match)) for a in args):
        return True
    return any(isinstance(a, Glob) for a in argv[1 : len(argv) - len(args)]) or any(
        isinstance(a, Glob) and may_be_option(a) for a in args
    )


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


BULK_PATHSPECS = set(
    [".", "./", ":/", ":", "*", "-A", "--all", "-u", "--update", "--no-ignore-removal"]
)


def bulk_spec(spec: str) -> bool:
    """A pathspec that names many files: `.`, `*`, `:/`, or a wildcard the
    shell turned into file names."""
    return spec in BULK_PATHSPECS or getattr(spec, "pattern", "") in BULK_PATHSPECS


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
    "unified",
    "inter-hunk-context",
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
        "unified",
        "inter-hunk-context",
        "pathspec-from-file",
    ]
)
COMMIT_WITH_ARG = set("mFcCtU")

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

# Required values, optional (attached only) values, and required values
# the guard must see. Single letters are short options. Include competing
# flags in the last column to rule out ambiguous long prefixes.
RUNTIME_VALUES = {
    "commit": (
        "m F c C t U message file reuse-message reedit-message template author date "
        "fixup squash trailer cleanup unified inter-hunk-context",
        "S u gpg-sign untracked-files",
        "pathspec-from-file",
        " ".join(COMMIT_LONG),
    ),
    "push": (
        "o push-option recurse-submodules",
        "signed force-with-lease",
        "repo receive-pack exec",
        " ".join(PUSH_LONG),
    ),
    "merge": (
        "m F s X message file strategy strategy-option into-name cleanup",
        "S gpg-sign log",
        "",
        "stat summary squash signoff compact-summary commit continue ff",
    ),
    "pull": (
        "s X o strategy strategy-option cleanup depth deepen shallow-since "
        "shallow-exclude "
        "refmap server-option negotiation-tip negotiation-restrict negotiation-include",
        "S r j gpg-sign rebase jobs recurse-submodules log signoff",
        "upload-pack",
        "stat squash show-forced-updates set-upstream compact-summary commit dry-run",
    ),
    "rebase": (
        "s X C strategy strategy-option onto trailer whitespace empty",
        "S r gpg-sign rebase-merges",
        "x exec",
        "stat signoff skip show-current-patch edit-todo reset-author-date "
        "rerere-autoupdate root reschedule-failed-exec reapply-cherry-picks",
    ),
    "am": (
        "C p patch-format directory exclude include whitespace resolvemsg "
        "quoted-cr empty",
        "S gpg-sign show-current-patch",
        "",
        "interactive ignore-date quiet quit resolved reject retry signoff "
        "scissors skip",
    ),
    "cherry-pick": (
        "m X mainline strategy strategy-option cleanup empty",
        "S gpg-sign",
        "",
        "commit continue edit signoff skip",
    ),
    "revert": (
        "m X mainline strategy strategy-option cleanup",
        "S gpg-sign",
        "",
        "commit continue signoff skip",
    ),
}


# The git commands with a rule, for as_git().
GIT_RULED = {"add", "bisect", "commit-tree", "config", "difftool", "fast-import"}
GIT_RULED |= {"remote", "stage", "submodule", "update-index", *RUNTIME_VALUES}


def runtime_arg(sub: str, args: list[str]) -> str | None:
    """The first run-time argument outside a safe option value, if any."""
    required, optional, checked, flags = RUNTIME_VALUES[sub]
    required, optional, checked = required.split(), optional.split(), checked.split()
    values = required + optional + checked
    long = {n for n in values + flags.split() if len(n) > 1}
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        at = runtime(a)
        prefix = a if at < 0 else a[:at]
        if a == "--":
            return next((w for w in args[i:] if runtime(w) >= 0), None)
        name = ""
        attached = False
        if prefix.startswith("--"):
            key, eq, _ = prefix[2:].partition("=")
            attached = bool(eq)
            matches = [n for n in long if n.startswith(key)]
            if key in long or len(matches) == 1:
                name = key if key in long else matches[0]
        elif prefix.startswith("-"):
            for k, ch in enumerate(prefix[1:], 2):
                if ch in values:
                    name, attached = ch, k < len(a)
                    break
        if at >= 0:
            if not attached or name not in required + optional:
                return a
        elif not attached and name in required + checked and i < len(args):
            # A literal value may itself look like an option.
            if name in checked and runtime(args[i]) >= 0:
                return args[i]
            i += 1
    return None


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
    if re.match(r"^(python3?(\.\d+)?|perl|ruby|node)$", name):
        for a in argv[1:]:
            if a in ("-c", "-e", "-m", "-E", "--eval", "-p"):
                return False
            if a == "-":
                return True
            if not a.startswith("-"):
                return False
        return True
    return name == "source" or name == "."
