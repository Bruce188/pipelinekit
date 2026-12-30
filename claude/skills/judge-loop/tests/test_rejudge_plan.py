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


def test_plan_reverted_during_start_keeps_the_result(sb, plan, monkeypatch):
    import loop_start

    original = plan.read_bytes()
    plan.write_text("changed")
    check = loop_start.check_roles

    def revert(panel):
        plan.write_bytes(original)
        check(panel)

    monkeypatch.setattr(loop_start, "check_roles", revert)
    assert sb.run("start", "plan", "--name", "p1").code == 3
    assert sb.state("plan", "p1")["outcome"] == "done"


def test_copied_plan_must_fit_the_budget(sb, plan):
    plan.write_bytes(b"step\n" * 20000)
    run = sb.run("start", "plan", "--name", "p1", "--tokens", "100k")
    assert run.code == 2, run
    assert "does not cover one round" in run.last
    assert sb.state("plan", "p1")["outcome"] == "done"


def test_plan_restart_instructions():
    from pathlib import Path

    skill = Path(__file__).resolve().parents[1]
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    assert "Keep a copied plan" in text
    docs = (skill.parents[2] / "docs-source/skills.md").read_text(encoding="utf-8")
    for source in (text, docs):
        assert "cannot compare" in source
        assert "indentation" in source


def test_rejudge_names_the_archive_it_filled_after_a_gap(sb, plan):
    older = plan.parent.with_name("plan.2")
    older.mkdir()
    (older / "plan.md").write_text("obsolete")
    run = sb.run("start", "plan", "--name", "p1", "--rejudge", "whether to build")
    assert run.code == 0, run
    path = "docs/loops/p1/plan.1/plan.md"
    assert path in run.out
    sb.criteria("plan", "p1")
    assert path in sb.run("brief").last
