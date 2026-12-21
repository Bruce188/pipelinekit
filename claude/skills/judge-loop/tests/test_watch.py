"""The watchdog beside a background Agent tool run, on fake agents and transcripts."""

import json
import os
import random
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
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
# Command lines of Bash call shells, captured from Claude Code 2.1.322 on Linux
# (cwd file names shortened): the command, and the end of its shell's args. A
# background call adds "< /dev/null".
CAPTURED = [
    (
        "sleep 34 # a\\b 'q' \"d\"",
        "&& eval 'sleep 34 # a\\b '\"'\"'q'\"'\"' \"d\"' < /dev/null "
        "&& pwd -P >| /tmp/claude-4f75-cwd",
    ),
    ("sleep${IFS}35", "&& eval 'sleep${IFS}35' < /dev/null && pwd -P >| /tmp/c-cwd"),
    (
        "for p in /proc/[0-9]*; do a=$(tr '\\0' ' ' <$p/cmdline 2>/dev/null); "
        'case "$a" in *"eval "*"IFS}35"*) echo "${a#*&& eval }";; esac; '
        "done 2>/dev/null",
        "&& eval 'for p in /proc/[0-9]*; do a=$(tr '\"'\"'\\0'\"'\"' '\"'\"' "
        '\'"\'"\' <$p/cmdline 2>/dev/null); case "$a" in *"eval "*"IFS}35"*) '
        'echo "${a#*&& eval }";; esac; done 2>/dev/null\' && pwd -P >| /tmp/c-cwd',
    ),
]
# How Claude Code starts a Bash call's shell, with the eval quoting captured above.
WRAP = (
    "source /dev/null 2>/dev/null || true && shopt -u extglob 2>/dev/null || true "
    "&& eval '{}' && pwd -P >| /dev/null"
)


def wrap(command):
    return WRAP.format(command.replace("'", "'\"'\"'"))


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class Claude:
    """Plays Claude Code: writes an agent's transcript, and runs its Bash calls
    as children of this process, each in a session of its own, with CLAUDE_PID
    set. The watcher runs in a session of its own under this process too, as a
    background Bash call does. Each assistant message used 105 tokens."""

    def __init__(self, path, tmp, procs):
        self.path, self.tmp, self.procs, self.count = path, tmp, procs, 0
        path.unlink(missing_ok=True)

    def write(self, kind, content, stop=None):
        self.count += 1
        message = {"id": f"m{self.count}", "stop_reason": stop, "content": content}
        if kind == "assistant":
            message["usage"] = {"input_tokens": 100, "output_tokens": 5}
        row = {"type": kind, "timestamp": now(), "message": message}
        with open(self.path, "a") as f:
            f.write(json.dumps(row) + "\n")

    def bash(self, command, background=False, close=True):
        """A Bash call; a foreground call that is not closed is still running."""
        cid = f"toolu_{self.count}"
        call = {"command": command, "run_in_background": background}
        self.write(
            "assistant",
            [{"type": "tool_use", "id": cid, "name": "Bash", "input": call}],
            "tool_use",
        )
        out = self.tmp / f"{cid}.output"
        with open(out, "w") as f:
            proc = subprocess.Popen(
                ["bash", "-c", wrap(command)],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=f,
                stderr=subprocess.STDOUT,
                env={**os.environ, "CLAUDE_PID": str(os.getpid())},
            )
        self.procs.append(proc)
        if background:
            self.result(
                cid,
                f"Command running in background with ID: {cid}. Output is being "
                f"written to: {out}. You will be notified when it completes.",
            )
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
    def __init__(self, sb):
        self.sb, self.procs = sb, []
        self.transcript = sb.tmp / "agent.jsonl"
        self.log = sb.loopdir("before-build", NAME) / "agents.jsonl"
        self.mark = random.randrange(10000, 99999)

    def argv(self, label, kind="before-build", name=NAME):
        return [sys.executable, WATCH, kind, name, label, self.transcript]

    def run(self, body=None, label="first", **kw):
        """The watcher, in a session of its own under this process."""
        if body is not None:
            self.transcript.write_text(body)
        return subprocess.run(
            self.argv(label, **kw),
            capture_output=True,
            text=True,
            timeout=30,
            start_new_session=True,
        )

    def start(self, label="first"):
        """The watcher in the background, once it logged its start."""
        proc = subprocess.Popen(
            self.argv(label), stdout=subprocess.PIPE, text=True, start_new_session=True
        )
        self.procs.append(proc)
        end = time.monotonic() + 10
        while not self.log.exists() and time.monotonic() < end:
            time.sleep(0.05)
        time.sleep(0.3)
        return proc

    def agent(self):
        """A fresh agent on a fresh transcript."""
        self.mark = random.randrange(10000, 99999)
        return Claude(self.transcript, self.sb.tmp, self.procs)

    def other(self, command):
        """Another Claude Code process running the same command."""
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import subprocess,sys,time\n"
                "subprocess.Popen(['bash','-c',sys.argv[1]],start_new_session=True)\n"
                "time.sleep(60)",
                wrap(command),
            ]
        )
        self.procs.append(proc)
        return proc

    def command(self):
        return f"sleep {self.mark}1 & sleep {self.mark}2 # it's mine"

    def events(self, log=None):
        log = log or self.log
        return [json.loads(row) for row in log.read_text().splitlines()]


@pytest.fixture
def watch(sb):
    sb.mp.setenv("PIPELINEKIT_STATE_DIR", str(sb.tmp / "events"))
    sb.mp.setenv("PIPELINEKIT_LOG", "1")
    Path(".pipelinekit-stall-minutes").write_text("0.008")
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
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stall", "stop", "finished"]
    assert rows[2]["processes"] == 3
    assert rows[2]["left"] == rows[2]["unproven"] == []
    assert rows[-1]["recovered"] is True and rows[-1]["tokens"] == 210
    assert all(r["time"].endswith("Z") and r["elapsed"] >= 0 for r in rows)
    global_log = sb.tmp / "events/events.jsonl"
    stall = watch.events(global_log)[0]
    assert (stall["rule"], stall["kind"]) == ("watch.stall", "info")
    for path in (global_log, watch.log):
        for private in ("it's mine", "done", str(watch.transcript)):
            assert private not in path.read_text()
    sb.start_build()
    assert not watch.log.exists()
    assert watch.events(sb.loopdir() / "agents.jsonl") == rows
    stats = json.loads(sb.run("status", "--json").out)["watchdog"]
    assert stats["stall"] == stats["stop"] == stats["finished"] == 1
    assert stats["retry"] == stats["retry-due"] == stats["failed"] == 0
    assert "Watchdog: start 1" in sb.run("status").out


def session(watch, label):
    """The session's steps: a stall without an answer starts the agent once more."""
    codes = []
    while not codes or codes[-1] == 3:
        watch.agent().bash(watch.command(), close=False)
        assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
        codes.append(watch.run(label=label).returncode)
        assert not sleepers(watch.mark)
    return codes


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


def test_agent_that_ends_between_polls_stops_its_leftovers(sb, watch):
    Path(".pipelinekit-stall-minutes").write_text("1")
    proc = watch.start()
    # The agent's last call and answer land after the watcher's last look.
    claude = watch.agent()
    claude.bash(watch.command(), background=True)
    claude.answer()
    assert wait_for(lambda: len(sleepers(watch.mark)) == 2)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 0
    assert not sleepers(watch.mark)
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stop", "finished"]
    assert rows[1]["processes"] == 3 and "recovered" not in rows[2]
    assert rows[2]["tokens"] == 210
    assert not list(watch.log.parent.glob("answer-*"))


def test_what_a_seen_shell_left_behind_is_stopped_after_it_exits(watch):
    Path(".pipelinekit-stall-minutes").write_text("1")
    claude = watch.agent()
    cid, shell = claude.bash(
        f"sleep {watch.mark}1 >/dev/null 2>&1 & sleep 2", close=False
    )
    proc = watch.start()
    shell.wait(timeout=10)
    claude.result(cid, "")
    claude.answer()
    assert len(sleepers(watch.mark)) == 1
    time.sleep(0.3)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 0
    assert not sleepers(watch.mark)
    assert watch.events()[1]["processes"] == 1


def test_what_an_unseen_shell_left_behind_is_listed_not_stopped(watch):
    claude = watch.agent()
    claude.bash(f"sleep {watch.mark}1 >/dev/null 2>&1 &")
    claude.answer()
    (pid,) = sleepers(watch.mark)
    proc = watch.run()
    assert proc.returncode == 0
    assert sleepers(watch.mark) == [pid]
    assert f"Not stopped, may be the agent's: pid {pid}: sleep {watch.mark}1" in (
        proc.stdout
    )
    stop = watch.events()[2]
    assert (stop["processes"], stop["unproven"]) == (0, [pid])


def test_the_same_command_elsewhere_is_left_alone(watch):
    claude = watch.agent()
    command = watch.command()
    claude.bash(command, close=False)
    # Another session runs it while the agent's call runs.
    other = watch.other(command)
    assert wait_for(lambda: len(sleepers(watch.mark)) == 4)
    proc = watch.run()
    assert proc.returncode == 3
    assert sleepers(watch.mark) == sorted(mine(other))
    assert "Not stopped" not in proc.stdout
    # This session runs it again after the agent's call ended.
    claude.result("toolu_0", "")
    claude.answer()
    Claude(watch.sb.tmp / "later.jsonl", watch.sb.tmp, watch.procs).bash(
        command, close=False
    )
    assert wait_for(lambda: len(sleepers(watch.mark)) == 4)
    before = sleepers(watch.mark)
    assert watch.run().returncode == 0
    assert sleepers(watch.mark) == before


def mine(proc):
    """The sleep processes below proc."""
    from agent_monitor import descendants, processes

    rows = processes()
    return {p for p in descendants(rows, {proc.pid}) if rows[p][4].startswith("sleep")}


def test_a_call_two_shells_match_proves_neither(watch):
    claude = watch.agent()
    command = watch.command()
    claude.bash(command, close=False)
    # This session runs the same command while the agent's call runs.
    Claude(watch.sb.tmp / "main.jsonl", watch.sb.tmp, watch.procs).bash(
        command, close=False
    )
    assert wait_for(lambda: len(sleepers(watch.mark)) == 4)
    before = sleepers(watch.mark)
    proc = watch.run()
    assert proc.returncode == 3
    assert sleepers(watch.mark) == before
    stop = watch.events()[2]
    assert stop["processes"] == 0
    assert set(before) <= set(stop["unproven"])
    assert proc.stdout.count("Not stopped, may be the agent's") == 6


def test_another_busy_process_does_not_keep_a_hung_agent_alive(watch):
    busy = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time\nend=time.monotonic()+4\nwhile time.monotonic()<end: pass",
        ]
    )
    try:
        watch.agent().bash(watch.command(), close=False)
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
    watch.agent().bash(work, close=False)
    begin = time.monotonic()
    assert watch.run().returncode == 3
    assert time.monotonic() - begin >= 1.5


def test_the_real_wrapper_quoting():
    from agent_monitor import quoted

    for command, args in CAPTURED:
        assert quoted(command) in args
        assert quoted(command) in wrap(command)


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


@pytest.mark.parametrize(
    ("body", "outcome"), [(UNFINISHED, "failed"), (FINAL, "finished")]
)
def test_commands_that_would_not_stop_block_a_retry(sb, watch, capsys, body, outcome):
    import argparse

    import watch as script

    watch.transcript.write_text(body)
    sb.mp.setattr(script.signal, "signal", lambda *a: None)
    sb.mp.setattr(script, "wait_for_stall", lambda *a: None)
    sb.mp.setattr(script, "stop", lambda m: (1, {123: "server"}, {}))
    args = argparse.Namespace(
        kind="before-build", name=NAME, label="first", transcript=watch.transcript
    )
    assert script.run(args) == 5
    out = capsys.readouterr().out
    assert "Would not stop, the agent's: pid 123: server" in out
    assert "start no other" in out
    rows = watch.events()
    assert [r["event"] for r in rows] == ["start", "stall", "stop", outcome]
    assert rows[2]["left"] == [123]
