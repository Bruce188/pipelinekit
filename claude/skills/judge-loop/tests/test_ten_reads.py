"""A judge's brief and save agree about the read needed for a 10."""

import pytest
from loop_fixtures import item, loop, nine, result


@pytest.mark.parametrize("kind", ["plan", "build"])
@pytest.mark.parametrize("stage", ["open", "delta", "after_part", "final"])
@pytest.mark.parametrize("read", ["full", "changes", "hunks", "part"])
def test_ten_read_rule(sb, kind, stage, read):
    if kind == "plan":
        sb.start_plan()
        target = ("plan", "p1")
    else:
        sb.start_build()
        target = ("build", None)

    if stage != "open":
        first = nine("I1")
        if stage == "after_part":
            first = result(9, improvements=[item("I1")], read="part", unread="end")
        assert sb.judge({"general": first}, *target).code == 1
        if kind == "plan":
            (sb.loopdir(*target) / "plan.md").write_text("# Revised plan\n")
        else:
            sb.change("app.py", 4)
    if stage == "final":
        assert sb.judge({"general": result(10, read="changes")}, *target).code == 1
        assert sb.state(*target)["final"]

    brief = sb.run("brief")
    assert brief.code == 0, brief
    state = sb.state(*target)
    delta = stage == "delta"
    assert bool(state.get("closed")) == (stage != "open")
    assert state["pending"]["modes"]["general"] == ("changes" if delta else "full")
    assert brief.out.count('A 10 requires "read": "full".') == int(not delta)
    assert brief.out.count('A 10 counts with any read except "part".') == int(delta)
    assert "a read that is not full" not in brief.out
    assert 'a 10 from "read": "changes" counts' not in brief.out
    allowed = read == "full" or (delta and read != "part")
    saved = sb.save("general", result(10, read=read), *target)
    assert saved.code == (0 if allowed else 3), saved
    if not allowed:
        assert loop.TEN_NOT_FULL in saved.last


def assert_full_read_rule(prompt):
    assert prompt.count('A 10 requires "read": "full".') == 1
    assert 'A 10 counts with any read except "part".' not in prompt
    assert 'a 10 from "read": "changes" counts' not in prompt


def test_strongest_first_read_after_escalation(sb):
    sb.start_build()
    assert sb.judge({"general": result(10, risk="M")}).code == 1
    brief = sb.run("brief")
    assert "----- brief strongest r2 -----" in brief.lines
    assert_full_read_rule(brief.out)


def test_first_read_after_sweep(sb):
    sb.sweep = True
    sb.start_build()
    assert "----- brief sweep -----" in sb.run("brief").lines
    (sb.loopdir() / "sweep.md").write_text("# Sweep\n\n## Items\n\n")
    assert sb.run("sweep", "save").code == 0
    assert_full_read_rule(sb.run("brief").out)
