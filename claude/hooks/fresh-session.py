#!/usr/bin/env python3
"""Stop hook: suggest a fresh session when the context has grown large.

Every call sends the whole conversation again. When a turn ends with nothing
running in the background and the last call sent more than LIMIT tokens, the
user sees one line: the tokens each call re-sends now, what a fresh session
started from a short hand-off note would start at, and the difference over
the next CALLS calls (also as a share of the weekly limit when
PIPELINEKIT_WEEKLY_TOKENS gives that limit in weighted tokens). The first time
in a session, Claude goes on once with OFFER: ask the user, and only when the user
accepts write the hand-off note and start the new session with the tools the
session has. Later lines go to the user only, with a cue to ask for the move.

A session can also restart almost full: a compaction puts back the system
prompt, the tools, the skills used and the summary. When it restarts above
FULL_SHARE of the size it compacted at, or compacts twice within
CLOSE_SECONDS, the user sees one line for that compaction, also while
background work runs. Claude asks once in a session (FULL_OFFER), and after
that neither line makes it ask again.

The suggestion comes at most once per task boundary, a prompt the user typed,
and after one the context has to grow or shrink by REPEAT_GROWTH tokens before
the next. A task started in the background (a background command or agent)
counts as running until its notification arrives, or for STALE_HOURS (from
the last timestamp the scan read, or the file time when there is none). Sessions
run from the SDK or `claude -p` are left alone. It is on in every project that
uses the kit; there is no switch. Stdlib only. It never holds up a turn: a
transcript it cannot read, or one too long to scan in SCAN_SECONDS, means no
suggestion, and its own failures go to the event log as `fresh-session.failed`.
transcript.py, next to this file, reads the transcript.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time

sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
try:
    import transcript
    from transcript import blocks, context_of, epoch, parse
except ImportError:
    transcript = None  # main() records it; the turn ends as usual

HOOK = "fresh-session"
LIMIT = 100_000  # tokens one call sends before the suggestion comes
REPEAT_GROWTH = 25_000  # change in tokens before a later suggestion
CALLS = 100  # compare the two sessions over this many calls
NOTE_TOKENS = 2_000  # what a short hand-off note adds to a fresh session
CACHE_READ = 0.1  # weight of a re-sent (cached) token in the weekly limit
TAIL = 4 * 1024 * 1024  # bytes read from the end for the last call
SCAN_SECONDS = 4  # for all reading; settings.json gives the hook 10
FULL_SHARE = 0.75  # a restart above this share of the compaction size is full
CLOSE_SECONDS = 30 * 60  # two compactions within this leave no room either
MAX_INPUT = 1_000_000
STALE_HOURS = 6  # a background task with no notification after this is over
KEEP_DAYS = 30  # state files older than this are removed
LAUNCHED = ("Async agent launched", "Command running in background")
LATER = " Ask Claude for a hand-off to move to a fresh session."
NOTIFIED = re.compile(r"<tool-use-id>([^<\s]{1,200})</tool-use-id>")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
MOVE = (
    "Only when the user accepts, now or after a later line like it: write a short "
    "hand-off note to docs/loops/handoff-<name>.md in this checkout and never "
    "stage it. Keep it under 12,000 characters (count them): the state of the "
    "work, the open pull requests, every running job, the decisions and rules "
    "still in force, and the next step. Give each running job with its id or "
    "link, what it does and what to do with its result, so the new session takes "
    "it over. Name the jobs that end with this session (a timer, a watch, a "
    "background command) as such, so the new session starts them again where "
    "they are still needed. Leave the history out: it stays in the old "
    "transcript, whose path the note gives: {path} . Then start "
    "the new session with what this session has. A tool that starts or hands "
    "off to a session (start_session, hand_off_to_session): use it, with a "
    "first message that gives the note's full path. Else spawn_task, with the "
    "note's text as its prompt, so the user gets a chip to click. Else tell the "
    "user the note's full path and the command to run in this checkout: "
    'claude "Read <the note\'s full path> and go on from it." '
)
OFFER = (
    "The pipelinekit Stop hook found this session's context large and showed "
    "the user this line: {line} Do not repeat the numbers. Unless a task is "
    "still running, ask the user in one sentence whether to go on in a fresh "
    "session from a hand-off note (if you just asked the user something, ask "
    "both together in one message), and end your turn. "
    + MOVE
    + "If the user declines, go on here and do not ask again in this session."
)
FULL_OFFER = (
    "The pipelinekit Stop hook found that compactions leave this session little "
    "room and showed the user this line: {line} Do not repeat the numbers. Also "
    "while work is running, ask the user in one sentence whether to go on in a "
    "fresh session from a hand-off note (if you just asked the user something, "
    "ask both together in one message), and end your turn. "
    + MOVE
    + "If the user declines, go on here and do not ask again in this session."
)


def record(rule, reason, data=None):
    try:
        import kitlog

        kitlog.log(HOOK, "error", rule, reason, data)
    except Exception:
        pass


def state_dir():
    try:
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


def last_call(tail, size):
    """Last call and entrypoint in the bounded suffix already read."""
    lines = tail.split(b"\n")
    if not lines[-1]:
        lines.pop()
    if size > TAIL:
        lines = lines[1:]  # the first line is cut
    tokens, entrypoint = None, ""
    for line in reversed(lines):
        entry = transcript.decode_entry(line)
        if entry is None or entry.get("isSidechain") is True:
            continue
        if not transcript.readable(entry):
            if tokens is None:
                tokens = 0
            continue
        source = entry.get("entrypoint")
        if not entrypoint and isinstance(source, str):
            entrypoint = source
        if tokens is None:
            if entry.get("type") == "assistant":
                tokens = context_of(entry)
            elif transcript.is_boundary(entry):
                tokens = 0
        if tokens is not None and entrypoint:
            break
    return tokens or 0, entrypoint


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
    kinds = [b.get("type") for b in blocks(entry)]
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


def candidate(line, need_prompt, need_time):
    """Check fields that could affect the result before decoding JSON."""
    if '"run_in_background"' in line:
        return True
    if '"user"' not in line and '"queued_command"' not in line:
        return False
    if need_time and '"timestamp"' in line:
        return True
    if need_prompt and (
        '"queued_command"' in line or ('"message"' in line and '"content"' in line)
    ):
        return True
    # Escaped identifiers or message text can hide a task event.
    if "\\" in line and "\\u" in line:
        return True
    return "tool" in line and (
        "<tool-use-id>" in line
        or '"is_error"' in line
        or LAUNCHED[0] in line
        or LAUNCHED[1] in line
    )


def event(line):
    squeezed = line.replace(" ", "")
    if (
        '"run_in_background":true' in squeezed
        or '"type":"user"' in squeezed
        or '"queued_command"' in squeezed
    ):
        return parse(line)
    return None


class Session:
    """Only the last prompt and timestamp in each batch can survive.
    Keep task events in file order, including those before the first call.
    """

    def __init__(self):
        self.first = self.at = None
        self.last_prompt = ""
        self.started, self.failed, self.done = {}, set(), set()
        self.base = 0

    def visit(self, data):
        if self.first == 0:
            return
        # Test the same three event markers in bulk before allocating rows.
        # A hit still needs the per-line filter, never a second file read.
        if (
            self.first
            and b'"user"' not in data
            and b'"queued_command"' not in data
            and b'"run_in_background"' not in data
        ):
            self.base += data.count(b"\n") + (not data.endswith(b"\n"))
            return
        rows = data.decode("utf-8", "replace").split("\n")
        if not rows[-1]:
            rows.pop()
        base = self.base
        self.base += len(rows)
        # Until the first main call, even a row without an event marker
        # can supply the fallback timestamp or a background task.
        first_call = -1
        if self.first is None:
            first_call = len(rows) - 1
            for index, line in enumerate(rows):
                if "assistant" not in line and "\\u" not in line:
                    continue
                entry = parse(line)
                if entry and entry.get("type") == "assistant":
                    first_call = index
                    self.first = context_of(entry)
                    if not self.first:
                        return
                    break

        # A repeated row has the same task ids, status and launch time.
        # Decode it once per batch, but replay every event in order.
        decoded = {}
        chosen = []
        prompt = timestamp = False
        for n in range(len(rows) - 1, -1, -1):
            line = rows[n]
            if n <= first_call:
                if not (
                    "tool" in line
                    or "\\u" in line
                    or (not timestamp and '"timestamp"' in line)
                    or (not prompt and ('"user"' in line or '"queued_command"' in line))
                ):
                    continue
                entry = parse(line)
            else:
                if not candidate(line, not prompt, not timestamp):
                    continue
                if line not in decoded:
                    decoded[line] = event(line)
                entry = decoded[line]
            if entry is None:
                continue
            at = epoch(entry["timestamp"]) if "timestamp" in entry else None
            if not timestamp and at:
                self.at = at
                timestamp = True
            if not prompt and self.prompt(base + n, entry):
                prompt = True
            chosen.append((entry, at))
        for entry, at in reversed(chosen):
            self.tasks(entry, at)

    def prompt(self, n, entry):
        if queued_prompt(entry) or (
            is_prompt(entry) and not entry.get("isCompactSummary")
        ):
            uuid = entry.get("uuid")
            prompt = uuid if isinstance(uuid, str) and SAFE_ID.fullmatch(uuid) else n
            self.last_prompt = str(prompt)
            return True
        return False

    def tasks(self, entry, at):
        self.done.update(notified(entry))
        for block in blocks(entry):
            kind = block.get("type")
            args = block.get("input")
            if kind == "tool_use" and isinstance(args, dict):
                if args.get("run_in_background") is True:
                    tid = block.get("id")
                    if isinstance(tid, str):
                        self.started[tid] = at
            elif kind == "tool_result":
                tid = block.get("tool_use_id")
                if not isinstance(tid, str):
                    continue
                if block.get("is_error") is True:
                    self.failed.add(tid)
                elif result_text(block).startswith(LAUNCHED):
                    self.started.setdefault(tid, at)

    def result(self, path):
        since = time.time() - STALE_HOURS * 3600
        unknown = self.at or os.path.getmtime(path)
        running = {
            tid
            for tid, at in self.started.items()
            if tid not in self.failed
            and tid not in self.done
            and (at or unknown) > since
        }
        return self.first, self.last_prompt, running


def scan(path, end, *, tail=b"", visit=True, restarts=None):
    """Collect prompts and active jobs alongside the latest two restarts."""
    size = os.path.getsize(path)
    if size > transcript.MAX_TRANSCRIPT or size < len(tail):
        return None
    session = Session()
    with open(path, "rb") as fh:
        try:
            batches = transcript.chunks(fh, size - len(tail), tail, end)
            found = transcript.history(
                batches, 2, end, session.visit if visit else None
            )
            if restarts is not None:
                restarts.extend(found)
        except TimeoutError:
            return None
    return session.result(path)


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


def no_room(found, warned):
    """Only the latest boundary can trigger a warning."""
    rows = reversed(found)
    now = next(rows, None)
    if now and now["offset"] > warned and now["pre"] and now["restart"]:
        previous = next(rows, None)
        twice = (
            previous is not None
            and previous["at"] is not None
            and now["at"] is not None
            and 0 <= now["at"] - previous["at"] <= CLOSE_SECONDS
        )
        if twice or now["restart"] > FULL_SHARE * now["pre"]:
            return warning(now, twice)
    return None


def warning(now, twice):
    if twice:
        what = (
            f"compacted twice within {CLOSE_SECONDS // 60} minutes, restarted at "
            f"{size(now['restart'])} tokens"
        )
    else:
        what = f"restarted at {size(now['restart'])} tokens after a compaction"
    line = (
        f"pipelinekit: this session {what} and compacts at {size(now['pre'])}; "
        "a fresh session would have more room."
    )
    return line, now["offset"]


def say(line, offer, path):
    """Show the user the line; with an offer, Claude goes on once to ask."""
    out = {"systemMessage": line + ("" if offer else LATER)}
    if offer:
        out["decision"] = "block"
        out["reason"] = offer.format(line=line, path=path)
    print(json.dumps(out))


def notify(state, seen, line, offer, path):
    """Save before asking. An exclusive marker survives a lost JSON file."""
    asked = seen.get("asked") is True
    try:
        remember(state, **dict(seen, asked=True))
    except OSError:
        return
    try:
        with open(state + ".asked", "x"):
            pass
    except OSError:
        asked = True
    say(line, "" if asked else offer, path)


def main():
    if transcript is None:
        record("fresh-session.failed", "transcript.py does not load")
        return
    data = hook_input()
    if data.get("stop_hook_active") is True:
        return  # Claude is already going on because of a Stop hook
    path = data.get("transcript_path")
    if not isinstance(path, str) or not os.path.isfile(path):
        return
    end = time.monotonic() + SCAN_SECONDS
    length = os.path.getsize(path)
    if length > transcript.MAX_TRANSCRIPT:
        return
    prefix = max(0, length - TAIL)
    with open(path, "rb") as fh:
        fh.seek(prefix)
        tail = fh.read(TAIL)
    tokens, entrypoint = last_call(tail, length)
    if entrypoint.startswith("sdk"):
        return
    state = state_file(data.get("session_id"))
    if state is None:
        return
    saved = last_suggestion(state) or {}
    before = saved.get("tokens")
    if not transcript.valid_count(before):
        before = None
    warned = saved.get("full")
    if not transcript.valid_count(warned) or warned >= os.path.getsize(path):
        warned = -1
    seen = {"tokens": tokens, "asked": saved.get("asked") is True or warned >= 0}
    if warned >= 0:
        seen["full"] = warned
    previous = saved.get("prompt")
    if isinstance(previous, str) and SAFE_ID.fullmatch(previous):
        seen["prompt"] = previous
    suggest = tokens > LIMIT and (
        before is None or abs(tokens - before) >= REPEAT_GROWTH
    )
    try:
        # A full restart in the suffix needs only the earlier boundary time.
        # Exclude a possibly cut first line until its prefix is available.
        cut = (tail.find(b"\n") + 1 or len(tail)) if prefix else 0
        visit = suggest
        if prefix and suggest:
            recent = transcript.history([(prefix + cut, tail[cut:])], 2, end)
            visit = not no_room(recent, warned)
        restarts = []
        result = scan(path, end, tail=tail, visit=visit, restarts=restarts)
        if result is None:
            if visit:
                with contextlib.suppress(OSError):
                    remember(state, **seen)
            return
        full = no_room(restarts, warned)
    except (transcript.DamagedBoundary, TimeoutError):
        return
    if full:
        line, seen["full"] = full
        notify(state, seen, line, FULL_OFFER, path)
        return
    if not suggest:
        return
    first, prompt, running = result
    if running or not first or seen.get("prompt") == prompt:
        return
    seen["prompt"] = prompt
    notify(state, seen, suggestion(tokens, first), OFFER, path)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken hook must not get in the way of a turn
        record("fresh-session.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
