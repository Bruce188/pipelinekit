"""Tests of loop.py: which read a 10 needs in the brief and in save, and what
happens to an answer save refuses for its form."""

from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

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


# Who is asked next ------------------------------------------------------------

HUNKS_TEN = result(10, read="hunks")
NO_JSON = b"The work is fine."
MARKER = re.compile(r"----- (brief|retry) (\S+) r(\d+) -----")
# a score a prompt could ask for
WANTED = re.compile(
    r"(?<![\w.:])(?:10|[0-9](?:\.5)?)(?![\w.:])|\bbelow\b|\bhigher\b|\blower\b"
    r"|\b(?:top|full|perfect) score\b",
    re.I,
)
# numbers in a retry that are no score: a place, a count, the form itself
FORM_NUMBERS = re.compile(
    r"answer \d:|round \d|app\.py:42|criterion 2|UTF-8|outside 0 to 10|step of 0\.5"
)


def prompts(run):
    """{role: (brief or retry, prompt)} of what a command printed."""
    out = {}
    for i, line in enumerate(run.lines):
        hit = MARKER.fullmatch(line)
        if hit:
            end = run.lines.index("----- end -----", i)
            out[hit[2]] = (hit[1], "\n".join(run.lines[i + 1 : end]))
    return out


def briefed(sb):
    sb.start_build()
    run = sb.run("brief")
    assert run.code == 0, run
    return run


def test_a_refused_answer_goes_to_the_same_judge_then_to_a_fresh_one(sb):
    first = prompts(briefed(sb))["general"]
    one = sb.save("general", HUNKS_TEN)
    assert one.code == 3
    assert one.last == (
        "STOP: not a score from general (overall: a 10 without a full read). Next: "
        "send the text above to that same judge as the whole message; write its "
        f"answer to {REL}/judge/in/r1_general.txt, loop.py save general (when that "
        "judge is gone: loop.py brief --fresh general)."
    )
    same = prompts(one)["general"]
    assert same[0] == "retry"
    # only what was missing, not the whole brief again
    assert loop.READ_REST in same[1]
    assert "Read only what you have not read yet" in same[1]
    assert loop.SCHEMA_TEXT not in same[1]

    two = sb.save("general", NO_JSON)
    assert two.code == 3
    assert two.last == (
        "STOP: second miss from general (json: not one JSON object). Next: start one "
        "fresh judge on the brief above; write its answer to "
        f"{REL}/judge/in/r1_general.txt, loop.py save general."
    )
    assert "Start: kit-judge" in two.lines and "Model: opus (T2 judge)" in two.lines
    fresh = prompts(two)["general"]
    assert fresh[0] == "brief"
    assert loop.SCHEMA_TEXT in fresh[1] and loop.FRESH_JUDGE in fresh[1]
    assert f"- answer 1: {loop.READ_REST}" in fresh[1]
    assert f"- answer 2: {loop.MISSED[loop.NOT_ONE_OBJECT]}" in fresh[1]
    for run in (one, two):
        assert "ask the user" not in run.last

    three = sb.save("general", HUNKS_TEN)
    assert (three.code, prompts(three)) == (3, {})
    assert three.last == (
        "STOP: miss 3 from general (overall: a 10 without a full read). Next: ask the "
        "user (the skill's options for a last miss); a fresh judge for this role "
        "needs their yes."
    )
    # with that yes, `brief` prints a prompt that names all three answers
    after = prompts(sb.run("brief"))["general"]
    assert "- answer 3: " in after[1]
    texts = [first[1], same[1], fresh[1], after[1]]
    assert len(set(texts)) == 4

    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 0


def test_brief_never_prints_the_same_prompt_again_after_a_miss(sb):
    first = prompts(briefed(sb))
    one = sb.save("general", HUNKS_TEN)
    again = sb.run("brief")
    assert prompts(again) == prompts(one) != first
    assert loop.GONE.format(role="general") in again.lines
    two = sb.save("general", HUNKS_TEN)
    assert prompts(sb.run("brief")) == prompts(two)
    status = sb.run("status")
    assert "loop.py brief prints what goes to general next" in status.last
    assert "ask the user" not in status.last
    run = sb.run("round")
    assert run.code == 3 and "loop.py brief prints what goes to a judge" in run.last


def test_a_judge_that_is_gone_leaves_one_fresh_judge(sb):
    briefed(sb)
    refused = sb.run("brief", "--fresh", "general")
    assert refused.code == 2, refused
    assert sb.save("general", HUNKS_TEN).code == 3
    fresh = sb.run("brief", "--fresh", "general")
    assert fresh.code == 0, fresh
    kind, text = prompts(fresh)["general"]
    assert kind == "brief" and f"- answer 1: {loop.READ_REST}" in text
    assert sb.run("brief", "--fresh", "general").code == 2
    assert prompts(sb.run("brief"))["general"] == (kind, text)
    run = sb.save("general", HUNKS_TEN)
    assert run.code == 3 and "ask the user" in run.last, run


def test_fresh_prints_only_the_judge_it_names(sb):
    sb.two_judges()
    briefed(sb)
    assert sb.save("general", NO_JSON).code == 3
    assert set(prompts(sb.run("brief", "--fresh", "general"))) == {"general"}
    assert sb.run("brief", "--fresh", "tests").code == 2
    assert sb.run("brief", "--fresh", "--name").code == 2


def test_a_codex_run_cannot_be_continued_so_its_retry_is_a_fresh_one(sb):
    sb.fake_codex()
    sb.on_base("CLAUDE.md", "Judges: general\nSecond family: codex\n")
    briefed(sb)
    source = sb.loopdir() / "judge" / "in" / "r1_codex.prompt.txt"
    before = source.read_text()
    one = sb.save("codex", HUNKS_TEN)
    assert prompts(one)["codex"][0] == "brief"
    assert any(line.startswith("Run: codex exec ") for line in one.lines)
    assert source.read_text() == prompts(one)["codex"][1] + "\n" != before
    assert "ask the user" in sb.save("codex", HUNKS_TEN).last


def test_a_plan_judge_is_asked_for_the_rest_of_the_plan(sb):
    sb.start_plan()
    assert sb.run("brief").code == 0
    run = sb.save("general", result(10, read="part"), "plan", "p1")
    assert loop.READ_PLAN in prompts(run)["general"][1]


def test_a_part_read_of_a_closed_round_asks_for_the_rest_of_the_delta(sb):
    closed_round(sb, "changes")
    run = sb.save("general", result(10, read="part"))
    assert loop.READ_DELTA in prompts(run)["general"][1]


BAD_FORMS = {
    loop.TEN_NOT_FULL: HUNKS_TEN,
    loop.BELOW_NO_ITEM: result(9, improvements=[item("I1", needed_for_10=False)]),
    loop.TEN_WITH_OPEN: result(10, improvements=["I1"]),
    loop.TEN_WITH_BLOCKING: result(10, blocking=["B1"]),
    loop.TEN_WITH_SERIOUS: result(10, improvements=[item("I1", about="money")]),
    loop.NO_PLACE: result(9, improvements=[item("I1", evidence="somewhere")]),
    loop.NOT_A_VERDICT: result(9, verdict="fine"),
    loop.APPROVE_WITH_CATCH: result(9, verdict="APPROVE"),
    loop.NOT_AN_ABOUT: result(9, improvements=[item("I1", about="speed")]),
    loop.NOT_A_LABEL: result(9, improvements=[item("I1", label="big")]),
    loop.WRONG_LIST: result(9, improvements=[item("I1", label="blocker")]),
    loop.NOT_ONE_OBJECT: NO_JSON,
    loop.NOT_UTF8: b"\xff\xfe",
    loop.MISSING: result(9, win=None),
    loop.OUT_OF_RANGE: result(11, improvements=["I1"]),
    loop.NOT_HALF_STEP: result(9.25),
}


@pytest.mark.parametrize("why", BAD_FORMS, ids=str)
def test_a_retry_says_what_was_missing_and_no_score(sb, why):
    before = prompts(briefed(sb))["general"][1].splitlines()
    one = sb.save("general", BAD_FORMS[why])
    assert one.code == 3 and why in one.last, one
    entry = json.loads(sb.stored("general", ext="meta").read_text())["refused"][0]
    assert entry["missing"]
    same = prompts(one)["general"][1]
    assert entry["missing"] in same
    fresh = prompts(sb.save("general", BAD_FORMS[why]))["general"][1].splitlines()
    added = [line for line in fresh if line not in before]
    assert f"- answer 1: {entry['missing']}" in added
    if why in (loop.NOT_AN_ABOUT, loop.NOT_A_LABEL, loop.NOT_UTF8):
        # Check the numeric suffix and paths exactly. They are data, not scores.
        for line in (
            "- [Refused1-2] blocking, about other",
            *(f"  evidence: {REL}/judge/r1_general.refused{k}.txt:1" for k in (1, 2)),
        ):
            assert added.count(line) == 1
            added.remove(line)
    for text in (same, "\n".join(added)):
        text = FORM_NUMBERS.sub("", text)
        assert not WANTED.search(text), WANTED.search(text)
        assert loop.NO_WANTED_SCORE in text


def test_every_reason_about_the_items_has_its_own_words():
    for why in (
        loop.BELOW_NO_ITEM,
        loop.TEN_WITH_OPEN,
        loop.TEN_WITH_BLOCKING,
        loop.TEN_WITH_SERIOUS,
        loop.SERIOUS_LATER,
        loop.NO_PLACE,
        loop.NOT_AN_OWNER_KIND,
    ):
        assert why in loop.WHY_PHRASES and why in loop.MISSED


# The serious items of a refused answer ----------------------------------------


def on(about, x="I1", **extra):
    return item(x, about=about, **extra)


def truncated(data):
    """An answer cut off after its items."""
    return data[: data.index(b'"win"')]


SERIOUS_FORMS = {
    "a blocker next to a 10": (result(10, blocking=["B1"]), "B1"),
    "a blocker on part of the work": (
        result(9, blocking=[item("B1", evidence="somewhere")]),
        "B1",
    ),
    "correctness": (result(10, improvements=[on("correctness")]), "I1"),
    "security under later": (
        result(9, improvements=["I2"], later=[on("security", label="nit")], win=None),
        "I1",
    ),
    "money as a nit": (
        result(9, improvements=[on("money", label="nit")], risk=3),
        "I1",
    ),
    "a fence around it": (
        b"```json\n" + result(9, blocking=["B1"]) + b"\n```",
        "B1",
    ),
    "a cut-off answer": (truncated(result(9, blocking=["B1"])), "B1"),
    "an item cut off itself": (
        b'{"overall": 6, "blocking": [{"id": "B1", "label": "blocker", "problem": "x',
        "Refused1",
    ),
    "single quotes": (
        b"{'overall': 7, 'improvements': [{'id': 'I1', 'about': 'security'}]}",
        "Refused1",
    ),
    "a blocker that is text": (
        result(9, improvements=["I2"]).replace(
            b'"blocking": []', b'"blocking": ["it leaks"]'
        ),
        "Refused1",
    ),
}


@pytest.mark.parametrize("name", SERIOUS_FORMS)
def test_a_serious_item_of_a_refused_answer_is_not_dropped(sb, name):
    data, item_id = SERIOUS_FORMS[name]
    briefed(sb)
    run = sb.save("general", data)
    assert run.code == 3, run
    held = run.lines[run.lines.index(loop.HELD_NOW) + 1]
    assert held.startswith(f"  [general {item_id}"), run
    status = sb.run("status")
    assert f"holds [general {item_id}]" in status.out, status
    # the later answer gives 10 and names nothing
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert run.code == 1 and run.last.startswith("Fix: 1 item (1 serious"), run
    assert any(line.startswith(f"  [general {item_id}") for line in run.lines), run
    assert "from a refused answer" in run.out
    assert loop.serious_open(sb.state()) == [f"general:{item_id}"]
    assert sb.stored("general", ext="refused1.txt").read_bytes() == data


@pytest.mark.parametrize(
    "data",
    [
        NO_JSON,
        HUNKS_TEN,
        b"",
        b"Overall 10. No blocking items.",
        b"Overall: 10/10\r\n\r\nNo findings.\r\n",
        b"# Verdict\n\n**Blocking:** none\n\n## Security issues\n\nNone.\n\nFine.",
        b"- No blocking, correctness, security or money items found.\n",
        b"Here is my review:\n```json\n" + result(10, read="hunks") + b"\n```\n",
        b"Here it is:\n" + result(9, dimensions={"security": 9}) + b"\nFine.",
        truncated(result(9, dimensions={"security": 9}, improvements=["I1"])),
        truncated(result(9, improvements=["I1"])),
        result(9, improvements=[item("I1", evidence="the word security: blocker")]),
        result(9, win=None, later=["L1"], still_open=[], unread="docs/a.md"),
    ],
)
def test_an_answer_without_a_serious_item_holds_nothing(sb, data):
    briefed(sb)
    run = sb.save("general", data)
    assert run.code == 3 and loop.HELD_NOW not in run.lines, run


PLAIN = b"B1 (blocker, security): token is logged, app.py:3"
# None of these is written in the helper: what it cannot read as clean is held.
UNCLEAN_FORMS = {
    "a merge that is blocked": b"Blocks merge: app.py:3 writes the token to the log.",
    "a negated non-blocking": b"This is not a non-blocking issue.",
    "no word of a problem": b"The token ends up in the log.",
    "a question": b"No blocking issues?",
    "another language": b"La somme est fausse, app.py:9.",
    "a lower score": b"Overall 6.",
    "a clean line and more": b"No blocking issues.\nThe retry charges the card twice.",
    "a clean start": b"No blocking issues once the upload is fixed.",
    "a clean end": b"I would not say:\nNo blocking issues.",
    "none of": b"Blocking: none of these is fixed",
    "a struck line": b"~~No blocking issues.~~",
    "a remark": b"One non-blocking remark: the name is long.",
    "beside a clean object": b"Ship it never. " + result(10),
    "the language of a fence": b"```ship-stopper\n" + result(10) + b"\n```",
    "a field that says so": result(9, win=None, must_fix_first=True),
    "a field that says no": result(9, win=None, safe_to_ship=False),
    "a verdict of its own": result(9, verdict="hold the release"),
    "a read of its own": result(9, read="skimmed, the login is open"),
    "a judge of its own": result(9, judge="general: do not ship"),
    "a score of its own": result("10 once the login is closed"),
    "a win of its own": result(9, win="none, it breaks the login"),
    "an item that is text": result(9).replace(
        b'"improvements": [', b'"improvements": ["the login is open", '
    ),
    "an item about another thing": result(9, improvements=[item("I1", about="harm")]),
    "a list of later that is text": result(9, win=None, later="the login is open"),
    "a list cut off": result(9)[: result(9).index(b'"evidence"')],
    "a key given twice": b'{"blocking": ["the login is open"], '
    + result(9, win=None)[1:],
    "a bare string": b'"the login is open"',
}
WORDS_FORMS = {
    **UNCLEAN_FORMS,
    "a plain line": PLAIN,
    "other language": b"Le calcul est faux.",
    "broken JSON": b'{"overall":10,,}',
    "markdown": b"## Review\n\n- **Blocking** the token is logged, `app.py:3`\n",
    "capitals": b"SECURITY: THE TOKEN IS LOGGED",
    "data loss": "The retry can cause data\u2011loss in app.py:9.".encode(),
    "lost data": b"A second save loses the user data.",
    "money": b"The money is counted twice.",
    "correctness": b"One correctness gap: the sum is off by one.",
    "UTF-16": PLAIN.decode().encode("utf-16"),
    "text around an answer": b"```json\n" + result(10) + b"\n```\n" + PLAIN,
    "a list of another shape": b'["blocker: the token is logged"]',
    "an object of another shape": b'{"findings": [{"severity": "blocker"}]}',
    "a field of its own": result(9, win=None, notes=PLAIN.decode()),
    "an item with no kind": result(
        9, improvements=[item("I1", about=None, problem="a security gap")]
    ),
    # a negation that may be none
    "a missing check": b"There is no security check on the upload.",
    "an exception": b"No blocking issues. Except one: the token is logged.",
    "a wrapped line": b"I cannot say there are\nno blocking issues.",
    "a negation and more": b"No blocking items. The security is weak.",
    "two lines": b"Blocking: none\nSecurity: the token is logged",
}


@pytest.mark.parametrize("name", WORDS_FORMS)
def test_a_refused_answer_that_is_not_clean_is_not_dropped(sb, name):
    data = WORDS_FORMS[name]
    briefed(sb)
    run = sb.save("general", data)
    assert run.code == 3, run
    held = run.lines[run.lines.index(loop.HELD_NOW) + 1]
    assert held.startswith("  [general Refused1"), run
    assert "cannot be read as clean" in held, run
    assert f"{REL}/judge/r1_general.refused1.txt" in held, run
    assert sb.stored("general", ext="refused1.txt").read_bytes() == data
    # a later clean 10 does not end the loop
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert run.code == 1 and run.last.startswith("Fix: 1 item (1 serious"), run
    assert any(line.startswith("  [general Refused1") for line in run.lines), run
    assert loop.serious_open(sb.state()) == ["general:Refused1"]
    # the user's decision closes it, as for any item held
    settle = ("settle", "general", "Refused1", "--note", "x", "--done")
    assert sb.run(*settle, "--user-ok").code == 0
    assert loop.serious_open(sb.state()) == []


def test_each_refused_text_is_held_on_its_own(sb):
    briefed(sb)
    assert sb.save("general", PLAIN).code == 3
    assert sb.save("general", b"Money is counted twice.").code == 3
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    # and a text of the next round does not replace one that is still open
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    assert sb.save("general", b"A blocker is left.").code == 3
    assert sb.save("general", 10).code == 0
    sb.run("round")
    items = sb.state()["items"].values()
    assert [it["evidence"].rpartition("/")[2] for it in items] == [
        "r1_general.refused1.txt:1",
        "r1_general.refused2.txt:1",
        "r2_general.refused1.txt:1",
    ]


def test_changed_work_does_not_overwrite_a_kept_text(sb):
    briefed(sb)
    assert sb.save("general", PLAIN).code == 3
    sb.change("app.py", 7, tag="new")
    assert sb.run("brief").code == 0
    assert sb.save("general", b"Money is counted twice.").code == 3
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    held = sb.state()["items"].values()
    names = [it["evidence"].rpartition("/")[2].partition(":")[0] for it in held]
    texts = [(sb.loopdir() / "judge" / name).read_bytes() for name in names]
    assert texts == [PLAIN, b"Money is counted twice."]


def test_a_long_refused_text_is_read_quickly():
    start = time.monotonic()
    parts = (
        "\n",
        "#",
        "- ",
        "no ",
        "blocking\n",
        "money, ",
        "none. ",
        "`",
        '"',
        "{",
        "[",
    )
    for part in parts:
        raw = (part * (200_000 // len(part))).encode()
        loop.serious_of(raw, "general", True, (), "x")
    assert time.monotonic() - start < 10


def test_a_held_item_takes_a_fix_and_a_judge_to_close(sb):
    briefed(sb)
    assert sb.save("general", result(10, blocking=["B1"])).code == 3
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    run = sb.run("brief")
    assert run.code == 2 and "nothing changed since round 1" in run.last, run
    sb.change("app.py", 5, tag="r2")
    # the judge at 10 is not skipped, and its brief names the item
    run = sb.run("brief")
    assert sb.state()["pending"]["modes"] == {"general": "changes"}
    text = prompts(run)["general"][1]
    assert loop.HELD_OPEN in text and "  problem: problem B1" in text
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert (run.code, sb.state()["outcome"]) == (0, "done"), run


def test_a_held_item_waits_for_the_user_after_the_last_round(sb):
    briefed(sb)
    sb.set_state(budget=1)
    assert sb.save("general", result(10, improvements=[on("money")])).code == 3
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert (run.code, sb.state()["outcome"]) == (3, "blocked"), run
    assert sb.run("accept", "--note", "x").code == 3
    settle = ("settle", "general", "I1", "--note", "x", "--done")
    assert sb.run(*settle).code == 3
    assert sb.run(*settle, "--user-ok").code == 0
    assert loop.serious_open(sb.state()) == []


@pytest.mark.parametrize("old", [False, True], ids=["new", "old"])
def test_a_loop_judged_to_ten_does_not_end_on_a_held_item(sb, old):
    sb.old_loop = old
    briefed(sb)
    sb.set_state(scope={"to": "ten", "why": "test"}, budget=1)
    data = (
        result(10, blocking=["B1"]) if old else result(10, improvements=[on("money")])
    )
    assert sb.save("general", data).code == 3
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert (run.code, sb.state()["outcome"]) == (1, "open"), run


def held_after(sb, *answers, final):
    """The open items after these refused answers and the counted one."""
    briefed(sb)
    for data in answers:
        assert sb.save("general", data).code == 3
    assert sb.save("general", final).code == 0
    assert sb.run("round").code == 1
    items = sb.state()["items"]
    return {
        key: (it["kind"], it["about"], it["problem"])
        for key, it in items.items()
        if it["open"]
    }


def test_the_same_item_in_a_later_answer_is_one_item(sb):
    vague = result(9, blocking=[item("B1", evidence="somewhere")])
    found = held_after(sb, vague, vague, final=result(9, blocking=["B1"]))
    assert found == {"general:B1": ("blocking", "other", "problem B1")}
    assert sb.state()["items"]["general:B1"]["evidence"] == "evidence B1 at app.py:1"
    assert "refused" not in sb.state()["items"]["general:B1"]


def test_a_later_answer_cannot_make_an_item_less_serious(sb):
    found = held_after(
        sb,
        result(10, blocking=[item("X1", about="security")]),
        final=result(9, improvements=["X1"]),
    )
    assert found == {"general:X1": ("blocking", "security", "problem X1")}


def test_a_fresh_judge_with_the_same_id_does_not_replace_the_item(sb):
    other = item("B1", problem="another thing")
    found = held_after(
        sb,
        result(10, blocking=["B1"]),
        result(10, blocking=[item("B1", problem="a third thing")]),
        final=result(9, blocking=[other]),
    )
    assert found == {
        "general:B1": ("blocking", "other", "another thing"),
        "general:B1-2": ("blocking", "other", "problem B1"),
        "general:B1-3": ("blocking", "other", "a third thing"),
    }


def test_an_open_item_of_an_earlier_round_keeps_its_id(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, blocking=["B1"])}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    worded = item("B1", problem="still there, in other words")
    assert sb.save("general", result(10, blocking=[worded])).code == 3
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    st = sb.state()
    assert list(st["items"]) == ["general:B1"]
    assert st["items"]["general:B1"]["problem"] == "problem B1"
    assert st["items"]["general:B1"]["last"] == 2
    assert loop.serious_open(st) == ["general:B1"]


def test_a_combined_judge_holds_the_item_of_its_role(sb):
    raw = result(10, blocking=["B1"]).replace(b'"id": "B1"', b'"id": "tests:B1"')
    (named,) = loop.serious_of(raw, "correctness+tests", True, (), "x")
    assert (named["role"], named["id"]) == ("tests", "B1")
    raw = result(10, blocking=["B1"])
    (bare,) = loop.serious_of(raw, "correctness+tests", True, (), "x")
    assert (bare["role"], bare["id"]) == ("correctness", "B1")


def test_changed_work_drops_neither_the_item_nor_the_tokens(sb):
    briefed(sb)
    run = sb.save("general", result(10, blocking=["B1"]), which=("--tokens", "4000"))
    assert run.code == 3, run
    sb.change("app.py", 7, tag="new")
    run = sb.run("brief")
    assert run.code == 0 and prompts(run)["general"][0] == "brief", run
    assert "4000 tokens" in sb.run("status").out
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["general:B1"]


def test_accept_and_abandon_do_not_drop_it(sb):
    sb.start_build()
    assert sb.judge({"general": result(9, blocking=["B2"])}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    assert sb.save("general", result(10, blocking=["B1"])).code == 3
    run = sb.run("accept", "--note", "x")
    assert run.code == 3 and "[general B1" in run.out, run
    run = sb.run("abandon", "--note", "x")
    assert run.code == 3 and "No issue yet: open item [general B1]" in run.lines, run
    # still open when the judge then gives a 10
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["general:B1"]


# What the retries cost --------------------------------------------------------


def test_status_shows_the_retries_and_their_tokens(sb):
    briefed(sb)
    assert not any(x.startswith("Refused answers") for x in sb.run("status").lines)
    sb.save("general", HUNKS_TEN, which=("--tokens", "4000"))
    sb.save("general", NO_JSON)
    want = [
        "Refused answers: 2, each a judge run in the cost so far "
        "(references/refused-answers.md)",
        "  r1 general, answer 1: overall: a 10 without a full read; 4000 tokens",
        "  r1 general, answer 2: json: not one JSON object; tokens estimated",
    ]
    lines = sb.run("status").lines
    at = lines.index(want[0])
    assert lines[at : at + 3] == want
    assert "(2 judge runs, 1 estimated)" in lines[at - 1]
    data = json.loads(sb.run("status", "--json").out)
    assert [(x["answer"], x["tokens"]) for x in data["refused"]] == [
        (1, 4000),
        (2, None),
    ]
    assert data["retries"] == {"general": "fresh"}
    assert data["cost"]["runs"] == 2 and data["cost"]["spent"] > 4000
    # still there once the round is counted
    assert sb.save("general", 9, which=("--tokens", "100")).code == 0
    sb.run("round")
    after = json.loads(sb.run("status", "--json").out)
    assert after["refused"] == data["refused"] and after["retries"] == {}
    assert after["cost"]["spent"] == data["cost"]["spent"] + 100


def test_the_retries_count_towards_the_token_budget(sb):
    briefed(sb)
    limit = sb.state()["token_budget"]["limit"]
    sb.save("general", HUNKS_TEN, which=("--tokens", limit))
    serious = result(9, improvements=[on("money")])
    assert sb.save("general", serious, which=("--tokens", "100")).code == 0
    run = sb.run("round")
    assert (run.code, sb.state()["outcome"]) == (3, "spent"), run


def refused_entry(**fields):
    entry = {
        "round": 1,
        "judge": "general",
        "briefed": "x",
        "answer": 1,
        "reason": "r",
        "missing": "m",
        "items": [],
    }
    return {**entry, **fields}


HELD = {**item("B1"), "role": "general", "kind": "blocking", "label": "blocker"}


def test_a_state_with_refused_answers_loads(sb):
    briefed(sb)
    sb.set_state(refused=[refused_entry(items=[HELD], tokens=5)])
    assert sb.run("status").code == 0


@pytest.mark.parametrize(
    "refused",
    [
        "text",
        [1],
        [refused_entry(round=0)],
        [refused_entry(judge="nobody")],
        [refused_entry(tokens=-1)],
        [refused_entry(missing=None)],
        [refused_entry(items=["B1"])],
        [refused_entry(items=[{**HELD, "id": "b 1"}])],
        [refused_entry(items=[{**HELD, "about": "speed"}])],
    ],
)
def test_a_damaged_record_is_no_loop_state(sb, refused):
    briefed(sb)
    sb.set_state(refused=refused)
    run = sb.run("status")
    assert run.code == 2 and "is not a readable loop state" in run.last, run


PAGE = Path(__file__).resolve().parents[1] / "references" / "refused-answers.md"


def test_the_page_on_refused_answers_says_what_the_helper_does():
    text = " ".join(PAGE.read_text(encoding="utf-8").split())
    for words in (
        "`----- retry <role> r<N> -----`",
        "`loop.py brief --fresh <role>`",
        "with the tokens of that answer alone",
        "never which score is wanted",
        "No prompt goes out twice",
        "`Held open from this answer`",
        "It stays open whatever a later answer says",
        "`Refused answers:`",
        "towards the token budget",
        "empty or whitespace-only",
        "loop.py accept --note",
    ):
        assert words in text, words


def test_brief_names_the_way_to_end_after_a_false_alarm(sb):
    briefed(sb)
    assert sb.save("general", PLAIN).code == 3
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert (
        sb.run(
            "settle", "general", "Refused1", "--note", "x", "--done", "--user-ok"
        ).code
        == 0
    )
    run = sb.run("brief")
    assert "loop.py accept --note" in run.last.partition("Next: ")[2], run
    assert sb.run("accept", "--note", "false alarm").code == 0
    assert sb.state()["outcome"] == "accepted"
    assert len(sb.state()["rounds"]) == 1


@pytest.mark.parametrize("data", ["\u00a0\u3000".encode(), b"", b"   ", b" \n\t"])
def test_empty_answer_needs_a_valid_retry_but_holds_no_item(sb, data):
    briefed(sb)
    assert sb.save("general", data).code == 3
    assert sb.run("round").code == 3
    assert sb.state()["rounds"] == []
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 0
    assert sb.state()["outcome"] == "done"
    assert sb.state()["items"] == {}


@pytest.mark.parametrize("plan", [False, True])
def test_pending_refusal(sb, plan):
    which = ("plan", "p1") if plan else ("build", None)
    if plan:
        sb.start_plan()
    else:
        sb.start_build()
    assert sb.run("brief").code == 0
    assert sb.save("general", PLAIN, *which).code == 3
    before = sb.state(*which)
    assert "Open items: 1 (" in sb.run("status").out
    assert json.loads(sb.run("status", "--json").out)["open"] == ["general:Refused1"]
    assert "1 item open (1 blocking)" in sb.run("leftovers").out
    args = ("settle", "general", "Refused1", "--done", "--note", "false alarm")
    assert sb.run(*args).code == 3
    assert sb.state(*which) == before
    assert sb.run(*args, "--user-ok").code == 0
    assert json.loads(sb.run("status", "--json").out)["open"] == []
    assert sb.save("general", 10, *which).code == 0
    assert sb.run("round").code == 0
    assert not loop.serious_open(sb.state(*which))


@pytest.mark.parametrize(
    "data",
    [
        result(later=[item("L1", label="blocker")]),
        *[
            result(later=[item("L1", about=a)])
            for a in ("security", "money", "correctness", "data loss")
        ],
        result(blocking=["B1"]).replace(
            b'"improvements":', b'"blocking": [], "improvements":'
        ),
    ],
    ids=["blocker", "security", "money", "correctness", "data loss", "duplicate"],
)
def test_hidden_serious_item(sb, data):
    briefed(sb)
    run = sb.save("general", data)
    assert run.code == 3 and "Held open from this answer" in run.out, run
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state())


@pytest.mark.parametrize("label", ["nit", "should"])
def test_honest_later_item(sb, label):
    briefed(sb)
    assert sb.save("general", result(later=[item("L1", label=label)])).code == 0


@pytest.mark.parametrize("plan", [False, True])
def test_refusals_across_changed_work_and_rounds(sb, plan):
    which = ("plan", "p1") if plan else ("build", None)
    if plan:
        sb.start_plan()
    else:
        sb.start_build()
    assert sb.run("brief").code == 0
    assert sb.save("general", PLAIN, *which).code == 3
    assert sb.save("general", b"Another problem", *which).code == 3

    def check_open():
        assert "Open items: 2 (" in sb.run("status").out
        assert "2 items open (2 blocking)" in sb.run("leftovers").out
        assert set(json.loads(sb.run("status", "--json").out)["open"]) == {
            "general:Refused1",
            "general:Refused1-2",
        }
        for key in ("Refused1", "Refused1-2"):
            assert sb.run("settle", "general", key, "--done", "--note", "x").code == 3

    check_open()
    if plan:
        (sb.loopdir(*which) / "plan.md").write_text("# Plan\nChanged step")
    else:
        sb.git("push", "origin", "HEAD:main")
        sb.change("app.py", 6)
    run = sb.run("brief")
    assert run.code == 0 and (plan or "base moved" in run.out), run
    check_open()
    assert sb.save("general", 10, *which).code == 0
    assert sb.run("round").code == 1
    check_open()
    if plan:
        (sb.loopdir(*which) / "plan.md").write_text("# Plan\nOne more step")
    else:
        sb.change("app.py", 9)
    assert sb.run("brief").code == 0
    assert sb.save("general", result(9, read="part", blocking=["B1"]), *which).code == 0
    sb.run("round")
    assert len(sb.state(*which)["rounds"]) == 2
    assert "Open items: 3 (" in sb.run("status").out
    assert "3 items open (3 blocking)" in sb.run("leftovers").out
    assert len(json.loads(sb.run("status", "--json").out)["open"]) == 3
    run = sb.run("accept", "--note", "x")
    assert run.code == 3 and "3 items" in run.out, run


@pytest.mark.parametrize("key", ["Blocking", "findings"])
@pytest.mark.parametrize("single", [True, False])
def test_misplaced_items(sb, key, single):
    briefed(sb)
    entry = (
        item("X1", about="security", label="should")
        if key == "findings"
        else item("X1")
    )
    data = result(**{key: entry if single else [entry]})
    run = sb.save("general", data)
    assert run.code == 3, run
    assert key in run.out and '"blocking"' in run.out and '"improvements"' in run.out
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["general:X1"]


@pytest.mark.parametrize(
    "where", ["top", "answers", "improvements", "later", "blocking"]
)
@pytest.mark.parametrize(
    "value",
    [
        "SQL injection at app.py:1",
        item("X1", label="blocker", about="security"),
        [item("X1", label="blocker", about="security")],
        "",
        [],
        {},
        None,
        "  ",
        0,
        False,
    ],
)
def test_unknown_content(where, value):
    data = json.loads(result())
    target = data
    if where == "answers":
        target = data[where]
    elif where != "top":
        target = item("I1", label="nit", about="other", needed_for_10=False)
        if where == "blocking":
            target["label"] = "blocker"
            data.update(overall=9, verdict="CHANGES")
        data.setdefault(where, []).append(target)
    target["findings"] = value
    raw = json.dumps(data).encode()
    if value is None or value in ("", [], {}, "  "):
        assert loop.check_result(raw, "general", about={})
        return
    with pytest.raises(loop.NoScore, match="findings"):
        loop.check_result(raw, "general", about={})
    held = loop.serious_of(raw, "general", True, (), "answer.json")
    assert any(e["id"] != "I1" for e in held)
    if isinstance(value, (list, dict)):
        assert any(e["id"] == "X1" for e in held)
    if isinstance(value, str):
        assert any(e["evidence"] == "answer.json:1" for e in held)


@pytest.mark.parametrize("key", ["Blocking", "findings", "answers"])
def test_misplaced_blocker_stays_open(sb, key):
    briefed(sb)
    data = json.loads(result())
    if key == "answers":
        data[key]["blocking"] = [item("X1")]
    else:
        data[key] = "SQL injection at app.py:1"
    raw = json.dumps(data).encode()
    assert sb.save("general", raw).code == 3
    assert sb.stored("general", ext="refused1.txt").read_bytes() == raw
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == [
        "general:X1" if key == "answers" else "general:Refused1"
    ]


def test_all_documented_result_fields():
    raw = result(
        9,
        judge="general",
        dimensions={"custom dimension": 9},
        blocking=[item("B1", pr=2, owner_kind="none", about="security")],
        improvements=[item("I1", pr=2, owner_kind="none", needed_for_10=False)],
        later=[item("L1", pr=2, owner_kind="none")],
        still_open=["B1"],
        read="part",
        unread="docs",
    )
    checked = loop.check_result(
        raw, "general", open_ids=["B1"], prs=[2], kinds=["scope"], about={}
    )
    assert checked["overall"] == 9


def test_blocker_in_any_field():
    rng = random.Random(506)
    fields = [
        "id",
        "problem",
        "fix",
        "check",
        "evidence",
        "label",
        "about",
        "pr",
        "needed_for_10",
        "owner_kind",
    ]
    for name in ("blocking", "improvements", "later"):
        for field in rng.sample(fields, len(fields)):
            for depth in (0, rng.randint(2, 12)):
                data = json.loads(result())
                target = item("I1", label="nit", about="other", needed_for_10=False)
                if name == "blocking":
                    target["label"] = "blocker"
                data[name] = [target]
                value = item("X1", label="blocker", problem="orders lost")
                for _ in range(depth):
                    value = rng.choice([[value], {"details": value}])
                target[field] = value
                raw = json.dumps(data).encode()
                with pytest.raises(loop.NoScore, match=field):
                    loop.check_result(raw, "general", about={})
                held = loop.serious_of(raw, "general", True, (), "answer.json")
                assert any(
                    e["problem"] == "orders lost" and e["id"].startswith("Refused")
                    for e in held
                ), (name, field, held)


@pytest.mark.parametrize("field", ["pr", "owner_kind", "needed_for_10"])
def test_nested_findings_survive_clean_retry(sb, field):
    briefed(sb)
    nit = item("I1", label="nit", about="other", needed_for_10=False)
    nit[field] = {
        "notes": [
            item("X1", label="blocker", problem="orders lost"),
            "the login is open",
        ]
    }
    run = sb.save("general", result(improvements=[nit]))
    assert run.code == 3 and "orders lost" in run.out and "the login is open" in run.out
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 1
    assert loop.serious_open(sb.state()) == ["general:Refused1", "general:Refused2"]


def test_misplaced_findings_in_the_rest_of_the_form():
    blocker = item("X1", label="blocker", problem="orders lost")
    for scope in ("result", "answers"):
        for key in loop.FIELD_TYPES[scope]:
            data = json.loads(result())
            target = data if scope == "result" else data["answers"]
            target[key] = blocker
            raw = json.dumps(data).encode()
            with pytest.raises(loop.NoScore):
                loop.check_result(raw, "general", about={})
            held = loop.serious_of(raw, "general", True, (), "answer.json")
            assert [(e["id"], e["problem"]) for e in held] == [
                ("Refused1", "orders lost")
            ], key


def test_each_misplaced_text_is_held():
    raw = result(
        read="login bypass",
        verdict="lost updates",
        still_open=["orders lost", "duplicate charges"],
    )
    held = loop.serious_of(raw, "general", True, (), "answer.json")
    assert len(held) == 4
    for problem in ("login bypass", "lost updates", "orders lost", "duplicate charges"):
        assert any(problem in e["problem"] for e in held)


@pytest.mark.parametrize("fields", [{}, {"problem": "same"}])
def test_distinct_refused_blockers_survive_a_clean_answer(sb, fields):
    def refused(path):
        blocker = dict(label="blocker", evidence=path, **fields)
        return result(9, improvements=[item("I1", label="nit", pr=blocker)])

    held_after(sb, refused("a.py:1"), refused("b.py:1"), final=result())
    items = sb.state()["items"]
    assert sorted(items[k]["evidence"] for k in loop.serious_open(sb.state())) == [
        "a.py:1",
        "b.py:1",
    ]


@pytest.mark.parametrize("earlier", [False, True])
def test_random_refused_sequences_keep_each_distinct_item_once(earlier):
    rng = random.Random(506)
    fields = ("problem", "evidence", "fix", "check", "kind", "label", "about", "pr")
    for _ in range(40):
        st = {"items": {}, "refused": []}
        if earlier:
            st["items"]["general:B1"] = dict(
                first=1, last=1, open=True, settled={}, problem="old"
            )
        # None of these evidence strings names a file. An earlier shown
        # id wins, otherwise only problem and PR distinguish these rows.
        expected = {}
        for n in range(20):
            data = {
                k: rng.choice([None, "same", "other"])
                for k in fields[:4]
                if rng.randrange(2)
            }
            data.update(
                id="B1",
                about=rng.choice(["other", "security"]),
                pr=rng.choice([1, 2, None]),
            )
            held = loop.held_item("blocking", data, "general", 1, True, (1, 2))
            identity = "shown" if earlier else (held["problem"], held.get("pr"))
            first = expected.setdefault(identity, held.copy())
            if held["about"] == "security":
                first["about"] = "security"
            st["refused"].append(
                dict(round=2, judge="general", answer=str(n), items=[held])
            )
        loop.hold_items(st, 2, set(st["items"]))
        actual = [
            tuple(it.get(k) for k in fields)
            for it in st["items"].values()
            if it["open"]
        ]
        assert set(actual) == {
            tuple(v.get(k) for k in fields) for v in expected.values()
        }
        assert len(actual) == len(expected)


def test_counted_old_id_does_not_swallow_an_unrelated_refusal(sb):
    sb.start_build()
    old = result(9, blocking=[item("B1", evidence="old.py:1")])
    assert sb.judge({"general": old}).code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    new = result(10, blocking=[item("B1", evidence="a.py:1")])
    assert sb.save("general", new).code == 3
    assert sb.save("general", old).code == 0
    assert sb.run("round").code == 1
    assert {k: v["evidence"] for k, v in sb.state()["items"].items() if v["open"]} == {
        "general:B1": "old.py:1",
        "general:B1-2": "a.py:1",
    }


def test_refused_problems_against_set_model():
    rng = random.Random(508)

    def finding(key, expected, source):
        path = rng.choice(["a.py:1", "b.py:1", "c.py:2"])
        name = rng.choice(["leak", "loss"])
        kind = rng.choice(["blocking", "improvement"])
        # Give each distinct problem in this set its own text and file.
        # Repeated draws across refused answers still name the same problem.
        path = f"{source}-{name}-{kind}-{path}"
        expected.add((path, name, kind))
        return item(
            "B1",
            id=key,
            evidence=path,
            problem=name,
            kind=kind,
            label="blocker" if kind == "blocking" else "should",
            about="security" if kind == "improvement" else "other",
        )

    for sequence in range(1000):
        st = dict(
            schema=loop.SCHEMA, items={}, refused=[], rounds=[], panel=["general"]
        )
        expected = set()

        for n in range(1, 6):
            # Each later round follows a fix. Only a complete read can
            # retire omitted problems from earlier rounds.
            partial = rng.choice([True, False])
            before = {k for k, v in st["items"].items() if v["open"]}
            previous = {k: v.copy() for k, v in st["items"].items() if v["open"]}
            expected.clear()
            # Start each sequence with a refusal. Later rounds can have none.
            for attempt in range(rng.randrange(int(n == 1), 4)):
                problems = []
                for slot in range(rng.randrange(1, 4)):
                    data = finding(rng.choice(["B1", "B2"]), expected, f"r{n}-{slot}")
                    if rng.randrange(2):
                        data.update(pr=None, owner_kind=None)
                    problems.append(
                        loop.held_item(data["kind"], data, "general", 1, True, ())
                    )
                st["refused"].append(
                    dict(round=n, judge="general", answer=attempt + 1, items=problems)
                )
                if rng.randrange(2):
                    loop.hold_items(st, n, before)
            answer = dict(
                blocking=[], improvements=[], read="part" if partial else "full"
            )
            for key in ("B1", "B2"):
                if rng.randrange(2):
                    data = finding(key, expected, "counted")
                    bucket = (
                        "blocking" if data["kind"] == "blocking" else "improvements"
                    )
                    answer[bucket].append(data)
            # Every generated item is serious. On a partial read another
            # file under its id cannot retire it.
            raised = {
                "general:" + v["id"]: v
                for v in answer["blocking"] + answer["improvements"]
            }
            for key, old in previous.items():
                new = raised.get(key)
                split = (
                    new
                    and ("refused" in old or partial)
                    and (
                        old["kind"] != new["kind"] or old["evidence"] != new["evidence"]
                    )
                )
                if split or (partial and not new):
                    expected.add((old["evidence"], old["problem"], old["kind"]))
            loop.update_items(st, "general", answer, n)
            loop.hold_items(st, n, before)
            actual = [
                (v["evidence"], v["problem"], v["kind"])
                for v in st["items"].values()
                if v["open"]
            ]
            assert set(actual) == expected, (sequence, n)
            held = [
                (v["evidence"], v["problem"], v["kind"])
                for v in st["items"].values()
                if v["open"] and "refused" in v
            ]
            assert all(actual.count(x) == 1 for x in held), (sequence, n)


@pytest.mark.parametrize("settle", [True, False])
def test_moved_line_after_a_refusal_keeps_the_counted_id(sb, settle):
    briefed(sb)
    assert sb.save("general", b"").code == 3
    assert sb.save("general", result(9, blocking=["B1", "B2"])).code == 0
    assert sb.run("round").code == 1
    if settle:
        assert (
            sb.run(
                "settle", "general", "B1", "--done", "--user-ok", "--note", "ok"
            ).code
            == 0
        )
    sb.change("app.py", 5, tag="r2")
    moved = item("B1", evidence="evidence B1 at app.py:4")
    assert sb.judge({"general": result(9, blocking=[moved])}).code == 1
    if settle:
        assert sb.state()["items"]["general:B1"]["settled"]["raised_again"] == 2
    else:
        sb.change("app.py", 8, tag="r3")
        assert sb.run("brief").code == 0
        answer = result(9, blocking=[moved], still_open=["B1"])
        assert sb.save("general", answer).code == 0
    assert "general:B1-2" not in sb.state()["items"]
