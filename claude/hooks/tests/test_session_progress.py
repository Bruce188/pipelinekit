"""Fresh-session Stop state across calls."""

import json
import os
import runpy

import pytest
from test_fresh_session import (
    HOOKS,
    append,
    background,
    call,
    notification,
    prompt,
    run,
    transcript,
)
from test_fresh_session import home as home
from test_restart_size import boundary


def test_prune_walks_past_recent_files_and_removes_at_most_100(tmp_path):
    for i in range(1101):
        (tmp_path / f"{i}.json").touch()
    # Keep the first thousand in directory order recent.
    files = list(tmp_path.iterdir())
    for path in files[1000:]:
        os.utime(path, (1, 1))
    prune = runpy.run_path(str(HOOKS / "fresh-session.py"))["prune"]
    prune(tmp_path)
    assert len(list(tmp_path.iterdir())) == 1001
    prune(tmp_path)
    assert set(tmp_path.iterdir()) == set(files[:1000])


def test_output_format_failure_leaves_offer_available(tmp_path):
    state = str(tmp_path / "session.json")
    notify = runpy.run_path(str(HOOKS / "fresh-session.py"))["notify"]
    with pytest.raises(KeyError):
        notify(state, {}, {}, "line", "{missing}", "session.jsonl")
    assert not list(tmp_path.iterdir())


def test_timeout_resumes_after_complete_rows(home, tmp_path, monkeypatch, capsys):
    path = transcript(tmp_path, prompt("p"), call(20000, background("job")))
    offset = path.stat().st_size
    append(path, call(150000))
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    env = hook["main"].__globals__
    payload = {"session_id": "s1", "transcript_path": str(path)}
    monkeypatch.setitem(env, "hook_input", lambda: payload)
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    reader = hook["transcript"]
    monkeypatch.setattr(reader, "CHUNK", offset)
    chunks = reader.chunks

    def slow(*args, **kwargs):
        yield next(chunks(*args, **kwargs))
        raise TimeoutError

    monkeypatch.setattr(reader, "chunks", slow)
    hook["main"]()
    assert not capsys.readouterr().out
    state = tmp_path / "state/fresh-session/s1.json"
    assert json.loads(state.read_text())["scan"]["offset"] == offset
    assert not state.with_suffix(".json.asked").exists()

    starts = []

    def tracked(stream, *args, **kwargs):
        starts.append(stream.tell())
        yield from chunks(stream, *args, **kwargs)

    monkeypatch.setattr(reader, "chunks", tracked)
    hook["main"]()
    assert not capsys.readouterr().out
    end = path.stat().st_size
    append(path, notification("job"))
    hook["main"]()
    assert starts == [offset, end]
    assert json.loads(capsys.readouterr().out)["decision"] == "block"


def test_compaction_across_stops_skips_growth_once(home, tmp_path):
    path = transcript(tmp_path, prompt("p"), call(20000), call(110000))
    assert run(home, path)["decision"] == "block"
    append(path, boundary())
    assert run(home, path) is None
    append(path, call(40000), prompt("next"))
    assert run(home, path) is None
    append(path, call(111000))
    assert "decision" not in run(home, path)
    append(path, prompt("later"), call(112000))
    assert run(home, path) is None


def test_pending_restart_and_partial_record(home, tmp_path):
    path = transcript(tmp_path, boundary())
    raw = json.dumps(call(155000)).encode()
    with path.open("ab") as stream:
        stream.write(raw[:30])
    assert run(home, path) is None
    with path.open("ab") as stream:
        stream.write(raw[30:] + b"\n")
    assert "restarted at 155k" in run(home, path)["systemMessage"]


def test_truncated_transcript_discards_jobs(home, tmp_path):
    path = transcript(
        tmp_path, prompt("old"), call(20000, background("job")), call(150000)
    )
    assert run(home, path) is None
    transcript(tmp_path, prompt("new"), call(20000), call(150000))
    assert run(home, path)["decision"] == "block"


def test_invalid_checkpoint_rebuilds_without_asking_again(home, tmp_path):
    path = transcript(tmp_path, prompt("p"), call(20000), call(110000))
    assert run(home, path)["decision"] == "block"
    state = tmp_path / "state/fresh-session/s1.json"
    saved = json.loads(state.read_text())
    saved["scan"]["started"] = None
    state.write_text(json.dumps(saved))
    append(path, prompt("next"), call(140000))
    assert "decision" not in run(home, path)


def test_longer_rewrite_discards_jobs(home, tmp_path):
    path = transcript(tmp_path, prompt("old"), call(20000, background("job")))
    assert run(home, path) is None
    transcript(tmp_path, prompt("new", "x" * 500), call(20000), call(150000))
    assert run(home, path)["decision"] == "block"


def test_oversized_unfinished_row_is_one_gap(home, tmp_path):
    path = transcript(tmp_path, prompt("p"), call(20000))
    offset = path.stat().st_size
    with path.open("ab") as stream:
        stream.write(b'{"type":"user","pad":"' + b"x" * (4 * 1024 * 1024))
    assert run(home, path) is None
    state = tmp_path / "state/fresh-session/s1.json"
    assert json.loads(state.read_text())["scan"]["offset"] == offset
    with path.open("ab") as stream:
        stream.write(b'","compactMetadata":{}}\n')
    append(path, call(150000))
    assert run(home, path) is None


def test_assistant_text_cannot_finish_job(home, tmp_path):
    echo = dict(notification("job"), type="assistant")
    path = transcript(tmp_path, prompt("p"), call(20000, background("job")))
    assert run(home, path) is None
    append(path, echo, call(150000))
    assert run(home, path) is None


def test_silent_sessions_also_expire_state(home, tmp_path):
    old = tmp_path / "state/fresh-session/old.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    os.utime(old, (1, 1))
    assert run(home, transcript(tmp_path, call(20000))) is None
    assert not old.exists()
