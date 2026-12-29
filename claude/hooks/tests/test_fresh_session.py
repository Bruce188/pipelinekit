"""fresh-session.py: one suggestion to hand off when the context is large."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "claude" / "hooks"
    root.mkdir(parents=True)
    for name in ("fresh-session.py", "kitlog.py", "transcript.py"):
        shutil.copy(HOOKS / name, root / name)
    return root


def prompt(uuid, text="go on"):
    return {
        "type": "user",
        "uuid": uuid,
        "entrypoint": "claude-desktop",
        "message": {"role": "user", "content": text},
    }


def call(tokens, *tool_uses, entrypoint="claude-desktop"):
    content = [{"type": "text", "text": "ok"}, *tool_uses]
    usage = {
        "input_tokens": 3,
        "cache_creation_input_tokens": 997,
        "cache_read_input_tokens": tokens - 1000,
        "output_tokens": 50,
    }
    return {
        "type": "assistant",
        "entrypoint": entrypoint,
        "message": {"role": "assistant", "content": content, "usage": usage},
    }


def background(tool_id):
    return {
        "type": "tool_use",
        "id": tool_id,
        "name": "Bash",
        "input": {"command": "make test", "run_in_background": True},
    }


def agent(tool_id):
    return {
        "type": "tool_use",
        "id": tool_id,
        "name": "Agent",
        "input": {"description": "review", "prompt": "review the change"},
    }


def result(tool_id, error=False, text="started", at=None):
    content = [{"type": "text", "text": text}]
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
    if error:
        block["is_error"] = True
    entry = {"type": "user", "message": {"role": "user", "content": [block]}}
    if at:
        entry["timestamp"] = at
    return entry


def notification(tool_id):
    text = f"<task-notification> <tool-use-id>{tool_id}</tool-use-id> done"
    return {
        "type": "user",
        "origin": {"kind": "task-notification"},
        "message": {"role": "user", "content": text},
    }


def transcript(tmp_path, *entries):
    path = tmp_path / "session.jsonl"
    path.write_text(
        "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in entries)
    )
    return path


def run(home, path, session="s1", **extra):
    env = dict(os.environ, PIPELINEKIT_STATE_DIR=str(home.parent.parent / "state"))
    for k in ("PIPELINEKIT_WEEKLY_TOKENS", "PIPELINEKIT_LOG"):
        env.pop(k, None)
    env.update(extra.pop("env", {}))
    data = {
        "session_id": session,
        "hook_event_name": "Stop",
        "transcript_path": str(path),
        "stop_hook_active": False,
        **extra,
    }
    p = subprocess.run(
        [sys.executable, str(home / "fresh-session.py")],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        env=env,
    )
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return json.loads(p.stdout) if p.stdout else None


def large(tmp_path, *more):
    return transcript(
        tmp_path,
        prompt("p1", "start"),
        call(20_000),
        call(60_000),
        *more,
        call(150_000),
    )


def test_a_large_context_gets_one_line_and_an_offer(home, tmp_path):
    out = run(home, large(tmp_path))
    line = out["systemMessage"]
    assert line == (
        "pipelinekit: each call re-sends 150k tokens; a fresh session from a "
        "hand-off note would start near 22k, 12.8M fewer tokens re-sent over "
        "the next 100 calls."
    )
    assert out["decision"] == "block"
    reason = out["reason"]
    assert line in reason and "docs/loops/handoff-" in reason
    for tool in ("start_session", "hand_off_to_session", "spawn_task"):
        assert tool in reason
    assert "full path" in reason and "claude " in reason
    ask = reason.index("ask the user")
    assert ask < reason.index("Only when the user accepts") < reason.index("docs/")
    assert "declines" in reason


@pytest.mark.parametrize(
    ("calls", "estimate", "share"),
    [
        ((150_000,), "152k, 200k more tokens re-sent", "about 1%"),
        ((148_001, 150_000), "150k, 100 more tokens re-sent", "under 1%"),
        ((148_000, 150_000), "150k, a difference of 0 tokens", "0%"),
    ],
)
def test_offer_without_savings_shows_the_difference_and_weekly_share(
    home, tmp_path, calls, estimate, share
):
    path = transcript(tmp_path, prompt("p1"), *(call(n) for n in calls))
    out = run(home, path, env={"PIPELINEKIT_WEEKLY_TOKENS": "2000000"})
    assert out is not None
    line = out["systemMessage"]
    assert len(line.splitlines()) == 1
    assert "each call re-sends 150k tokens" in line
    assert line.endswith(
        f"from a hand-off note would start near {estimate} over the next 100 calls "
        f"({share} of the weekly limit)."
    )
    assert out["decision"] == "block" and line in out["reason"]
    assert run(home, path) is None


def test_the_weekly_share_when_the_limit_is_known(home, tmp_path):
    out = run(home, large(tmp_path), env={"PIPELINEKIT_WEEKLY_TOKENS": "64000000"})
    assert out["systemMessage"].endswith("100 calls (about 2% of the weekly limit).")


def test_a_small_context_says_nothing(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), call(99_000))
    assert run(home, path) is None


def test_nothing_while_a_background_task_runs(home, tmp_path):
    path = large(tmp_path, call(80_000, background("t1")), result("t1"))
    assert run(home, path) is None


def test_a_finished_or_failed_background_task_does_not_count(home, tmp_path):
    path = large(
        tmp_path,
        call(80_000, background("t1"), background("t2")),
        result("t1"),
        result("t2", error=True),
        notification("t1"),
    )
    assert run(home, path) is not None


def test_a_background_agent_counts_until_its_notification(home, tmp_path):
    launched = "Async agent launched successfully.\nagentId: a1"
    path = large(tmp_path, call(80_000, agent("a1")), result("a1", text=launched))
    assert run(home, path) is None
    with path.open("a") as fh:
        fh.write(json.dumps(notification("a1")) + "\n" + json.dumps(call(150_000)))
    assert run(home, path) is not None


def test_a_launch_never_notified_stops_counting_after_hours(home, tmp_path):
    old = "2020-01-01T00:00:00.000Z"
    path = large(
        tmp_path,
        call(80_000, agent("a1")),
        result("a1", text="Async agent launched successfully.", at=old),
    )
    assert run(home, path) is not None


def test_once_per_prompt_then_again_after_growth(home, tmp_path):
    path = large(tmp_path)
    assert run(home, path)["decision"] == "block"
    assert run(home, path) is None  # same prompt
    with path.open("a") as fh:
        fh.write(json.dumps(prompt("p2")) + "\n" + json.dumps(call(160_000)) + "\n")
    assert run(home, path) is None  # a new prompt, but only 10k more
    with path.open("a") as fh:
        fh.write(json.dumps(prompt("p3")) + "\n" + json.dumps(call(176_000)) + "\n")
    out = run(home, path)
    assert "176k" in out["systemMessage"]
    assert out["systemMessage"].endswith("hand-off to move to a fresh session.")
    assert "decision" not in out  # later lines go to the user only


def test_a_notification_turn_under_the_same_prompt_says_nothing(home, tmp_path):
    path = large(tmp_path)
    assert run(home, path) is not None
    with path.open("a") as fh:
        fh.write(json.dumps(notification("x")) + "\n" + json.dumps(call(190_000)))
    assert run(home, path) is None


def queued_entry(text):
    return {
        "type": "attachment",
        "uuid": "q1",
        "attachment": {"type": "queued_command", "prompt": text},
    }


def test_a_notification_queued_mid_turn_ends_the_task(home, tmp_path):
    launched = "Async agent launched successfully."
    note = "<task-notification> <tool-use-id>a1</tool-use-id> done"
    path = large(
        tmp_path,
        call(80_000, agent("a1")),
        result("a1", text=launched),
        queued_entry(note),
    )
    assert run(home, path) is not None


def test_a_prompt_queued_mid_turn_is_a_new_prompt(home, tmp_path):
    path = large(tmp_path)
    assert run(home, path) is not None
    append(path, queued_entry("and fix the tests too"), call(180_000))
    assert run(home, path) is not None


def test_old_state_files_are_removed(home, tmp_path):
    state = home.parent.parent / "state" / "fresh-session"
    state.mkdir(parents=True)
    old, new = state / "old.json", state / "new.json"
    for f in (old, new):
        f.write_text("{}")
    os.utime(old, (1, 1))
    assert run(home, large(tmp_path)) is not None
    assert not old.exists() and new.exists()


def append(path, *entries):
    with path.open("a") as fh:
        fh.write("".join(json.dumps(e) + "\n" for e in entries))


def test_after_a_compaction_claude_asks_again(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), call(101_000))
    assert run(home, path)["decision"] == "block"
    summary = dict(prompt("c1", "This session is being continued"))
    summary["isCompactSummary"] = True
    append(path, summary, prompt("p2"), call(40_000))
    assert run(home, path) is None  # under the limit
    append(path, call(105_000))
    assert run(home, path) is None  # within 25k of the last line
    append(path, prompt("p3"), call(130_000))
    assert run(home, path)["decision"] == "block"


def test_an_interrupt_is_not_a_prompt(home, tmp_path):
    path = large(tmp_path)
    assert run(home, path) is not None
    with path.open("a") as fh:
        stop = prompt("p2", "[Request interrupted by user]")
        fh.write(json.dumps(stop) + "\n" + json.dumps(call(180_000)) + "\n")
    assert run(home, path) is None


def test_a_broken_state_file_starts_over(home, tmp_path):
    state = home.parent.parent / "state" / "fresh-session"
    path = large(tmp_path)
    assert run(home, path) is not None
    (f,) = state.iterdir()
    f.write_text('{"prompt": "x", "tokens": "lots"}')
    assert run(home, path)["decision"] == "block"
    assert [p.name for p in state.iterdir()] == [f.name]


def test_a_huge_line_is_skipped(home, tmp_path):
    path = large(tmp_path)
    with path.open("a") as fh:
        fh.write('{"type":"user","x":"' + "a" * (5 * 1024 * 1024) + '"}\n')
        fh.write(json.dumps(call(150_000)) + "\n")
    assert run(home, path) is not None


def test_a_new_session_starts_over(home, tmp_path):
    path = large(tmp_path)
    assert run(home, path) is not None
    assert run(home, path, session="s2") is not None


def test_not_while_a_stop_hook_already_keeps_claude_going(home, tmp_path):
    assert run(home, large(tmp_path), stop_hook_active=True) is None


def test_not_in_sdk_and_print_runs(home, tmp_path):
    path = transcript(
        tmp_path, prompt("p1"), call(20_000), call(150_000, entrypoint="sdk-cli")
    )
    assert run(home, path) is None


def test_subagent_lines_do_not_count(home, tmp_path):
    side = call(150_000)
    side["isSidechain"] = True
    path = transcript(tmp_path, prompt("p1"), call(20_000), call(90_000), side)
    assert run(home, path) is None


def test_a_missing_or_broken_transcript_says_nothing(home, tmp_path):
    assert run(home, tmp_path / "gone.jsonl") is None
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n" * 3)
    assert run(home, bad) is None


def test_there_is_no_switch(home, tmp_path):
    off = {"PIPELINEKIT_SESSION_CHECK": "0", "PIPELINEKIT_FRESH_SESSION": "0"}
    assert run(home, large(tmp_path), env=off) is not None


def test_the_template_wires_it_on_every_stop():
    repo = HOOKS.parents[1]
    settings = json.loads(
        (repo / "claude" / "config" / "settings.template.json").read_text()
    )
    entries = [
        h
        for g in settings["hooks"]["Stop"]
        for h in g["hooks"]
        if h["command"].endswith("/hooks/fresh-session.py")
    ]
    assert len(entries) == 1 and entries[0]["timeout"] >= 5
    assert all("matcher" not in g for g in settings["hooks"]["Stop"])
