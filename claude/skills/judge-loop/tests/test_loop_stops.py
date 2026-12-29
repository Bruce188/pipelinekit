"""Tests of loop.py: labels, the verdict, the round log and the early stops."""

from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest
from loop_fixtures import AGENTS, HERE, ROLES_DIR, item, loop, play, result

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


def stop_line(rule, why):
    return (
        f"Stopped early ({rule}): {why}. Turn it off with 'Judge rules off: {rule}' "
        "(references/stopping.md)."
    )


def test_a_round_of_nits_alone_stops_the_loop(sb):
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=[nit("I1"), nit("I2")])})
    assert run.code == 0, run
    line = stop_line("all-nits", "round 1 raised only nits")
    assert line in run.lines, run
    assert run.last.startswith("Stopped early by all-nits after round 1: 1 round"), run
    assert run.last.endswith(
        "Next: loop.py leftovers --file, push the branch, open its pull request, "
        "loop.py finish, then the acceptance test."
    ), run
    st = sb.state()
    assert st["outcome"] == "budget"
    assert st["stop"] == {"rule": "all-nits", "round": 1, "why": st["stop"]["why"]}
    assert sb.run("leftovers").code == 3
    status = sb.run("status")
    assert status.last == run.last
    assert line in status.lines
    assert json.loads(sb.run("status", "--json").out)["stop"] == st["stop"]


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
    why = "two rounds in a row (rounds 1 and 2) raised no blocker and no should"
    assert stop_line("two-dry", why) in run.lines, run
    assert run.last.startswith("Stopped early by two-dry after round 2: "), run
    assert sb.state()["stop"]["rule"] == "two-dry"


def test_a_real_catch_between_dry_rounds_keeps_the_loop_open(sb):
    sb.on_base("CLAUDE.md", "Judge rules off: all-nits\nJudge rounds: 5\n")
    sb.start_build()
    assert judge_round(sb, 0, result(7, improvements=[nit("I1")])).code == 1
    assert judge_round(sb, 1, result(8, improvements=["I1"])).code == 1
    run = judge_round(sb, 2, result(9, improvements=[nit("I1")]))
    assert run.code == 1, run
    assert sb.state()["outcome"] == "open"


def first_round(sb, *, blocking=(), nits=False):
    """Round 1 with a should open, or with nits alone and all-nits turned off."""
    if nits:
        sb.on_base("CLAUDE.md", "Judge rules off: all-nits\n")
    sb.start_build()
    improvements = [nit("I1")] if nits else ["I1"]
    run = sb.judge({"general": result(9, blocking=blocking, improvements=improvements)})
    assert run.code == 1, run


DOCS_WHY = "the fixes after round 1 changed only docs, comments or formatting"


def test_fixes_that_change_only_docs_stop_the_loop(sb):
    first_round(sb, nits=True)
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 0, run
    assert stop_line("docs-only", DOCS_WHY) in run.lines, run
    assert run.last.startswith("Stopped early by docs-only after round 1: "), run
    assert "Next: loop.py leftovers" in run.last
    st = sb.state()
    assert st["outcome"] == "budget" and st["stop"]["rule"] == "docs-only"
    assert not st["pending"]


@pytest.mark.parametrize(
    "text",
    (
        "line 0\n# a note on line 0\nline 1\nline 2\n",
        "line 0\n\nline 1   \n\nline 2\n",
    ),
)
def test_fixes_to_comments_or_spacing_alone_stop_the_loop(sb, text):
    first_round(sb, nits=True)
    sb.write("app.py", text)
    sb.commit()
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["stop"]["rule"] == "docs-only"


def test_a_code_fix_goes_on(sb):
    first_round(sb)
    sb.change("app.py", 4, tag="fixed")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2 of 4"), run


@pytest.mark.parametrize(
    ("rel", "before", "after"),
    (
        ("app.py", "line 0\nline 1\nline 2\n", "line 0\n  line   1\nline 2\n"),
        ("tool.py", "if x:\n    y = 1\n    z = 2\n", "if x:\n    y = 1\nz = 2\n"),
        ("conf.yml", "a:\n  b: 1\nc: 2\n", "a:\n  b: 1\n  c: 2\n"),
        (
            "app.ts",
            'run("src/**/*.ts", old, "lib/**/*.js");\n',
            'run("src/**/*.ts", neu, "lib/**/*.js");\n',
        ),
    ),
    ids=("re-indented", "py dedent", "yml re-nested", "ts between globs"),
)
def test_a_change_that_looks_like_formatting_but_is_code_goes_on(
    sb, rel, before, after
):
    if rel != "app.py":
        sb.write(rel, before)
        sb.commit()
    first_round(sb, nits=True)
    sb.write(rel, after)
    sb.commit()
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run


def test_the_code_of_a_file():
    assert loop.code_of("a.ts", "/* a\n b */ run(1);\n\n// note\n") == ["run(1);"]
    assert loop.code_of("a.ts", "x  =   1;  \n") == ["x = 1;"]
    assert loop.code_of("run.sh", "#!/bin/sh\n# note\n  echo hi \n") == [
        "#!/bin/sh",
        "  echo hi",
    ]
    assert loop.code_of("Makefile", "all:\n\tmake it\n") == ["all:", "\tmake it"]


def test_a_docs_stop_with_a_blocker_open_asks_the_user(sb):
    first_round(sb, blocking=["B1"])
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 3, run
    assert stop_line("docs-only", DOCS_WHY) in run.lines, run
    assert sb.state()["outcome"] == "blocked"


def test_a_docs_stop_with_a_should_open_asks_the_user(sb):
    first_round(sb)
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 3, run
    assert run.last.startswith("STOP: stopped early by docs-only after round 1;"), run
    assert "blocking items left" not in run.out
    st = sb.state()
    assert st["outcome"] == "blocked" and st["stop"]["rule"] == "docs-only"
    status = sb.run("status")
    assert stop_line("docs-only", DOCS_WHY) in status.lines
    assert status.last == run.last
    refused = sb.run("round")
    assert refused.code == 3 and refused.last == run.last, refused


def test_rendered_pages_do_not_count_as_code(sb):
    first_round(sb, nits=True)
    sb.write("docs-source/x.md", "# X\n")
    sb.write("documentation/x.html", "<p>x</p>\n")
    sb.commit()
    run = sb.run("brief")
    assert run.code == 0, run
    assert sb.state()["stop"]["rule"] == "docs-only"


def test_a_lockfile_does_not_count_as_growth(sb):
    first_round(sb)
    sb.change("package-lock.json", 500, tag="lock")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run


def test_a_lockfile_is_never_cosmetic(sb):
    first_round(sb, nits=True)
    sb.write("package-lock.json", '{"version": "2.0.0"}\n')
    sb.write("README.md", "more\n")
    sb.commit()
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run
    assert sb.state()["outcome"] == "open"


def test_a_lockfile_the_base_marks_generated_is_never_cosmetic(sb):
    sb.on_base(".gitattributes", "package-lock.json linguist-generated\n")
    sb.git("merge", "-q", "--no-edit", "main")
    test_a_lockfile_is_never_cosmetic(sb)
    assert "stop" not in sb.state() or not sb.state()["stop"]


def test_a_delta_shows_the_lines_of_files_the_work_marks_generated(sb):
    sb.write(".gitattributes", "src/** linguist-generated\n")
    sb.write("src/x.py", "x = 1\n")
    sb.commit()
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=["I1"])})
    assert run.code == 1, run
    sb.write("src/x.py", "x = 2\n")
    sb.commit()
    assert sb.run("brief").code == 0
    assert "+x = 2" in sb.stored("general", ext="delta.diff").read_text()


def test_a_delta_reads_the_marks_of_the_round_base(sb):
    sb.on_base(".gitattributes", "src/** linguist-generated\n")
    sb.git("merge", "-q", "--no-edit", "main")
    sb.write("src/x.py", "x = 1\n")
    sb.commit()
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=["I1"])})
    assert run.code == 1, run
    # the round the base moves in is read whole; the next one reads a delta
    sb.on_base(".gitattributes", "")
    sb.git("merge", "-q", "--no-edit", "origin/main")
    sb.write("src/x.py", "x = 2\n")
    sb.commit()
    run = sb.judge({"general": result(9, improvements=["I1"], still_open=["I1"])})
    assert run.code == 1, run
    sb.write("src/x.py", "x = 3\n")
    sb.commit()
    assert sb.run("brief").code == 0
    assert "+x = 3" in sb.stored("general", ext="delta.diff").read_text()


def test_files_the_work_marks_generated_still_count_as_code(sb):
    sb.write(".gitattributes", "src/** linguist-generated\n")
    sb.write("src/x.py", "x = 1\n")
    sb.commit()
    first_round(sb, nits=True)
    sb.write("src/x.py", "x = 2\n")
    sb.write("README.md", "more\n")
    sb.commit()
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run
    assert "stop" not in sb.state() or not sb.state()["stop"]


def test_a_moved_base_is_exempt_from_docs_only(sb):
    first_round(sb, nits=True)
    sb.on_base("OTHER.md", "from main\n")
    sb.git("merge", "-q", "--no-edit", "origin/main")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run


def test_fixes_that_grow_the_change_too_much_ask_the_user(sb):
    first_round(sb, nits=True)
    sb.change("big.py", 500, tag="code")
    run = sb.run("brief", "--fix-tokens", "700")
    assert run.code == 3, run
    why = "the fixes after round 1 added 500 lines, over the limit of 400"
    assert stop_line("growth", why) in run.lines, run
    assert run.last.startswith("STOP: stopped early by growth after round 1;"), run
    st = sb.state()
    assert st["outcome"] == "blocked"
    assert st["stop"] == {"rule": "growth", "round": 1, "why": why, "fix_tokens": 700}
    log = (sb.loopdir() / "rounds.jsonl").read_text().splitlines()
    assert json.loads(log[-1]) == {"stop": "growth", "round": 1, "fix_tokens": 700}


@pytest.mark.parametrize(("lines", "stops"), ((10, False), (11, True)))
def test_the_growth_limit_is_a_bound(sb, lines, stops):
    sb.on_base("CLAUDE.md", "Judge growth: 10\n")
    first_round(sb)
    sb.change("big.py", lines, tag="code")
    run = sb.run("brief")
    if stops:
        assert run.code == 3 and sb.state()["stop"]["rule"] == "growth", run
    else:
        assert run.code == 0 and run.last.startswith("Open: round 2"), run


def test_a_project_sets_the_growth_limit(sb):
    sb.on_base("CLAUDE.md", "Judge growth: 1000\n")
    first_round(sb)
    sb.change("big.py", 500, tag="code")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run


@pytest.mark.parametrize("rule", ("docs-only", "growth"))
def test_resume_after_a_stop_judges_the_fixes(sb, rule):
    first_round(sb, nits=True)
    if rule == "growth":
        sb.change("big.py", 500, tag="code")
    else:
        sb.change("NOTES.md", 2, tag="note")
    assert sb.run("brief").code in (0, 3)
    assert sb.state()["stop"]["rule"] == rule
    run = sb.run("resume", "--note", "judge the fixes")
    assert run.code == 0 and run.last.startswith("Open: "), run
    assert sb.state()["passed_stops"] == [rule]
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run
    sb.answer("general", result(9, improvements=[nit("I1")]))
    assert sb.run("save", "general").code == 0
    assert sb.run("round").code == 1
    sb.change("NOTES.md", 3, tag="again")
    run = sb.run("brief")
    if rule == "docs-only":  # the rule the user went past does not stop it again
        assert run.code == 0 and run.last.startswith("Open: round 3"), run
    else:
        assert run.code == 0 and sb.state()["stop"]["rule"] == "docs-only", run


def test_two_dry_counts_from_the_stop_the_user_went_past(sb):
    sb.on_base("CLAUDE.md", "Judge rounds: 5\n")
    sb.start_build()
    assert judge_round(sb, 0, result(9, improvements=[nit("I1")])).code == 0
    assert sb.state()["stop"]["rule"] == "all-nits"
    assert sb.run("resume", "--note", "one more look").code == 0
    run = judge_round(sb, 1, result(9, improvements=[nit("I1")]))
    assert run.code == 1 and "Stopped early" not in run.out, run
    assert sb.state()["outcome"] == "open"


def test_a_judge_to_10_loop_never_stops_early(sb):
    sb.on_base("CLAUDE.md", "Judge to 10: `app.py`\n")
    sb.start_build()
    run = sb.judge({"general": result(9, improvements=[nit("I1")])})
    assert run.code == 1 and run.last.startswith("Fix: 1 item"), run
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 0 and run.last.startswith("Open: round 2"), run


def test_a_build_that_comes_to_touch_a_judge_to_10_path_never_stops_early(sb):
    sb.on_base("CLAUDE.md", "Judge to 10: `secret.py`\n")
    sb.start_build()
    assert sb.state()["scope"]["to"] == "cap"
    sb.change("secret.py", 2, tag="late")
    run = sb.judge({"general": result(9, improvements=[nit("I1")])})
    assert run.code == 1 and run.last.startswith("Fix: 1 item"), run
    assert sb.state()["scope"]["to"] == "ten"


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


def test_the_state_check_refuses_bad_stop_fields(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, improvements=["I1"])}).code == 1
    good = sb.state()
    assert loop.stop_fields_ok(good)
    bad = (
        lambda st: next(iter(st["items"].values())).update(label="major"),
        lambda st: st["rounds"][0].update(labels={"nit": -1}),
        lambda st: st.update(stop={"rule": "bogus", "round": 1, "why": "x"}),
        lambda st: st.update(full_final="yes"),
        lambda st: st.update(high_risk="yes"),
        lambda st: st.update(passed_stops=["bogus"]),
        lambda st: st.update(
            stop={"rule": "growth", "round": 1, "why": "x", "fix_tokens": -1}
        ),
    )
    for i, spoil in enumerate(bad):
        st = json.loads(json.dumps(good))
        spoil(st)
        assert not loop.stop_fields_ok(st), i


# The round cap ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "flags", "budget"),
    (
        ("", (), 4),
        ("", ("--high-risk",), 4),
        ("Judge rounds: 2\n", (), 2),
        ("Judge rounds: 2\n", ("--high-risk",), 2),
        ("Judge rounds: 8\n", ("--high-risk",), 8),
        ("High risk: app.py\n", (), 4),
        ("Judge rules off: round-cap\n", (), 5),
        ("Judge rules off: round-cap\nJudge rounds: 6\n", (), 6),
    ),
)
def test_the_round_cap(sb, lines, flags, budget):
    if lines:
        sb.on_base("CLAUDE.md", lines)
    run = sb.start_build(*flags)
    assert sb.state()["budget"] == budget
    assert sb.state()["high_risk"] is bool(flags)
    assert f"at most {budget} rounds." in run.last


@pytest.mark.parametrize("flags", ((), ("--high-risk",)))
def test_a_high_risk_path_gets_the_same_rounds(sb, flags):
    run = sb.start_build(*flags, rel="auth.py")
    note = (
        "--high-risk no longer changes the number of rounds; a `Judge rounds: N` line "
        "in CLAUDE.md on the base branch sets it for loops started after that"
    )
    assert (note in run.lines) is bool(flags), run
    assert "looks high-risk" not in run.out
    assert "Budget: 4 rounds" in run.lines
    assert sb.state()["high_risk"] is bool(flags)


@pytest.mark.parametrize("kind", ("plan", "build"))
def test_a_new_loop_says_round_one_of_four(sb, kind):
    which = ("plan", "p1") if kind == "plan" else ("build", None)
    sb.start_plan() if kind == "plan" else sb.start_build()
    run = sb.judge({"general": 9}, *which)
    assert run.lines[0].startswith("Round 1 of 4: average 9.0"), run


@pytest.mark.parametrize("budget", (3, 5))
def test_an_open_loop_keeps_its_number_of_rounds(sb, budget):
    scores = [6 + i / 2 for i in range(budget)]
    run = play(sb, "build", budget, scores)
    assert run.lines[0].startswith(f"Round {budget} of {budget}: "), run
    assert (sb.state()["budget"], sb.state()["outcome"]) == (budget, "budget"), run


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


def test_a_loop_started_before_the_choice_keeps_its_full_final_round(sb):
    sb.start_build("--panel", "full")
    assert sb.judge({role: result(9) for role in loop.FULL_PANEL}).code == 1
    st = sb.state()
    del st["full_final"]
    sb.put_state(st)
    sb.change("app.py", 4, tag="fixed")
    run = sb.judge({judge: result(10) for judge in loop.COMBINED})
    assert run.code == 1 and run.last == loop.COMBINED_FINAL, run


def test_a_final_round_never_stops_early(sb):
    full_then_combined(sb, "--full-final")
    assert sb.state()["final"] is True
    sb.change("NOTES.md", 2, tag="note")
    run = sb.run("brief")
    assert run.code == 0 and "Stopped early" not in run.out, run
    st = sb.state()
    assert st["outcome"] == "open" and st["pending"] and "stop" not in st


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


def test_a_closed_brief_asks_for_blockers_under_blocking(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, improvements=["I1"])}).code == 1
    assert sb.state()["closed"] == 1
    sb.change("app.py", 4, tag="fixed")
    run = sb.run("brief")
    marker = run.lines.index("----- brief general r2 -----")
    prompt = "\n".join(run.lines[marker:])
    assert 'label "blocker"' in prompt
    for sentence in re.split(r"(?<=[.:])\s+", prompt):
        if "should" in sentence:
            assert 'under "blocking"' not in sentence, sentence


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


def test_retry_interrupted_round(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    assert sb.save("general", result(9, improvements=["I1"])).code == 0
    script = """
import os
import sys
sys.path.insert(0, sys.argv[1])
import loop
loop.Loop.save = lambda *args, **kwargs: os._exit(73)
loop.main(["round"])
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(sb.kit().parent)], check=False
    )
    assert proc.returncode == 73
    log = sb.loopdir() / "rounds.jsonl"
    record = log.read_bytes()
    assert json.loads(record)["round"] == 1
    assert sb.rounds() == 0
    assert sb.run("round").code == 1
    assert sb.rounds() == 1
    assert log.read_bytes() == record


def test_retry_brief_replaces_interrupted_stop(sb):
    first_round(sb, nits=True)
    sb.change("big.py", 500, tag="code")
    state = sb.loopdir() / "state.json"
    before = state.read_bytes()
    log = sb.loopdir() / "rounds.jsonl"
    counted = log.read_bytes()
    assert sb.run("brief", "--fix-tokens", "700").code == 3
    state.write_bytes(before)
    assert sb.run("brief", "--fix-tokens", "701").code == 3
    assert log.read_bytes().startswith(counted)
    assert [
        json.loads(row) for row in log.read_bytes()[len(counted) :].splitlines()
    ] == [{"stop": "growth", "round": 1, "fix_tokens": 701}]


@pytest.mark.parametrize("point", ["log", "save", "replace"])
@pytest.mark.parametrize("undo", [True, False])
def test_interrupted_brief(sb, point, undo):
    first_round(sb, nits=True)
    sb.change("big.py", 500, tag="code")
    log = sb.loopdir() / "rounds.jsonl"
    counted = log.read_bytes()
    script = """
import os, sys
sys.path.insert(0, sys.argv[1])
import loop
point = sys.argv[2]
replace = os.replace
save = loop.Loop.save
def interrupt(src, dst):
    if dst.name == 'state.json' and point == 'replace':
        os._exit(77)
    replace(src, dst)
    if dst.name == 'rounds.jsonl' and point == 'log':
        os._exit(77)
def before_save(self, *args):
    if point == 'save':
        os._exit(77)
    save(self, *args)
os.replace = interrupt
loop.Loop.save = before_save
loop.main(['brief'])
"""
    assert (
        subprocess.run(
            [sys.executable, "-c", script, str(sb.kit().parent), point]
        ).returncode
        == 77
    )
    assert log.read_bytes() != counted
    if undo:
        sb.change("big.py", 1, tag="small")
        assert sb.run("brief").code == 0
        assert log.read_bytes() == counted
    else:
        assert sb.run("brief").code == 3
        assert len(log.read_bytes().splitlines()) == 2
        stopped = log.read_bytes()
        assert sb.run("resume", "--note", "continue").code == 0
        assert sb.run("brief").code == 0
        assert log.read_bytes() == stopped
