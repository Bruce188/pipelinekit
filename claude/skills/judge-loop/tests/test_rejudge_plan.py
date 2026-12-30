"""Plan comparisons when starting another judge loop."""

import os

import pytest


@pytest.fixture
def plan(sb):
    sb.start_plan(plan="one\ntwo\n")
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    return sb.loopdir("plan", "p1") / "plan.md"


def test_damaged_judged_copy_asks(sb, plan):
    plan.with_name("plan.r1.md").write_text("one\n")
    assert sb.run("start", "plan", "--name", "p1").code == 3
    assert not plan.parent.with_name("plan.1").exists()


@pytest.mark.parametrize("data", [b" \n\t\n", b"one\n (#23)\ntwo\n", b"one\rtwo\r"])
def test_empty_or_unchanged_plan_asks(sb, plan, data):
    plan.write_bytes(data)
    assert sb.run("start", "plan", "--name", "p1").code == 3


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires named pipes")
def test_unreadable_plan_does_not_wait_for_a_writer(sb, plan):
    plan.unlink()
    os.mkfifo(plan)
    proc = sb.spawn("start", "plan", "--name", "p1")
    try:
        proc.communicate(timeout=5)
        assert proc.returncode == 3
    finally:
        proc.kill()
        proc.wait()
