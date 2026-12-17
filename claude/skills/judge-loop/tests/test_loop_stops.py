"""Tests of loop.py: labels, the verdict, the round log and the early stops."""

from __future__ import annotations

import json

import pytest
from loop_fixtures import AGENTS, HERE, ROLES_DIR, item, loop, result

SKILL = HERE.parent
REPO = HERE.parents[3]


def nit(x):
    return item(x, label="nit")


def refused(data, reason, **kw):
    with pytest.raises(loop.NoScore) as err:
        loop.check_result(data, "general", {"I1"}, **kw)
    assert err.value.reason == reason
    assert err.value.reason.split(": ", 1)[1] in loop.WHY_PHRASES


# The result rules -------------------------------------------------------------


def test_a_result_needs_a_verdict():
    refused(result(9, verdict=None), "verdict: missing")
    refused(result(9, verdict="MAYBE"), "verdict: not APPROVE or CHANGES")
    refused(result(9, verdict=1), "verdict: not APPROVE or CHANGES")


def test_each_item_needs_a_label():
    refused(
        result(9, improvements=[item("I1", label=None)]),
        "improvements[1].label: missing",
    )
    refused(
        result(9, improvements=[item("I1", label="major")]),
        "improvements[1].label: not blocker, should or nit",
    )
    refused(result(9, blocking=[item("B1", label=None)]), "blocking[1].label: missing")


def test_a_label_goes_in_its_list():
    wrong = "a blocker goes in blocking, should and nit in improvements"
    refused(
        result(9, blocking=[item("B1", label="nit")]), f"blocking[1].label: {wrong}"
    )
    refused(
        result(9, improvements=[item("I1", label="blocker")]),
        f"improvements[1].label: {wrong}",
    )


def test_approve_holds_no_blocker_and_no_should():
    refused(
        result(9, improvements=["I1"], verdict="APPROVE"),
        "verdict: APPROVE with a blocker or should item",
    )
    refused(
        result(9, blocking=["B1"], verdict="APPROVE"),
        "verdict: APPROVE with a blocker or should item",
    )
    # nits only: either verdict is taken
    for verdict in ("APPROVE", "CHANGES"):
        data = result(9, improvements=[nit("I1")], verdict=verdict)
        assert loop.check_result(data, "general")["verdict"] == verdict


def test_a_checked_result_keeps_the_labels():
    data = result(8, blocking=["B1"], improvements=["I1", nit("I2")])
    out = loop.check_result(data, "general")
    assert out["verdict"] == "CHANGES"
    assert [e["label"] for e in out["blocking"]] == ["blocker"]
    assert [e["label"] for e in out["improvements"]] == ["should", "nit"]


def test_a_result_stored_before_labels_still_loads():
    old = result(9, improvements=[item("I1", label=None)], verdict=None)
    out = loop.check_result(old, "general", legacy=True)
    assert "label" not in out["improvements"][0]
    assert "verdict" not in out


def test_every_label_rule_has_its_advice():
    for why in (
        loop.NOT_A_VERDICT,
        loop.NOT_A_LABEL,
        loop.WRONG_LIST,
        loop.APPROVE_WITH_CATCH,
    ):
        assert why in loop.WHY_PHRASES
        assert why in loop.FIRST_MISS


# Save and round ---------------------------------------------------------------


def test_save_refuses_an_item_without_a_label(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    run = sb.save("general", result(9, improvements=[item("I1", label=None)]))
    assert run.code == 3, run
    assert "not a score from general (improvements[1].label: missing)" in run.last


def make_legacy(sb, role="general"):
    """Rewrite a saved result as the helper stored it before labels."""
    path = sb.stored(role)
    data = json.loads(path.read_bytes())
    data.pop("verdict", None)
    for name in ("blocking", "improvements"):
        for entry in data[name]:
            entry.pop("label", None)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    meta_path = sb.stored(role, ext="meta")
    meta = json.loads(meta_path.read_text())
    assert meta.pop("labels") == 1
    meta["sha256"] = loop.sha256(raw)
    meta_path.write_text(json.dumps(meta))


def test_a_result_saved_before_labels_counts_as_a_real_catch(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    assert sb.save("general", result(9, improvements=[nit("I1")])).code == 0
    make_legacy(sb)
    run = sb.run("round")
    assert run.code == 1, run
    assert run.last.startswith("Fix: 1 item"), run
    assert "Labels r1: 0 blocker, 0 should, 0 nit, 1 unlabelled" in run.out
    st = sb.state()
    assert st["outcome"] == "open"
    assert "stop" not in st


def test_each_round_logs_its_labels_and_cost(sb):
    sb.start_build()
    run = sb.judge(
        {"general": result(8, blocking=["B1"], improvements=["I1", nit("I2")])}
    )
    assert run.code == 1, run
    line = (
        "Labels r1: 1 blocker, 1 should, 1 nit; "
        "cost: judge tokens unknown, fix tokens unknown"
    )
    assert line in run.lines
    st = sb.state()
    assert st["rounds"][0]["labels"] == {"blocker": 1, "should": 1, "nit": 1}
    log = (sb.loopdir() / "rounds.jsonl").read_text().splitlines()
    assert [json.loads(x) for x in log] == [
        {
            "round": 1,
            "labels": {"blocker": 1, "should": 1, "nit": 1},
            "judge_tokens": "unknown",
            "fix_tokens": "unknown",
        }
    ]
    status = sb.run("status")
    assert line in status.lines
    data = json.loads(sb.run("status", "--json").out)
    assert data["scores"][0]["labels"] == {"blocker": 1, "should": 1, "nit": 1}
    # round 2 with the tokens given
    sb.change("app.py", 4, tag="fixed")
    assert sb.run("brief", "--fix-tokens", "500").code == 0
    sb.answer("general", result(9, improvements=["I1"]))
    assert sb.run("save", "general", "--tokens", "1234").code == 0
    run = sb.run("round")
    assert (
        "Labels r2: 0 blocker, 1 should, 0 nit; cost: judge tokens 1234, fix tokens 500"
    ) in run.lines
    log = (sb.loopdir() / "rounds.jsonl").read_text().splitlines()
    assert json.loads(log[1])["judge_tokens"] == 1234
    assert json.loads(log[1])["fix_tokens"] == 500


# The early stops --------------------------------------------------------------


def test_a_round_of_nits_alone_stops_the_loop(sb):
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=[nit("I1"), nit("I2")])})
    assert run.code == 0, run
    assert run.last.startswith("Stopped early: round 1 raised only nits"), run
    assert "Next: loop.py leftovers, file each as an issue" in run.last
    st = sb.state()
    assert st["outcome"] == "budget"
    assert st["stop"] == {"rule": "all-nits", "round": 1, "why": st["stop"]["why"]}
    assert sb.run("leftovers").code == 0
    assert sb.run("status").last == run.last


def judge_round(sb, i, data):
    if i:
        sb.change("app.py", 3 + i, tag=f"r{i}")
    return sb.judge({"general": data})


def test_two_dry_rounds_in_a_row_stop_the_loop(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: all-nits\n")
    sb.start_build()
    assert judge_round(sb, 0, result(9, improvements=[nit("I1")])).code == 1
    run = judge_round(sb, 1, result(9, improvements=[nit("I1")]))
    assert run.code == 0, run
    assert run.last.startswith("Stopped early: two rounds in a row"), run
    assert sb.state()["stop"]["rule"] == "two-dry"


def test_a_real_catch_between_dry_rounds_keeps_the_loop_open(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: all-nits\nJudge rounds: 5\n")
    sb.start_build()
    assert judge_round(sb, 0, result(7, improvements=[nit("I1")])).code == 1
    assert judge_round(sb, 1, result(8, improvements=["I1"])).code == 1
    run = judge_round(sb, 2, result(9, improvements=[nit("I1")]))
    assert run.code == 1, run
    assert sb.state()["outcome"] == "open"


def first_round(sb, *, blocking=()):
    sb.start_build()
    run = sb.judge({"general": result(9, blocking=blocking, improvements=["I1"])})
    assert run.code == 1, run


def test_fixes_that_change_only_docs_stop_the_loop(sb):
    first_round(sb)
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 0, run
    assert run.last.startswith("Stopped early: the fixes after round 1 changed "), run
    assert "Next: loop.py leftovers" in run.last
    st = sb.state()
    assert st["outcome"] == "budget" and st["stop"]["rule"] == "docs-only"
    assert not st["pending"]


@pytest.mark.parametrize(
    "text",
    (
        "line 0\n# a note on line 0\nline 1\nline 2\n",
        "line 0\n\n  line   1\nline 2\n",
    ),
)
def test_fixes_to_comments_or_spacing_alone_stop_the_loop(sb, text):
    first_round(sb)
    sb.write("app.py", text)
    sb.commit()
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["stop"]["rule"] == "docs-only"


def test_a_code_fix_goes_on(sb):
    first_round(sb)
    sb.change("app.py", 4, tag="fixed")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2 of 3"), run


def test_a_docs_stop_with_a_blocker_open_asks_the_user(sb):
    first_round(sb, blocking=["B1"])
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 3, run
    assert any(x.startswith("Stopped early: ") for x in run.lines), run
    assert sb.state()["outcome"] == "blocked"


def test_fixes_that_grow_the_change_too_much_stop_the_loop(sb):
    first_round(sb)
    sb.change("big.py", 500, tag="code")
    run = sb.run("brief")
    assert run.code == 0, run
    assert run.last.startswith("Stopped early: the fixes after round 1 added 50"), run
    assert sb.state()["stop"]["rule"] == "growth"


def test_a_project_sets_the_growth_limit(sb):
    sb.on_base("CLAUDE.md", "Judge growth: 1000\n")
    first_round(sb)
    sb.change("big.py", 500, tag="code")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run


def test_a_project_turns_every_rule_off(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: all\n")
    run = sb.start_build()
    assert "switch used: Judge rules off: all" in run.out
    st = sb.state()
    assert st["budget"] == 5 and st["full_final"] is True
    assert judge_round(sb, 0, result(9, improvements=[nit("I1")])).code == 1
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2 of 5"), run


def test_an_unknown_rule_name_is_dropped(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: growth, bogus\n")
    run = sb.start_build()
    assert "is not a rule: dropped" in run.out
    assert "switch used: Judge rules off: growth" in run.out


# The round cap ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "flags", "budget"),
    (
        ("", (), 3),
        ("", ("--high-risk",), 5),
        ("Judge rounds: 4\n", (), 4),
        ("Judge rounds: 4\n", ("--high-risk",), 5),
        ("Judge rounds: 8\n", ("--high-risk",), 8),
        ("Judge rules off: round-cap\n", (), 5),
    ),
)
def test_the_round_cap(sb, lines, flags, budget):
    if lines:
        sb.on_base("CLAUDE.md", lines)
    run = sb.start_build(*flags)
    assert sb.state()["budget"] == budget
    assert f"at most {budget} rounds." in run.last


# The final round --------------------------------------------------------------


def full_then_combined(sb, *flags):
    sb.start_build("--panel", "full", *flags)
    run = sb.judge({role: result(9) for role in loop.FULL_PANEL})
    assert run.code == 1, run
    sb.change("app.py", 4, tag="fixed")
    return sb.judge({judge: result(10) for judge in loop.COMBINED})


def test_combined_judges_at_10_end_the_loop(sb):
    run = full_then_combined(sb)
    assert run.code == 0 and run.last.startswith("Done: 10 from every judge"), run


def test_the_full_panel_final_round_is_a_choice(sb):
    run = full_then_combined(sb, "--full-final")
    assert run.code == 1 and run.last == loop.COMBINED_FINAL, run
    data = json.loads(sb.run("status", "--json").out)
    assert data["next_panel"] == "full"


# The brief and the docs -------------------------------------------------------


def test_the_brief_asks_for_labels_and_a_verdict(sb):
    sb.start_build()
    run = sb.run("brief")
    marker = run.lines.index("----- brief general r1 -----")
    prompt = "\n".join(run.lines[marker:])
    for rule in (loop.LABEL_RULE, loop.NIT_RULE, loop.VERDICT_RULE):
        assert rule in prompt
    assert "10 minus" not in prompt
    assert '"verdict"' in loop.SCHEMA_TEXT and '"label"' in loop.SCHEMA_TEXT


def test_the_role_files_and_the_judge_ask_for_labels():
    for path in sorted(ROLES_DIR.glob("*.md")):
        text = path.read_text()
        if path.stem == "sweep":
            continue
        for word in ("blocker", "should", "nit", "verdict"):
            assert word in text, (path.name, word)
        assert "10 minus named items" not in text, path.name
    judge = (AGENTS / "kit-judge.md").read_text()
    assert "keep it from a 10" not in judge
    assert "10 minus named items" not in judge
    for word in ('"verdict"', '"label"', "blocker", "should", "nit"):
        assert word in judge, word


def test_the_docs_explain_every_rule_and_how_to_turn_it_off():
    text = (SKILL / "references" / "stopping.md").read_text()
    for rule in loop.STOP_RULES:
        assert f"`{rule}`" in text, rule
    for words in (
        "Judge rules off:",
        "Judge growth:",
        "Judge rounds:",
        "--high-risk",
        "--full-final",
        "rounds.jsonl",
        "t3dotgg/tstack",
        "MIT",
    ):
        assert words in text, words
    assert "references/stopping.md" in (SKILL / "SKILL.md").read_text()
    assert "t3dotgg/tstack" in (REPO / "README.md").read_text()
