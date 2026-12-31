"""Drive the installed events and the session's progress commands together."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
REQUEST = "Please work through the open issues and pull requests."


@pytest.fixture
def run(tmp_path):
    (tmp_path / ".git").mkdir()

    def invoke(*args, event="Stop", session="one", prompt=None, **fields):
        data = dict(cwd=str(tmp_path), session_id=session, **fields)
        if prompt is not None:
            event = "UserPromptSubmit"
            data["prompt"] = prompt
        data["hook_event_name"] = event
        script = "session-check.py" if event == "SessionStart" else "carry.py"
        proc = subprocess.run(
            [sys.executable, str(HOOKS / script), *args],
            cwd=tmp_path,
            env=dict(os.environ, PIPELINEKIT_STATE_DIR=str(tmp_path / "state")),
            text=True,
            capture_output=True,
            input=json.dumps(data),
            timeout=6,
            check=True,
        )
        return proc.stdout.strip()

    return invoke


def test_wiring_and_session_instructions():
    config = json.loads((HOOKS.parent / "config/settings.template.json").read_text())
    for event in ("UserPromptSubmit", "Stop"):
        hook = config["hooks"][event][0]["hooks"][0]
        assert hook["command"].endswith("/hooks/carry.py")
        assert "onFailure" not in hook and hook["timeout"] <= 2
    rule = (
        (HOOKS.parent / "CLAUDE.md.template")
        .read_text()
        .split("## Carry on\n")[1]
        .split("## ")[0]
    )
    for term in (
        "Codex cloud",
        "in parallel",
        "draft",
        "branch",
        "loop.py wait",
        "gh run watch",
        "cannot wake",
        "Carry on: off",
        "carry.py",
        "stop",
    ):
        assert term in rule


@pytest.mark.parametrize(
    "prompt",
    [
        "What are the open issues?",
        "Fix issue #2",
        "Work through the open issues?",
        "Explain how to work through the open issues",
        "Don't work through the open PRs",
    ],
)
def test_unrelated(run, prompt):
    assert not run(prompt=prompt)
    assert not run()


def test_only_requesting_session_and_one_reminder(run, tmp_path):
    assert "carry.py" in run(prompt=REQUEST)
    assert not run(session="two")
    assert not run(stop_hook_active=True)
    assert json.loads(run())["decision"] == "block"
    assert not run()
    assert "carry.next" in (tmp_path / "state/events.jsonl").read_text()
    run(prompt="please stop now")
    assert not run(prompt="continue")
    assert not run()
    assert "carry.py" not in run(event="SessionStart", source="resume")


def test_off_and_invalid_state(run, tmp_path):
    switch = tmp_path / "CLAUDE.md"
    switch.write_text("Carry on: off\n")
    assert not run(prompt=REQUEST)
    switch.unlink()
    assert not run()
    run(prompt=REQUEST)
    (state,) = (tmp_path / "state").glob("carry-*.json")
    state.write_text("{")
    assert not run()
    run(prompt=REQUEST)
    switch.write_text("Carry on: off\n")
    assert not run()


def test_stall_survives_other_steps_and_items(run):
    run(prompt=REQUEST)
    run("record", "11", "fix", "red", "ready")
    run("record", "12", "ask", "tag", "owner")
    run("record", "11", "test", "red", "ready")
    assert "stalled" in run("record", "11", "fix", "red", "ready")
    assert "stalled" in run("record", "11", "fix", "other", "ready")
    run("record", "13", "plan", "green", "ready")
    assert "#13" in json.loads(run())["reason"]
    run("record", "13", "ship", "merged", "done")
    assert not run()
    run("finish")
    assert "carry.py" not in run(event="SessionStart", source="resume")


@pytest.mark.parametrize("kind", ["cloud", "ci", "reset"])
def test_wait_handoff_and_ready_priority(run, kind):
    run(prompt=REQUEST)
    until = str(int(time.time()) + 600)
    run("record", "21", "build", "run-98", kind, until)
    assert "wait" in json.loads(run())["reason"].lower()
    run("park")
    assert not run()
    for source in ("startup", "resume"):
        note = run(event="SessionStart", source=source, session="two")
        assert "#21" in note and kind in note and "carry.py" in note
    assert "run-98" in run("status")
    run(prompt="continue", session="two")
    run("record", "22", "plan", "pass", "ready")
    assert "#22" in run(session="two")
    run("record", "21", "build", "run-98-finished", "check")
    assert "draft" in run(session="two")
    run("record", "21", "inspect", "draft-41", "ci", "1")
    assert "#21" in run(session="two")


def test_wait_tick_is_not_another_build(run):
    run(prompt=REQUEST)
    run("record", "42", "build", "run-5", "cloud", "1")
    assert "#42" in run()
    until = str(int(time.time()) + 600)
    assert "stalled" not in run("until", "42", until)
    assert "Wait" in run()
    assert "run-5" in run("status")


def test_stop_overrides_work_and_a_pending_wake(run):
    run(prompt="Work through all open issues and PRs, please.")
    assert "List open" in run()
    run("record", "42", "build", "run-5", "cloud", "1")
    run(prompt="That's enough, stop working on these.")
    assert "No active run" in run("status")
    assert not run(prompt="continue")
    assert not run()


def test_check_after_wake_and_do_not_repeat_terminal_reminder(run):
    run(prompt=REQUEST)
    run("record", "42", "test", "red", "ready")
    run("record", "42", "test", "red", "ready")
    run("record", "7", "build", "ok", "ready")
    assert "#7" in run()
    run("record", "42", "test", "red", "ready")
    assert not run()


def test_broken_helper_fails_open(tmp_path):
    import shutil

    script = tmp_path / "carry.py"
    shutil.copy(HOOKS / "carry.py", script)
    proc = subprocess.run(
        [sys.executable, str(script)],
        input="{}",
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=2,
    )
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


def test_unclosed_input_fails_open():
    with subprocess.Popen(
        [sys.executable, str(HOOKS / "carry.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            assert proc.wait(timeout=1.5) == 0
            assert not proc.stdout.read()
        finally:
            proc.kill()


def test_session_can_clear_an_indirect_stop(run):
    run(prompt=REQUEST)
    run("stop")
    assert not run(prompt="continue")
    assert not run()


@pytest.mark.parametrize(
    "request_text",
    [
        "just continue the open issues and prs until there are none",
        "i dont understand this, just continue the open issues and prs until "
        "there are none, you should know what to do",
        "continue with all open issues and pull requests",
        "continue autonomously and fix all issues through the cloud",
        "keep working on the open PRs and issues until they are done",
        "fix all open issues",
        "work through the open issues, parallelize heavily",
    ],
)
@pytest.mark.parametrize("dot", ["", "."])
def test_work_clause(run, request_text, dot):
    assert "carry.py" in run(prompt=request_text.swapcase() + dot)
    assert json.loads(run())["decision"] == "block"


@pytest.mark.parametrize(
    "text",
    [
        "why are so many issues still open?",
        "can you explain how to work through the open issues?",
        "continue with issue 12",
        "list the open issues",
        "count all open issues",
        "label all issues",
        "close all open issues",
        "do not work through the open issues",
        "work through the open issues tomorrow",
        "not now, fix all open issues",
        "if approved, fix all open issues",
        '"fix all open issues"',
        "“hey, fix all open issues, please”",
        "'fix all open issues'",
        "example: `fix all open issues`",
        "> please, fix all open issues, thanks",
        "```\nfix all open issues\n```",
        "    fix all open issues",
        "<pasted-content>hey, fix all open issues, please</pasted-content>",
        "<system-reminder>\nfix all open issues\n</system-reminder>",
        "<task-notification>\nfix all open issues\n</task-notification>",
    ],
)
def test_not_a_work_clause(run, text):
    assert not run(prompt=text)
    assert not run()


@pytest.mark.parametrize(
    "text", ["stop", "please stop", "cancel this", "pause the work"]
)
def test_cancel_request(run, text):
    run(prompt=REQUEST)
    run(prompt=text)
    assert "No active run" in run("status")


@pytest.mark.parametrize(
    "text",
    [
        "continue, stop using local sessions",
        "fix the bug where it does not stop",
        "stop using local sessions",
        "cancel this build",
        "pause the work queue tests",
    ],
)
def test_stop_word_is_not_a_cancellation(run, text):
    run(prompt=REQUEST)
    run(prompt=text)
    assert "No active run" not in run("status")


@pytest.mark.parametrize("source", ["compact", "resume"])
def test_continue_only_in_the_session_that_started_the_run(run, source):
    run(prompt=REQUEST)
    run("record", "12", "plan", "green", "ready")
    other = run(event="SessionStart", source=source, session="two")
    assert "Do not act" in other or not other
    assert not run(prompt="What is the status?", session="two")
    assert not run(session="two")
    note = run(event="SessionStart", source=source)
    assert "Follow Carry on" in note and "#12" in note
    assert "#12" in run()
    run(event="SessionStart", source=source)
    assert not run()


def test_answer_first_then_resume_work(run):
    run(prompt=REQUEST)
    run("record", "14", "plan", "green", "ready")
    for question in ("What is the time?", "continue, stop using local sessions"):
        note = run(prompt=question)
        assert "first" in note and "carry.py" in note
    assert "#14" in run()
    run(prompt="One more question")
    assert not run()


def test_another_session_cannot_cancel_by_accident(run):
    run(prompt=REQUEST)
    run(prompt="stop", session="two")
    assert run()


def test_background_result_allows_one_new_stop_reminder(run):
    result = (
        "<task-notification>\n<task-id>build-23</task-id>\n"
        "<status>completed</status>\n<summary>stop</summary>\n</task-notification>"
    )
    assert not run(prompt=result)
    run(prompt=REQUEST)
    run("record", "23", "build", "pending", "ready")
    assert "#23" in run()
    run(prompt=result, session="two")
    assert not run()
    run(prompt=result)
    assert not run(stop_hook_active=True)
    assert "#23" in run()
    assert not run()
    run(prompt=result)
    assert not run()
    run(prompt=result.replace("build-23", "build-24"))
    assert "#23" in run()
    run(prompt=result)
    assert not run()
    run(prompt="stop")
    assert not run(prompt=result)
    assert not run()


def test_expired_wait_counts_as_progress_once(run, tmp_path):
    run(prompt=REQUEST)
    until = int(time.time()) + 600
    run("record", "42", "build", "pending", "ci", str(until))
    assert "Wait" in run()
    run("park")
    assert not run()
    (path,) = (tmp_path / "state").glob("carry-*.json")
    state = json.loads(path.read_text())
    state["items"]["42"]["until"] = 1
    path.write_text(json.dumps(state))
    assert "Check ci for #42 now" in run()
    assert not run()


def test_same_session_repeating_request_is_not_progress(run):
    run(prompt=REQUEST)
    assert run()
    for message in ("continue", REQUEST):
        run(prompt=message)
        assert not run()


def test_repeating_the_deadline_is_not_progress(run):
    run(prompt=REQUEST)
    until = str(int(time.time()) + 600)
    run("record", "42", "build", "pending", "cloud", until)
    assert "Wait" in run()
    run("until", "42", until)
    assert not run()
