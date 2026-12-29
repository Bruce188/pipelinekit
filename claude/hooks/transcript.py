"""Read a Claude Code transcript: its rows, and what each compaction left.

  compactions(path, want, end) -> the last `want` compactions, oldest first

A compaction is a row of subtype compact_boundary. Each one found is a dict:

  pre      tokens in the context when it compacted, 0 when the row lacks them
  restart  tokens the first call of the main session after it sent, 0 without one
  at       seconds since 1970, or None
  offset   where its row starts in the file, which tells one from another
  parts    {name: characters} of what was put back before that call

A transcript can reach hundreds of MB, so it is read from the end in chunks,
and no line over LINE_CAP is taken in. `end` is a time.monotonic() value. The
row shapes differ by Claude Code version: a field that is missing or unknown is
left out. Only numbers come back, never text of the session. Used by
fresh-session.py and by the kit skill's check_context.py. Stdlib only.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

MAX_TRANSCRIPT = 1024 * 1024 * 1024  # a longer transcript is not scanned
LINE_CAP = 4 * 1024 * 1024  # a longer transcript line is skipped
CHUNK = 1024 * 1024  # bytes read at a time on the way back
MARKER = b"compact_boundary"
# What an attachment row puts back: its type, the part it counts for, the field.
PARTS = {
    "invoked_skills": ("skills", "skills"),
    "skill_listing": ("skills", "content"),
    "deferred_tools_delta": ("tool definitions", "addedLines"),
    "mcp_instructions_delta": ("server instructions", "addedBlocks"),
    "agent_listing_delta": ("agent list", "addedLines"),
}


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


def epoch(value):
    """Seconds since 1970 for a transcript timestamp; None if it has none."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def in_time(end):
    if time.monotonic() > end:
        raise TimeoutError


def lines(fh, end):
    """(number, text) of each line up to LINE_CAP bytes; longer lines are
    skipped. Raises TimeoutError past end."""
    n = 0
    while True:
        in_time(end)
        raw = fh.readline(LINE_CAP)
        if not raw:
            return
        if len(raw) == LINE_CAP and not raw.endswith(b"\n"):
            while raw and not raw.endswith(b"\n"):  # the rest of a long line
                in_time(end)
                raw = fh.readline(LINE_CAP)
            n += 1
            continue
        yield n, raw.decode("utf-8", "replace")
        n += 1


def find_back(fh, needle, stop, end, low=0):
    """Where needle last starts in the bytes from low up to stop, or -1."""
    high = stop
    while high > low:
        in_time(end)
        start = max(high - CHUNK, low)
        fh.seek(start)
        # Some bytes more, for a needle that crosses the edge of the chunk.
        data = fh.read(min(high + len(needle) - 1, stop) - start)
        at = data.rfind(needle)
        if at >= 0:
            return start + at
        high = start
    return -1


def boundaries(fh, size, end):
    """(offset, entry) of each compaction row, the last one first."""
    stop = size
    while (hit := find_back(fh, MARKER, stop, end)) >= 0:
        low = max(hit - LINE_CAP, 0)
        start = find_back(fh, b"\n", hit, end, low) + 1
        if start == 0 and low > 0:  # inside a line over the cap
            stop = low
            continue
        fh.seek(start)
        raw = fh.readline(LINE_CAP)
        entry = parse(raw.decode("utf-8", "replace"))
        if (
            entry is not None
            and entry.get("type") == "system"
            and entry.get("subtype") == "compact_boundary"
        ):
            yield start, entry
        stop = start


def characters(value):
    """Characters in a text, or in a list of texts or of {content: text}."""
    if isinstance(value, str):
        return len(value)
    if not isinstance(value, list):
        return 0
    texts = [v.get("content") if isinstance(v, dict) else v for v in value]
    return sum(len(t) for t in texts if isinstance(t, str))


def put_back(entry):
    """(part, characters) of a row after a compaction; ("", 0) for others."""
    if entry.get("isCompactSummary") is True:
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = [b.get("text") for b in content if isinstance(b, dict)]
        return "summary", characters(content)
    attachment = entry.get("attachment")
    kind = attachment.get("type") if isinstance(attachment, dict) else None
    if not isinstance(kind, str) or kind not in PARTS:
        return "", 0
    part, field = PARTS[kind]
    return part, characters(attachment.get(field))


def restart_after(fh, offset, end):
    """(tokens of the first call after the compaction row at offset, parts
    put back before it); the tokens are 0 when the next compaction or the end
    of the file comes first."""
    fh.seek(offset)
    parts = {}
    for n, line in lines(fh, end):
        entry = parse(line)
        if n == 0 or entry is None:
            continue
        if entry.get("subtype") == "compact_boundary":
            break
        tokens = context_of(entry)
        if tokens:
            return tokens, parts
        part, count = put_back(entry)
        if count:
            parts[part] = parts.get(part, 0) + count
    return 0, parts


def compactions(path, want, end):
    """The last `want` compactions, oldest first. Out of time, those it got to;
    none for a transcript over MAX_TRANSCRIPT."""
    found = []
    with open(path, "rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        if size > MAX_TRANSCRIPT:
            return found
        try:
            for offset, entry in boundaries(fh, size, end):
                restart, parts = restart_after(fh, offset, end)
                data = entry.get("compactMetadata")
                pre = data.get("preTokens") if isinstance(data, dict) else None
                known = isinstance(pre, int) and not isinstance(pre, bool) and pre > 0
                found.append(
                    {
                        "pre": pre if known else 0,
                        "restart": restart,
                        "at": epoch(entry.get("timestamp")),
                        "offset": offset,
                        "parts": parts,
                    }
                )
                if len(found) == want:
                    break
        except TimeoutError:
            pass
    return found[::-1]
