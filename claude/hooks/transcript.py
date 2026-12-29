"""Read a Claude Code transcript: its rows, and what each compaction left.

  compactions(path, want, end) -> the last `want` compactions, oldest first

A system row with compactMetadata or subtype compact_boundary is a compaction.
Each one found is a dict:

  pre      tokens in the context when it compacted, 0 when the row lacks them
  restart  tokens the first call of the main session after it sent, 0 without one
  at       seconds since 1970, or None
  offset   where its row starts in the file, which tells one from another
  parts    {name: characters} of what was put back before that call
  tool_note  coverage of tool definitions when fields are missing

A transcript can reach hundreds of MB, so it is read from the end in chunks,
and no line over LINE_CAP is taken in. `end` is a time.monotonic() value. The
row shapes differ by Claude Code version: a field that is missing or unknown is
left out. No session text is returned. Used by
fresh-session.py and by the kit skill's check_context.py. Stdlib only.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from datetime import datetime
from itertools import islice

MAX_TRANSCRIPT = 1024 * 1024 * 1024  # a longer transcript is not scanned
LINE_CAP = 4 * 1024 * 1024  # a longer transcript line is skipped
CHUNK = 1024 * 1024  # bytes read at a time on the way back
SCHEMA_KEYS = ("schema", "input_schema", "inputSchema")
MARKER = b'"compact'  # compact_boundary or compactMetadata if subtype is lost
# What an attachment row puts back: its type, the part it counts for, the field.
PARTS = {
    "invoked_skills": ("skills", "skills"),
    "skill_listing": ("skills", "content"),
    "mcp_instructions_delta": ("server instructions", "addedBlocks"),
    "agent_listing_delta": ("agent list", "addedLines"),
}


def decode_entry(line):
    """Keep sidechains distinguishable from unreadable rows."""
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


def parse(line):
    """The main-chain transcript entry on a line, or None."""
    entry = decode_entry(line)
    if entry is None or entry.get("isSidechain"):
        return None
    return entry


def blocks(entry):
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict)]


def valid_count(value):
    return type(value) is int and 0 <= value < 2**31


def usage_total(entry):
    """None for damaged usage, zero for an empty call."""
    message = entry.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return None
    # Older records omit both cache counts. A lone count leaves an unknown gap.
    if ("cache_creation_input_tokens" in usage) != ("cache_read_input_tokens" in usage):
        return None
    values = (
        usage.get("input_tokens"),
        usage.get("cache_creation_input_tokens", 0),
        usage.get("cache_read_input_tokens", 0),
    )
    if not all(map(valid_count, values)):
        return None
    total = sum(values)
    return total if valid_count(total) else None


def context_of(entry):
    """Tokens the call behind an assistant entry sent; 0 for anything else."""
    if not isinstance(entry, dict) or entry.get("type") != "assistant":
        return 0
    return usage_total(entry) or 0


def epoch(value):
    """Seconds since 1970 for a transcript timestamp; None if it has none."""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def in_time(end):
    if time.monotonic() > end:
        raise TimeoutError


def lines(fh, end, *, binary=False):
    """Numbered lines up to LINE_CAP, as bytes if binary, otherwise text.
    Longer lines leave gaps in the numbering. Raises TimeoutError past end."""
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
        yield n, raw if binary else raw.decode("utf-8", "replace")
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


class DamagedBoundary(Exception):
    """The next older compaction cannot safely stand in for this one."""


def readable(entry):
    return (
        entry is not None
        and isinstance(entry.get("type"), str)
        and bool(entry["type"])
        and isinstance(entry.get("isSidechain", False), bool)
    )


def is_boundary(entry):
    return entry.get("subtype") == "compact_boundary" or "compactMetadata" in entry


def boundaries(fh, size, end):
    """(offset, entry) of each compaction row, the last one first."""
    stop = size
    while (hit := find_back(fh, MARKER, stop, end)) >= 0:
        low = max(hit - LINE_CAP, 0)
        start = find_back(fh, b"\n", hit, end, low) + 1
        if start == 0 and low > 0:  # inside a line over the cap
            raise DamagedBoundary
        fh.seek(start)
        raw = fh.readline(LINE_CAP)
        entry = decode_entry(raw)
        if not readable(entry) or (len(raw) == LINE_CAP and not raw.endswith(b"\n")):
            raise DamagedBoundary
        if not entry.get("isSidechain") and is_boundary(entry):
            if entry["type"] != "system":
                raise DamagedBoundary
            yield start, entry
        stop = start


def characters(value, field="content"):
    """Count readable text independently in each block."""
    if isinstance(value, str):
        return len(value)
    if not isinstance(value, list):
        return None
    count = 0
    for item in value:
        if isinstance(item, dict):
            if field == "text" and item.get("type", "text") != "text":
                continue
            item = item.get(field)
        if isinstance(item, str):
            count += len(item)
    return count


def schema_length(item):
    """Count compact JSON characters, or the supplied schema text."""
    for key in SCHEMA_KEYS:
        schema = item.get(key)
        if isinstance(schema, str) and schema:
            return len(schema)
        if isinstance(schema, dict):
            return len(json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    return 0


def add_tools(tools, items, *, snapshot=False, leading=False):
    """Merge fields by name. Snapshot definitions take priority over listings."""
    if not isinstance(items, list):
        return False
    complete = True
    for item in items:
        schema = 0
        if leading and isinstance(item, list) and len(item) == 2:
            name, description = item
            if not isinstance(description, str):
                complete = False
        elif isinstance(item, str):
            name, _, description = item.partition(": ")
            name = name.strip()
        elif isinstance(item, dict):
            name = item.get("name")
            description = item.get("description", item.get("content", ""))
            if not isinstance(description, str):
                complete = False
                description = item.get("content")
            schema = schema_length(item)
            if not schema and any(k in item for k in SCHEMA_KEYS):
                complete = False
        else:
            complete = False
            continue
        if not isinstance(name, str) or not name.strip():
            complete = False
            continue
        tool = tools.setdefault(name, {})
        if (
            isinstance(description, str)
            and description
            and (snapshot or "text" not in tool)
        ):
            tool["text"] = len(description)
        if schema and (snapshot or "schema" not in tool):
            tool["schema"] = schema
    return complete


def coverage(tools):
    """Describe exactly which fields contribute to the tool total."""
    schemas = sum("schema" in tool for tool in tools.values())
    descriptions = sum("text" in tool for tool in tools.values())
    if not schemas:
        if not descriptions:
            return "names only"
        if descriptions == len(tools):
            return "descriptions only"
        return "descriptions and names only"
    if not descriptions and schemas == len(tools):
        return "input schemas only"
    missing = []
    if schemas < len(tools):
        missing.append("some input schemas missing")
    if descriptions < len(tools):
        missing.append("some descriptions missing")
    return ", ".join(missing)


def put_back(entry, tools):
    """(part, characters) of a row after a compaction; ("", 0) for others."""
    if entry.get("type") == "user" and entry.get("isCompactSummary") is True:
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        return "summary", characters(content, "text")
    if entry.get("type") != "attachment":
        return "", 0
    attachment = entry.get("attachment")
    kind = attachment.get("type") if isinstance(attachment, dict) else None
    if kind == "prompt_snapshot":
        leading = add_tools(tools, attachment.get("leadingTools", []), leading=True)
        definitions = add_tools(tools, attachment.get("tools", []), snapshot=True)
        return "tool definitions", 0 if leading and definitions else None
    if kind == "deferred_tools_delta":
        valid = add_tools(tools, attachment.get("addedLines"))
        return "tool definitions", 0 if valid else None
    if not isinstance(kind, str) or kind not in PARTS:
        return "", 0
    part, field = PARTS[kind]
    value = attachment.get(field)
    if field != "content" and not isinstance(value, list):
        return part, None
    return part, characters(value)


def restart_after(fh, offset, end):
    """(tokens of the first call after the compaction row at offset, parts
    put back before it, tool coverage note). Zero tokens means unknown."""
    fh.seek(offset)
    parts, tools = {}, {}
    # A gap can hide the first call and any part. A malformed field affects
    # only its own total. Missing tool fields have explicit coverage labels.
    incomplete_tools = False
    ancestors = set()
    for expected, (n, line) in enumerate(lines(fh, end, binary=True)):
        entry = decode_entry(line)
        if n != expected or not readable(entry):
            return 0, {}, ""
        if entry.get("isSidechain"):
            continue
        if n and is_boundary(entry):
            return 0, {}, ""
        # Older transcripts omit links. A recorded parent must be reachable
        # since the boundary, even when the gap precedes a later user turn.
        parent = entry.get("parentUuid")
        if (
            n
            and "parentUuid" in entry
            and (not isinstance(parent, str) or parent not in ancestors)
        ):
            return 0, {}, ""
        uuid = entry.get("uuid")
        if isinstance(uuid, str) and uuid:
            ancestors.add(uuid)
        if n == 0:
            continue
        if entry["type"] == "assistant":
            tokens = context_of(entry)
            break
        if entry["type"] == "user" and any(
            block.get("type") == "tool_result" for block in blocks(entry)
        ):
            return 0, {}, ""
        part, count = put_back(entry, tools)
        if part == "tool definitions" and count is None:
            incomplete_tools = True
        elif count:
            parts[part] = parts.get(part, 0) + count
    else:
        return 0, {}, ""

    if not tools:
        return tokens, parts, ""
    parts["tool definitions"] = sum(
        tool.get("text", 0) + tool.get("schema", 0) or len(name)
        for name, tool in tools.items()
    )
    note = coverage(tools)
    if incomplete_tools:
        note = f"incomplete, {note}" if note else "incomplete"
    return tokens, parts, note


def compactions(path, want, end):
    """The last `want` compactions, oldest first. Out of time, those it got to;
    none for a transcript over MAX_TRANSCRIPT."""
    found = []
    with contextlib.suppress(DamagedBoundary):
        found.extend(islice(newest_first(path, end), want))
    return found[::-1]


def newest_first(path, end):
    """Read until the caller has enough or time runs out."""
    with open(path, "rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        if size > MAX_TRANSCRIPT:
            return
        try:
            for offset, entry in boundaries(fh, size, end):
                restart, parts, note = restart_after(fh, offset, end)
                data = entry.get("compactMetadata")
                pre = data.get("preTokens") if isinstance(data, dict) else None
                yield {
                    "pre": pre if valid_count(pre) else 0,
                    "restart": restart,
                    "at": epoch(entry.get("timestamp")),
                    "offset": offset,
                    "parts": parts,
                    "tool_note": note,
                }
        except TimeoutError:
            pass
