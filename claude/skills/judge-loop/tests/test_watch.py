"""Run real process groups with private, fake agent CLIs."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from loop_fixtures import LOOP_PY, NAME

WATCH = LOOP_PY.with_name("watch.py")
FAKE = """
import json, os, signal, subprocess, sys, time
from pathlib import Path

assert sys.stdin.read() == "private brief"
with open("calls", "a") as out:
    print(json.dumps(sys.argv[1:]), file=out)
mode = os.environ["MODE"]
def emit(**event):
    print(json.dumps(event), flush=True)

if mode == "error":
    sys.exit(7)
if mode == "retry" and len(Path("calls").read_text().splitlines()) == 1:
    time.sleep(6)
if mode == "busy":
    until = time.monotonic() + 1
    while time.monotonic() < until:
        pass
if mode == "writing":
    for _ in range(10):
        emit(type="progress")
        time.sleep(.1)
if mode == "codex":
    emit(type="item.completed", item={"type":"agent_message","text":"done"})
    emit(type="turn.completed")
elif mode == "missing":
    emit(type="assistant", message={"stop_reason":"end_turn",
        "content":[{"type":"text","text":"stale"}]})
    emit(type="user")
else:
    emit(type="result", subtype="success", is_error=False, result="done",
         usage={"input_tokens":2,"output_tokens":5})
if mode == "finished":
    child = subprocess.Popen([sys.executable, "-c",
        "import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN);"
        "time.sleep(6);open('leaked','w').close()"])
    Path("child").write_text(str(child.pid))
    def stop(*args):
        Path("term").touch()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
if mode in ("finished", "missing", "codex"):
    time.sleep(6)
"""


@pytest.fixture
def agent(sb):
    for name in ("claude", "codex"):
        binary = sb.bin / name
        binary.write_text(f"#!{sys.executable}\n" + FAKE)
        binary.chmod(0o755)
    sb.mp.setenv("PIPELINEKIT_STATE_DIR", str(sb.tmp / "events"))
    sb.mp.setenv("PIPELINEKIT_LOG", "1")
    Path(".pipelinekit-stall-minutes").write_text("0.008")
    folder = sb.loopdir("before-build", NAME)
    folder.mkdir(parents=True)
    (folder / "prompt-first.md").write_text("private brief")

    def launch(mode, role="kit-builder"):
        sb.mp.setenv("MODE", mode)
        return subprocess.run(
            [sys.executable, WATCH, "before-build", NAME, role, "first"],
            capture_output=True,
            text=True,
            timeout=5,
        )

    return launch, folder / "agents.jsonl"


def events(log):
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_final_then_hang_stops_whole_group_and_counts_as_finished(sb, agent):
    run, log = agent
    proc = run("finished")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "done"
    assert "tokens: 7" in proc.stderr
    assert Path("term").exists()
    pid = int(Path("child").read_text())
    for _ in range(50):
        state = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
        ).stdout.strip()
        if not state or state.startswith("Z"):
            break
        time.sleep(0.02)
    else:
        os.kill(pid, 9)
        pytest.fail("child still running")
    rows = events(log)
    assert [r["event"] for r in rows] == ["start", "stall", "stop", "finished"]
    assert rows[-1]["recovered"] is True
    assert len(Path("calls").read_text().splitlines()) == 1
    assert "--agent" in events(Path("calls"))[0]
    global_log = sb.tmp / "events/events.jsonl"
    assert events(global_log)[0]["rule"] == "watch.stall"
    for path in (global_log, log):
        for private in ("private brief", "--agent", "done"):
            assert private not in path.read_text()
    sb.start_build()
    assert not log.exists()
    assert events(sb.loopdir() / "agents.jsonl") == rows
    stats = json.loads(sb.run("status", "--json").out)["watchdog"]
    assert stats["stall"] == stats["stop"] == stats["finished"] == 1
    assert stats["retry"] == stats["failed"] == 0
    assert "Watchdog" in sb.run("status").out


def test_unfinished_twice_fails_without_reusing_old_answer(agent):
    run, log = agent
    proc = run("missing")
    assert proc.returncode == 4, proc.stderr
    assert not proc.stdout
    rows = events(log)
    assert [r["event"] for r in rows] == [
        "start",
        "stall",
        "stop",
        "retry",
        "start",
        "stall",
        "stop",
        "failed",
    ]
    assert [r["attempt"] for r in rows if r["event"] == "stall"] == [1, 2]
    assert len({r["run"] for r in rows}) == 1
    assert all(r["time"].endswith("Z") and r["elapsed"] >= 0 for r in rows)
    assert len(events(Path("calls"))) == 2


@pytest.mark.parametrize("mode", ["writing", "busy", "normal", "retry", "codex"])
def test_activity_and_recovery(agent, mode):
    run, log = agent
    proc = run(mode, "codex" if mode == "codex" else "kit-builder")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "done"
    kinds = [r["event"] for r in events(log)]
    assert kinds.count("stall") == int(mode in ("retry", "codex"))
    assert kinds.count("retry") == int(mode == "retry")
    assert kinds[-1] == "finished"
    if mode == "codex":
        assert events(Path("calls"))[0][:2] == ["exec", "--json"]


def test_normal_failure_never_retried(agent):
    run, log = agent
    assert run("error").returncode == 7
    assert [r["event"] for r in events(log)] == ["start", "failed"]


def test_linked_log_refused_before_launch(sb, agent):
    run, log = agent
    log.symlink_to(sb.root / "README.md")
    assert run("normal").returncode == 2
    assert not Path("calls").exists()
    assert events(sb.tmp / "events/events.jsonl")[0]["rule"] == "watch.run"


def test_project_window(tmp_path):
    from watch import stall_seconds

    path = tmp_path / ".pipelinekit-stall-minutes"
    assert stall_seconds(tmp_path) == 600
    for bad in ("nan", "inf", "0", "-1", "x"):
        path.write_text(bad)
        assert stall_seconds(tmp_path) == 600
    path.write_text("3\n")
    assert stall_seconds(tmp_path) == 180


def test_skills_require_watched_launches():
    for skill in ("ship", "judge-loop"):
        text = (WATCH.parents[1] / skill / "SKILL.md").read_text()
        assert "python3 ~/.claude/skills/judge-loop/watch.py " in text
        assert "exit 4" in text


def test_watchdog_ids_documented():
    docs = WATCH.parents[3] / "docs-source/components.md"
    if not docs.is_file():
        pytest.skip("outside repository")
    text = docs.read_text()
    for rule in ("watch.run", "watch.stall"):
        assert f"`{rule}`" in text


def test_setup_notes_never_mix_with_answers(sb, agent):
    import watch

    sb.mp.setenv("MODE", "normal")
    sb.mp.setattr(watch, "ensure_ignored", lambda ctx: print("setup note"))
    sb.mp.setattr(sys, "argv", ["watch.py", "before-build", NAME, "kit-judge", "first"])
    sb.mp.setattr(watch.signal, "signal", lambda *args: None)
    assert watch.main() == 0
    captured = sb.capsys.readouterr()
    assert "setup note" in captured.err
    assert captured.out == "done"
    assert "Read,Grep,Glob" in events(Path("calls"))[0]


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (
            {"stop_reason": "end_turn", "content": [{"type": "text", "text": "OK"}]},
            "OK",
        ),
        (
            {"stop_reason": "tool_use", "content": [{"type": "text", "text": "OK"}]},
            None,
        ),
        ({"stop_reason": "end_turn", "content": [{"type": "tool_use"}]}, None),
    ],
)
def test_assistant_before_result(record, expected):
    from agent_monitor import answer_text

    event = {"type": "assistant", "message": record}
    assert answer_text(event) == expected
    assert answer_text(dict(event, parent_tool_use_id="subtask")) is None


@pytest.mark.parametrize(
    "tail",
    [
        b'{"type":"result","subtype":"success","result":"old"}\n{',
        b'{"type":"result","subtype":"success","is_error":true,"result":"error"}',
        b'{"type":"result","subtype":"success","result":" "}',
        b'{"type":"result","subtype":"success","result":"ok","parent_tool_use_id":"1"}',
        b'{"type":"item.completed","item":{"type":"agent_message","text":"working"}}',
        b'{"type":"turn.completed"}',
        b'{"type":"turn.failed"}',
        b"plain output",
        b"",
    ],
)
def test_no_partial_error_or_nested_result(tmp_path, tail):
    from agent_monitor import final_answer

    path = tmp_path / "transcript"
    path.write_bytes(tail)
    with path.open("rb") as stream:
        for codex in (True, False):
            assert final_answer(stream, len(tail), codex)[0] is None


def test_safe_path_launch(sb, agent):
    run, _ = agent
    sb.mp.setenv("PYTHONSAFEPATH", "1")
    sb.mp.delenv("PYTHONPATH", raising=False)
    assert run("normal", "tester").stdout == "done"


def test_invalid_pending_log_cannot_break_build_start(sb, agent):
    _, log = agent
    log.symlink_to(sb.root / "README.md")
    sb.start_build()
    assert log.is_symlink()
    assert not (sb.loopdir() / "agents.jsonl").exists()
