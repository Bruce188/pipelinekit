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
    raw = json.dumps(entry, ensure_ascii=False, separators=(",", ":")).encode()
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
        "assistant": call(40000),
        "long": call(40000),
        "user": prompt(None),
        "prompt": prompt("typed"),
        "queued": queued_entry("continue"),
        "meta": dict(prompt(None), isMeta=True),
        "result": result("job", text="\x1b[32m雪"),
        "launch": call(40000, background("job")),
        "done": notification("job"),
        "broken": {},
        **{word + "-quote": dict(call(40000), prose=f'say "{word}"') for word in words},
    }
    if shares is None:
        shares = {key: rng.random() for key in entries}
    output = bytearray()
    pending = None
    for i, key in enumerate(rng.choices(list(shares), shares.values(), k=count)):
        # Pair launches with their own notification even in a random mix.
        if pending is not None:
            key = "done"
        elif key == "launch" and i + 1 == count:
            key = "assistant"
        entry = entries[key]
        if key == "result":
            block = entry["message"]["content"][0]
            block.pop("is_error", None)
            if i % 3:
                block["is_error"] = i % 3 == 1
            keys = ["type", "tool_use_id"]
            if i % 2:
                keys.reverse()
            entry["message"]["content"][0] = {k: block[k] for k in keys} | block
        entry.update(
            uuid=f"u{i}", timestamp=f"2099-01-01T00:00:00.{i:06}Z", toolId="job"
        )
        tool_id = pending or f"job{i}"
        pending = tool_id if key == "launch" else None
        raw = row(entry, {"long": 4096, "prompt": 2048}.get(key, 300)).replace(
            b"job", tool_id.encode()
        )
        output.extend(raw[:-2] + b"\n" if key == "broken" else raw)
    return bytes(output)


@pytest.mark.parametrize(
    "kind",
    ["result", "meta", "user", "compactMetadata-quote", "compact_boundary-quote"],
)
def test_irrelevant_history_work(tmp_path, monkeypatch, kind):
    jobs = (
        [
            row(notification("settled")),
            row(
                dict(
                    call(20000, background("settled")), timestamp="2099-01-01T00:00:00Z"
                )
            ),
            row(
                dict(
                    call(20000, background("failed")), timestamp="2099-01-01T00:00:01Z"
                )
            ),
            row(result("failed", error=True)),
        ]
        if kind == "result"
        else []
    )
    data = (
        row(call(20000))
        + b"".join(jobs)
        + mix(520, 12000, {"assistant": 1, kind: 9})
        + row(prompt("last"))
        + row(call(150000))
    )
    path = tmp_path / "session.jsonl"
    path.write_bytes(data)
    consumed = parsed = 0
    reads = []

    class Stream(io.BytesIO):
        def read(self, *args):
            nonlocal consumed
            start = self.tell()
            raw = super().read(*args)
            reads.append((start, self.tell()))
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
    reads.clear()
    consumed = 0
    parsed = 0
    assert hook["scan"](path, float("inf")) == (20000, "last", set())
    assert consumed == len(data)
    # Each chunk can include one split row. Track the last prompt, time,
    # entrypoint and call per batch, plus every job event for later Stops.
    events = data.count(b'"is_error":true') + len(jobs)
    bound = 12 * (1 + len(data) // reader.CHUNK) + events
    assert parsed <= bound

    # The Stop hook must also read every byte exactly once.
    reads.clear()
    consumed = parsed = 0
    namespace = hook["main"].__globals__
    payload = {"session_id": "sample", "transcript_path": str(path)}
    sent = []
    monkeypatch.setitem(namespace, "hook_input", lambda: payload)
    monkeypatch.setitem(namespace, "last_suggestion", lambda _: None)
    monkeypatch.setitem(namespace, "notify", lambda *args: sent.append(args))
    hook["main"]()
    assert len(sent) == 1
    cursor = 0
    for start, stop in sorted(reads):
        assert start == cursor
        cursor = stop
    assert cursor == len(data)
    assert parsed <= bound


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


def test_adjacent_settlements_and_reused_ids(tmp_path):
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    path = tmp_path / "session.jsonl"
    past = "2001-01-01T00:00:00Z"
    future = "2099-01-01T00:00:00Z"
    data = b"".join(
        map(
            row,
            [
                call(20000),
                notification("one"),
                notification("two"),
                call(30000, background("one"), background("two")),
                dict(call(40000, background("repeat")), timestamp=future),
                dict(call(40000, background("repeat")), timestamp=past),
                result("agent", text="Async agent launched", at=past),
                result("agent", text="Async agent launched", at=future),
                prompt("typed"),
                call(150000),
            ],
        )
    )
    path.write_bytes(data)
    assert hook["scan"](path, float("inf")) == (20000, "typed", set())


def test_prompt_behind_results_and_meta(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "CHUNK", 197)
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    path = tmp_path / "session.jsonl"
    last = result("last")
    block = last["message"]["content"][0]
    block["type"] = block.pop("type")
    path.write_bytes(
        row(call(20000))
        + row(prompt(None))
        + mix(520, 500, {"result": 8, "meta": 2})
        + row(last)
        + row(call(150000)).rstrip()
    )
    parsed = []
    decode = reader.decode_entry

    def counted(raw):
        parsed.append(raw)
        return decode(raw)

    monkeypatch.setattr(reader, "decode_entry", counted)
    assert hook["scan"](path, float("inf")) == (20000, "1", set())
    # With chunks smaller than a row, each row can itself be a checkpoint.
    # Only timestamp, entrypoint and job lookups should touch these results.
    assert sum(b'"tool_result"' in r for r in parsed) <= 2 * 500 + 1


def test_escaped_events_and_ambiguous_prompt(tmp_path, monkeypatch):
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    path = tmp_path / "session.jsonl"
    monkeypatch.setattr(reader, "CHUNK", 103)
    data = (
        row(call(20000, background("error"), background("a/b")))
        + row(result("error", True)).replace(b"is_error", rb"is_\u0065rror")
        + row(notification("a/b")).replace(b"a/b", rb"a\/b")
        + row(dict(prompt("last"), nested=result("t")))
        + row(call(150000))
    )
    path.write_bytes(data)
    assert hook["scan"](path, float("inf")) == (20000, "last", set())
    path.write_bytes(
        data
        + row(result("new", text="Async agent launched")).replace(
            b"Async", rb"\u0041sync"
        )
    )
    assert hook["scan"](path, float("inf")) == (20000, "last", {"new"})


def test_full_restart_keeps_jobs_for_later_stops(tmp_path, monkeypatch, capsys):
    from test_restart_size import compacted

    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    path = tmp_path / "session.jsonl"
    before = row(call(20000, background("pending")))
    path.write_bytes(
        before
        + b"".join(map(row, compacted(150000)))
        + row(result("other")) * 40
        + row(call(155000))
    )

    payload = {"session_id": "sample", "transcript_path": str(path)}
    namespace = hook["main"].__globals__
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path))
    monkeypatch.setitem(namespace, "hook_input", lambda: payload)
    monkeypatch.setattr(reader, "CHUNK", 1024)
    collected = []
    collect = hook["Session"].collect

    def counted(session, offset, data, end):
        collected.append(offset)
        collect(session, offset, data, end)

    monkeypatch.setattr(hook["Session"], "collect", counted)
    hook["main"]()
    assert "restarted at 150k" in json.loads(capsys.readouterr().out)["systemMessage"]
    state = tmp_path / "fresh-session" / "sample.json"
    saved = json.loads(state.read_text())
    progress = saved.pop("scan")
    assert progress["offset"] == path.stat().st_size
    assert "pending" in progress["started"]
    assert saved == {
        "compactions": 1,
        "tokens": 155000,
        "asked": True,
        "full": len(before),
    }
    assert collected[0] == 0
    collected.clear()

    # Once warned, the pending job still suppresses the ordinary suggestion.
    with path.open("ab") as stream:
        stream.write(row(prompt("next")) + row(call(185000)))
    hook["main"]()
    assert collected == [progress["offset"]] and not capsys.readouterr().out
    with path.open("ab") as stream:
        stream.write(row(notification("pending")) + row(call(185000)))
    hook["main"]()
    assert (
        "each call re-sends 185k"
        in json.loads(capsys.readouterr().out)["systemMessage"]
    )
