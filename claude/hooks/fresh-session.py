#!/usr/bin/env python3
"""Stop hook: suggest a fresh session when the context has grown large.

Every call sends the whole conversation again. When a turn ends with nothing
running in the background and the last call sent more than LIMIT tokens, the
user sees one line: the tokens each call re-sends now, what a fresh session
started from a short hand-off note would start at, and the difference over
the next CALLS calls (also as a share of the weekly limit when
PIPELINEKIT_WEEKLY_TOKENS gives that limit in weighted tokens). The first time
in a session, and again after a compaction (which may have dropped it from the
context), Claude goes on once with OFFER: ask the user, and only when the user
accepts write the hand-off note and start the new session with the tools the
session has. Later lines go to the user only, with a cue to ask for the move.

The suggestion comes at most once per task boundary, a prompt the user typed,
and after one the context has to grow or shrink by REPEAT_GROWTH tokens before
the next. A task started in the background (a background command or agent)
counts as running until its notification arrives, or for STALE_HOURS (from
the last timestamp the scan read, or the file time when there is none). Sessions
run from the SDK or `claude -p` are left alone. It is on in every project that
uses the kit; there is no switch. Stdlib only. It never holds up a turn: a
transcript it cannot read, or one too long to scan in SCAN_SECONDS, means no
suggestion, and its own failures go to the event log as `fresh-session.failed`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime

HOOK = "fresh-session"
LIMIT = 100_000  # tokens one call sends before the suggestion comes
REPEAT_GROWTH = 25_000  # change in tokens before a later suggestion
CALLS = 100  # compare the two sessions over this many calls
NOTE_TOKENS = 2_000  # what a short hand-off note adds to a fresh session
CACHE_READ = 0.1  # weight of a re-sent (cached) token in the weekly limit
TAIL = 4 * 1024 * 1024  # bytes read from the end for the last call
MAX_TRANSCRIPT = 1024 * 1024 * 1024  # a longer transcript is not scanned
SCAN_SECONDS = 4  # settings.json gives the hook 10
MAX_INPUT = 1_000_000
LINE_CAP = 4 * 1024 * 1024  # a longer transcript line is skipped
STALE_HOURS = 6  # a background task with no notification after this is over
KEEP_DAYS = 30  # state files older than this are removed
LAUNCHED = ("Async agent launched", "Command running in background")
LATER = " Ask Claude for a hand-off to move to a fresh session."
NOTIFIED = re.compile(r"<tool-use-id>([^<\s]{1,200})</tool-use-id>")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
OFFER = (
    "The pipelinekit Stop hook found this session's context large and showed "
    "the user this line: {line} Do not repeat the numbers. Unless a task is "
    "still running, ask the user in one sentence whether to go on in a fresh "
    "session from a hand-off note (if you just asked the user something, ask "
    "both together in one message), and end your turn. Only when the user "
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
    """(first call's tokens, id of the last prompt, compactions, background
    tasks still running); None when the transcript is too long to scan in
    time."""
    if os.path.getsize(path) > MAX_TRANSCRIPT:
        return None
    end = time.monotonic() + SCAN_SECONDS
    seen = {"first": 0, "prompt": "", "compactions": 0, "at": None}
    started, failed, done = {}, set(), set()
    with open(path, "rb") as fh:
        try:
            read_lines(lines(fh, end), seen, started, failed, done)
        except TimeoutError:
            return None
    since = time.time() - STALE_HOURS * 3600
    unknown = seen["at"] or os.path.getmtime(path)
    running = {
        tid
        for tid, at in started.items()
        if tid not in failed and tid not in done and (at or unknown) > since
    }
    return seen["first"], seen["prompt"], seen["compactions"], running


def queued(entry):
    """The text of a message queued while Claude was busy (a prompt the user
    typed, or a task notification), or None."""
    att = entry.get("attachment")
    if isinstance(att, dict) and att.get("type") == "queued_command":
        text = att.get("prompt")
        return text if isinstance(text, str) else ""
    return None


def notified(entry):
    """The tool ids a task notification names, whether it came as a user
    entry or queued while Claude was busy."""
    text = queued(entry)
    if text is None:
        message = entry.get("message")
        text = message.get("content") if isinstance(message, dict) else None
    if isinstance(text, str) and text.lstrip().startswith("<task-notif"):
        return NOTIFIED.findall(text)
    return []


def queued_prompt(entry):
    text = queued(entry)
    return bool(text) and not text.lstrip().startswith("<task-notif")


def read_lines(numbered, seen, started, failed, done):
    """Fill seen (first, prompt, compactions, last timestamp), started (id:
    launch time), failed and done."""
    for n, line in numbered:
        squeezed = line.replace(" ", "") if seen["first"] else ""
        if seen["first"] and not (
            '"run_in_background":true' in squeezed
            or '"type":"user"' in squeezed
            or '"isCompactSummary":true' in squeezed
            or '"queued_command"' in squeezed
        ):
            continue
        entry = parse(line)
        if entry is None:
            continue
        seen["first"] = seen["first"] or context_of(entry)
        if entry.get("isCompactSummary") is True:
            seen["compactions"] += 1
        if queued_prompt(entry) or (
            is_prompt(entry) and not entry.get("isCompactSummary")
        ):
            uuid = entry.get("uuid")
            prompt = uuid if isinstance(uuid, str) and SAFE_ID.fullmatch(uuid) else n
            seen["prompt"] = str(prompt)
        done.update(notified(entry))
        at = epoch(entry.get("timestamp"))
        seen["at"] = at or seen["at"]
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


def remember(path, **state):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
    prune(folder)


def prune(folder):
    """Remove state files of sessions older than KEEP_DAYS (at most 100)."""
    old = time.time() - KEEP_DAYS * 86400
    try:
        names = os.listdir(folder)[:1000]
    except OSError:
        return
    gone = 0
    for name in names:
        full = os.path.join(folder, name)
        try:
            if gone < 100 and os.path.getmtime(full) < old:
                os.remove(full)
                gone += 1
        except OSError:
            pass


def size(n):
    if n < 1000:
        return str(n)
    if n >= 999_500:
        return f"{n / 1_000_000:.1f}M"
    return f"{round(n / 1000)}k"


def weekly_share(difference):
    """Share of the weekly limit saved or spent, if the limit is known."""
    try:
        limit = int(os.environ.get("PIPELINEKIT_WEEKLY_TOKENS", ""))
    except ValueError:
        return ""
    if limit <= 0:
        return ""
    if difference == 0:
        return " (0% of the weekly limit)"
    share = difference * CACHE_READ / limit * 100
    text = "under 1%" if share < 1 else f"about {share:.0f}%"
    return f" ({text} of the weekly limit)"


def suggestion(tokens, first):
    """Compare the two sessions even when the first call was already large."""
    fresh = first + NOTE_TOKENS
    difference = abs(tokens - fresh) * CALLS
    if difference:
        direction = "fewer" if fresh < tokens else "more"
        estimate = f"{size(difference)} {direction} tokens re-sent"
    else:
        estimate = "a difference of 0 tokens"
    return (
        f"pipelinekit: each call re-sends {size(tokens)} tokens; a fresh session "
        f"from a hand-off note would start near {size(fresh)}, {estimate} "
        f"over the next {CALLS} calls{weekly_share(difference)}."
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
    seen = last_suggestion(state) or {}
    before = seen.get("tokens")
    if not isinstance(before, int) or isinstance(before, bool):
        seen, before = {}, None
    if before is not None and abs(tokens - before) < REPEAT_GROWTH:
        return  # before the scan, which can take seconds
    asked = seen.get("asked") is True
    compacted = seen.get("compactions")
    found = scan(path)
    if found is None:  # too long to scan: wait for the next 25k before trying
        remember(state, **dict(seen, tokens=tokens))
        return
    first, prompt, compactions, running = found
    if running or not first or seen.get("prompt") == prompt:
        return
    line = suggestion(tokens, first)
    ask = not asked or compactions != compacted
    remember(state, prompt=prompt, tokens=tokens, asked=True, compactions=compactions)
    if ask:
        out = {"systemMessage": line, "decision": "block"}
        out["reason"] = OFFER.format(line=line)
    else:
        out = {"systemMessage": line + LATER}
    print(json.dumps(out))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken hook must not get in the way of a turn
        record("fresh-session.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
