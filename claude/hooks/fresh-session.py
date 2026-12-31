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
import fcntl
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
TAIL = 4 * 1024 * 1024  # bytes read from the end for the last call
DEFER_JOBS = 32 * 1024 * 1024  # above this size, check for a warning first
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


LAUNCH_KEYS = (b'"run_in_background"', *(text.encode() for text in LAUNCHED))
ERROR = re.compile(rb'"is_error"[ \t\r]*:[ \t\r]*true')
NOTICE = b"<tool-use-id>"
ESCAPE = re.compile(rb"\\u00[2-7]")
RESULT_ID = re.compile(rb'"tool_use_id"\s*:\s*"([^"\\]*)"')
NOTICE_ID = re.compile(rb"<tool-use-id>([^<\\\s]+)</tool-use-id>")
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


def backwards(fh, size, tail, end):
    """Join cut rows across reverse reads, retaining at most one capped row."""
    pos = size - len(tail)
    data = tail
    partial = b""
    while True:
        transcript.in_time(end)
        rows = data.split(b"\n")
        rows[-1] += partial
        if pos:
            partial = rows.pop(0)[: transcript.LINE_CAP]
        yield rows
        if not pos:
            return
        length = min(pos, transcript.CHUNK)
        pos -= length
        fh.seek(pos)
        data = fh.read(length)
        if len(data) != length:
            raise OSError("transcript shortened")


def earlier_entrypoint(path, size, tail, end):
    """Recover the launch mode when the suffix has no complete source row."""
    with open(path, "rb") as fh:
        for rows in backwards(fh, size, tail, end):
            for raw in reversed(rows):
                if b'"entrypoint"' not in raw or len(raw) >= transcript.LINE_CAP:
                    continue
                transcript.in_time(end)
                entry = parse(raw)
                source = entry and entry.get("entrypoint")
                if isinstance(source, str) and source:
                    return source
    return ""


class Session:
    """Index possible task events during history(), then resolve only live jobs."""

    def __init__(self, fh, size, tail, end):
        self.fh, self.size, self.tail, self.end = fh, size, tail, end
        self.first = self.first_offset = self.first_line = None
        self.lines = 0
        self.launches = []
        self.settlements = {}
        self.doubtful = set()

    def collect(self, offset, data):
        if self.first == 0:
            return
        escaped = hits(data, ESCAPE)
        if self.first is None:
            # An ASCII escape can hide both the first call and a task event.
            # Reuse those hits below. Stop the assistant search at the first call.
            escaped = list(escaped)
            previous = -1
            for left, right in heapq.merge(hits(data, b"assistant"), escaped):
                if left == previous:
                    continue
                previous = left
                entry = parse(data[left:right].decode(errors="replace"))
                if entry and entry.get("type") == "assistant":
                    self.first_offset = offset + left
                    self.first_line = self.lines + data.count(b"\n", 0, left)
                    self.first = context_of(entry)
                    if not self.first:
                        return
                    break
        # A gap from chunks() contributes exactly one LF, even for a huge row.
        self.lines += data.count(b"\n")
        for pattern in LAUNCH_KEYS:
            for a, b in hits(data, pattern):
                self.launches.append((offset + a, b - a))
        for pattern, ids in ((ERROR, RESULT_ID), (NOTICE, NOTICE_ID)):
            for a, b in hits(data, pattern):
                ref = (offset + a, b - a)
                raw = data[a:b]
                names = ids.findall(raw)
                marker = b'"tool_use_id"' if pattern is ERROR else NOTICE
                if not names or (b"\\" in raw and len(names) < raw.count(marker)):
                    self.doubtful.add(ref)
                for name in names:
                    self.settlements.setdefault(
                        name.decode(errors="replace"), []
                    ).append(ref)
        for a, b in escaped:
            ref = (offset + a, b - a)
            self.launches.append(ref)
            self.doubtful.add(ref)

    def entry(self, offset, length):
        transcript.in_time(self.end)
        prefix = self.size - len(self.tail)
        raw = b""
        if offset < prefix:
            self.fh.seek(offset)
            raw = self.fh.read(min(length, prefix - offset))
        if offset + length > prefix:
            raw += self.tail[max(0, offset - prefix) : offset + length - prefix]
        return self.event(raw, offset > self.first_offset)

    @staticmethod
    def event(raw, after_first):
        # Preserve the original session filter, including its timestamp scope.
        line = raw.decode(errors="replace")
        if after_first:
            squeezed = line.replace(" ", "").replace("\t", "").replace("\r", "")
            if not (
                '"run_in_background":true' in squeezed
                or '"type":"user"' in squeezed
                or '"queued_command"' in squeezed
            ):
                return None
        return parse(line)

    def latest(self, timestamp=False):
        # The final empty field of a terminated file counts in the reverse split.
        number = self.lines
        for rows in backwards(self.fh, self.size, self.tail, self.end):
            base = number - len(rows) + 1
            if timestamp:
                candidates = [
                    i
                    for i, r in enumerate(rows)
                    if b'"timestamp"' in r or b"\\u00" in r
                ]
            else:
                candidates = [
                    i
                    for i, r in enumerate(rows)
                    if r.find(b'"user"') >= 0 or r.find(b'"queued_command"') >= 0
                ]
            for i in reversed(candidates):
                raw = rows[i]
                if len(raw) >= transcript.LINE_CAP:
                    continue
                if not timestamp and raw.find(b'"queued_command"') < 0:
                    tool = COMPACT_TOOL.search(raw) or TOOL.search(raw)
                    if (
                        tool
                        and raw.find(b'"message"') == tool.start()
                        and raw.find(b'"message"', tool.end()) < 0
                    ):
                        continue
                    if META.search(raw) and raw.count(b'"isMeta"') == 1:
                        continue
                entry = self.event(raw, base + i > self.first_line)
                if not entry:
                    continue
                if timestamp:
                    if at := epoch(entry.get("timestamp")):
                        return at
                elif queued_prompt(entry) or (
                    is_prompt(entry) and not entry.get("isCompactSummary")
                ):
                    uuid = entry.get("uuid")
                    return (
                        uuid
                        if isinstance(uuid, str) and SAFE_ID.fullmatch(uuid)
                        else str(base + i)
                    )
            number = base - 1
        return None if timestamp else ""

    def running(self, path):
        # The newest explicit launch wins. Without one, setdefault in
        # chronological order means the earliest launch result wins.
        since = time.time() - STALE_HOURS * 3600
        fallback = None
        explicit = set()
        implicit = {}
        settled = set()
        checked = set()

        def live(tid, at):
            nonlocal fallback
            if not at:
                if fallback is None:
                    fallback = self.latest(timestamp=True) or os.path.getmtime(path)
                at = fallback
            if at <= since or tid in settled:
                return False
            refs = self.settlements.get(tid, [])
            if self.doubtful:
                refs.extend(self.doubtful)
                self.doubtful.clear()
            for ref in refs:
                if ref in checked:
                    continue
                checked.add(ref)
                row = self.entry(*ref)
                if row:
                    settled.update(notified(row))
                    for block in blocks(row):
                        if (
                            block.get("type") == "tool_result"
                            and block.get("is_error") is True
                        ):
                            name = block.get("tool_use_id")
                            if isinstance(name, str):
                                settled.add(name)
            return tid not in settled

        previous = None
        self.launches.sort(reverse=True)
        for ref in self.launches:
            if previous == ref:
                continue
            previous = ref
            entry = self.entry(*ref)
            if not entry:
                continue
            at = epoch(entry.get("timestamp"))
            for block in blocks(entry):
                args = block.get("input")
                if (
                    block.get("type") == "tool_use"
                    and isinstance(args, dict)
                    and args.get("run_in_background") is True
                ):
                    tid = block.get("id")
                    if isinstance(tid, str) and tid not in explicit:
                        explicit.add(tid)
                        if live(tid, at):
                            return {tid}
                elif (
                    block.get("type") == "tool_result"
                    and block.get("is_error") is not True
                    and result_text(block).startswith(LAUNCHED)
                ):
                    tid = block.get("tool_use_id")
                    if isinstance(tid, str):
                        implicit[tid] = at
        for tid, at in implicit.items():
            if tid not in explicit and live(tid, at):
                return {tid}
        return set()


def scan(path, end, *, tail=b"", visit=True, restarts=None, warned=-1):
    """Collect prompts and active jobs alongside the latest two restarts."""
    size = os.path.getsize(path)
    if size > transcript.MAX_TRANSCRIPT or size < len(tail):
        return None
    with open(path, "rb") as fh:
        try:
            if visit and not tail:
                fh.seek(max(0, size - TAIL))
                tail = fh.read(TAIL)
                fh.seek(0)
            session = Session(fh, size, tail, end)
            batches = transcript.chunks(fh, size - len(tail), tail, end)
            # On large transcripts a full restart makes the job index wasted
            # work. Keep the shared pass for small files and standalone scans.
            defer = visit and restarts is not None and size > DEFER_JOBS
            found = transcript.history(
                batches, 2, end, session.collect if visit and not defer else None
            )
            if defer and not no_room(found, warned):
                fh.seek(0)
                for offset, data in transcript.chunks(fh, size - len(tail), tail, end):
                    session.collect(offset, data)
                transcript.in_time(end)
            if restarts is not None:
                restarts.extend(found)
            if not session.first:
                return session.first, "", set()
            running = session.running(path)
            prompt = "" if running and restarts is not None else session.latest()
            transcript.in_time(end)
            return session.first, prompt, running
        except TimeoutError:
            return None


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


def remember(path, saved, seen):
    """Commit only if no competing Stop has updated this session."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if (last_suggestion(path) or {}) != saved:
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
        result = scan(
            path, end, tail=tail, visit=visit, restarts=restarts, warned=warned
        )
        # Never combine a cached suffix with a prefix from a changed file.
        current = os.stat(path)
        if (
            not os.path.samestat(initial, current)
            or current.st_size != length
            or current.st_mtime_ns != initial.st_mtime_ns
        ):
            return
        if result is None:
            return
        full = no_room(restarts, warned)
        if prefix and not entrypoint and (full or suggest):
            if earlier_entrypoint(path, length, tail, end).startswith("sdk"):
                return
            transcript.in_time(end)
    except (transcript.DamagedBoundary, TimeoutError):
        return
    if full:
        line, seen["full"] = full
        notify(state, saved, seen, line, FULL_OFFER, path)
        return
    if not suggest:
        return
    first, prompt, running = result
    if running or not first or seen.get("prompt") == prompt:
        return
    seen["prompt"] = prompt
    notify(state, saved, seen, suggestion(tokens, first), OFFER, path)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken hook must not get in the way of a turn
        record("fresh-session.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
