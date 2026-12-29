"""fresh-session.py on a session whose compactions leave no room, and the
reader in transcript.py behind it. Every transcript here is made up."""

import json
import re
import shutil
import sys
import time
from pathlib import Path

import pytest
from test_fresh_session import (
    append,
    background,
    call,
    prompt,
    result,
    run,
    transcript,
)

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS))
import transcript as reader  # noqa: E402

FAR = 60.0  # seconds a reader call gets in these tests


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "claude" / "hooks"
    root.mkdir(parents=True)
    for name in ("fresh-session.py", "kitlog.py", "transcript.py"):
        shutil.copy(HOOKS / name, root / name)
    return root


def boundary(pre=167_000, at="2026-01-05T10:00:00.000Z", **changes):
    entry = {
        "type": "system",
        "subtype": "compact_boundary",
        "timestamp": at,
        "compactMetadata": {
            "trigger": "auto",
            "preTokens": pre,
            "postTokens": 9_000,
            "durationMs": 60_000,
        },
    }
    entry.update(changes)
    return {k: v for k, v in entry.items() if v is not None}


def summary(size=100):
    return dict(prompt("c1", "s" * size), isCompactSummary=True)


def attached(kind, **fields):
    return {"type": "attachment", "attachment": {"type": kind, **fields}}


def compacted(restart, pre=167_000, at="2026-01-05T10:00:00.000Z"):
    return [boundary(pre, at), summary(), call(restart)]


def read(path, want=5):
    return reader.compactions(str(path), want, time.monotonic() + FAR)


# ---------------------------------------------------------------- the line


def test_a_restart_above_three_quarters_gets_the_line(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), *compacted(164_000))
    out = run(home, path)
    assert out["systemMessage"] == (
        "pipelinekit: this session restarted at 164k tokens after a compaction "
        "and compacts at 167k; a fresh session would have more room."
    )
    assert out["decision"] == "block" and out["systemMessage"] in out["reason"]


def test_the_line_comes_below_the_limit_of_the_other_rule(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), *compacted(80_000, pre=100_000))
    line = run(home, path)["systemMessage"]
    assert "restarted at 80k" in line and "compacts at 100k" in line


@pytest.mark.parametrize(("restart", "shown"), [(75_000, False), (75_001, True)])
def test_the_share_is_above_not_at_three_quarters(home, tmp_path, restart, shown):
    path = transcript(tmp_path, prompt("p1"), *compacted(restart, pre=100_000))
    assert (run(home, path) is not None) is shown


@pytest.mark.parametrize(
    ("second", "shown"),
    [("2026-01-05T10:30:00.000Z", True), ("2026-01-05T10:30:01.000Z", False)],
)
def test_a_second_compaction_within_30_minutes(home, tmp_path, second, shown):
    path = transcript(
        tmp_path,
        prompt("p1"),
        *compacted(40_000),
        *compacted(50_000, at=second),
    )
    out = run(home, path)
    assert (out is not None) is shown
    if shown:
        assert out["systemMessage"] == (
            "pipelinekit: this session compacted twice within 30 minutes, restarted "
            "at 50k tokens and compacts at 167k; a fresh session would have more room."
        )


def test_the_line_comes_while_background_work_runs(home, tmp_path):
    path = transcript(
        tmp_path,
        prompt("p1"),
        call(20_000, background("t1")),
        result("t1"),
        *compacted(164_000),
    )
    assert run(home, path)["decision"] == "block"
    # The other rule stays silent then, also with the context over its limit.
    append(path, prompt("p2"), call(20_000), call(150_000))
    assert run(home, path) is None


def test_claude_asks_once_in_a_session(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), *compacted(164_000))
    assert run(home, path)["decision"] == "block"
    assert run(home, path) is None  # the same compaction
    append(path, prompt("p2"), *compacted(165_000, at="2026-01-05T12:00:00.000Z"))
    out = run(home, path)
    assert "restarted at 165k" in out["systemMessage"]
    assert out["systemMessage"].endswith("hand-off to move to a fresh session.")
    assert "decision" not in out
    # Neither does the other rule ask after a later compaction.
    append(path, *compacted(40_000, at="2026-01-05T16:00:00.000Z"), prompt("p3"))
    append(path, call(120_000))
    out = run(home, path)
    assert "each call re-sends 120k" in out["systemMessage"]
    assert "decision" not in out


def test_an_earlier_offer_does_not_keep_the_line_away(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), call(150_000))
    assert "each call re-sends" in run(home, path)["systemMessage"]
    append(path, *compacted(160_000))
    out = run(home, path)
    assert "restarted at 160k" in out["systemMessage"]
    assert out["decision"] == "block"


def test_not_in_sdk_runs_or_while_a_stop_hook_keeps_claude_going(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), *compacted(164_000))
    assert run(home, path, stop_hook_active=True) is None
    append(path, call(164_000, entrypoint="sdk-cli"))
    assert run(home, path) is None


# ---------------------------------------------------------------- the hand-off


def test_the_offer_says_what_the_note_holds(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), *compacted(164_000))
    reason = run(home, path)["reason"]
    ask = reason.index("ask the user")
    assert ask < reason.index("Only when the user accepts") < reason.index("docs/")
    assert "declines" in reason and "do not ask again in this session" in reason
    for part in (
        "under 12,000 characters",
        "the state of the work",
        "the open pull requests",
        "every running job",
        "its id or link, what it does and what to do with its result",
        "a timer, a watch, a background command",
        "end with this session",
        "decisions and rules still in force",
        "the next step",
    ):
        assert part in reason, part
    assert str(path) in reason  # where the history stays


def test_the_other_offer_asks_for_the_same_note(home, tmp_path):
    path = transcript(tmp_path, prompt("p1"), call(20_000), call(150_000))
    reason = run(home, path)["reason"]
    assert "under 12,000 characters" in reason and str(path) in reason


# ---------------------------------------------------------------- silence


@pytest.mark.parametrize(
    "rows",
    [
        [boundary(compactMetadata=None), summary(), call(90_000)],
        [boundary(compactMetadata={"trigger": "auto"}), summary(), call(90_000)],
        [boundary(compactMetadata=["x"]), summary(), call(90_000)],
        [boundary(pre="167000"), summary(), call(90_000)],
        [boundary(pre=True), summary(), call(90_000)],
        [boundary(pre=0), summary(), call(90_000)],
        [boundary(), summary()],
        [boundary(), {"type": "assistant", "message": {"usage": None}}],
        [dict(boundary(), subtype="microcompact_boundary"), call(90_000)],
        [dict(boundary(), isSidechain=True), call(90_000)],
        [prompt("p2", json.dumps(boundary(90_000))), call(90_000)],
    ],
)
def test_a_missing_field_shows_nothing(home, tmp_path, rows):
    path = transcript(tmp_path, prompt("p1"), call(20_000), *rows)
    assert run(home, path) is None


def test_a_missing_time_leaves_only_the_30_minute_rule_out(home, tmp_path):
    rows = [boundary(at=None), summary(), call(40_000)] * 2
    path = transcript(tmp_path, prompt("p1"), *rows)
    assert run(home, path) is None
    append(path, boundary(at=None), summary(), call(164_000))
    assert run(home, path) is not None


def test_a_transcript_over_the_size_limit_stays_silent(home, tmp_path):
    rows = [prompt("p1"), call(20_000), *compacted(164_000)]
    path = tmp_path / "long.jsonl"
    with path.open("wb") as fh:  # sparse: takes no room on the disk
        fh.seek(reader.MAX_TRANSCRIPT)
        fh.write(b"\n")
        fh.write("".join(json.dumps(r) + "\n" for r in rows).encode())
    assert run(home, path) is None
    assert run(home, transcript(tmp_path, *rows)) is not None


def test_out_of_time_shows_nothing(tmp_path):
    path = transcript(tmp_path, *compacted(164_000))
    assert reader.compactions(str(path), 5, time.monotonic() - 1) == []


def test_a_missing_reader_ends_the_turn_as_usual(home, tmp_path):
    (home / "transcript.py").unlink()
    path = transcript(tmp_path, prompt("p1"), *compacted(164_000))
    assert run(home, path) is None
    log = (home.parent.parent / "state" / "events.jsonl").read_text()
    assert "fresh-session.failed" in log


# ---------------------------------------------------------------- the reader


def test_the_restart_is_the_first_main_call_with_usage(tmp_path):
    side = dict(call(150_000), isSidechain=True)
    empty = {"type": "assistant", "message": {"usage": {"input_tokens": 0}}}
    path = transcript(
        tmp_path, boundary(), summary(), side, empty, call(107_000), call(120_000)
    )
    (found,) = read(path)
    assert (found["restart"], found["pre"]) == (107_000, 167_000)


def test_a_compaction_without_a_call_does_not_take_the_next_ones(tmp_path):
    path = transcript(
        tmp_path, boundary(150_000), summary(), *compacted(90_000, pre=160_000)
    )
    first, second = read(path)
    assert first["restart"] == 0 and second["restart"] == 90_000


def test_the_last_compactions_in_order_from_a_long_transcript(tmp_path, monkeypatch):
    # Chunks far smaller than a row: every row and marker crosses an edge.
    monkeypatch.setattr(reader, "CHUNK", 37)
    rows = []
    for n in range(7):
        rows += [prompt(f"p{n}", "x" * 500), *compacted(100_000 + n)]
    path = transcript(tmp_path, *rows)
    assert [f["restart"] for f in read(path)] == [100_000 + n for n in range(2, 7)]
    assert [f["restart"] for f in read(path, 2)] == [100_005, 100_006]


def test_a_huge_line_and_a_cut_last_line_are_skipped(tmp_path):
    path = transcript(tmp_path, *compacted(90_000))
    with path.open("a") as fh:
        fh.write('{"x":"' + "a" * (reader.LINE_CAP + 10) + ' compact_boundary"}\n')
        fh.write(json.dumps(boundary())[:40])
    assert [f["restart"] for f in read(path)] == [90_000]


def test_the_parts_put_back_in_characters(tmp_path):
    path = transcript(
        tmp_path,
        boundary(),
        summary(1_000),
        attached("invoked_skills", skills=[{"content": "a" * 70}, {"content": "b"}]),
        attached("skill_listing", content="c" * 9),
        attached("deferred_tools_delta", addedLines=["d" * 5, "e" * 6]),
        attached("mcp_instructions_delta", addedBlocks=["f" * 300]),
        attached("agent_listing_delta", addedLines=["g" * 40]),
        call(90_000),
        attached("skill_listing", content="h" * 5_000),
    )
    (found,) = read(path)
    assert found["parts"] == {
        "summary": 1_000,
        "skills": 80,
        "tool definitions": 11,
        "server instructions": 300,
        "agent list": 40,
    }


def test_unknown_or_odd_parts_are_left_out(tmp_path):
    path = transcript(
        tmp_path,
        boundary(),
        dict(summary(), message={"content": 5}),
        attached("something_new", content="x" * 50),
        attached("invoked_skills", skills=7),
        attached("invoked_skills", skills=[{"text": "z"}, 4]),
        attached("deferred_tools_delta"),
        attached(["odd"]),
        {"type": "attachment", "attachment": "text"},
        call(90_000),
    )
    (found,) = read(path)
    assert found["parts"] == {} and found["restart"] == 90_000


def test_a_summary_in_blocks_counts_its_text(tmp_path):
    blocks = [{"type": "text", "text": "abc"}, {"type": "image"}]
    row = {"type": "user", "isCompactSummary": True, "message": {"content": blocks}}
    (found,) = read(transcript(tmp_path, boundary(), row, call(90_000)))
    assert found["parts"] == {"summary": 3}


def test_the_template_says_what_a_summary_keeps():
    text = (HOOKS.parent / "CLAUDE.md.template").read_text()
    part = re.split(r"^## ", text, flags=re.M)
    (rule,) = [p for p in part if p.startswith("Compact Instructions\n")]
    for words in (
        "under 12,000 characters",
        "the state",
        "open pull requests",
        "running jobs",
        "decisions and rules still in force",
        "the next step",
        "Leave out finished work and results that can be read again",
    ):
        assert words in rule, words
