"""Deterministic transcript mixes and work bounds independent of machine speed."""

import io
import json
import random
import runpy
import sys
from pathlib import Path

import pytest
from test_fresh_session import (
    background,
    call,
    notification,
    prompt,
    queued_entry,
    result,
)

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS))
import transcript as reader  # noqa: E402


def row(entry, width=300):
    raw = json.dumps(entry, separators=(",", ":")).encode()
    return raw[:-1] + b',"pad":"' + b"x" * max(0, width - len(raw) - 10) + b'"}\n'


def mix(seed, count, shares=None):
    rng = random.Random(seed)
    words = (
        "compactMetadata",
        "compact_boundary",
        "user",
        "queued_command",
        "run_in_background",
        "tool_result",
        "timestamp",
        "tool-use-id",
    )
    entries = {
        "assistant": row(call(40000)),
        "long": row(call(40000), 4096),
        "user": row(prompt(None)),
        "prompt": row(prompt("typed"), 2048),
        "queued": row(queued_entry("continue")),
        "result": row(result("job")),
        "launch": row(call(40000, background("job"))),
        "done": row(notification("job")),
        "broken": b'{"type":\n',
        **{
            word + "-quote": row(dict(call(40000), prose=f'say "{word}"'))
            for word in words
        },
    }
    if shares is None:
        shares = {key: rng.random() for key in entries}
    return b"".join(
        rng.choices([entries[key] for key in shares], shares.values(), k=count)
    )


@pytest.mark.parametrize(
    "kind", ["user", "compactMetadata-quote", "compact_boundary-quote"]
)
def test_irrelevant_history_work(tmp_path, monkeypatch, kind):
    data = (
        row(call(20000))
        + mix(520, 12000, {"assistant": 9, kind: 1})
        + row(prompt("last"))
        + row(call(150000))
    )
    path = tmp_path / "session.jsonl"
    path.write_bytes(data)
    consumed = parsed = 0

    class Stream(io.BytesIO):
        def read(self, *args):
            nonlocal consumed
            raw = super().read(*args)
            consumed += len(raw)
            return raw

        def readline(self, *args):
            nonlocal consumed
            raw = super().readline(*args)
            consumed += len(raw)
            return raw

    decode = reader.decode_entry

    def counted(raw):
        nonlocal parsed
        parsed += 1
        return decode(raw)

    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    monkeypatch.setattr(reader, "decode_entry", counted)
    monkeypatch.setattr(reader, "open", lambda *_: Stream(data), raising=False)
    monkeypatch.setitem(hook["scan"].__globals__, "open", lambda *_: Stream(data))
    assert reader.compactions(path, 5, float("inf")) == []
    assert consumed == len(data)
    assert parsed == 0
    consumed = 0
    parsed = 0
    assert hook["scan"](path, float("inf")) == (20000, "last", set())
    assert consumed == len(data)
    assert parsed <= 10

    # Include the last-call lookup. Its suffix must be reused by both scans.
    consumed = parsed = 0
    namespace = hook["main"].__globals__
    payload = {"session_id": "sample", "transcript_path": str(path)}
    sent = []
    monkeypatch.setitem(namespace, "TAIL", reader.CHUNK)
    monkeypatch.setitem(namespace, "hook_input", lambda: payload)
    monkeypatch.setitem(namespace, "last_suggestion", lambda _: None)
    monkeypatch.setitem(namespace, "notify", lambda *args: sent.append(args))
    hook["main"]()
    assert len(sent) == 1
    assert consumed == len(data)
    assert parsed <= 10


def test_mixed_history_across_small_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "CHUNK", 127)
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    path = tmp_path / "session.jsonl"
    data = mix(520, 200) + row(call(30000, background("pending")))
    path.write_bytes(row(call(20000)) + data + row(prompt(None)))
    assert hook["scan"](path, float("inf")) == (
        20000,
        str(1 + data.count(b"\n")),
        {"pending"},
    )
