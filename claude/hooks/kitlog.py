#!/usr/bin/env python3
"""Event log for the kit's hooks: one JSON line per block, ask, override, warn, error.

  kitlog.log(hook, kind, rule, reason="", data=None, prog="") -> bool
  kitlog.py HOOK KIND RULE [REASON]        (shell hooks; always exits 0)

The log is $PIPELINEKIT_STATE_DIR/events.jsonl, by default
~/.local/state/pipelinekit ($XDG_STATE_HOME is honoured; a leading ~ in either
is expanded, and a relative path is not used). Only its owner can
read it: a log or a directory made before with a wider mode is made private (a
shared directory keeps its mode). Every event
is a single write, and at 1 MB it moves to events.jsonl.1. A log that cannot be
moved (a read-only directory, something else at events.jsonl.1) still takes
events until it holds 4 MB.
PIPELINEKIT_LOG=0 switches it off.

The command text is never logged: an event holds the rule id, the hook's
reason and where it happened. A log that cannot be written is ignored, because
logging must not change what a hook decides. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time

VERSION = 1
KINDS = ("block", "ask", "override", "error", "warn")
HOOK = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
RULE = re.compile(r"^[a-z-]{1,30}\.[a-z0-9-]{1,40}$")
MAX_BYTES = 1_000_000  # rotate at this size; one older file is kept
MAX_UNROTATED = 4_000_000  # a log that cannot be rotated grows to this size
MAX_LINE = 2048
# Characters that can change how a line reads: controls (C0 and C1), the soft
# hyphen, line and paragraph separators, direction marks, zero-width and tag
# characters, halves of a surrogate pair, the Mongolian vowel separator (a
# format character, like the zero-width ones) and letters that draw as nothing
# (the Hangul fillers and the blank Braille pattern; check_base.BLANK lists the
# same letters, a test holds that).
CONTROL = re.compile(
    r"[\x00-\x1f\x7f-\x9f\xad\u061c\u115f\u1160\u034f\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e"
    r"\u2060-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb"
    r"\U0001d173-\U0001d17a\U000e0100-\U000e01ef\ud800-\udfff\U000e0000-\U000e007f]+"
)
# Start only at the beginning of a candidate username. The colon and @
# delimit searches so adjacent candidates cannot rescan a long suffix.
LOGIN = r"""(?<![^\s/@:'"])[^\s/@:'"]+:"""
SPACED_USER = re.compile(
    LOGIN + r"(?!//)(?![0-9]+/\S*\s+\S+\s)[^@:\s]+\s[^@:]*@"
    r"|(//)[^/@:\s]+\s[^/@:\s]+@"
)
USER = re.compile(r"://?|//|" + LOGIN + r"(?!/)")
# Quoted values can themselves contain spaces. Leave a surrounding quote
# after an unquoted value in the reason.
VALUE = r"""(?:=(?:'[^']*'|"[^"]*")?|[^\s'"=]|['"](?=\S))+"""
URL_QUERY = re.compile(r"""(?<=[^\s'"])(?:[?#&]|%(?:25)*(?:3[BbFf]|23|26))""" + VALUE)
URL_PARAMS = re.compile(r"""([/:][^/:\s'";]*|(?<=\S)(?=;[^\s;=]+=));""" + VALUE)
ENCODED_AT = re.compile(r"%(?:25)*40", re.I)
# Files used by the state writers.
OWN_FILES = {
    "events.jsonl",
    "events.jsonl.1",
    "update.json",
    "update.json.tmp",
    "garden-reminders.json",
}


def env_dir(name: str) -> str:
    """A directory named in the environment: a leading ~ is expanded, and a
    path that is still relative is not used (it would depend on where a hook
    runs)."""
    value = os.path.expanduser(os.environ.get(name) or "")
    return value if os.path.isabs(value) else ""


def state_dir() -> str:
    explicit = env_dir("PIPELINEKIT_STATE_DIR")
    if explicit:
        return explicit
    base = env_dir("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state"
    )
    return os.path.join(base, "pipelinekit")


def log_path() -> str:
    return os.path.join(state_dir(), "events.jsonl")


def tidy(text: object, limit: int) -> str:
    """One printable line."""
    return CONTROL.sub(" ", "" if text is None else str(text)).strip()[:limit]


def without_credentials(text: str) -> str:
    """Without what a URL or remote can carry as a secret: user:password@,
    a user in front of the host, a query string, a fragment and path
    parameters."""

    def clean_word(match: re.Match[str]) -> str:
        # Even / and @ can occur in an unencoded password. Look for its
        # beginning once per word, only if there is an @ to end it.
        word = match[0]
        # A scoped package in the path is not a second login.
        end = word.rfind("@")
        if end > 0 and word[end - 1] == "/":
            prefix = word[:end].split("//", 1)[-1].rsplit("@", 1)[-1]
            if re.match(r"^[^/:]+(?::[0-9]+)?/", prefix):
                end = word.rfind("@", 0, end)
        if end >= 0:
            start = USER.search(word, 0, end)
            if start:
                keep = start.end() if start[0].endswith("/") else start.start()
                return word[:keep] + word[end + 1 :]
        return word

    # A literal @ may end a spaced password that itself contains %40.
    if ENCODED_AT.search(text):
        text = ENCODED_AT.sub("@", SPACED_USER.sub(r"\1", text))
    text = SPACED_USER.sub(r"\1", text)
    text = re.sub(r"\S+", clean_word, text)
    return URL_PARAMS.sub(r"\1", URL_QUERY.sub("", text))


def as_text(value: object) -> str:
    """A field of the hook's input: a string, or empty for anything else."""
    return value if isinstance(value, str) else ""


def event(
    hook: str,
    kind: str,
    rule: str,
    reason: str = "",
    data: dict | None = None,
    prog: str = "",
) -> dict:
    data = data if isinstance(data, dict) else {}
    cwd = data.get("cwd")
    out: dict = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "v": VERSION,
        "hook": hook,
        "kind": kind,
        "rule": rule,
        "reason": tidy(without_credentials(as_text(reason)), 300),
    }
    optional = {
        "prog": tidy(prog, 40),
        "session": tidy(as_text(data.get("session_id")), 80),
        "tool_use_id": tidy(as_text(data.get("tool_use_id")), 80),
        "cwd": tidy(os.getcwd() if "cwd" not in data else as_text(cwd), 400),
    }
    out.update({k: v for k, v in optional.items() if v})
    if os.environ.get("CLAUDECODE") == "1":
        out["claude"] = True  # the hook ran inside a Claude Code session
    return out


def encode(e: dict) -> bytes:
    """One JSON line of at most MAX_LINE bytes: the long fields give way first."""
    reason = e["reason"]
    last = {"cwd": "", "session": "", "tool_use_id": "", "prog": ""}
    steps = (
        {},
        {"cwd": e.get("cwd", "")[:120], "reason": reason[:80]},
        {**last, "reason": reason[:40]},
    )
    line = b""
    for change in steps:
        cur = {k: v for k, v in {**e, **change}.items() if v != "" or k == "reason"}
        line = (json.dumps(cur, separators=(",", ":")) + "\n").encode("ascii")
        if len(line) <= MAX_LINE:
            break
    return line


def private_dir(directory: str) -> None:
    """Create the state directory, or close one made before with a wider mode."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        st = os.stat(directory)
        if (
            st.st_mode & 0o077
            and st.st_uid == os.geteuid()
            and not st.st_mode & stat.S_ISVTX  # a shared directory such as /tmp
            and not os.path.islink(directory)
            and not os.path.samefile(directory, "/")
        ):
            os.chmod(directory, 0o700)
    except OSError:
        pass  # the log itself is still private


def private_log(fd: int) -> int:
    """Check the opened file before touching its permissions or contents."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise OSError("the log is not a single regular file")
    if st.st_uid != os.geteuid():
        raise OSError("the log belongs to another user")
    if stat.S_IMODE(st.st_mode) != 0o600:
        os.fchmod(fd, 0o600)
    return st.st_size


def secure_existing(path: str, flags: int) -> None:
    """Repair a log even if the old mode allows only reading or only writing."""
    try:
        fd = os.open(path, flags | os.O_RDONLY)
    except PermissionError:
        fd = os.open(path, flags | os.O_WRONLY)
    try:
        private_log(fd)
    finally:
        os.close(fd)


def append(line: bytes) -> None:
    path = log_path()
    private_dir(os.path.dirname(path))
    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    rotate = True
    try:
        secure_existing(path + ".1", flags)
    except FileNotFoundError:
        pass
    except OSError:
        rotate = False  # never replace a link or someone else's file
    for first in (True, False):
        write_flags = flags | os.O_WRONLY | os.O_APPEND | os.O_CREAT
        try:
            fd = os.open(path, write_flags, 0o600)
        except PermissionError:
            secure_existing(path, flags)
            fd = os.open(path, write_flags, 0o600)
        try:
            size = private_log(fd)
            if first and size >= MAX_BYTES:
                try:
                    if not rotate:
                        raise OSError("cannot rotate the log")
                    os.replace(path, path + ".1")
                except OSError:
                    if size >= MAX_UNROTATED:
                        raise
                else:
                    continue
            os.write(fd, line)
            return
        finally:
            os.close(fd)


def log(
    hook: str,
    kind: str,
    rule: str,
    reason: str = "",
    data: dict | None = None,
    prog: str = "",
) -> bool:
    """Append one event. True when it was written. Never raises."""
    try:
        if os.environ.get("PIPELINEKIT_LOG") == "0":
            return False
        if kind not in KINDS or not HOOK.fullmatch(hook) or not RULE.fullmatch(rule):
            return False
        append(encode(event(hook, kind, rule, reason, data, prog)))
        return True
    except Exception:
        return False


def main(argv: list[str]) -> int:
    if len(argv) >= 3:
        log(argv[0], argv[1], argv[2], " ".join(argv[3:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
