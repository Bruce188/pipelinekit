"""The watchdog beside a background Agent tool run, on fake agents and transcripts."""

import contextlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone

import pytest
from agent_monitor import ENVIRON
from loop_fixtures import BRANCH, LOOP_PY, NAME

WATCH = LOOP_PY.with_name("watch.py")
USAGE = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 30,
    "cache_read_input_tokens": 400,
    "output_tokens": 5,
}
# Proof needs the files processes write to: /proc, or lsof without it (macOS).
proof = pytest.mark.skipif(
    not (os.path.isdir("/proc/self/fd") or shutil.which("lsof")),
    reason="no /proc and no lsof",
)
# The unproven listing reads CLAUDE_PID from /proc/<pid>/environ; without it
# a stall is never retried.
environ = pytest.mark.skipif(not ENVIRON, reason="no /proc environ")


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def background_result(cid, out):
    return (
        f"Command running in background with ID: {cid}. Output is being "
        f"written to: {out}. You will be notified when it completes."
    )


class Claude:
    """Plays Claude Code: writes an agent's transcript, and runs its Bash calls
    as children of this process, each in a session of its own, with CLAUDE_PID
    set. The watcher runs in a session of its own under this process too, as a
    background Bash call does. Each assistant message used 105 tokens."""

    def __init__(self, path, tmp, procs):
        self.path, self.tmp, self.procs, self.count = path, tmp, procs, 0
        self.shells = []
        path.unlink(missing_ok=True)

    def write(self, kind, content, stop=None):
        self.count += 1
        message = {"id": f"m{self.count}", "stop_reason": stop, "content": content}
        if kind == "assistant":
            message["usage"] = {"input_tokens": 100, "output_tokens": 5}
        row = {"type": kind, "timestamp": now(), "message": message}
        with open(self.path, "a") as f:
            f.write(json.dumps(row) + "\n")

    def call(self, command, background=False, timeout=100):
        cid = f"toolu_{self.count}"
        call = {"command": command, "run_in_background": background}
        if not background:
            call["timeout"] = timeout
        self.write(
            "assistant",
            [{"type": "tool_use", "id": cid, "name": "Bash", "input": call}],
            "tool_use",
        )
        return cid

    def bash(self, command, background=False, close=True, timeout=100):
        """A Bash call; a foreground call that is not closed is still running."""
        cid = self.call(command, background, timeout)
        out = self.tmp / f"{cid}.output"
        with open(out, "w") as f:
            proc = subprocess.Popen(
                ["bash", "-c", command],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=f,
                stderr=subprocess.STDOUT,
                env={**os.environ, "CLAUDE_PID": str(os.getpid())},
            )
        self.procs.append(proc)
        self.shells.append(proc)
        if background:
            self.result(cid, background_result(cid, out))
        elif close:
            proc.wait(timeout=30)
            self.result(cid, "")
        return cid, proc

    def result(self, cid, text):
        self.write(
            "user", [{"type": "tool_result", "tool_use_id": cid, "content": text}]
        )

    def answer(self):
        self.write("assistant", [{"type": "text", "text": "done"}], "end_turn")

    def stop(self):
        """TaskStop on the agent: Claude Code ends its calls' shells."""
        for proc in self.shells:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)


# A live agent for the whole handoff: one background call; when the watcher
# stops it, the agent starts another, once (mode "answer": it gives its final
# answer after the first call and hangs). TaskStop (SIGTERM) ends it and its
# shells, as Claude Code does.
AGENT = r"""
import json, os, signal, subprocess, sys, time
path, tmp, mark, mode = sys.argv[1:]
shells = []
def write(kind, content, stop=None):
    row = {"type": kind, "message": {"stop_reason": stop, "content": content}}
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")
def call(n, command):
    cid = f"toolu_live{n}"
    write("assistant", [{"type": "tool_use", "id": cid, "name": "Bash",
        "input": {"command": command, "run_in_background": True}}], "tool_use")
    out = os.path.join(tmp, cid + ".output")
    with open(out, "w") as f:
        shells.append(subprocess.Popen(["bash", "-c", command], stdout=f,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True))
    write("user", [{"type": "tool_result", "tool_use_id": cid,
        "content": "Output is being written to: " + out + "."}])
def task_stop(*_):
    for shell in shells:
        try:
            os.killpg(shell.pid, signal.SIGKILL)
        except OSError:
            pass
    os._exit(0)
signal.signal(signal.SIGTERM, task_stop)
call(1, f"sleep {mark}1 & sleep {mark}2")
if mode == "answer":
    write("assistant", [{"type": "text", "text": "live answer"}], "end_turn")
    while True:
        time.sleep(1)
while shells[0].poll() is None:
    time.sleep(0.01)
call(2, f"sleep {mark}3 & sleep {mark}4")
while True:
    time.sleep(1)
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

    return sorted(
        p for p, row in processes().items() if row[4].startswith(f"sleep {mark}")
    )


class Watch:
    """The session's task folder holds the watcher's output file, each
    background call's output file and a link to the agent's transcript, as
    Claude Code lays them out."""

    def __init__(self, sb):
        self.sb, self.procs = sb, []
        self.tasks = sb.tmp / "tasks"
        self.tasks.mkdir()
        (sb.tmp / "projects").mkdir()
        self.target = sb.tmp / "projects" / "agent.jsonl"
        self.transcript = self.tasks / "agent.output"
        self.transcript.symlink_to(self.target)
        self.log = sb.loopdir("before-build", NAME) / "agents.jsonl"
        self.mark = random.randrange(10000, 99999)

    def argv(self, label, kind="before-build", name=NAME, extra=()):
        return [sys.executable, WATCH, kind, name, label, self.transcript, *extra]

    def run(self, body=None, label="first", **kw):
        """The watcher, in a session of its own under this process, with its
        output in the task folder."""
        if body is not None:
            self.target.write_text(body)
        out = self.tasks / f"watch-{label}.output"
        with open(out, "w") as f:
            proc = subprocess.run(
                self.argv(label, **kw),
                stdout=f,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                start_new_session=True,
            )
        proc.stdout = out.read_text()
        return proc

    def done(self, label="first"):
        return subprocess.run(
            [sys.executable, WATCH, "--done", "before-build", NAME, label],
            capture_output=True,
            text=True,
            timeout=90,
        )

    def start(self, label="first", extra=()):
        """The watcher in the background, once it logged its start."""
        before = len(self.events()) if self.log.exists() else 0
        with open(self.tasks / f"watch-{label}.output", "w") as f:
            proc = subprocess.Popen(
                self.argv(label, extra=extra), stdout=f, start_new_session=True
            )
        self.procs.append(proc)
        assert wait_for(lambda: self.log.exists() and len(self.events()) > before), (
            "the watcher did not start"
        )
        time.sleep(0.3)
        return proc

    def agent(self):
        """A fresh agent on a fresh transcript."""
        self.mark = random.randrange(10000, 99999)
        return Claude(self.target, self.tasks, self.procs)

    def live(self, mode="retry"):
        """A live fake agent on a fresh transcript."""
        self.target.unlink(missing_ok=True)
        proc = subprocess.Popen(
            [sys.executable, "-c", AGENT, self.target, self.tasks, str(self.mark), mode]
        )
        self.procs.append(proc)
        return proc

    def other(self, command):
        """Another Claude Code process running the same command."""
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import os,subprocess,sys,time\n"
                "os.environ['CLAUDE_PID']=str(os.getpid())\n"
                "subprocess.Popen(['bash','-c',sys.argv[1]],start_new_session=True)\n"
                "time.sleep(60)",
                command,
            ]
        )
        self.procs.append(proc)
        return proc

    def command(self):
        return f"sleep {self.mark}1 & sleep {self.mark}2 # it's mine"

    def events(self, log=None):
        log = log or self.log
        return [json.loads(row) for row in log.read_text().splitlines()]

    def stop_row(self):
        return next(r for r in self.events() if r["event"] == "stop")


@pytest.fixture
def watch(sb):
    sb.mp.setenv("PIPELINEKIT_STATE_DIR", str(sb.tmp / "events"))
    sb.mp.setenv("PIPELINEKIT_LOG", "1")
    sb.mp.setenv("PIPELINEKIT_STALL_SECONDS", "0.5")
    # This process plays Claude Code; the watcher is one of its Bash calls.
    sb.mp.setenv("CLAUDE_PID", str(os.getpid()))
    w = Watch(sb)
    marks = []
    original = w.agent

    def agent():
        claude = original()
        marks.append(w.mark)
        return claude

    w.agent = agent
    marks.append(w.mark)
    yield w
    for proc in w.procs:
        proc.kill()
        proc.wait()
    for mark in marks:
        for pid in sleepers(mark):
            subprocess.run(["kill", "-9", str(pid)], check=False)


def wait_for(check):
    end = time.monotonic() + 10
    while not check() and time.monotonic() < end:
        time.sleep(0.05)
    return check()


@proof
def test_answered_then_hung_agent_counts_as_finished(sb, watch):
    claude = watch.agent()
    claude.bash(watch.command(), background=True)
    claude.answer()
    assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
    proc = watch.run()
    assert proc.returncode == 0, proc.stderr
    # The agent's commands are gone before the watcher reports.
    assert not sleepers(watch.mark)
    answer = sb.loopdir("before-build", NAME) / "answer-first.md"
    assert f"docs/loops/{NAME}/before-build/answer-first.md" in proc.stdout
    assert answer.read_text() == "done"
    # Both assistant messages count, each once.
    assert "tokens: 210" in proc.stderr
    # A final answer, then idle: finished, no stall (the session may just be
    # slow to run --done).
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stop", "finished"]
    assert rows[1]["processes"] == 3
    assert rows[1]["left"] == rows[1]["unproven"] == []
    assert rows[-1]["recovered"] is True and rows[-1]["tokens"] == 210
    assert all(r["time"].endswith("Z") and r["elapsed"] >= 0 for r in rows)
    assert not (sb.tmp / "events/events.jsonl").exists()
    for private in ("it's mine", "done", str(watch.transcript)):
        assert private not in watch.log.read_text()
    sb.start_build()
    assert not watch.log.exists()
    assert watch.events(sb.loopdir() / "agents.jsonl") == rows
    stats = json.loads(sb.run("status", "--json").out)["watchdog"]
    assert stats["stop"] == stats["finished"] == 1
    assert stats["stall"] == stats["retry"] == stats["retry-due"] == 0
    assert stats["failed"] == 0
    assert "Watchdog: start 1" in sb.run("status").out


def session(watch, label):
    """The session's steps: a stall without an answer starts the agent once
    more. The agent hangs on a foreground call Claude Code never answered,
    past its timeout; the call's command has ended."""
    codes = []
    while not codes or codes[-1] == 3:
        claude = watch.agent()
        claude.bash(watch.command(), background=True)
        claude.call("true")
        assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
        proc = watch.run(label=label)
        codes.append(proc.returncode)
        # The watcher stopped the background call; the session stops the agent.
        assert not sleepers(watch.mark), proc.stdout
        claude.stop()
    return codes


@proof
@environ
def test_hung_agent_is_retried_once_then_failed(sb, watch):
    assert session(watch, "first") == [3, 4]
    rows = watch.events()
    assert [r["event"] for r in rows] == [
        "start",
        "stall",
        "stop",
        "retry-due",
        "start",
        "retry",
        "stall",
        "stop",
        "failed",
    ]
    assert [r["attempt"] for r in rows if r["event"] == "stall"] == [1, 2]
    assert [r["processes"] for r in rows if r["event"] == "stop"] == [3, 3]
    assert not list(watch.log.parent.glob("answer-*"))
    # A new run with the label after the failure, and another label, start over.
    assert watch.run(UNFINISHED).returncode == 3
    assert watch.run(UNFINISHED, label="other").returncode == 3
    # Only the replacement that started counts as a retry.
    out = sb.run("status")
    assert (
        "Watchdog before build: start 4, stall 4, stop 4, retry-due 3, retry 1"
        in out.out
    )
    pending = json.loads(sb.run("status", "--json").out)["watchdog_pending"]
    assert pending["failed"] == 1
    sb.start_plan()
    assert "Watchdog before build: start 4" in sb.run("status").out


@proof
@environ
def test_a_live_agent_is_stopped_retried_and_failed(watch):
    """The whole handoff: the watcher stops the agent's commands, also the
    ones it starts while it is being stopped, and exits; the session then
    stops the agent and starts it once more."""
    codes = []
    while not codes or codes[-1] == 3:
        agent = watch.live()
        assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
        codes.append(watch.run().returncode)
        # Nothing of the agent's runs before the session stops the agent.
        assert not sleepers(watch.mark)
        agent.send_signal(signal.SIGTERM)
        assert agent.wait(timeout=10) == 0
    assert codes == [3, 4]
    stops = [r for r in watch.events() if r["event"] == "stop"]
    # Each stop got the first call's shell and sleeps and the second call's.
    assert all(r["processes"] >= 4 and r["left"] == [] for r in stops)
    assert [r["event"] for r in watch.events()][-1] == "failed"


@proof
@pytest.mark.parametrize("how", ["done", "TaskStop"])
def test_agent_that_ends_between_polls_stops_its_leftovers(sb, watch, how):
    sb.mp.setenv("PIPELINEKIT_STALL_SECONDS", "60")
    proc = watch.start()
    # The agent's last call and answer land after the watcher's last look.
    claude = watch.agent()
    claude.bash(watch.command(), background=True)
    claude.answer()
    assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
    if how == "done":
        done = watch.done()
        assert done.returncode == 0, done.stderr
        assert done.stdout == "The watcher logged finished.\n"
    else:
        proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 0
    assert not sleepers(watch.mark)
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stop", "finished"]
    assert rows[1]["processes"] == 3 and "recovered" not in rows[2]
    assert rows[2]["tokens"] == 210
    assert not list(watch.log.parent.glob("answer-*"))
    assert not (watch.log.parent / "done-first").exists()


@proof
def test_a_live_agent_that_answered_and_hung_is_finished(sb, watch):
    """The whole handoff for a live agent that gave its final answer and
    hangs: the watcher stops its commands and saves the answer; the session
    then stops the agent."""
    agent = watch.live("answer")
    assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
    assert wait_for(lambda: "live answer" in watch.target.read_text())
    proc = watch.run()
    assert proc.returncode == 0, proc.stderr
    assert not sleepers(watch.mark)
    # The agent itself still hangs until the session stops it.
    assert agent.poll() is None
    agent.send_signal(signal.SIGTERM)
    assert agent.wait(timeout=10) == 0
    answer = watch.log.parent / "answer-first.md"
    assert answer.read_text() == "live answer"
    assert str(answer.relative_to(sb.root)) in proc.stdout
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stop", "finished"]
    assert rows[1]["processes"] >= 3 and rows[2]["recovered"] is True


def test_done_needs_a_running_watcher(watch):
    assert watch.done().returncode == 2
    assert watch.run(FINAL).returncode == 0
    proc = watch.done()
    assert proc.returncode == 2 and "No watcher" in proc.stderr


@proof
def test_what_a_seen_shell_left_behind_is_stopped_after_it_exits(sb, watch):
    sb.mp.setenv("PIPELINEKIT_STALL_SECONDS", "60")
    claude = watch.agent()
    _, shell = claude.bash(
        f"sleep {watch.mark}1 >/dev/null 2>&1 & sleep 2", background=True
    )
    proc = watch.start()
    shell.wait(timeout=10)
    claude.answer()
    assert len(sleepers(watch.mark)) == 1
    assert watch.done().returncode == 0
    assert proc.wait(timeout=20) == 0
    assert not sleepers(watch.mark)
    assert watch.events()[1]["processes"] == 1


@proof
def test_a_server_in_a_session_of_its_own_is_stopped_after_its_shell_exits(watch):
    """Seen once as the agent's, a process stays the agent's while it runs,
    also after its shell exited and with a session and output of its own."""
    watch.sb.mp.setenv("PIPELINEKIT_STALL_SECONDS", "60")
    claude = watch.agent()
    server = (
        f"{sys.executable} -c 'import os; os.setsid(); "
        f'os.execvp("sleep", ["sleep", "{watch.mark}1"])\''
    )
    _, shell = claude.bash(f"{server} >/dev/null 2>&1 & sleep 2", background=True)
    proc = watch.start()
    shell.wait(timeout=10)
    claude.answer()
    assert len(sleepers(watch.mark)) == 1
    assert watch.done().returncode == 0
    assert proc.wait(timeout=20) == 0
    assert not sleepers(watch.mark)
    assert watch.events()[1]["processes"] == 1


@environ
@pytest.mark.parametrize("answered", [True, False])
def test_what_an_unseen_shell_left_behind_is_listed_and_blocks_a_retry(watch, answered):
    claude = watch.agent()
    claude.bash(f"sleep {watch.mark}1 >/dev/null 2>&1 &")
    if answered:
        claude.answer()
    (pid,) = wait_for(lambda: sleepers(watch.mark))
    proc = watch.run()
    assert sleepers(watch.mark) == [pid]
    # The pid and program name, never the arguments.
    assert f"Not stopped, may be the agent's: pid {pid} (sleep)" in proc.stdout
    assert str(watch.mark) not in proc.stdout
    stop = watch.stop_row()
    assert (stop["processes"], stop["unproven"]) == (0, [pid])
    if answered:
        # A finished run only lists it: it may be another agent's.
        assert proc.returncode == 0 and "start no other" not in proc.stdout
    else:
        assert proc.returncode == 2
        assert "start no other" in proc.stdout
        assert watch.events()[-1]["event"] == "failed"


@environ
def test_an_unanswered_calls_live_shell_blocks_a_retry(watch):
    claude = watch.agent()
    claude.bash(f"sleep {watch.mark}1", close=False, timeout=100)
    (pid,) = wait_for(lambda: sleepers(watch.mark))
    proc = watch.run()
    assert proc.returncode == 2
    assert f"pid {pid} (sleep)" in proc.stdout
    assert sleepers(watch.mark) == [pid]
    claude.stop()


@proof
@environ
def test_the_same_command_elsewhere_is_left_alone(watch):
    claude = watch.agent()
    command = watch.command()
    claude.bash(command, background=True)
    # Another Claude Code process runs it meanwhile.
    other = watch.other(command)
    assert wait_for(lambda: len(sleepers(watch.mark)) == 4)
    proc = watch.run()
    assert proc.returncode == 3, proc.stdout
    assert sleepers(watch.mark) == sorted(mine(other))
    assert watch.stop_row()["processes"] == 3


def mine(proc):
    """The sleep processes below proc."""
    from agent_monitor import descendants, processes

    rows = processes()
    return {p for p in descendants(rows, {proc.pid}) if rows[p][4].startswith("sleep")}


@proof
@environ
def test_a_foreground_call_proves_nothing(watch):
    claude = watch.agent()
    command = watch.command()
    cid = claude.call(command)
    # This session runs the same command while the agent's call is open, and
    # the agent's own call is refused.
    Claude(watch.sb.tmp / "main.jsonl", watch.tasks, watch.procs).bash(
        command, close=False
    )
    assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
    claude.result(cid, "Permission to use Bash has been denied.")
    before = sleepers(watch.mark)
    proc = watch.run()
    assert proc.returncode == 3, proc.stdout
    assert sleepers(watch.mark) == before
    assert watch.stop_row()["processes"] == 0


@proof
def test_text_naming_an_output_file_proves_nothing(watch):
    out = watch.tasks / "elsewhere.output"
    with open(out, "w") as f:
        writer = subprocess.Popen(
            ["sleep", f"{watch.mark}1"], stdout=f, start_new_session=True
        )
    watch.procs.append(writer)
    time.sleep(2.5)
    claude = watch.agent()
    # A foreground call's output that quotes another call's answer.
    cid = claude.call(f"cat {out}")
    claude.result(cid, background_result("other", out))
    # A background call whose file a process older than the call writes to.
    cid = claude.call("true", background=True)
    claude.result(cid, background_result(cid, out))
    claude.answer()
    assert watch.run().returncode == 0
    assert writer.poll() is None
    assert watch.stop_row()["processes"] == 0


@proof
@environ
def test_another_busy_process_does_not_keep_a_hung_agent_alive(watch):
    busy = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time\nend=time.monotonic()+4\nwhile time.monotonic()<end: pass",
        ]
    )
    try:
        watch.agent().bash(watch.command(), background=True)
        begin = time.monotonic()
        assert watch.run().returncode == 3
        assert time.monotonic() - begin < 3
    finally:
        busy.kill()
        busy.wait()


@proof
@environ
def test_the_agents_busy_command_keeps_it_alive(watch):
    # Short-lived children, reaped between two samples, still count.
    work = (
        "python3 -c 'import subprocess,sys,time\n"
        "end=time.monotonic()+1.5\n"
        "while time.monotonic()<end: "
        'subprocess.run([sys.executable,"-c","sum(range(10**6))"])\''
    )
    watch.agent().bash(work, background=True)
    begin = time.monotonic()
    assert watch.run().returncode == 3
    assert time.monotonic() - begin >= 1.5


def test_a_waiting_foreground_call_is_no_stall_before_its_timeout(watch):
    claude = watch.agent()
    claude.bash(f"sleep {watch.mark}1", close=False, timeout=1500)
    begin = time.monotonic()
    # The call's shell still runs: no retry beside it, where it can be seen.
    assert watch.run().returncode == 2
    # The call's timeout and the clock margin passed, then the window.
    assert time.monotonic() - begin >= 3.5
    claude.stop()


def test_a_stop_signal_while_reading_loses_no_line(tmp_path, monkeypatch):
    from agent_monitor import Transcript

    path = tmp_path / "t.jsonl"
    tool = {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "x"}}
    path.write_text(line("assistant", "tool_use", [tool]))
    t = Transcript(path)
    add = Transcript.add

    def stopped(self, row):
        monkeypatch.setattr(Transcript, "add", add)
        raise KeyboardInterrupt

    monkeypatch.setattr(Transcript, "add", stopped)
    with pytest.raises(KeyboardInterrupt):
        t.update()
    t.update()
    assert list(t.calls) == ["a"]


@pytest.mark.skipif(not shutil.which("lsof"), reason="no lsof")
def test_lsof_finds_what_writes_to_a_file(tmp_path):
    from agent_monitor import lsof_writers

    out = os.path.realpath(tmp_path / "x.output")
    with open(out, "w") as f:
        proc = subprocess.Popen(["sleep", "30"], stdout=f)
    try:
        assert lsof_writers({out: 0}) == {proc.pid: out}
    finally:
        proc.kill()
        proc.wait()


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


def test_a_missing_transcript_is_no_stall(sb, watch):
    watch.transcript = watch.tasks / "none.output"
    proc = watch.run()
    assert proc.returncode == 2 and "[watch.run]" in proc.stderr
    assert not watch.log.exists()
    # The link is there, its transcript never is: refused after the window.
    watch.transcript = watch.tasks / "dangling.output"
    watch.transcript.symlink_to(sb.tmp / "projects/none.jsonl")
    proc = watch.run()
    assert proc.returncode == 2 and "[watch.run]" in proc.stderr
    assert [r["event"] for r in watch.events()] == ["start", "ended"]


def test_only_this_sessions_task_folder(sb, watch):
    """A transcript outside the task folder of the watcher's own output, or a
    watcher whose output is no file, is refused."""
    outside = sb.tmp / "agent.output"
    outside.symlink_to(watch.target)
    watch.target.write_text(FINAL)
    watch.transcript = outside
    assert watch.run().returncode == 2
    watch.transcript = watch.tasks / "agent.output"
    proc = subprocess.run(
        watch.argv("first"), capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 2 and "background Bash" in proc.stderr
    assert not watch.log.exists()


def forged(outs):
    """Background calls dated 1970, each naming one of outs."""
    body = ""
    for i, out in enumerate(outs):
        tool = {
            "type": "tool_use",
            "id": f"f{i}",
            "name": "Bash",
            "input": {"command": "x", "run_in_background": True},
        }
        result = {
            "type": "tool_result",
            "tool_use_id": f"f{i}",
            "content": background_result(f"f{i}", out),
        }
        for kind, content in (("assistant", tool), ("user", result)):
            row = {
                "type": kind,
                "timestamp": "1970-01-01T00:00:01Z",
                "message": {"stop_reason": None, "content": [content]},
            }
            body += json.dumps(row) + "\n"
    return body


@proof
def test_a_forged_transcript_stops_nothing_of_others(sb, watch):
    """Calls dated 1970 naming a file outside the task folder, and one written
    by a process of no Claude Code process: neither is stopped. One of this
    session's own processes, started after the transcript's link, is."""
    elsewhere = sb.tmp / "elsewhere"
    elsewhere.mkdir()
    ours = spawn(watch, watch.tasks / "ours.output")
    others = [spawn(watch, elsewhere / "x.output")]
    outs = [watch.tasks / "ours.output", elsewhere / "x.output"]
    if ENVIRON:
        others.append(spawn(watch, watch.tasks / "nobody.output", claude=False))
        outs.append(watch.tasks / "nobody.output")
    proc = watch.run(forged(outs))
    assert all(w.poll() is None for w in others), proc.stdout
    assert ours.wait(timeout=10) is not None
    assert watch.stop_row()["processes"] == 1


@proof
def test_a_call_older_than_the_transcript_proves_nothing(watch):
    old = watch.tasks / "old.output"
    writer = spawn(watch, old)
    # The agent's link is made after that process started.
    later = time.time() + 10
    os.utime(watch.transcript, (later, later), follow_symlinks=False)
    watch.run(forged([old]))
    assert writer.poll() is None
    assert watch.stop_row()["processes"] == 0


def spawn(watch, out, claude=True):
    env = dict(os.environ)
    if not claude:
        env.pop("CLAUDE_PID")
    with open(out, "w") as f:
        proc = subprocess.Popen(
            ["sleep", f"{watch.mark}9"], stdout=f, env=env, start_new_session=True
        )
    watch.procs.append(proc)
    return proc


@environ
def test_a_continued_agent_starts_after_its_last_answer(sb, watch):
    """A judge continued on its transcript: the earlier answer and tokens are
    not this attempt's."""
    sb.mp.setenv("PIPELINEKIT_STALL_SECONDS", "1")
    watch.target.write_text(FINAL)
    proc = watch.run(extra=["--continued"])
    assert proc.returncode == 3, proc.stdout
    assert not (watch.log.parent / "answer-first.md").exists()
    assert watch.events()[-1]["event"] == "retry-due"
    proc = watch.start("again", extra=["--continued"])
    usage = {"input_tokens": 7, "output_tokens": 1}
    with open(watch.target, "a") as f:
        f.write(line("user", content=[text("JSON alone")], msg_id="u3"))
        f.write(line("assistant", "end_turn", [text("{}")], msg_id="m3", usage=usage))
    assert proc.wait(timeout=20) == 0
    assert (watch.log.parent / "answer-again.md").read_text() == "{}"
    assert watch.events()[-1]["tokens"] == 8


def test_the_branch_name_or_its_loop_name(sb, watch):
    assert watch.run(FINAL, name=BRANCH).returncode == 0
    assert watch.run(FINAL, label="b", name=NAME).returncode == 0
    assert len(watch.events()) == 6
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


def test_project_window(tmp_path, monkeypatch):
    from watch import stall_seconds

    monkeypatch.delenv("PIPELINEKIT_STALL_SECONDS", raising=False)
    path = tmp_path / ".pipelinekit-stall-minutes"
    assert stall_seconds(tmp_path) == 600
    for bad in ("nan", "inf", "0", "-1", "x"):
        path.write_text(bad)
        assert stall_seconds(tmp_path) == 600
    for value, seconds in (("3\n", 180), ("0.002", 60), ("1e9", 14400)):
        path.write_text(value)
        assert stall_seconds(tmp_path) == seconds
    monkeypatch.setenv("PIPELINEKIT_STALL_SECONDS", "0.5")
    assert stall_seconds(tmp_path) == 0.5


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
        assert "watch.py --done " in text
        # The watcher takes the branch name as it is.
        assert "with `/` turned into `-`" not in text
        for headless in ("claude -p", "codex exec"):
            assert headless not in text


@pytest.mark.parametrize(
    ("body", "outcome", "left", "unproven", "code"),
    [
        (UNFINISHED, "failed", {123: "/bin/server --token x"}, {}, 2),
        (FINAL, "finished", {123: "/bin/server --token x"}, {}, 2),
        (UNFINISHED, "failed", {}, {123: "/bin/server --token x"}, 2),
        (FINAL, "finished", {}, {123: "/bin/server --token x"}, 0),
    ],
    ids=["stall-left", "answer-left", "stall-unproven", "answer-unproven"],
)
def test_what_may_still_run_blocks_a_retry(
    sb, watch, capsys, body, outcome, left, unproven, code
):
    """Processes that would not stop always stop the work; unproven ones
    block a retry, and a finished run only lists them."""
    import argparse

    import watch as script

    watch.target.write_text(body)
    sb.mp.setattr(script, "task_dir", lambda: str(watch.tasks))
    sb.mp.setattr(script.signal, "signal", lambda *a: None)
    # Idle for the window, after one read of the transcript.
    sb.mp.setattr(script, "wait_for_stall", lambda m, *a: m.transcript.update() < 0)
    sb.mp.setattr(script, "stop", lambda m: (1, left, unproven))
    args = argparse.Namespace(
        kind="before-build",
        name=NAME,
        label="first",
        transcript=watch.transcript,
        continued=False,
    )
    assert script.run(args) == code
    out = capsys.readouterr().out
    assert "pid 123 (server)" in out and "token" not in out
    assert ("start no other" in out) == (code == 2)
    events = [r["event"] for r in watch.events()]
    assert events[-1] == outcome and ("stall" in events) == (body == UNFINISHED)
    stop = watch.stop_row()
    assert stop["left"] + stop["unproven"] == [123]


@pytest.mark.parametrize(("left", "code"), [([123], 2), ([], 0)])
def test_done_reports_what_would_not_stop(sb, watch, capsys, left, code):
    """--done exits as the watcher does: 2 when something would not stop."""
    import argparse
    import threading

    import watch as script

    watch.log.parent.mkdir(parents=True)
    rows = [
        {"run": "r", "label": "first", "event": "start"},
        "not json",
        {"run": "r", "label": "first", "event": "stop", "left": left, "unproven": [7]},
        {"run": "r", "label": "first", "event": "finished"},
    ]
    watch.log.write_text(json.dumps(rows[0]) + "\n" + rows[1] + "\n")

    def watcher():
        wait_for(lambda: (watch.log.parent / "done-first").exists())
        with open(watch.log, "a") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows[2:]))

    thread = threading.Thread(target=watcher)
    thread.start()
    args = argparse.Namespace(kind="before-build", name=NAME, label="first")
    assert script.done(args) == code
    thread.join()
    out = capsys.readouterr().out
    assert "pids 7" in out
    assert ("start no other" in out) == bool(left)


def test_a_bad_or_large_event_log_keeps_the_watcher(watch):
    watch.log.parent.mkdir(parents=True)
    with open(watch.log, "w") as f:
        f.write('{"event": "start", "label": "x"}\n' * 40000 + "{broken\n")
    assert watch.log.stat().st_size > 1024 * 1024
    proc = watch.run(FINAL)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(watch.log.read_text().splitlines()[-1])["event"] == "finished"


def test_an_agent_that_ends_in_the_last_interval_is_no_stall():
    from agent_monitor import wait_for_stall

    class Idle:
        class transcript:
            size = 0

            @staticmethod
            def waiting(now):
                return False

        @staticmethod
        def sample():
            return {}, set()

    begin = time.monotonic()
    # The marker appears after the last check before the window ran out.
    assert wait_for_stall(Idle, 0.5, lambda: time.monotonic() - begin >= 0.5)
