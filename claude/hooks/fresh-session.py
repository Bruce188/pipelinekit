#!/usr/bin/env python3
"""Stop hook: suggest a fresh session when the context has grown large.

Every call sends the whole conversation again. When a turn ends with nothing
running in the background and the last call sent more than LIMIT tokens, the
user sees one line: the tokens each call re-sends now, what a fresh session
started from a short hand-off note would start at, and what that saves over
the next CALLS calls (also as a share of the weekly limit when
PIPELINEKIT_WEEKLY_TOKENS gives that limit in weighted tokens). The first time
in a session, and again after the context shrank (a compaction may have
dropped it), Claude goes on once with OFFER: ask the user, and only when the
user accepts write the hand-off note and start the new session with the tools
the session has. Later lines go to the user only.

The suggestion comes at most once per task boundary, a prompt the user typed,
and after one the context has to grow or shrink by REPEAT_GROWTH tokens before
the next. A task started in the background (a background command or agent)
counts as running until its notification arrives, or for STALE_HOURS. Sessions
run from the SDK or `claude -p` are left alone. It is on in every project that
uses the kit; there is no switch. Stdlib only. It never holds up a turn: a
transcript it cannot read, or one too long to scan in SCAN_SECONDS, means no
suggestion, and its own failures go to the event log as `fresh-session.failed`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime

HOOK = "fresh-session"
LIMIT = 100_000  # tokens one call sends before the suggestion comes
REPEAT_GROWTH = 25_000  # change in tokens before a later suggestion
CALLS = 100  # the saving is given over this many calls
NOTE_TOKENS = 2_000  # what a short hand-off note adds to a fresh session
CACHE_READ = 0.1  # weight of a re-sent (cached) token in the weekly limit
TAIL = 4 * 1024 * 1024  # bytes read from the end for the last call
MAX_TRANSCRIPT = 1024 * 1024 * 1024  # a longer transcript is not scanned
SCAN_SECONDS = 4  # settings.json gives the hook 10
MAX_INPUT = 1_000_000
LINE_CAP = 4 * 1024 * 1024  # a longer transcript line is skipped
STALE_HOURS = 6  # a background task with no notification after this is over
LAUNCHED = ("Async agent launched", "Command running in background")
NOTIFIED = re.compile(r"<tool-use-id>([^<\s]{1,200})</tool-use-id>")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
OFFER = (
    "The pipelinekit Stop hook found this session's context large and showed "
    "the user this line: {line} Do not repeat the numbers. Unless a task is "
    "still running, ask the user in one sentence whether to go on in a fresh "
    "session from a hand-off note, and end your turn. Only when the user "
    "accepts, now or after a later line like it: write a short hand-off note to "
    "docs/loops/handoff-<name>.md in this checkout (the state of the work, the "
    "open pull requests, run ids and the next step; never stage it), then start "
    "the new session with what this session has. A tool that starts or hands "
    "off to a session (start_session, hand_off_to_session): use it, with a "
    "first message that gives the note's full path. Else spawn_task, with the "
    "note's text as its prompt, so the user gets a chip to click. Else tell the "
    "user the note's full path and the command to run in this checkout: "
    'claude "Read <the note\'s full path> and go on from it." '
    "If the user declines, go on here."
)


def record(rule, reason, data=None):
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import kitlog

        kitlog.log(HOOK, "error", rule, reason, data)
    except Exception:
        pass


def state_dir():
    try:
        sys.dont_write_bytecode = True
        import kitlog

        return kitlog.state_dir()
    except Exception:
        return os.environ.get("PIPELINEKIT_STATE_DIR") or os.path.join(
            os.path.expanduser("~"), ".local", "state", "pipelinekit"
        )


def hook_input():
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        data = json.loads(raw[:MAX_INPUT] or b"{}")
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def parse(line):
    """The main-chain transcript entry on a line, or None."""
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(entry, dict) or entry.get("isSidechain"):
        return None
    return entry


def blocks(entry):
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict)]


def context_of(entry):
    """Tokens the call behind an assistant entry sent; 0 for anything else."""
    if entry.get("type") != "assistant":
        return 0
    message = entry.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return 0
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    values = [usage.get(k) for k in keys]
    return sum(v for v in values if isinstance(v, int) and v > 0)


def last_call(path):
    """(tokens the last call sent, entrypoint), read from the transcript's end."""
    with open(path, "rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        fh.seek(max(size - TAIL, 0))
        lines = fh.read().splitlines()
    if size > TAIL:
        lines = lines[1:]  # the first line is cut
    tokens, entrypoint = 0, ""
    for line in reversed(lines):
        entry = parse(line)
        if entry is None:
            continue
        entrypoint = entrypoint or str(entry.get("entrypoint") or "")
        tokens = tokens or context_of(entry)
        if tokens and entrypoint:
            break
    return tokens, entrypoint


def is_prompt(entry):
    """A prompt the user typed: no tool result, notification or meta line."""
    if entry.get("type") != "user" or entry.get("isMeta"):
        return False
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("kind"):
        return False
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        text = content.lstrip()
        return not text.startswith(("<task-notification>", "[Request interrupted"))
    kinds = {b.get("type") for b in blocks(entry)}
    texts = [b.get("text") for b in blocks(entry) if b.get("type") == "text"]
    if any(isinstance(t, str) and t.startswith("[Request interrupted") for t in texts):
        return False
    return "text" in kinds and "tool_result" not in kinds


def result_text(block):
    """The start of a tool result's text."""
    content = block.get("content")
    if isinstance(content, list):
        content = next(
            (b.get("text") for b in content if isinstance(b, dict) and "text" in b),
            "",
        )
    return content.lstrip()[:100] if isinstance(content, str) else ""


def epoch(value):
    """Seconds since 1970 for a transcript timestamp; None if it has none."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def lines(fh, end):
    """(number, text) of each line up to LINE_CAP bytes; longer lines are
    skipped. Raises TimeoutError past end."""
    n = 0
    while True:
        if time.monotonic() > end:
            raise TimeoutError
        raw = fh.readline(LINE_CAP)
        if not raw:
            return
        if len(raw) == LINE_CAP and not raw.endswith(b"\n"):
            while raw and not raw.endswith(b"\n"):  # the rest of a long line
                if time.monotonic() > end:
                    raise TimeoutError
                raw = fh.readline(LINE_CAP)
            n += 1
            continue
        yield n, raw.decode("utf-8", "replace")
        n += 1


def scan(path):
    """(first call's tokens, id of the last prompt, background tasks still
    running); None when the transcript is too long to scan in time."""
    if os.path.getsize(path) > MAX_TRANSCRIPT:
        return None
    end = time.monotonic() + SCAN_SECONDS
    first, prompt = 0, ""
    started, failed, done = {}, set(), set()
    with open(path, "rb") as fh:
        try:
            first, prompt = read_lines(lines(fh, end), started, failed, done)
        except TimeoutError:
            return None
    since = time.time() - STALE_HOURS * 3600
    running = {
        tid
        for tid, at in started.items()
        if tid not in failed and tid not in done and (at is None or at > since)
    }
    return first, prompt, running


def read_lines(numbered, started, failed, done):
    """Fill started (id: launch time), failed and done; (first, prompt)."""
    first, prompt = 0, ""
    for n, line in numbered:
        if "<tool-use-id>" in line:
            done.update(NOTIFIED.findall(line))
        squeezed = line.replace(" ", "") if first else ""
        if first and not (
            '"run_in_background":true' in squeezed or '"type":"user"' in squeezed
        ):
            continue
        entry = parse(line)
        if entry is None:
            continue
        first = first or context_of(entry)
        if is_prompt(entry):
            uuid = entry.get("uuid")
            prompt = uuid if isinstance(uuid, str) and SAFE_ID.fullmatch(uuid) else n
            prompt = str(prompt)
        at = epoch(entry.get("timestamp"))
        for block in blocks(entry):
            kind = block.get("type")
            args = block.get("input")
            if kind == "tool_use" and isinstance(args, dict):
                if args.get("run_in_background") is True:
                    started[str(block.get("id"))] = at
            elif kind == "tool_result":
                tid = str(block.get("tool_use_id"))
                if block.get("is_error"):
                    failed.add(tid)
                elif result_text(block).startswith(LAUNCHED):
                    started.setdefault(tid, at)
    return first, prompt


def state_file(session):
    name = session if isinstance(session, str) and SAFE_ID.fullmatch(session) else ""
    if not name:
        return None
    return os.path.join(state_dir(), "fresh-session", f"{name}.json")


def last_suggestion(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def remember(path, prompt, tokens):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"prompt": prompt, "tokens": tokens}, fh)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def size(n):
    if n >= 999_500:
        return f"{n / 1_000_000:.1f}M"
    return f"{round(n / 1000)}k"


def weekly_share(saved):
    """' (about N% of the weekly limit)' when the limit is known, else ''."""
    try:
        limit = int(os.environ.get("PIPELINEKIT_WEEKLY_TOKENS", ""))
    except ValueError:
        return ""
    if limit <= 0:
        return ""
    share = saved * CACHE_READ / limit * 100
    text = "under 1%" if share < 1 else f"about {share:.0f}%"
    return f" ({text} of the weekly limit)"


def suggestion(tokens, first):
    """The line for the user, or '' when a fresh session would not save."""
    fresh = first + NOTE_TOKENS
    saved = (tokens - fresh) * CALLS
    if saved <= 0:
        return ""
    return (
        f"pipelinekit: each call re-sends {size(tokens)} tokens; a fresh session "
        f"from a hand-off note would start near {size(fresh)}, {size(saved)} "
        f"fewer tokens re-sent over the next {CALLS} calls{weekly_share(saved)}."
    )


def main():
    data = hook_input()
    if data.get("stop_hook_active") is True:
        return  # Claude is already going on because of a Stop hook
    path = data.get("transcript_path")
    if not isinstance(path, str) or not os.path.isfile(path):
        return
    tokens, entrypoint = last_call(path)
    if tokens <= LIMIT or entrypoint.startswith("sdk"):
        return
    state = state_file(data.get("session_id"))
    if state is None:
        return
    seen = last_suggestion(state)
    before = seen.get("tokens") if seen else None
    if not isinstance(before, int):
        seen = before = None
    if seen and abs(tokens - before) < REPEAT_GROWTH:
        return  # before the scan, which can take seconds
    found = scan(path)
    if found is None:
        return
    first, prompt, running = found
    if running or not first or (seen and seen.get("prompt") == prompt):
        return
    line = suggestion(tokens, first)
    if not line:
        return
    remember(state, prompt, tokens)
    out = {"systemMessage": line}
    if not seen or tokens < before:  # first time, or the context was compacted
        out.update(decision="block", reason=OFFER.format(line=line))
    print(json.dumps(out))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken hook must not get in the way of a turn
        record("fresh-session.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
