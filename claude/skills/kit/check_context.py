"""What compactions leave in the newest session of the project, for check.py.

The numbers come from that session's transcript, read by transcript.py next to
the kit's hooks. Only sizes are shown, no text of the session. A transcript
without a compaction, one over the size limit and a missing field give no line.
"""

from __future__ import annotations

import importlib.util
import os
import re
import time

READER = "hooks/transcript.py"
SECONDS = 4  # reading time, as in fresh-session.py
LAST = 5  # compactions shown
LARGEST = 4  # parts shown
SLUG = re.compile(r"[^A-Za-z0-9]")  # Claude Code writes each of these as "-"


def newest_session(home: str, folders: list[str]) -> str:
    """The transcript changed last among the sessions of these folders, or ''."""
    newest, when = "", -1.0
    for folder in {SLUG.sub("-", f) for f in folders if f}:
        try:
            entries = list(os.scandir(os.path.join(home, "projects", folder)))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.name.endswith(".jsonl") or not e.is_file():
                    continue
                at = e.stat().st_mtime
            except OSError:
                continue
            if at > when:
                newest, when = e.path, at
    return newest


def load_reader(path: str):
    spec = importlib.util.spec_from_file_location("kit_transcript", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(c, folders: list[str]) -> None:
    """Info lines: the restart size after each of the last compactions, and the
    largest parts the last one put back. A missing reader is an install
    problem, which the report names on its own."""
    path = newest_session(c.home, folders)
    if not path:
        return
    try:
        reader = load_reader(c.path(READER))
        found = reader.compactions(path, LAST, time.monotonic() + SECONDS)
    except Exception:  # noqa: BLE001 - information only: show nothing
        return
    for one in found:
        if not one["pre"] or not one["restart"]:
            continue
        when = ""
        if one["at"] is not None:
            at = time.gmtime(one["at"])
            when = f", {time.strftime('%Y-%m-%d %H:%M UTC', at)}"
        share = round(one["restart"] / one["pre"] * 100)
        c.add(
            "context",
            "info",
            f"restarted at {one['restart']:,} tokens after compacting at "
            f"{one['pre']:,} ({share}%){when}",
        )
    if not found or not found[-1]["pre"] or not found[-1]["restart"]:
        return
    parts = found[-1]["parts"]
    if parts:
        largest = sorted(parts.items(), key=lambda kv: (-kv[1], kv[0]))[:LARGEST]
        note = found[-1]["tool_note"]
        shown = ", ".join(
            f"{name} {count:,}"
            + (f" ({note})" if name == "tool definitions" and note else "")
            for name, count in largest
        )
        c.add(
            "context",
            "info",
            f"largest parts the last compaction put back, in characters: {shown}",
        )
