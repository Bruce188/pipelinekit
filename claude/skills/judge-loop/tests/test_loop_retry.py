"""Tests of loop.py: which read a 10 needs in the brief and in save, and what
happens to an answer save refuses for its form."""

from __future__ import annotations

import pytest
from loop_fixtures import brief_of, item, loop, result

REL = "docs/loops/feat-1-x/build"
READS = ("full", "changes", "part")


# The read a 10 needs ----------------------------------------------------------


def closed_round(sb, mode, plan=False):
    """A loop with a closed list, briefed for round 2 in this mode; the prompt."""
    which = ("plan", "p1") if plan else ("build", None)
    if plan:
        sb.start_plan()
    else:
        sb.start_build()
    sb.set_state(*which, scope={"to": "ten", "why": "test"})
    # a part read brings the whole read back in the next round
    read = "part" if mode == "full" else "full"
    assert sb.judge({"general": result(9, read=read)}, *which).code == 1
    assert sb.state(*which)["closed"] == 1
    if plan:
        (sb.loopdir(*which) / "plan.md").write_text("# Plan\n\nanother step\n")
    else:
        sb.change("app.py", 5, tag="r2")
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state(*which)["pending"]["modes"] == {"general": mode}
    return " ".join(" ".join(brief_of(run, "general", 2)[1]).split())


@pytest.mark.parametrize("plan", [False, True], ids=["build", "plan"])
@pytest.mark.parametrize("old", [False, True], ids=["new", "old"])
@pytest.mark.parametrize("mode", ["full", "changes"])
def test_the_brief_and_save_agree_on_the_read_a_ten_needs(sb, mode, old, plan):
    sb.old_loop = old
    prompt = closed_round(sb, mode, plan)
    only_full = '10 counts only with "read": "full"' in prompt
    changes_too = 'with the list closed a 10 from "read": "changes" counts' in prompt
    assert (only_full, changes_too) == (mode == "full", mode == "changes"), prompt
    # the general rule of the form says nothing else; a loop of schema 1 keeps its
    # words, as old_loop.json records them
    strict = "A 10 is refused for a read that is not full" in prompt
    assert strict is (mode == "full" or old), prompt
    promised = {"full": True, "changes": changes_too, "part": False}
    which = ("plan", "p1") if plan else ("build", None)
    for read in READS:
        meta = sb.stored("general", *which, ext="meta")
        meta.unlink(missing_ok=True)
        run = sb.save("general", result(10, read=read), *which)
        assert (run.code == 0) is promised[read], (read, run)


def test_a_score_that_only_later_items_lower_needs_the_same_read(sb):
    prompt = closed_round(sb, "full")
    assert "a score that only later items lower counts as a 10" in prompt
    data = result(9, improvements=[item("I7")], read="hunks")
    run = sb.save("general", data)
    assert run.code == 3 and loop.TEN_NOT_FULL in run.last, run


def test_a_round_with_an_open_list_keeps_the_strict_rule(sb):
    sb.start_build()
    run = sb.run("brief")
    prompt = " ".join(brief_of(run, "general", 1)[1])
    assert "A 10 is refused for a read that is not full" in " ".join(prompt.split())
    assert '"read": "changes" counts' not in prompt
