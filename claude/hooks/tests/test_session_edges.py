"""Regression cases for restart reports and Stop hook state."""

from test_fresh_session import call, run, transcript
from test_fresh_session import home as home
from test_restart_size import boundary, kit_lines, summary


def test_no_parts_without_both_sizes(tmp_path):
    folder = tmp_path / "projects/project"
    folder.mkdir(parents=True)
    for start, end in (
        (boundary(compactMetadata=None), call(80_000)),
        (boundary(), {"type": "assistant"}),
    ):
        transcript(folder, start, summary(), end)
        assert kit_lines(tmp_path) == []


def test_date_without_time_cannot_establish_a_half_hour_gap(home, tmp_path):
    rows = [boundary(at="2026-01-05"), call(40_000)] * 2
    assert run(home, transcript(tmp_path, *rows)) is None


def test_sdk_entrypoint_before_tail(home, tmp_path):
    path = transcript(
        tmp_path,
        boundary(),
        call(150_000, entrypoint="sdk-cli"),
        {"type": "progress", "data": "x" * 4_300_000},
    )
    assert run(home, path) is None


def test_background_launch_with_json_whitespace(home, tmp_path):
    from test_fresh_session import background, prompt

    path = transcript(
        tmp_path, prompt("p"), call(20_000), call(120_000, background("job"))
    )
    path.write_bytes(path.read_bytes().replace(b'":true', b'":\ttrue'))
    assert run(home, path) is None


def test_overlapping_stops_emit_one_line(home, tmp_path, monkeypatch, capsys):
    import runpy

    path = transcript(tmp_path, boundary(), call(150_000))
    hook = runpy.run_path(str(home / "fresh-session.py"))
    env = hook["main"].__globals__
    payload = {"session_id": "s1", "transcript_path": str(path)}
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setitem(env, "hook_input", lambda: payload)

    def overlapping_scan(*args, **kwargs):
        assert run(home, path)["decision"] == "block"
        return hook["scan"](*args, **kwargs)

    monkeypatch.setitem(env, "scan", overlapping_scan)
    hook["main"]()
    assert capsys.readouterr().out == ""


def test_cleanup_preserves_declined_offer_for_resumed_session(home, tmp_path):
    import os

    from test_fresh_session import append, prompt

    path = transcript(tmp_path, boundary(), call(150_000))
    assert run(home, path)["decision"] == "block"
    append(path, prompt("declined", "no"))
    for state in (tmp_path / "state/fresh-session").iterdir():
        os.utime(state, (1, 1))
    assert run(home, path, session="other")
    append(path, boundary(), call(155_000))
    assert "decision" not in run(home, path)


def test_append_during_scan_cannot_replay_an_old_restart(
    home, tmp_path, monkeypatch, capsys
):
    import runpy

    path = transcript(tmp_path, boundary(100_000), call(90_000))
    hook = runpy.run_path(str(home / "fresh-session.py"))
    env = hook["main"].__globals__
    payload = {"session_id": "s1", "transcript_path": str(path)}
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setitem(env, "hook_input", lambda: payload)

    def growing_scan(*args, **kwargs):
        path.write_bytes(
            path.read_bytes()
            + path.read_bytes()
            .replace(b"10:00:", b"12:00:")
            .replace(b"89000", b"29000")
        )
        return hook["scan"](*args, **kwargs)

    monkeypatch.setitem(env, "scan", growing_scan)
    hook["main"]()
    assert capsys.readouterr().out == ""


def test_timed_out_scan_does_not_consume_first_offer(
    home, tmp_path, monkeypatch, capsys
):
    import runpy

    from test_fresh_session import prompt

    path = transcript(tmp_path, prompt("p"), call(20_000), call(150_000))
    hook = runpy.run_path(str(home / "fresh-session.py"))
    env = hook["main"].__globals__
    payload = {"session_id": "s1", "transcript_path": str(path)}
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setitem(env, "hook_input", lambda: payload)
    monkeypatch.setitem(env, "SCAN_SECONDS", -1)
    hook["main"]()
    assert capsys.readouterr().out == ""
    assert run(home, path)["decision"] == "block"


def test_missing_backup_marker_is_restored_on_a_later_warning(home, tmp_path):
    from test_fresh_session import append

    path = transcript(tmp_path, boundary(), call(150_000))
    assert run(home, path)["decision"] == "block"
    folder = tmp_path / "state/fresh-session"
    (folder / "s1.json.asked").unlink()
    append(path, boundary(), call(155_000))
    assert "decision" not in run(home, path)
    (folder / "s1.json").unlink()
    append(path, boundary(), call(160_000))
    assert "decision" not in run(home, path)
