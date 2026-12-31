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
the next, unless a compaction intervenes. A background command or agent counts
as running until its notification arrives, or for STALE_HOURS (from
the last timestamp the scan read, or the file time when there is none). Sessions
run from the SDK or `claude -p` are left alone. It is on in every project that
uses the kit; there is no switch. Stdlib only. It never holds up a turn: a
transcript it cannot read means no suggestion. A scan that runs out of
time resumes at the last complete batch on the next Stop. Failures go to
the event log as `fresh-session.failed`.
transcript.py, next to this file, reads the transcript.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import heapq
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
SCAN_SECONDS = 4  # for all reading; settings.json gives the hook 10
FULL_SHARE = 0.75  # a restart above this share of the compaction size is full
CLOSE_SECONDS = 30 * 60  # two compactions within this leave no room either
MAX_INPUT = 1_000_000
STALE_HOURS = 6  # a background task with no notification after this is over
KEEP_DAYS = 30  # expire JSON state, retain the once-per-session marker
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
    """Last call and entrypoint in a batch, excluding a cut first row."""
    lines = tail.split(b"\n")
    if size > len(tail):
        lines = lines[1:]
    if lines and not lines[-1]:
        lines.pop()
    tokens, entrypoint = None, ""
    for line in reversed(lines):
        if not line or (
            b'"entrypoint"' not in line
            and b"assistant" not in line
            and b"compact" not in line
            and b"\\u00" not in line
            and (COMPACT_TOOL.search(line) or TOOL.search(line) or META.search(line))
        ):
            continue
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


LAUNCH_KEYS = (b'"run_in_background"', *(text.encode() for text in LAUNCHED))
ERROR = re.compile(rb'"is_error"[ \t\r]*:[ \t\r]*true')
NOTICE = b"<tool-use-id>"
ESCAPE = re.compile(rb"\\u00[2-7]")
META = re.compile(rb'"isMeta"\s*:\s*true[^{}\[\]]*}\s*$')
COMPACT_TOOL = re.compile(
    rb'"message":\{"role":"user","content":\[\{'
    rb'(?:"tool_use_id":"[^"\\]*",'
    rb'(?:"content":\[\{[^{}\[\]]*\}\],)?(?:"is_error":(?:true|false),)?)?'
    rb'"type":"tool_result"'
)
TOOL = re.compile(
    rb'"message"\s*:\s*\{[^{}\[\]]*"content"\s*:\s*\[\s*\{\s*'
    rb'(?:"tool_use_id"\s*:\s*"[^"\\]*"\s*,\s*)?"type"\s*:\s*"tool_result"'
)


def hits(data, pattern):
    """Yield each matching row once, skipping straight to its LF."""
    # Use native single-byte search for rare initial bytes.
    start = 0
    literal = isinstance(pattern, bytes)
    if pattern is ESCAPE:
        start = data.find(b"\\")
    elif literal and pattern[:1] != b'"':
        start = data.find(pattern[:1])
    if start < 0:
        return
    while True:
        if literal:
            pos = data.find(pattern, start)
            if pos < 0:
                return
        else:
            match = pattern.search(data, start)
            if not match:
                return
            pos = match.start()
        left = data.rfind(b"\n", 0, pos) + 1
        right = data.find(b"\n", pos)
        if right < 0:
            right = len(data)
        yield left, right
        start = right + 1


def latest_prompt(rows, base):
    """Look backwards only within the new batch, skipping common tool rows."""
    for i in reversed(range(len(rows))):
        raw = rows[i]
        if b'"queued_command"' not in raw:
            if b'"user"' not in raw:
                continue
            tool = COMPACT_TOOL.search(raw) or TOOL.search(raw)
            if (
                tool
                and raw.find(b'"message"') == tool.start()
                and raw.find(b'"message"', tool.end()) < 0
            ):
                continue
            if META.search(raw) and raw.count(b'"isMeta"') == 1:
                continue
        entry = parse(raw)
        if entry and (
            queued_prompt(entry)
            or (is_prompt(entry) and not entry.get("isCompactSummary"))
        ):
            uuid = entry.get("uuid")
            return (
                uuid
                if isinstance(uuid, str) and SAFE_ID.fullmatch(uuid)
                else str(base + i)
            )
    return ""


def job_events(data):
    """Parse only possible launches, errors and notifications, in file order."""
    patterns = (*LAUNCH_KEYS, ERROR, NOTICE, ESCAPE)
    previous = -1
    for left, right in heapq.merge(*(hits(data, p) for p in patterns)):
        if left != previous:
            previous = left
            entry = parse(data[left:right])
            if entry:
                yield entry


def matches_samples(path, cache):
    """Check small samples of the first and last batches after growth."""
    with open(path, "rb") as stream:
        for key in ("head", "tail"):
            sample = cache.get(key)
            if not isinstance(sample, list) or len(sample) != 3:
                return False
            start, length, digest = sample
            if not (
                transcript.valid_count(start)
                and transcript.valid_count(length)
                and 0 < length <= 4096
                and start + length <= cache["offset"]
            ):
                return False
            stream.seek(start)
            if hashlib.sha256(stream.read(length)).hexdigest() != digest:
                return False
    return True


def reusable(cache, initial, path):
    """Only resume a well-formed checkpoint of this append-only transcript."""
    if not isinstance(cache, dict):
        return False
    valid = transcript.valid_count
    if not (
        cache.get("file") == [initial.st_dev, initial.st_ino]
        and valid(cache.get("offset"))
        and valid(cache.get("size"))
        and cache["offset"] <= cache["size"] <= initial.st_size
        and (
            matches_samples(path, cache)
            if cache["size"] < initial.st_size
            else cache.get("mtime") == initial.st_mtime_ns
        )
    ):
        return False

    def timestamp(value):
        return value is None or type(value) in (float, int)

    def names(value):
        return isinstance(value, list) and all(isinstance(s, str) for s in value)

    rows = cache.get("restarts")
    return (
        all(valid(cache.get(k)) for k in ("lines", "tokens", "compactions"))
        and (cache.get("first") is None or valid(cache["first"]))
        and isinstance(cache.get("prompt"), str)
        and isinstance(cache.get("sdk"), bool)
        and isinstance(cache.get("damaged"), bool)
        and timestamp(cache.get("at"))
        and isinstance(cache.get("started"), dict)
        and all(timestamp(at) for at in cache["started"].values())
        and names(cache.get("done"))
        and isinstance(rows, list)
        and len(rows) <= 2
        and all(
            isinstance(row, dict)
            and all(valid(row.get(k)) for k in ("pre", "restart", "offset"))
            and "at" in row
            and timestamp(row["at"])
            for row in rows
        )
        and ("ancestors" not in cache or (bool(rows) and names(cache["ancestors"])))
    )


class Session:
    """Summarize complete batches without retaining any conversation text."""

    def __init__(self, cache):
        self.cache = cache
        self.history = history = transcript.History(2)
        history.found.extend(dict(row) for row in cache.get("restarts", []))
        history.damaged = cache.get("damaged", False)
        history.count = cache.get("compactions", 0)
        if "ancestors" in cache:
            history.active = transcript.Restart(0, {})
            history.active.result = history.found[-1]
            history.active.ancestors.update(cache["ancestors"])
        self.first = cache.get("first")
        self.prompt = cache.get("prompt", "")
        self.lines = cache.get("lines", 0)
        self.tokens = cache.get("tokens", 0)
        self.sdk = cache.get("sdk", False)
        self.at = cache.get("at")
        self.started = dict(cache.get("started", {}))
        self.done = set(cache.get("done", []))

    def collect(self, offset, data, end):
        self.history.feed(offset, data, end)
        rows = data.split(b"\n")
        first_index = -1
        if self.first is None:
            first_index = len(rows)
            for i, raw in enumerate(rows):
                if b"assistant" in raw or ESCAPE.search(raw):
                    entry = parse(raw)
                    if entry and entry.get("type") == "assistant":
                        first_index = i
                        self.first = context_of(entry)
                        break
        tokens, source = last_call(data, len(data))
        if tokens is not None:
            self.tokens = tokens
        if source:
            self.sdk = source.startswith("sdk")
        self.prompt = latest_prompt(rows, self.lines) or self.prompt
        self.lines += data.count(b"\n")
        # After the first call, only task events and user rows supply
        # fallback timestamps. A compaction may carry a much older time.
        for i in reversed(range(len(rows))):
            raw = rows[i]
            if b'"timestamp"' not in raw and b"\\u00" not in raw:
                continue
            if i > first_index:
                squeezed = raw.translate(None, b" \t\r")
                if not (
                    b'"run_in_background":true' in squeezed
                    or b'"type":"user"' in squeezed
                    or b'"queued_command"' in squeezed
                ):
                    continue
            entry = parse(raw)
            if entry and (at := epoch(entry.get("timestamp"))):
                self.at = at
                break
        for entry in job_events(data):
            if entry.get("type") == "user" or queued(entry) is not None:
                self.done.update(notified(entry))
            at = epoch(entry.get("timestamp"))
            for block in blocks(entry):
                args = block.get("input")
                if (
                    block.get("type") == "tool_use"
                    and isinstance(args, dict)
                    and args.get("run_in_background") is True
                    and isinstance(block.get("id"), str)
                ):
                    self.started[block["id"]] = at
                elif block.get("type") == "tool_result":
                    tid = block.get("tool_use_id")
                    if isinstance(tid, str):
                        if block.get("is_error") is True:
                            self.done.add(tid)
                        elif result_text(block).startswith(LAUNCHED):
                            self.started.setdefault(tid, at)

    def checkpoint(self, offset):
        history = self.history
        state = dict(
            offset=offset,
            lines=self.lines,
            first=self.first,
            prompt=self.prompt,
            tokens=self.tokens,
            sdk=self.sdk,
            at=self.at,
            started=self.started.copy(),
            done=sorted(self.done),
            compactions=history.count,
            damaged=history.damaged,
            restarts=[
                {k: row[k] for k in ("pre", "restart", "at", "offset")}
                for row in history.found
            ],
        )
        if history.active:
            state["ancestors"] = sorted(history.active.ancestors)
        return state

    def running(self, path):
        fallback = self.at or os.path.getmtime(path)
        since = time.time() - STALE_HOURS * 3600
        return {
            tid
            for tid, at in self.started.items()
            if tid not in self.done and (at or fallback) > since
        }


def scan(path, end, *, session=None):
    """Advance the checkpoint only after processing a whole batch."""
    size = os.path.getsize(path)
    if session is None:
        session = Session({})
    start = session.cache.get("offset", 0)
    if not start <= size <= transcript.MAX_TRANSCRIPT:
        return None
    with open(path, "rb") as fh:
        fh.seek(start)
        try:
            for offset, length, data in transcript.chunks(fh, size - start, b"", end):
                session.collect(start + offset, data, end)
                # A writer may still be appending the last JSON record.
                if data.endswith(b"\n"):
                    stop = start + offset + length
                    state = session.checkpoint(stop)
                    if len(data) == length:
                        head = data[:4096]
                        tail = data[-4096:]
                        state["head"] = session.cache.get("head") or [
                            start + offset,
                            len(head),
                            hashlib.sha256(head).hexdigest(),
                        ]
                        state["tail"] = [
                            stop - len(tail),
                            len(tail),
                            hashlib.sha256(tail).hexdigest(),
                        ]
                    else:
                        # Only the LF survives an oversized complete row.
                        gap = [stop - 1, 1, hashlib.sha256(b"\n").hexdigest()]
                        state["head"] = session.cache.get("head", gap)
                        state["tail"] = session.cache.get("tail", gap)
                    session.cache = state
            transcript.in_time(end)
        except TimeoutError:
            return None
    if session.history.damaged:
        return None
    return session.first, session.prompt, session.running(path)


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


def remember(path, saved, seen, *, progress=False):
    """Commit only if no competing Stop has updated this session."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if (last_suggestion(path) or {}) != saved:
            return None
        if progress:
            if not saved:
                prune(folder)
            write_state(path, seen)
            return None
        write_state(path, dict(seen, asked=True))
        asked = seen.get("asked") is True
        try:
            with open(path + ".asked", "x"):
                pass
        except OSError:
            asked = True
    finally:
        os.close(fd)
    prune(folder)
    return asked


def write_state(path, state):
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def prune(folder):
    """Remove state files of sessions older than KEEP_DAYS (at most 100)."""
    old = time.time() - KEEP_DAYS * 86400
    gone = 0
    with contextlib.suppress(OSError), os.scandir(folder) as entries:
        for entry in entries:
            # Keep the .asked marker even if the session resumes months later.
            if not entry.name.endswith(".json"):
                continue
            with contextlib.suppress(OSError):
                if entry.stat().st_mtime < old:
                    os.remove(entry.path)
                    gone += 1
                    if gone == 100:
                        return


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


def output(line, offer, path):
    """Show the user the line; with an offer, Claude goes on once to ask."""
    out = {"systemMessage": line + ("" if offer else LATER)}
    if offer:
        out["decision"] = "block"
        out["reason"] = offer.format(line=line, path=path)
    return json.dumps(out)


def notify(state, saved, seen, line, offer, path):
    """Save before asking. An exclusive marker survives a lost JSON file."""
    first = output(line, offer, path)
    later = output(line, "", path)
    try:
        asked = remember(state, saved, seen)
    except OSError:
        return
    if asked is None:
        return
    print(later if asked else first)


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
    initial = os.stat(path)
    length = initial.st_size
    if length > transcript.MAX_TRANSCRIPT:
        return
    state = state_file(data.get("session_id"))
    if state is None:
        return
    saved = last_suggestion(state) or {}
    cache = saved.get("scan")
    session = Session(cache.copy() if reusable(cache, initial, path) else {})
    result = scan(path, end, session=session)
    cache = session.cache
    current = os.stat(path)
    if (
        not os.path.samestat(initial, current)
        or current.st_size != length
        or current.st_mtime_ns != initial.st_mtime_ns
    ):
        return
    if cache:
        cache.update(
            file=[initial.st_dev, initial.st_ino],
            size=length,
            mtime=initial.st_mtime_ns,
        )
    tokens = session.tokens
    count = session.history.count
    before = saved.get("tokens")
    warned = saved.get("full")
    if not transcript.valid_count(warned) or warned >= length:
        warned = -1
    seen = {
        "tokens": tokens,
        "asked": saved.get("asked") is True or warned >= 0,
        "compactions": count,
        "scan": cache,
    }
    if warned >= 0:
        seen["full"] = warned
    previous = saved.get("prompt")
    if isinstance(previous, str) and SAFE_ID.fullmatch(previous):
        seen["prompt"] = previous
    if result is not None and not session.sdk:
        full = no_room(session.history.found, warned)
        if full:
            line, seen["full"] = full
            notify(state, saved, seen, line, FULL_OFFER, path)
            return
        first, prompt, running = result
        suggest = tokens > LIMIT and (
            not transcript.valid_count(before)
            or abs(tokens - before) >= REPEAT_GROWTH
            or count != saved.get("compactions", 0)
        )
        if suggest and not running and first and seen.get("prompt") != prompt:
            seen["prompt"] = prompt
            notify(state, saved, seen, suggestion(tokens, first), OFFER, path)
            return
    if cache and cache != saved.get("scan"):
        with contextlib.suppress(OSError):
            remember(state, saved, dict(saved, scan=cache), progress=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken hook must not get in the way of a turn
        record("fresh-session.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
