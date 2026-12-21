"""The watchdog beside a background Agent tool run, on fake agents and transcripts."""

import json
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from loop_fixtures import BRANCH, LOOP_PY, NAME

WATCH = LOOP_PY.with_name("watch.py")
USAGE = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 30,
    "cache_read_input_tokens": 400,
    "output_tokens": 5,
}
EVENTS = ("start", "stall", "stop", "retry", "finished", "ended", "failed")

# A fake agent: it writes its transcript as Claude Code does, starts its Bash
# call the way Claude Code runs one (eval in a session of its own), leaves the
# call running and then hangs (hang), answers and hangs (answer), or answers
# and exits (exit). Each assistant message used 105 tokens.
FAKE = r"""
import json, subprocess, sys, time
from datetime import datetime, timezone
path, mode, command = sys.argv[1:4]
count = 0
def write(kind, stop, content):
    global count
    count += 1
    row = {
        "type": kind,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "message": {"id": f"m{count}", "stop_reason": stop, "content": content,
                    "usage": {"input_tokens": 100, "output_tokens": 5}},
    }
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")
write("assistant", "tool_use",
      [{"type": "tool_use", "name": "Bash", "input": {"command": command}}])
wrapped = "'" + command.replace("'", "'\"'\"'") + "'"
subprocess.Popen(["bash", "-c", "true && eval " + wrapped + " && pwd -P"],
                 start_new_session=True)
write("user", None, [{"type": "tool_result"}])
if mode != "hang":
    write("assistant", "end_turn", [{"type": "text", "text": "done"}])
if mode != "exit":
    time.sleep(300)
"""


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


def sleepers(mark):
    from agent_monitor import processes

    return [p for p, row in processes().items() if row[4].startswith(f"sleep {mark}")]


class Watch:
    def __init__(self, sb):
        self.sb, self.agents = sb, []
        self.transcript = sb.tmp / "agent.jsonl"
        self.log = sb.loopdir("before-build", NAME) / "agents.jsonl"
        self.fake = sb.tmp / "fake_agent.py"
        self.fake.write_text(FAKE)
        self.mark = None

    def argv(self, label, kind="before-build", name=NAME):
        return [sys.executable, WATCH, kind, name, label, self.transcript]

    def run(self, body=None, label="first", **kw):
        """The watcher on a transcript written beforehand."""
        if body is not None:
            self.transcript.write_text(body)
        return subprocess.run(
            self.argv(label, **kw), capture_output=True, text=True, timeout=30
        )

    def agent(self, mode, command=None):
        """A fresh fake agent on a fresh transcript."""
        self.transcript.unlink(missing_ok=True)
        self.mark = random.randrange(10000, 99999)
        command = command or f"sleep {self.mark}1 & sleep {self.mark}2 # it's mine"
        proc = subprocess.Popen(
            [sys.executable, self.fake, self.transcript, mode, command]
        )
        self.agents.append(proc)
        return proc

    def events(self, log=None):
        log = log or self.log
        return [json.loads(row) for row in log.read_text().splitlines()]


@pytest.fixture
def watch(sb):
    sb.mp.setenv("PIPELINEKIT_STATE_DIR", str(sb.tmp / "events"))
    sb.mp.setenv("PIPELINEKIT_LOG", "1")
    Path(".pipelinekit-stall-minutes").write_text("0.008")
    w = Watch(sb)
    yield w
    for proc in w.agents:
        proc.kill()
        proc.wait()
    if w.mark:
        for pid in sleepers(w.mark):
            subprocess.run(["kill", "-9", str(pid)], check=False)


def stop_agent(proc):
    """What TaskStop does to the agent itself."""
    proc.terminate()
    proc.wait(timeout=10)


def test_answered_then_hung_agent_counts_as_finished(sb, watch):
    agent = watch.agent("answer")
    proc = watch.run()
    assert proc.returncode == 0, proc.stderr
    # The agent's commands are gone before the watcher reports.
    assert not sleepers(watch.mark)
    assert agent.poll() is None
    stop_agent(agent)
    answer = sb.loopdir("before-build", NAME) / "answer-first.md"
    assert f"docs/loops/{NAME}/before-build/answer-first.md" in proc.stdout
    assert answer.read_text() == "done"
    # Both assistant messages count, each once.
    assert "tokens: 210" in proc.stderr
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stall", "stop", "finished"]
    assert (rows[2]["processes"], rows[2]["left"]) == (3, 0)
    assert rows[-1]["recovered"] is True and rows[-1]["tokens"] == 210
    assert all(r["time"].endswith("Z") and r["elapsed"] >= 0 for r in rows)
    global_log = sb.tmp / "events/events.jsonl"
    assert watch.events(global_log)[0]["rule"] == "watch.stall"
    for path in (global_log, watch.log):
        for private in ("it's mine", "done", str(watch.transcript)):
            assert private not in path.read_text()
    sb.start_build()
    assert not watch.log.exists()
    assert watch.events(sb.loopdir() / "agents.jsonl") == rows
    stats = json.loads(sb.run("status", "--json").out)["watchdog"]
    assert stats["stall"] == stats["stop"] == stats["finished"] == 1
    assert stats["retry"] == stats["failed"] == 0
    assert "Watchdog: start 1" in sb.run("status").out


def session(watch, label):
    """The session's steps: a stall without an answer starts the agent once more."""
    codes = []
    while not codes or codes[-1] == 3:
        agent = watch.agent("hang")
        codes.append(watch.run(label=label).returncode)
        assert not sleepers(watch.mark)
        stop_agent(agent)
    return codes


def test_hung_agent_is_retried_once_then_failed(sb, watch):
    assert session(watch, "first") == [3, 4]
    rows = watch.events()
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
    assert not list(watch.log.parent.glob("answer-*"))
    # A new run with the label after the failure, and another label, start over.
    assert watch.run(UNFINISHED).returncode == 3
    assert watch.run(UNFINISHED, label="other").returncode == 3
    # The pending log shows in status before any loop exists, and after one.
    out = sb.run("status")
    assert "Watchdog before build: start 4, stall 4, stop 4, retry 3" in out.out
    pending = json.loads(sb.run("status", "--json").out)["watchdog_pending"]
    assert pending["failed"] == 1
    sb.start_plan()
    assert "Watchdog before build: start 4" in sb.run("status").out


def test_agent_that_ends_stops_its_leftovers_when_the_watcher_is_stopped(sb, watch):
    Path(".pipelinekit-stall-minutes").write_text("1")
    watch.agent("exit").wait(timeout=10)
    assert sleepers(watch.mark)
    proc = subprocess.Popen(watch.argv("first"), stdout=subprocess.PIPE, text=True)
    end = time.monotonic() + 10
    while not watch.log.exists() and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(0.3)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 0
    assert not sleepers(watch.mark)
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stop", "finished"]
    assert rows[1]["processes"] == 3 and "recovered" not in rows[2]
    assert rows[2]["tokens"] == 210
    assert not list(watch.log.parent.glob("answer-*"))


def test_another_busy_process_does_not_keep_a_hung_agent_alive(watch):
    busy = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time\nend=time.monotonic()+4\nwhile time.monotonic()<end: pass",
        ]
    )
    try:
        watch.agent("hang")
        begin = time.monotonic()
        assert watch.run().returncode == 3
        assert time.monotonic() - begin < 3
    finally:
        busy.kill()
        busy.wait()


def test_the_agents_busy_command_keeps_it_alive(watch):
    # Short-lived children, reaped between two samples, still count.
    work = (
        "python3 -c 'import subprocess,sys,time\n"
        "end=time.monotonic()+1.5\n"
        "while time.monotonic()<end: "
        'subprocess.run([sys.executable,"-c","sum(range(10**6))"])\''
    )
    watch.agent("answer", command=work)
    begin = time.monotonic()
    assert watch.run().returncode == 0
    assert time.monotonic() - begin >= 1.5


def test_reaped_children_count_as_cpu():
    from agent_monitor import processes

    code = (
        "import subprocess,sys,time\n"
        "subprocess.run([sys.executable,'-c','import time\\n"
        "end=time.process_time()+.5\\nwhile time.process_time()<end: pass'])\n"
        "time.sleep(30)"
    )
    proc = subprocess.Popen([sys.executable, "-c", code])
    try:
        end = time.monotonic() + 10
        while time.monotonic() < end and processes()[proc.pid][3] < 0.4:
            time.sleep(0.1)
        assert processes()[proc.pid][3] >= 0.4
    finally:
        proc.kill()
        proc.wait()


def test_transcript_writes_keep_the_run_alive(watch):
    code = (
        "import sys,time\n"
        "for _ in range(15):\n"
        "    open(sys.argv[1],'a').write('{}\\n'); time.sleep(.1)\n"
    )
    watch.transcript.write_text(FINAL)
    helper = subprocess.Popen([sys.executable, "-c", code, str(watch.transcript)])
    try:
        begin = time.monotonic()
        assert watch.run().returncode == 0
        assert time.monotonic() - begin >= 1.5
    finally:
        helper.wait(timeout=10)


def test_missing_transcript_is_a_stall_without_answer(sb, watch):
    watch.transcript = sb.tmp / "none"
    assert watch.run().returncode == 3


def test_the_branch_name_or_its_loop_name(sb, watch):
    assert watch.run(FINAL, name=BRANCH).returncode == 0
    assert watch.run(FINAL, label="b", name=NAME).returncode == 0
    assert len(watch.events()) == 8
    assert watch.run(FINAL, name="other").returncode == 2


@pytest.mark.parametrize("kind", ["build", "plan"])
def test_a_loop_kind_needs_its_loop(sb, watch, kind):
    name = NAME if kind == "build" else "p1"
    proc = watch.run(FINAL, kind=kind, name=name)
    assert proc.returncode == 2 and "before-build" in proc.stderr
    assert not (sb.root / "docs/loops" / name / kind).exists()
    if kind == "build":
        sb.start_build()
    else:
        sb.start_plan()
    assert watch.run(FINAL, kind=kind, name=name).returncode == 0


def test_tracked_answer_never_overwritten(sb, watch):
    answer = watch.log.parent / "answer-first.md"
    answer.parent.mkdir(parents=True)
    answer.write_text("mine")
    sb.git("add", "-f", answer)
    sb.commit("chore: track answer")
    assert watch.run(FINAL).returncode == 2
    assert answer.read_text() == "mine"


def test_tokens_count_each_message_once(tmp_path):
    from agent_monitor import Transcript

    path = tmp_path / "t.jsonl"
    usage = {"input_tokens": 100, "output_tokens": 5}
    path.write_text(
        line("assistant", "tool_use", [{"type": "tool_use"}], usage=usage)
        + line("assistant", "tool_use", [{"type": "tool_use"}], usage=usage)
        + line(
            "assistant",
            "end_turn",
            [text("x")],
            msg_id="m2",
            usage={**usage, "output_tokens": 105},
        )
    )
    t = Transcript(path)
    t.update()
    assert t.tokens == 310


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (FINAL, "done"),
        (line("assistant", "end_turn", [text("a"), text("b")]), "ab"),
        (line("assistant", "stop_sequence", [text("a")]), "a"),
        (line("assistant", None, [text("a")]), None),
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
    assert final_answer(path) == expected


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
    watch.log.parent.mkdir(parents=True)
    watch.log.symlink_to(sb.root / "README.md")
    assert watch.run(FINAL).returncode == 2
    assert watch.events(sb.tmp / "events/events.jsonl")[0]["rule"] == "watch.run"
    sb.start_build()
    assert watch.log.is_symlink()
    assert not (sb.loopdir() / "agents.jsonl").exists()


def test_tracked_log_never_changed_or_moved(sb, watch):
    watch.log.parent.mkdir(parents=True)
    watch.log.write_text("")
    sb.git("add", "-f", watch.log)
    sb.commit("chore: track log")
    assert watch.run(FINAL).returncode == 2
    assert watch.log.read_text() == ""
    sb.start_build()
    assert watch.log.exists()
    assert not (sb.loopdir() / "agents.jsonl").exists()


def test_safe_path_launch(sb, watch):
    sb.mp.setenv("PYTHONSAFEPATH", "1")
    sb.mp.delenv("PYTHONPATH", raising=False)
    assert watch.run(FINAL).returncode == 0


def test_skills_keep_the_agent_tool_and_watch_it():
    for skill in ("ship", "judge-loop"):
        text = (WATCH.parents[1] / skill / "SKILL.md").read_text()
        head = text.split("\n---\n", 1)[0]
        assert "Bash(python3 ~/.claude/skills/judge-loop/watch.py *)" in head
        assert "python3 ~/.claude/skills/judge-loop/watch.py " in text
        assert "TaskStop" in text and "Exit 4" in text or "- 4:" in text
        # The watcher takes the branch name as it is.
        assert "with `/` turned into `-`" not in text
        for headless in ("claude -p", "codex exec"):
            assert headless not in text


def test_watchdog_ids_documented():
    docs = WATCH.parents[3] / "docs-source/components.md"
    if not docs.is_file():
        pytest.skip("outside repository")
    text = docs.read_text()
    for rule in ("watch.run", "watch.stall"):
        assert f"`{rule}`" in text
