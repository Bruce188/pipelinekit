"""check.py: what compactions leave in the newest session of the project.
Every transcript here is made up."""

import json
import os
import re

from check_fixtures import REPO, check

TITLE = "Context of the newest session of this project"


def compaction(restart, pre=167_000, hour=10, words=0):
    return [
        {
            "type": "system",
            "subtype": "compact_boundary",
            "timestamp": f"2026-01-05T{hour}:00:00.000Z",
            "compactMetadata": {"trigger": "auto", "preTokens": pre},
        },
        {
            "type": "user",
            "isCompactSummary": True,
            "message": {"content": "SECRET" * 200},
        },
        {
            "type": "attachment",
            "attachment": {
                "type": "invoked_skills",
                "skills": [{"name": "HIDDEN", "content": "k" * (43_000 + words)}],
            },
        },
        {
            "type": "attachment",
            "attachment": {"type": "deferred_tools_delta", "addedLines": ["t" * 900]},
        },
        {
            "type": "attachment",
            "attachment": {"type": "mcp_instructions_delta", "addedBlocks": ["i" * 7]},
        },
        {"type": "assistant", "message": {"usage": {"input_tokens": restart}}},
    ]


def session(kit, project, rows, name="s1", age=0):
    folder = kit["home"] / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(project))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    os.utime(path, (1_800_000_000 - age,) * 2)
    return path


def context(out):
    """The lines of the Context section."""
    if TITLE not in out:
        return []
    rest = out.split(TITLE + "\n", 1)[1].splitlines()
    return [x.strip() for x in rest[: [*map(is_title, rest), True].index(True)]]


def is_title(line):
    return not line.startswith(" ")


def project(kit):
    path = kit["user"] / "my.project"
    path.mkdir()
    return path


def test_the_last_five_restarts_and_the_largest_parts(kit):
    where = project(kit)
    rows = []
    for n in range(7):
        rows += compaction(100_000 + n * 10_000, hour=10 + n, words=n)
    session(kit, where, rows)
    session(kit, where, compaction(1_234), name="older", age=60)
    rc, out = check(kit, cwd=where)
    assert rc == 0, out
    assert context(out) == [
        "[info] restarted at 120,000 tokens after compacting at 167,000 (72%), "
        "2026-01-05 12:00 UTC",
        "[info] restarted at 130,000 tokens after compacting at 167,000 (78%), "
        "2026-01-05 13:00 UTC",
        "[info] restarted at 140,000 tokens after compacting at 167,000 (84%), "
        "2026-01-05 14:00 UTC",
        "[info] restarted at 150,000 tokens after compacting at 167,000 (90%), "
        "2026-01-05 15:00 UTC",
        "[info] restarted at 160,000 tokens after compacting at 167,000 (96%), "
        "2026-01-05 16:00 UTC",
        "[info] largest parts the last compaction put back, in characters: "
        "skills 43,006, summary 1,200, tool definitions 900 (names only), "
        "server instructions 7",
    ]
    assert "SECRET" not in out and "HIDDEN" not in out
    assert "Result: healthy" in out


def test_nothing_without_a_session_a_compaction_or_a_field(kit):
    where = project(kit)
    assert context(check(kit, cwd=where)[1]) == []
    usage = {"type": "assistant", "message": {"usage": {"input_tokens": 5}}}
    path = session(kit, where, [usage])
    assert context(check(kit, cwd=where)[1]) == []
    bare = {"type": "system", "subtype": "compact_boundary"}
    path.write_text(json.dumps(bare) + "\n" + json.dumps(usage) + "\n")
    rc, out = check(kit, cwd=where)
    assert context(out) == [] and "Result: healthy" in out


def test_a_transcript_over_the_size_limit_stays_silent(kit):
    where = project(kit)
    path = session(kit, where, [])
    rows = compaction(160_000)
    with path.open("wb") as fh:  # sparse: takes no room on the disk
        fh.seek(1024 * 1024 * 1024)
        fh.write(b"\n" + "".join(json.dumps(r) + "\n" for r in rows).encode())
    assert context(check(kit, cwd=where)[1]) == []


def test_not_in_the_quick_check(kit):
    where = project(kit)
    session(kit, where, compaction(160_000))
    assert context(check(kit, "--quick", cwd=where)[1]) == []


def test_a_missing_reader_is_an_install_problem(kit):
    where = project(kit)
    session(kit, where, compaction(160_000))
    (kit["home"] / "hooks" / "transcript.py").unlink()
    rc, out = check(kit, cwd=where)
    assert rc == 1 and context(out) == []
    assert "hook helper missing: transcript.py" in out


def test_the_skill_relays_the_context_lines():
    text = (REPO / "claude" / "skills" / "kit" / "SKILL.md").read_text()
    steps = text.split("## How to answer", 1)[1].split("\n## ", 1)[0]
    assert "the lines of the Context section" in steps
    assert "| Context |" in text


def test_snapshot_and_deferred_tools_count_once(kit):
    where = project(kit)
    rows = compaction(100_000)
    rows[3]["attachment"]["addedLines"] = ["Read", "d" * 400]
    snapshot = {
        "type": "prompt_snapshot",
        "tools": [{"name": "Read", "description": "HIDDEN" * 38_333 + "xx"}],
    }
    rows.insert(-1, {"type": "attachment", "attachment": snapshot})
    session(kit, where, rows)
    rc, out = check(kit, cwd=where)
    assert rc == 0 and "tool definitions 230,400" in out and "HIDDEN" not in out


def test_bad_sizes_do_not_hide_a_good_restart(kit):
    where = project(kit)
    rows = compaction(80_000)
    for bad in [True, -1, None, "1", [], {}, 10**400]:
        rows += compaction(bad) + compaction(50_000, pre=bad)
    rows += compaction(90_000)
    session(kit, where, rows)
    rc, out = check(kit, cwd=where)
    assert rc == 0 and "90,000 tokens" in out and out.count("restarted at") == 1


def test_snapshot_schema_and_interrupted_restart(kit):
    where = project(kit)
    rows = compaction(80_000)
    schema = {"x": "y" * 148_910}
    rows[3]["attachment"] = {
        "type": "prompt_snapshot",
        "tools": [{"name": "A", "description": "d" * 71_154, "schema": schema}],
        "leadingTools": [["A", "abc"]],
    }
    path = session(kit, where, rows)
    assert "tool definitions 220,072," in check(kit, cwd=where)[1]
    session(kit, where, rows[:-1])
    with path.open("a") as fh:
        fh.write('{"type":"assistant"\n' + json.dumps(rows[-1]) + "\n")
    assert context(check(kit, cwd=where)[1]) == []


def test_missing_first_call_before_followup(kit):
    where = project(kit)
    rows = compaction(140_000)
    rows[0]["uuid"] = "boundary"
    rows[1].update(uuid="summary", parentUuid="boundary")
    rows.insert(-1, {"type": "user", "uuid": "next", "parentUuid": "missing"})
    rows[-1]["parentUuid"] = "next"
    session(kit, where, rows)
    assert context(check(kit, cwd=where)[1]) == []
