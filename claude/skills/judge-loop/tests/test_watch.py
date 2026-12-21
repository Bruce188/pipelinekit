"""The watchdog beside a background Agent tool run, on fake transcripts."""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from loop_fixtures import LOOP_PY, NAME

WATCH = LOOP_PY.with_name("watch.py")
USAGE = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 30,
    "cache_read_input_tokens": 400,
    "output_tokens": 5,
}


def line(kind, stop=None, content=(), msg_id="m1", **extra):
    message = {"id": msg_id, "stop_reason": stop, "content": list(content), **extra}
    return json.dumps({"type": kind, "message": message}) + "\n"


def text(value):
    return {"type": "text", "text": value}


FINAL = (
    line("user", content=[text("private brief")])
    + json.dumps({"type": "api-request"})
    + "\n"
    + line("assistant", content=[{"type": "thinking", "thinking": "x"}], msg_id="m2")
    + line("assistant", "end_turn", [text("done")], msg_id="m2", usage=USAGE)
)
UNFINISHED = line("assistant", "tool_use", [{"type": "tool_use"}]) + line(
    "user", content=[{"type": "tool_result"}]
)


@pytest.fixture
def watch(sb):
    sb.mp.setenv("PIPELINEKIT_STATE_DIR", str(sb.tmp / "events"))
    sb.mp.setenv("PIPELINEKIT_LOG", "1")
    Path(".pipelinekit-stall-minutes").write_text("0.008")
    transcript = sb.tmp / "agent.jsonl"
    folder = sb.loopdir("before-build", NAME)

    def launch(body, label="first", kind="before-build"):
        transcript.write_text(body)
        return subprocess.run(
            [sys.executable, WATCH, kind, NAME, label, transcript],
            capture_output=True,
            text=True,
            timeout=20,
        )

    launch.transcript = transcript
    return launch, folder / "agents.jsonl"


def events(log):
    return [json.loads(row) for row in log.read_text().splitlines()]


def test_final_answer_then_stall_counts_as_finished(sb, watch):
    run, log = watch
    proc = run(FINAL)
    assert proc.returncode == 0, proc.stderr
    answer = sb.loopdir("before-build", NAME) / "answer-first.md"
    assert f"docs/loops/{NAME}/before-build/answer-first.md" in proc.stdout
    assert answer.read_text() == "done"
    assert "tokens: 437" in proc.stderr
    rows = events(log)
    assert [r["event"] for r in rows] == ["start", "stall", "stop", "finished"]
    assert rows[-1]["recovered"] is True
    assert all(r["time"].endswith("Z") and r["elapsed"] >= 0 for r in rows)
    global_log = sb.tmp / "events/events.jsonl"
    assert events(global_log)[0]["rule"] == "watch.stall"
    for path in (global_log, log):
        for private in ("private brief", "done", str(run.transcript)):
            assert private not in path.read_text()
    sb.start_build()
    assert not log.exists()
    assert events(sb.loopdir() / "agents.jsonl") == rows
    stats = json.loads(sb.run("status", "--json").out)["watchdog"]
    assert stats["stall"] == stats["stop"] == stats["finished"] == 1
    assert stats["retry"] == stats["failed"] == 0
    assert "Watchdog: start 1" in sb.run("status").out


def test_unfinished_is_retried_once_then_failed(sb, watch):
    run, log = watch
    first = run(UNFINISHED)
    assert first.returncode == 3, first.stderr
    assert "start it once more" in first.stdout
    second = run(FINAL.replace("end_turn", "tool_use"))
    assert second.returncode == 4, second.stderr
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
    assert not list(log.parent.glob("answer-*"))
    # Another run on the branch has its own retry.
    assert run(UNFINISHED, label="other").returncode == 3
    # The pending log shows in status before start build.
    sb.start_plan()
    out = sb.run("status").out
    assert "Watchdog before build: start 3, stall 3, stop 3, retry 2" in out


def test_missing_transcript_is_a_stall_without_answer(sb, watch):
    run, log = watch
    proc = subprocess.run(
        [sys.executable, WATCH, "before-build", NAME, "x", sb.tmp / "none"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 3, proc.stderr


@pytest.mark.parametrize("mode", ["writing", "busy"])
def test_activity_keeps_the_run_alive(watch, mode):
    run, log = watch
    if mode == "writing":
        code = (
            "import sys,time\n"
            "for _ in range(15):\n"
            "    open(sys.argv[1],'a').write('{}\\n'); time.sleep(.1)\n"
        )
    else:
        code = (
            "import time\nend=time.monotonic()+1.5\nwhile time.monotonic()<end: pass\n"
        )
    helper = subprocess.Popen([sys.executable, "-c", code, str(run.transcript)])
    try:
        begin = time.monotonic()
        assert run(FINAL).returncode == 0
        assert time.monotonic() - begin >= 1.5
    finally:
        helper.wait(timeout=10)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (FINAL, "done"),
        (line("assistant", "end_turn", [text("a"), text("b")]), "ab"),
        (line("assistant", "end_turn", [{"type": "tool_use"}]), None),
        (line("assistant", "end_turn", [text(" ")]), None),
        (UNFINISHED, None),
        (FINAL + line("user", content=[text("more")]), None),
        (FINAL + '{"type":"assistant"', "done"),
        ("plain output", None),
        ("", None),
    ],
)
def test_final_answer(tmp_path, body, expected):
    from agent_monitor import final_answer

    path = tmp_path / "t.jsonl"
    path.write_text(body)
    assert final_answer(path)[0] == expected


def test_project_window(tmp_path):
    from watch import stall_seconds

    path = tmp_path / ".pipelinekit-stall-minutes"
    assert stall_seconds(tmp_path) == 600
    for bad in ("nan", "inf", "0", "-1", "x"):
        path.write_text(bad)
        assert stall_seconds(tmp_path) == 600
    path.write_text("3\n")
    assert stall_seconds(tmp_path) == 180


def test_linked_log_refused(sb, watch):
    run, log = watch
    log.parent.mkdir(parents=True)
    log.symlink_to(sb.root / "README.md")
    assert run(FINAL).returncode == 2
    assert events(sb.tmp / "events/events.jsonl")[0]["rule"] == "watch.run"
    sb.start_build()
    assert log.is_symlink()
    assert not (sb.loopdir() / "agents.jsonl").exists()


def test_tracked_log_never_changed_or_moved(sb, watch):
    run, log = watch
    log.parent.mkdir(parents=True)
    log.write_text("")
    sb.git("add", "-f", log)
    sb.commit("chore: track log")
    assert run(FINAL).returncode == 2
    assert log.read_text() == ""
    sb.start_build()
    assert log.exists()
    assert not (sb.loopdir() / "agents.jsonl").exists()


def test_safe_path_launch(sb, watch):
    run, _ = watch
    sb.mp.setenv("PYTHONSAFEPATH", "1")
    sb.mp.delenv("PYTHONPATH", raising=False)
    assert run(FINAL).returncode == 0


def test_skills_keep_the_agent_tool_and_watch_it():
    for skill in ("ship", "judge-loop"):
        text = (WATCH.parents[1] / skill / "SKILL.md").read_text()
        head = text.split("\n---\n", 1)[0]
        assert "Bash(python3 ~/.claude/skills/judge-loop/watch.py *)" in head
        assert "python3 ~/.claude/skills/judge-loop/watch.py " in text
        assert "TaskStop" in text and "Exit 4" in text or "- 4:" in text
        for headless in ("claude -p", "codex exec"):
            assert headless not in text


def test_watchdog_ids_documented():
    docs = WATCH.parents[3] / "docs-source/components.md"
    if not docs.is_file():
        pytest.skip("outside repository")
    text = docs.read_text()
    for rule in ("watch.run", "watch.stall"):
        assert f"`{rule}`" in text
