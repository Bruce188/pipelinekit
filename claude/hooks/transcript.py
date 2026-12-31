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

A transcript can reach hundreds of MB, so it is read once in chunks,
and no line over LINE_CAP is taken in. `end` is a time.monotonic() value. The
row shapes differ by Claude Code version: a field that is missing or unknown is
left out. No session text is returned. Used by
fresh-session.py and by the kit skill's check_context.py. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from datetime import datetime

MAX_TRANSCRIPT = 1024 * 1024 * 1024  # a longer transcript is not scanned
LINE_CAP = 4 * 1024 * 1024  # a longer transcript line is skipped
CHUNK = 1024 * 1024  # bytes read at a time
SCHEMA_KEYS = ("schema", "input_schema", "inputSchema")
# Even a cut compaction has an unescaped key, so an escaped mention is prose.
MARKER = re.compile(rb'"compact(?<!\\"compact)')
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
        if not re.search(r"[Tt ]\d{2}:?\d{2}", value):
            return None
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def in_time(end):
    if time.monotonic() > end:
        raise TimeoutError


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


class Restart:
    """Track only the open interval from a boundary to its first main call."""

    def __init__(self, offset, entry):
        data = entry.get("compactMetadata")
        pre = data.get("preTokens") if isinstance(data, dict) else None
        self.result = {
            "pre": pre if valid_count(pre) else 0,
            "restart": 0,
            "at": epoch(entry.get("timestamp")),
            "offset": offset,
            "parts": {},
            "tool_note": "",
        }
        self.parts = {}
        self.tools = {}
        self.incomplete = False
        self.ancestors = set()
        self.link(entry)

    def link(self, entry):
        uuid = entry.get("uuid")
        if isinstance(uuid, str) and uuid:
            self.ancestors.add(uuid)

    def more(self, entry):
        """False closes this interval. Publish no parts across a gap."""
        if not readable(entry):
            return False
        if entry.get("isSidechain"):
            return True
        if is_boundary(entry):
            return False
        parent = entry.get("parentUuid")
        if "parentUuid" in entry and (
            not isinstance(parent, str) or parent not in self.ancestors
        ):
            return False
        self.link(entry)
        if entry["type"] == "assistant":
            self.finish(context_of(entry))
            return False
        if entry["type"] == "user" and any(
            block.get("type") == "tool_result" for block in blocks(entry)
        ):
            return False
        part, count = put_back(entry, self.tools)
        if part == "tool definitions" and count is None:
            self.incomplete = True
        elif count:
            self.parts[part] = self.parts.get(part, 0) + count
        return True

    def finish(self, tokens):
        note = ""
        if self.tools:
            self.parts["tool definitions"] = sum(
                tool.get("text", 0) + tool.get("schema", 0) or len(name)
                for name, tool in self.tools.items()
            )
            note = coverage(self.tools)
            if self.incomplete:
                note = f"incomplete, {note}" if note else "incomplete"
        self.result.update(restart=tokens, parts=self.parts, tool_note=note)


def chunks(fh, remaining, tail, end):
    """Yield (offset, original length, row-aligned data) for each batch.
    Represent an oversized row by one gap, preserving offsets and numbering.
    """
    offset = 0
    partial = bytearray()
    length = 0
    marked = False
    while remaining or tail:
        in_time(end)
        if remaining:
            data = fh.read(min(CHUNK, remaining, LINE_CAP))
            if not data:
                raise OSError("transcript shortened")
            remaining -= len(data)
        else:
            data, tail = tail, b""
        if length:
            cut = data.find(b"\n") + 1
            piece = data[: cut or len(data)]
            length += len(piece)
            partial.extend(piece)
            oversized = length > LINE_CAP or (length == LINE_CAP and not cut)
            if oversized:
                # Retain only enough overlap for a marker crossing the edge.
                marked = marked or bool(MARKER.search(partial))
                del partial[: -len(b'\\"compact')]
            if not cut and (remaining or tail):
                continue
            if oversized:
                # One unreadable row. A marker also invalidates older restarts.
                gap = b'"compact' if marked else b" "
                yield offset, length, gap + (b"\n" if cut else b"")
            else:
                yield offset, length, bytes(partial)
            offset += length
            partial.clear()
            length, marked = 0, False
            data = data[len(piece) :]
        cut = data.rfind(b"\n") + 1
        if cut:
            yield offset, cut, data[:cut]
            offset += cut
        partial.extend(data[cut:])
        length = len(partial)
    if length:
        if length >= LINE_CAP:
            yield offset, length, b'"compact' if MARKER.search(partial) else b" "
        else:
            yield offset, length, bytes(partial)


class History:
    """Track recent restarts, including a boundary awaiting its first call."""

    def __init__(self, want):
        self.found = deque(maxlen=want)
        self.active = None
        self.damaged = False
        self.count = 0

    def feed(self, offset, data, end):
        if self.active is None and not MARKER.search(data):
            return
        lines = data.split(b"\n")
        if not lines[-1]:
            lines.pop()
        for line in lines:
            marker = MARKER.search(line)
            if marker or self.active:
                in_time(end)
                valid = len(line) < LINE_CAP
                entry = decode_entry(line) if valid else None
                if self.active and not self.active.more(entry):
                    self.active = None
                if marker:
                    if not readable(entry) or (
                        not entry.get("isSidechain")
                        and is_boundary(entry)
                        and entry["type"] != "system"
                    ):
                        self.found.clear()
                        self.damaged = True
                    elif not entry.get("isSidechain") and is_boundary(entry):
                        self.active = Restart(offset, entry)
                        self.count += 1
                        self.found.append(self.active.result)
                        self.damaged = False
            offset += len(line) + 1


def compactions(path, want, end):
    """The last want compactions, oldest first."""
    with open(path, "rb") as fh:
        size = os.path.getsize(path)
        if size > MAX_TRANSCRIPT:
            return []
        try:
            history = History(want)
            for offset, _, data in chunks(fh, size, b"", end):
                history.feed(offset, data, end)
            in_time(end)
            return [] if history.damaged else list(history.found)
        except TimeoutError:
            return []
