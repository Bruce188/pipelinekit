"""Plan comparisons when starting another judge loop."""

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
