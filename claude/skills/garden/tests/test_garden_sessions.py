"""Local Claude Code transcripts in garden scan and record."""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from garden_testkit import DEEP_JSON, GARDEN, Sandbox, section

NOW = datetime.now(timezone.utc)
SECRET = "plantedPrivateText"


@pytest.fixture
def sb(tmp_path):
    return Sandbox(tmp_path)


def transcript(sb, *events, root=None, name="chat.jsonl"):
    key = re.sub("[^a-zA-Z0-9]", "-", str(root or sb.root))
    path = Path(sb.env["HOME"]) / ".claude" / "projects" / key / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for event in events:
            print(event if isinstance(event, str) else json.dumps(event), file=f)
    return path


def message(at, role, *blocks):
    return {"timestamp": at.isoformat(), "type": role, "message": {"content": blocks}}


def use(number, name, **args):
    return {"type": "tool_use", "id": str(number), "name": name, "input": args}


def result(number, error=None):
    return {
        "type": "tool_result",
        "tool_use_id": str(number),
        "is_error": error is not None,
        "content": error or "ok",
    }


def call(name, seconds, *, at=NOW, error=None, **args):
    return (
        message(at - timedelta(seconds=seconds), "assistant", use(1, name, **args)),
        message(at, "user", result(1, error)),
    )


def test_current_project_and_linked_worktrees_only_including_subagents(sb):
    sb.write("sample")
    sb.commit_all()
    tree = sb.tmp / "second tree.v2"
    sb.git("worktree", "add", "-qb", "second", str(tree))
    transcript(
        sb,
        *call("Read", 900, at=NOW - timedelta(days=31)),
        *call("Read", 30, at=NOW - timedelta(days=29)),
        *call("Read", 950, at=NOW + timedelta(days=1)),
    )
    transcript(sb, *call("Bash", 50), root=tree)
    transcript(sb, *call("Edit", 40), root=tree, name="chat/subagents/agent-1.jsonl")
    transcript(sb, *call("Read", 600), root=sb.tmp / "project-other")
    # Different paths can give the same Claude directory name.
    collision = sb.tmp / "second-tree-v2"
    transcript(
        sb,
        *(dict(e, cwd=str(collision)) for e in call("Read", 700)),
        root=collision,
        name="other.jsonl",
    )
    for cwd in (sb.root, tree):
        data = json.loads(sb.garden("scan", "--json", cwd=cwd).stdout)
        assert data["friction"]["sessions"]["files"] == 3
        assert data["friction"]["sessions"]["slowest"] == [
            {"tool": "shell", "seconds": 50},
            {"tool": "file edit", "seconds": 40},
            {"tool": "file read", "seconds": 30},
        ]


def test_recently_copied_old_transcripts_do_not_count(sb):
    transcript(sb, *call("Bash", 400, at=NOW - timedelta(days=31)))
    assert "no session transcripts in the last 30 days" in sb.scan()


def test_project_outside_git_reads_its_own_sessions(tmp_path):
    sb = Sandbox(tmp_path, git=False)
    transcript(sb, *call("Bash", 12))
    data = sb.scan_json()
    assert not data["git"]
    assert data["friction"]["sessions"]["slowest"] == [{"tool": "shell", "seconds": 12}]


def test_pairs_parallel_calls_by_id_and_ranks_each_kind_of_friction(sb):
    start = NOW - timedelta(seconds=420)
    transcript(
        sb,
        message(start, "assistant", use(1, "Read"), use(2, "Bash", command="sleep 3")),
        message(start + timedelta(seconds=3), "user", result(2)),
        message(NOW, "user", result(1)),
        *call("Bash", 10, command="gh run watch 123"),
        *call("Bash", 6, command="echo sleep"),
        *call("TaskOutput", 7, block=True),
        *call("Read", 2, error="same failure"),
        *call("Read", 1, error="different failure"),
        *call("Bash", 2, error="PreToolUse:Bash hook error: blocked"),
        *call("Task", 5, error="[Request interrupted by user for tool use]"),
        *call("Agent", 5),
        message(NOW, "assistant", use(8, "Agent"), use(9, "Bash")),
    )
    transcript(sb, *call("Read", 1, error="same failure"), name="two.jsonl")
    data = sb.scan_json()
    s = data["friction"]["sessions"]
    assert s["slowest"][0] == {"tool": "file read", "seconds": 420}
    assert s["repeated_errors"] == [{"tool": "file read", "count": 2}]
    assert s["hook_blocks"] == s["stopped_agents"] == s["missing_results"] == 1
    assert (s["wait_calls"], s["wait_seconds"]) == (3, 20)
    keys = {f["key"] for f in data["findings"] if f["area"] == "Friction"}
    assert keys == {
        "friction.sessions.slow",
        "friction.sessions.unknown",
        "friction.sessions.hook",
        "friction.sessions.cut-off",
        "friction.sessions.agents",
        "friction.sessions.wait",
    }
    text = section(sb.scan(), "## Friction")
    for fact in (
        "file read 7 min 0 s",
        "file read 2 times",
        "1 hook block",
        "1 stopped",
        "1 without a result",
        "3 calls",
        "20 s",
    ):
        assert fact in text


def test_no_transcript_text_reaches_either_report_or_any_record(sb):
    planted = [{"type": "text", "text": SECRET}]
    transcript(
        sb,
        message(NOW, "user", *planted),
        message(NOW, "assistant", *planted),
        *call("Bash", 60, command=f": > {SECRET}"),
        *call("Write", 30, file_path=SECRET, content=SECRET),
        *call(SECRET, 600, error=planted),
        *call(SECRET, 610, error=planted),
        message(NOW, "assistant", use(SECRET, "Agent", prompt=SECRET)),
        SECRET,
        name=f"{SECRET}.jsonl",
    )
    raw = sb.garden("scan", "--json")
    data = json.loads(raw.stdout)
    assert data["friction"]["sessions"]["repeated_errors"] == [
        {"tool": "other", "count": 2}
    ]
    assert not (sb.root / "docs").exists()
    record = sb.garden("record", "--scan", data["scan"], "--picked", "G1")
    assert record.returncode == 0
    files = [p for p in (sb.root / "docs/garden").rglob("*") if p.is_file()]
    assert {p.suffix for p in files} == {".md", ".json"}
    for output in (raw, record, sb.garden("scan")):
        assert SECRET not in output.stdout + output.stderr
    for path in files:
        text = path.read_text()
        assert SECRET not in path.name + text
        assert "friction.sessions" in text or "10 min" in text
    assert not (sb.root / SECRET).exists()


def test_missing_unreadable_and_broken_history_are_notes_and_scan_continues(sb):
    assert "no session transcripts" in sb.scan()
    transcript(sb, DEEP_JSON, "bad json", "[]", *call("Read", 11))
    bad = transcript(sb, name="unreadable.jsonl")
    bad.unlink()
    bad.symlink_to(transcript(sb, *call("Read", 700), root=sb.tmp / "unrelated"))
    text = section(sb.scan(), "## Friction")
    assert "1 unreadable" in text
    assert "3 broken lines" in text
    assert "file read 11 s" in text
    assert "11 min" not in text


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read files without permissions")
def test_file_permission_failure_is_a_note(sb):
    transcript(sb, *call("Read", 100)).chmod(0)
    assert "1 unreadable" in sb.scan()


def test_oversized_and_invalid_lines_do_not_hide_later_calls(sb):
    path = transcript(sb, *call("Bash", 20))
    with path.open("ab") as stream:
        stream.write(b"\xff\n" + b"x" * (2 * 1024 * 1024) + b"\n")
        for event in call("Read", 50):
            stream.write(json.dumps(event).encode() + b"\n")
    text = section(sb.scan(), "## Friction")
    assert "1 oversized line" in text and "1 broken line" in text
    assert "file read 50 s" in text and "shell 20 s" in text


def test_agent_status_empty_results_and_hook_denials_are_distinct(sb):
    start, stop = call("Agent", 12)
    stop["toolUseResult"] = {"status": "stopped"}
    empty = message(NOW, "user", dict(result(1), content=[]))
    transcript(
        sb,
        start,
        stop,
        start,
        empty,
        *call("Bash", 5, error="Permission denied by hook"),
        *call("Bash", 5, error="Permission denied"),
        *call("Bash", 5, error="File not found"),
    )
    s = sb.scan_json()["friction"]["sessions"]
    assert s["stopped_agents"] == s["missing_results"] == s["hook_blocks"] == 1
    assert not s["repeated_errors"]


def test_agent_outcomes_in_tool_metadata_and_error_results(sb):
    start, reply = call("Agent", 4)
    stop, stopped = call("TaskStop", 1)
    transcript(
        sb,
        start,
        dict(reply, toolUseResult={"interrupted": True}),
        start,
        dict(reply, toolUseResult={"status": "completed", "content": []}),
        start,
        dict(reply, toolUseResult={"status": "async_launched", "content": []}),
        *call("Task", 2, error="Agent returned no result"),
        stop,
        dict(stopped, toolUseResult={"task_type": "local_agent"}),
        stop,
        dict(stopped, toolUseResult={"task_type": "local_bash"}),
    )
    s = sb.scan_json()["friction"]["sessions"]
    assert s["stopped_agents"] == 2
    assert s["missing_results"] == 2


def test_a_damaged_line_may_hold_the_missing_agent_result(sb):
    transcript(sb, message(NOW, "assistant", use(2, "Agent")), "{", *call("Read", 8))
    s = sb.scan_json()["friction"]["sessions"]
    assert s["notes"] == ["1 broken line"]
    assert s["missing_results"] == 0
    assert s["slowest"] == [{"tool": "file read", "seconds": 8}]


def test_opt_out_covers_both_scan_and_record(sb):
    transcript(sb, "broken", *call("Read", 600))
    sb.env["PIPELINEKIT_GARDEN_SESSIONS"] = "0"
    assert "session history disabled" in sb.scan()
    assert sb.garden("record").returncode == 0
    report = next((sb.root / "docs/garden").glob("*.md")).read_text()
    assert "session history disabled" in report
    assert "broken line" not in report and "10 min" not in report
    assert "PIPELINEKIT_GARDEN_SESSIONS=0" in (GARDEN / "SKILL.md").read_text()


@pytest.fixture
def history(sb, monkeypatch):
    monkeypatch.syspath_prepend(str(GARDEN))
    monkeypatch.setenv("HOME", sb.env["HOME"])
    monkeypatch.delenv("PIPELINEKIT_GARDEN_SESSIONS", raising=False)
    import garden_sessions
    from garden_common import Project

    return garden_sessions, Project(sb.root)


def test_scan_stops_mid_file_at_the_deadline_and_reports_omissions(
    sb, history, monkeypatch
):
    sessions, project = history
    start = message(NOW, "assistant", use(1, "Agent"))
    transcript(sb, *call("Read", 20), start, *["{}"] * 1000)
    ticks = iter(range(100))
    monkeypatch.setattr(sessions, "monotonic", lambda: next(ticks) / 10)
    s = sessions.scan_sessions(project, NOW)
    assert any("left out" in note for note in s["notes"])
    assert s["slowest"]
    assert s["missing_results"] == 0


def test_byte_limit_does_not_count_an_agent_cut_off_before_its_result(
    sb, history, monkeypatch
):
    sessions, project = history
    start, reply = call("Agent", 5)
    path = transcript(sb, *call("Read", 10), start, reply)
    monkeypatch.setattr(sessions, "MAX_BYTES", path.stat().st_size - 10)
    s = sessions.scan_sessions(project, NOW)
    assert any("left out" in note for note in s["notes"])
    assert s["slowest"] == [{"tool": "file read", "seconds": 10}]
    assert s["missing_results"] == 0


@pytest.mark.parametrize("cap", ["MAX_ENTRIES", "MAX_FILES"])
def test_large_directory_keeps_a_partial_sample(sb, history, monkeypatch, cap):
    sessions, project = history
    for i in range(6):
        transcript(sb, *call("Read", 10), name=f"{i}.jsonl")
    monkeypatch.setattr(sessions, cap, 2)
    s = sessions.scan_sessions(project, NOW)
    assert any("left out" in note for note in s["notes"])
    assert s["files"] == 2


def test_malformed_events_are_not_silently_discarded(sb):
    transcript(
        sb,
        {"type": "progress"},
        {"a": 1},
        message(NOW, "assistant", use(1, "Agent")),
        message(NOW, "user", dict(result(1), tool_use_id=None)),
        *call("Read", 8),
    )
    s = sb.scan_json()["friction"]["sessions"]
    assert s["notes"] == ["2 broken lines"]
    assert s["missing_results"] == 0
    assert s["slowest"] == [{"tool": "file read", "seconds": 8}]


def test_empty_agent_text_is_no_result(sb):
    start, reply = call("Agent", 4)
    transcript(
        sb,
        start,
        dict(reply, toolUseResult={"content": [{"type": "text", "text": " "}]}),
        start,
        message(NOW, "user", dict(result(1), content="  ")),
    )
    assert sb.scan_json()["friction"]["sessions"]["missing_results"] == 2


def test_wait_commands_have_to_be_command_words(sb):
    transcript(
        sb,
        *call("Bash", 20, command="echo do sleep"),
        *call("Bash", 30, command="wait-for-it db"),
        *call("Bash", 4, command="while true; do sleep 4; done"),
        *call("Bash", 5, command="/bin/sleep 5"),
    )
    s = sb.scan_json()["friction"]["sessions"]
    assert (s["wait_calls"], s["wait_seconds"]) == (2, 9)


def test_one_broken_line_can_contain_multiple_bad_blocks_and_a_valid_call(sb):
    transcript(
        sb,
        message(NOW, "assistant", use(1, ""), use(2, ""), {}, use(3, "Read")),
        message(NOW, "user", result(3)),
        {"type": "progress"},
    )
    s = sb.scan_json()["friction"]["sessions"]
    assert s["notes"] == ["1 broken line"]
    assert s["slowest"] == [{"tool": "file read", "seconds": 0}]


def test_an_image_result_is_not_empty(sb):
    start, reply = call("Agent", 4)
    transcript(sb, start, dict(reply, toolUseResult={"content": [{"type": "image"}]}))
    assert sb.scan_json()["friction"]["sessions"]["missing_results"] == 0


def test_missing_message_content_is_broken(sb):
    transcript(sb, {"timestamp": NOW.isoformat(), "type": "user", "message": {}})
    assert sb.scan_json()["friction"]["sessions"]["notes"] == ["1 broken line"]


# First match wins, even if a lower priority message appears first in the text.
EXAMPLES = {
    "hook": "Refused by policy [guard.pause]\nNext: wait for a notification",
    "permission": "This command requires approval",
    "cut-off": "[Tool call interrupted: the session ended "
    "before this call's result was recorded]",
    "check": "Exit code 1\n=== 2 failed, 8 passed in 1.4s ===",
    "program": "Exit code 127\nbash: mistberry: command not found",
    "shell": "bash: syntax error near unexpected token 'olive'",
    "large": "File content exceeds maximum allowed tokens (32000)",
    "unread": "File has not been read yet. Read it before editing.",
    "edit": "String to replace not found in file: plum.txt",
    "timeout": "Command timed out after 5s",
    "network": "GraphQL: API rate limit exceeded",
    "git": "fatal: not a git repository",
    "path": "pear.txt: No such file or directory",
    "access": "Permission denied",
    "input": "InputValidationError: invalid parameter",
    "unknown": "unusual outcome",
}


def test_failure_order_and_overlaps(history):
    from garden_causes import classify

    for index, (cause, text) in enumerate(EXAMPLES.items()):
        assert classify(text) == cause
        for other in list(EXAMPLES.values())[index + 1 :]:
            assert classify(other + "\n" + text) == cause, (cause, other)


@pytest.mark.parametrize(
    ("cause", "text"),
    [
        ("hook", "<tool_use_error>Blocked: sleep 37 is too long"),
        ("permission", "The user doesn't want to proceed with this tool use"),
        ("program", "mint is not recognized as the name of a cmdlet"),
        ("shell", "ParserError: unexpected token pepper"),
        ("edit", "Found 2 matches of the string to replace"),
        ("unread", "File has been modified since read"),
        ("cut-off", "Tool call cancelled by user"),
        ("check", "Found 3 errors.\n2 fixable with the --fix option."),
        ("check", "FAILED tests/test_apple.py::test_green - File not found"),
        ("path", ".github/workflows/fruit.yml: No such file or directory"),
        ("path", "cat: tests/test_timeout.py: No such file or directory"),
        ("path", "ls: cannot access 'github': No such file or directory"),
        ("timeout", "TimeoutError: the page did not load"),
        ("timeout", "Error: connect timeout"),
        ("network", "error connecting to api.github.com"),
        ("network", "unable to access 'https://github.com/a/b/': error: 403"),
        ("network", "GitHub: try again later"),
        ("cut-off", "Exit code 137\nThis command was cut off: it was killed"),
        ("cut-off", "Cancelled"),
        ("permission", "Permission to use Bash has been denied by the user"),
        ("unknown", ""),
    ],
)
def test_failure_variants(history, cause, text):
    from garden_causes import classify

    assert classify(text) == cause


def test_private_causes_and_session_totals(sb):
    events = []
    for text in EXAMPLES.values():
        events.extend(call(SECRET, 1, command=SECRET, error=text + " " + SECRET))
    transcript(
        sb, *events, *call("Bash", 1, error="command not found"), *call("Read", 1)
    )
    transcript(sb, *call("Bash", 1, error="command not found"), name="two.jsonl")
    data = sb.scan_json()
    s = data["friction"]["sessions"]
    assert (s["calls"], s["failed"]) == (19, 18)
    assert set(s["causes"]) == set(EXAMPLES)
    assert sum(c["count"] for c in s["causes"].values()) == 18
    assert s["causes"]["program"] == {
        "count": 3,
        "tool": "shell",
        "sessions": 2,
        "per_1000": 157.89,
    }
    assert "18 of 19 tool calls failed (94.7%)" in sb.scan()
    assert sb.garden("record").returncode == 0
    for report in [
        json.dumps(data),
        sb.scan(),
        *(p.read_text() for p in (sb.root / "docs/garden").iterdir()),
    ]:
        assert (
            SECRET not in report
            and "mistberry" not in report
            and "pear.txt" not in report
        )


def test_rank_only_major_causes_and_never_checks(sb):
    events = []
    for cause in ["check"] * 17 + ["program"] * 2 + ["hook"]:
        events.extend(call("Bash", 1, error=EXAMPLES[cause]))
    transcript(sb, *events)
    data = sb.scan_json()
    findings = [f for f in data["findings"] if f["area"] == "Friction"]
    assert [f["key"] for f in findings] == ["friction.sessions.program"]
    assert "Install" in findings[0]["change"]
    assert data["friction"]["sessions"]["causes"]["check"]["count"] == 17


def test_compare_rates_including_new_and_resolved_causes(sb):
    def write(causes):
        events = []
        for cause in causes:
            events.extend(call("Read", 1, error=EXAMPLES.get(cause)))
        transcript(sb, *events)

    write(["path", "program", "git", None])
    assert sb.garden("record").returncode == 0
    write(["path", "program", "program", "access", None, None, None, None])
    causes = sb.scan_json()["friction"]["sessions"]["causes"]
    assert {k: v["trend"] for k, v in causes.items()} == {
        "path": "down",
        "program": "unchanged",
        "git": "down",
        "access": "up",
    }
    assert "125 per 1,000 calls (down from 250)" in sb.scan()
    sb.env["PIPELINEKIT_GARDEN_SESSIONS"] = "0"
    assert not sb.scan_json()["friction"]["sessions"]["causes"]


def test_check_command_and_shared_subagent_session(sb):
    for name in ("chat.jsonl", "chat/subagents/agent-1.jsonl"):
        transcript(
            sb,
            *(
                dict(event, sessionId=SECRET)
                for event in call(
                    "Bash", 1, command="python3 -m pytest -q", error="Exit code 1"
                )
            ),
            name=name,
        )
    data = sb.scan_json()
    assert data["friction"]["sessions"]["causes"]["check"]["sessions"] == 1
    assert not [f for f in data["findings"] if f["area"] == "Friction"]


def test_long_numeric_diagnostic_stays_cheap(history):
    from time import process_time

    from garden_causes import classify

    start = process_time()
    assert classify("1" * 100000) == "unknown"
    assert process_time() - start < 0.03


def test_skill_and_docs_follow_failure_order(history):
    from garden_causes import RULES

    for path in (GARDEN / "SKILL.md", GARDEN.parents[2] / "docs-source/skills.md"):
        text = path.read_text(encoding="utf-8")
        for title, change, _ in RULES.values():
            row = f"| {title} | {change or 'Count only. The check did its job.'} |"
            assert row in text
            text = text.split(row, 1)[1]
