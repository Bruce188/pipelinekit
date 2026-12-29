"""fresh-session.py on a session whose compactions leave no room, and the
reader in transcript.py behind it. Every transcript here is made up."""

import json
import re
import runpy
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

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
    [
        ("2026-01-05T10:30:00.000Z", True),
        ("2026-01-05T10:30:01.000Z", False),
        ("2026-01-05T10:31:00.000Z", False),
    ],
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
    assert "decision" not in out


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
    path = transcript(
        tmp_path, boundary(), summary(), side, call(107_000), call(120_000)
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
        fh.write(json.dumps(call(80_000))[:40])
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


@pytest.mark.parametrize(
    "first", [compacted(160_000), compacted(40_000) + compacted(50_000)]
)
def test_roomier_restarts_supersede_the_warning(home, tmp_path, first):
    path = transcript(
        tmp_path,
        prompt("p"),
        *first,
        *compacted(30_000, at=None),
        *compacted(20_000, at=None),
    )
    assert run(home, path) is None


@pytest.mark.parametrize("damage", [None, "{", "[]", '{"tokens":1,"full":false}'])
def test_lost_state_never_repeats_the_question(home, tmp_path, damage):
    path = transcript(tmp_path, *compacted(160_000))
    assert run(home, path)["decision"] == "block"
    state = tmp_path / "state/fresh-session/s1.json"
    if damage is None:
        state.unlink()
    else:
        state.write_text(damage)
    append(path, prompt("no"), *compacted(155_000))
    assert "decision" not in run(home, path)


def test_failed_write_stays_quiet(home, tmp_path):
    path = transcript(tmp_path, *compacted(160_000))
    (tmp_path / "state/fresh-session/s1.json").mkdir(parents=True)
    for _ in range(2):
        assert run(home, path) is None


BAD = [None, "3", -1, True, 10**400, [{}], {"nested": 2}, 1.5]


@pytest.mark.parametrize(
    "key", ["input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"]
)
@pytest.mark.parametrize("bad", BAD)
def test_invalid_usage_never_gives_a_partial_total(key, bad):
    row = call(150_000)
    row["message"]["usage"][key] = bad
    assert reader.context_of(row) == 0


def test_missing_base_count_and_optional_cache_counts():
    row = call(150_000)
    del row["message"]["usage"]["input_tokens"]
    assert reader.context_of(row) == 0
    row["message"]["usage"] = {"input_tokens": 500}
    assert reader.context_of(row) == 500


def test_bad_blocks_and_cut_rows_do_not_stop_the_hook(home, tmp_path):
    path = transcript(
        tmp_path,
        None,
        [],
        2,
        {"type": "user", "message": {"content": [{"type": []}]}},
        prompt("p"),
        call(150_000),
    )
    with path.open("a") as fh:
        fh.write('{"type":')
    assert "150k" in run(home, path)["systemMessage"]


def test_state_cannot_supply_arguments_to_remember(home, tmp_path):
    path = transcript(tmp_path, *compacted(160_000))
    state = tmp_path / "state/fresh-session/s1.json"
    state.parent.mkdir(parents=True)
    state.write_text('{"tokens": 1, "path": [], "full": false}')
    assert run(home, path)["decision"] == "block"


def test_damaged_first_call_is_not_replaced_by_a_later_call(tmp_path):
    damaged = call(150_000)
    damaged["message"]["usage"]["input_tokens"] = None
    path = transcript(tmp_path, boundary(), damaged, call(180_000))
    assert read(path)[0]["restart"] == 0


def test_nested_summary_and_invalid_attachment_are_ignored(tmp_path):
    row = dict(summary(), message={"content": [{"text": {"content": "oops"}}]})
    path = transcript(
        tmp_path,
        boundary(),
        row,
        dict(attached("skill_listing", content="bad"), type=None),
        call(90_000),
    )
    assert read(path)[0]["parts"] == {}


def test_snapshot_strings_and_deferred_names_in_either_order(tmp_path):
    snapshot = attached("prompt_snapshot", tools=["Read", "Write"])
    delta = attached("deferred_tools_delta", addedLines=["Read", "Bash"])
    for rows in [(snapshot, delta), (delta, snapshot)]:
        path = transcript(tmp_path, boundary(), *rows, call(90_000))
        assert read(path)[0]["parts"] == {"tool definitions": 13}


@pytest.mark.parametrize("first", [True, False])
def test_bad_calls_never_borrow_a_neighbours_size(home, tmp_path, first):
    damaged = call(150_000)
    damaged["message"]["usage"]["input_tokens"] = False
    rows = [damaged, call(160_000)]
    path = transcript(tmp_path, prompt("p"), *(rows if first else rows[::-1]))
    assert run(home, path) is None


def test_bad_dates_and_counts_do_not_create_restart_figures(tmp_path):
    for bad in BAD:
        row = boundary(pre=bad, at=bad)
        path = transcript(tmp_path, row, call(160_000))
        (found,) = read(path)
        assert not found["pre"] and found["at"] is None
        for key in ["message", "usage"]:
            row = call(160_000)
            target = row if key == "message" else row["message"]
            target[key] = bad
            assert reader.context_of(row) == 0
            del target[key]
            assert reader.context_of(row) == 0


@pytest.mark.parametrize("bad", BAD)
def test_bad_state_fields_cannot_hide_a_first_warning(home, tmp_path, bad):
    state = tmp_path / "state/fresh-session/s1.json"
    state.parent.mkdir(parents=True)
    state.write_text(
        json.dumps(dict.fromkeys(["tokens", "prompt", "full", "compactions"], bad))
    )
    path = transcript(tmp_path, *compacted(160_000))
    assert run(home, path)["decision"] == "block"


def test_tool_listing_with_descriptions_and_repeated_snapshot(tmp_path):
    tools = [{"name": "Read", "description": "abc"}]
    path = transcript(
        tmp_path,
        boundary(),
        attached("prompt_snapshot", tools=tools),
        attached("deferred_tools_delta", addedLines=["Read: abc", "Write"]),
        attached("prompt_snapshot", tools=tools),
        call(90_000),
    )
    assert read(path)[0]["parts"] == {"tool definitions": 8}


def test_malformed_flags_and_part_fields_are_not_counts(tmp_path):
    for bad in BAD:
        rows = [
            attached("invoked_skills", skills=bad),
            attached("deferred_tools_delta", addedLines=bad),
            attached("mcp_instructions_delta", addedBlocks=bad),
            attached("prompt_snapshot", tools=bad),
        ]
        path = transcript(tmp_path, boundary(), *rows, call(150_000))
        assert not read(path)[0]["parts"]


def test_unfinished_compaction_does_not_report_the_old_context(home, tmp_path):
    path = transcript(tmp_path, prompt("p"), call(160_000), boundary(), summary())
    assert run(home, path) is None


def test_invalid_fields_never_invent_sizes(tmp_path):
    rows = [
        boundary(),
        summary(8),
        attached("invoked_skills", skills=[{"content": "abc"}]),
        attached("skill_listing", content="abc"),
        attached("prompt_snapshot", tools=[{"name": "Read", "description": "abcdef"}]),
        attached("deferred_tools_delta", addedLines=["Read", "Write"]),
        attached("mcp_instructions_delta", addedBlocks=["abc"]),
        attached("agent_listing_delta", addedLines=["abc"]),
        call(150_000),
    ]
    for row in rows:
        for record in [
            row,
            row.get("attachment", {}),
            row.get("message", {}),
            row.get("compactMetadata", {}),
            row.get("message", {}).get("usage", {}),
        ]:
            for key, original in list(record.items()):
                for bad in [*BAD, False, 10**4000, ...]:
                    if bad is ...:
                        del record[key]
                    else:
                        record[key] = bad
                    found = read(transcript(tmp_path, *rows))
                    for one in found:
                        assert one["pre"] in (0, 167_000)
                        assert one["restart"] in (0, 150_000)
                        assert all(0 < count <= 11 for count in one["parts"].values())
                record[key] = original


@pytest.mark.parametrize("damage", ["oversized", "cut", "invalid"])
def test_unreadable_first_call_ends_the_search(home, tmp_path, damage):
    path = transcript(tmp_path, boundary(), summary())
    raw = json.dumps(call(80_000))
    if damage == "oversized":
        raw = json.dumps(dict(call(80_000), padding="x" * reader.LINE_CAP))
    elif damage == "cut":
        raw = raw[:40]
    else:
        raw = "{broken}"
    with path.open("a") as fh:
        fh.write(raw + "\n")
    append(path, call(160_000))
    assert read(path)[0]["restart"] == 0
    assert not read(path)[0]["parts"]
    assert "restarted" not in (run(home, path) or {}).get("systemMessage", "")


def test_unfinished_restart_suppresses_older_warning(home, tmp_path):
    path = transcript(tmp_path, *compacted(160_000), boundary(), summary())
    assert run(home, path) is None


def context_report(tmp_path, *rows):
    folder = tmp_path / "projects/project"
    folder.mkdir(parents=True)
    transcript(folder, boundary(), *rows, call(80_000))
    return kit_lines(tmp_path)[-1]


def kit_lines(tmp_path):
    kit = HOOKS.parent / "skills/kit"
    sys.path.insert(0, str(kit))
    try:
        import check_context
    finally:
        sys.path.pop(0)
    lines = []
    report = SimpleNamespace(
        home=str(tmp_path),
        path=lambda name: str(HOOKS.parent / name),
        add=lambda section, level, text: lines.append(text),
    )
    check_context.check(report, ["project"])
    return lines


def test_cr_between_tokens(home, tmp_path):
    folder = tmp_path / "projects/project"
    folder.mkdir(parents=True)
    path = transcript(folder, *compacted(90000, pre=100000))
    raw = path.read_bytes().replace(b'"usage":', b'"usage":\r')
    path.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert "90%" in kit_lines(tmp_path)[0]
    assert "restarted at 90k" in run(home, path)["systemMessage"]
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    assert hook["last_call"](raw, len(raw))[0] == 90000


@pytest.mark.parametrize("field", ["schema", "input_schema", "inputSchema"])
@pytest.mark.parametrize("snapshot", [True, False])
def test_schema_counts_once_from_either_source(tmp_path, field, snapshot):
    schema = {"type": "object", "description": "é" * 3000}
    tool = {"name": "Read", "description": "x" * 1500}
    full = {**tool, field: schema}
    rows = [
        attached("prompt_snapshot", tools=[full if snapshot else tool]),
        attached("deferred_tools_delta", addedLines=[tool if snapshot else full]),
    ]
    total = 1500 + len(json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    line = context_report(tmp_path, *rows)
    assert f"tool definitions {total:,}" in line
    assert "descriptions only" not in line and "é" not in line


def test_descriptions_only_are_labelled(tmp_path):
    tool = {"name": "Read", "description": "x" * 1500}
    line = context_report(tmp_path, attached("prompt_snapshot", tools=[tool]))
    assert "tool definitions 1,500 (descriptions only)" in line


def test_docs_describe_tool_sources_and_failed_writes():
    docs = HOOKS.parents[1] / "docs-source"
    context = (docs / "self-check.md").read_text()
    assert "prompt snapshots" in context and "input schemas" in context
    assert "cannot save its state, it stays silent" in (docs / "hooks.md").read_text()


def test_mixed_tool_coverage_distinguishes_bare_names(tmp_path):
    tools = [{"name": "Read", "description": "abc"}, "Write"]
    line = context_report(tmp_path, attached("prompt_snapshot", tools=tools))
    assert "tool definitions 8 (descriptions and names only)" in line


@pytest.mark.parametrize(
    "row",
    [
        {"type": "assistant"},
        {"type": "assistant", "message": {"usage": {"input_tokens": 0}}},
        dict(call(2000), isSidechain="false"),
        result("missing"),
        {"type": ""},
    ],
)
def test_first_call_cannot_be_replaced(home, tmp_path, row):
    path = transcript(tmp_path, boundary(100_000), summary(), row, call(80_000))
    assert not read(path)[0]["restart"]
    assert run(home, path) is None


@pytest.mark.parametrize(
    "damage", ["cut", "prefix", "oversized", "type", "flag", "subtype"]
)
def test_unreadable_latest_boundary_blocks_old_warning(home, tmp_path, damage):
    path = transcript(tmp_path, *compacted(80_000, pre=100_000))
    row = boundary()
    if damage == "subtype":
        del row["subtype"]
    if damage == "type":
        del row["type"]
    if damage == "flag":
        row["isSidechain"] = "false"
    if damage == "oversized":
        row["padding"] = "x" * reader.LINE_CAP
    raw = json.dumps(row)
    if damage == "prefix":
        raw = raw[:40]
    with path.open("a") as fh:
        fh.write(raw[:-5] if damage == "cut" else raw)
    assert run(home, path) is None


@pytest.mark.parametrize(
    ("tools", "leading", "expected"),
    [
        ([], [["Read", "abcd"]], "4 (descriptions only)"),
        (
            [{"name": "Read", "description": "abc", "schema": "{}"}],
            [["Read", "abcd"]],
            "5",
        ),
        (["Read", "Write"], [], "9 (names only)"),
        (
            [
                {"name": "A", "schema": "{}"},
                {"name": "B", "description": "a", "schema": "{}"},
            ],
            [],
            "5 (some descriptions missing)",
        ),
        ([{"name": "A", "schema": "{}"}], [], "2 (input schemas only)"),
        (
            [{"name": "A", "schema": "{}"}, "B"],
            [],
            "3 (some input schemas missing, some descriptions missing)",
        ),
        (
            [
                {"name": "A", "description": "ab", "schema": "{}"},
                {"name": "B", "description": "c"},
            ],
            [],
            "5 (some input schemas missing)",
        ),
    ],
)
def test_tool_coverage(tmp_path, tools, leading, expected):
    snapshot = attached("prompt_snapshot", tools=tools, leadingTools=leading)
    line = context_report(
        tmp_path,
        snapshot,
        attached("deferred_tools_delta", addedLines=["Read"]) if leading else snapshot,
    )
    assert line.endswith("tool definitions " + expected)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (attached("invoked_skills", skills=["abc", None]), {"skills": 3}),
        (
            attached("mcp_instructions_delta", addedBlocks=["abc", {}]),
            {"server instructions": 3},
        ),
        (
            dict(summary(), message={"content": [{"text": "abc"}, {"type": "text"}]}),
            {"summary": 3},
        ),
        (attached("prompt_snapshot", tools=["A", {}]), {"tool definitions": 1}),
    ],
)
def test_incomplete_part_keeps_valid_entries(tmp_path, row, expected):
    (found,) = read(transcript(tmp_path, boundary(), row, call(80_000)))
    assert found["restart"] == 80_000
    assert found["parts"] == expected


@pytest.fixture
def snapshot_358():
    """Claude Code 2.1.358 attachment layout with synthetic definitions."""
    names = [
        "mcp__claude-artifacts__edit_version",
        "mcp__claude-artifacts__get_artifact",
    ]
    names.extend(f"tool_{i}" for i in range(57))
    tools = [
        {"name": name, "description": "d" * 3700, "schema": {"type": "object"}}
        for name in names
    ]
    tools[-1]["description"] += "x" * 769
    return dict(
        attached("prompt_snapshot", leadingTools=names[:7], tools=tools),
        version="2.1.358",
    )


@pytest.mark.parametrize("extra", ["", "Other"])
def test_leading_names_count_only_when_undefined(tmp_path, snapshot_358, extra):
    if extra:
        snapshot_358["attachment"]["leadingTools"].append(extra)
    line = context_report(tmp_path, snapshot_358)
    assert f"tool definitions {220_072 + len(extra):,}" in line


@pytest.mark.parametrize("key", ["schema", "input_schema"])
def test_leading_objects_and_mixed_entries(tmp_path, key):
    tool = {"name": "A", "description": "abc", key: {}}
    row = attached("prompt_snapshot", tools=["B"], leadingTools=[tool, None, "C"])
    assert "tool definitions 7 (" in context_report(tmp_path, row)


def test_damaged_fields_keep_other_sources(tmp_path):
    tool = {
        "name": "A",
        "description": [],
        "content": "abc",
        "schema": 4,
        "input_schema": {},
    }
    row = attached("prompt_snapshot", leadingTools=42, tools=[None, tool])
    line = context_report(
        tmp_path,
        row,
        attached("skill_listing", content="abc"),
        attached("invoked_skills", skills=42),
    )
    assert "skills 3" in line and "tool definitions 5 (incomplete)" in line


def test_removed_first_call_breaks_chain(home, tmp_path):
    first = dict(call(60_000), uuid="first", parentUuid="c1")
    later = dict(call(140_000), uuid="later", parentUuid="first")
    rows = [boundary(uuid="b"), dict(summary(), parentUuid="b")]
    path = transcript(tmp_path, *rows, first, later)
    assert read(path)[0]["restart"] == 60_000
    path = transcript(tmp_path, *rows, later)
    assert "restarted" not in (run(home, path) or {}).get("systemMessage", "")
    assert not read(path)[0]["restart"] and not read(path)[0]["parts"]


@pytest.mark.parametrize("subtype", [5, "compact_bound"])
def test_metadata_stops_stale_warning(home, tmp_path, subtype):
    path = transcript(tmp_path, *compacted(164_000), boundary(subtype=subtype))
    assert run(home, path) is None
    older, latest = read(path)
    assert older["restart"] == 164_000 and not latest["restart"]
    append(path, call(50_000))
    assert read(path)[-1]["restart"] == 50_000


def test_bad_sidechain_flag_never_revives_old_call(home, tmp_path):
    path = transcript(
        tmp_path, prompt("p"), call(160_000), dict(call(30_000), isSidechain="false")
    )
    assert run(home, path) is None


def test_bad_tool_fields_keep_schema_and_flag_incomplete(tmp_path):
    tool = {"name": "A", "description": 4, "schema": {}}
    row = attached("prompt_snapshot", leadingTools=[tool], tools=["B"])
    line = context_report(tmp_path, row)
    assert "tool definitions 3 (incomplete" in line


@pytest.mark.parametrize("width", [300, 4096])
def test_large_session_skips_irrelevant_history(home, tmp_path, monkeypatch, width):
    filler = dict(call(40_000), padding="x" * (width - 200))
    path = transcript(
        tmp_path,
        prompt("start"),
        call(20_000),
        *([filler] * (8 * reader.CHUNK // width)),
        prompt("last"),
        call(150_000),
    )
    processed = 0
    original = reader.decode_entry

    def counted(line):
        nonlocal processed
        processed += len(line)
        return original(line)

    monkeypatch.setattr(reader, "decode_entry", counted)
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    assert hook["scan"](path, float("inf")) == (20_000, "last", set())
    assert processed < path.stat().st_size // 2
    assert "150k" in run(home, path)["systemMessage"]


def test_scan_keeps_line_numbers_and_launches_across_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "CHUNK", 64)
    monkeypatch.setattr(reader, "LINE_CAP", 1024)
    hook = runpy.run_path(str(HOOKS / "fresh-session.py"))
    path = transcript(
        tmp_path,
        call(20_000),
        call(30_000),
        prompt("oversized", "x" * 3000),
        prompt(None),
        call(150_000, background("job")),
    )
    assert hook["scan"](path, float("inf")) == (20_000, "3", {"job"})


@pytest.mark.parametrize("broken", ["prompt", "call"])
def test_null_parent_after_linked_summary(home, tmp_path, broken):
    rows = [
        dict(call(20_000), parentUuid=None),
        dict(boundary(uuid="b"), parentUuid=None),
        dict(summary(), parentUuid="b"),
        dict(prompt("next"), parentUuid="c1"),
        dict(call(140_000), parentUuid="next"),
    ]
    path = transcript(tmp_path, *rows)
    assert read(path)[0]["restart"] == 140_000
    rows[-2 if broken == "prompt" else -1]["parentUuid"] = None
    path = transcript(tmp_path, *rows)
    row = read(path)[0]
    assert not row["restart"] and not row["parts"]
    assert "start near 22k" in run(home, path)["systemMessage"]


@pytest.mark.parametrize("escaped", [True, False])
def test_damaged_marker_after_restart(home, tmp_path, escaped):
    folder = tmp_path / "projects/project"
    folder.mkdir(parents=True)
    path = transcript(folder, *compacted(90000, pre=100000))
    with path.open("ab") as stream:
        stream.write(
            rb'{"text":"say \"compactMetadata\"' if escaped else b'{"compactMetadata":'
        )
    assert bool(run(home, path)) is escaped
    assert bool(kit_lines(tmp_path)) is escaped
