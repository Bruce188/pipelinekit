"""Tests of loop.py: the areas of map.md, skipped judges, the change log, the
sentences of a brief, the size limit and the layout of the modules."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from loop_fixtures import (
    HOSTILE,
    LOOP_PY,
    brief_of,
    item,
    loop,
    nine,
    one_round,
    result,
)

# These loops go on by the rules of schema 1; test_loop_serious.py has the new ones.
OLD_LOOP = True

FOLDER = "docs/loops/feat-1-x/build"
SKILL = LOOP_PY.parent
MAP_LINE = (
    "Refused: map.md line {n} is not an area line. "
    "Next: write it as name | paths | roles, then loop.py brief."
)


def write_map(sb, text, kind="build", name=None, encoding=None):
    (sb.loopdir(kind, name) / "map.md").write_text(text, encoding=encoding)


def modes(sb, kind="build", name=None):
    return sb.state(kind, name)["pending"]["modes"]


def ten_and_nine(sb, area="code | app.py | tests\n"):
    sb.two_judges()
    sb.start_build()
    if area:
        write_map(sb, area)
    assert sb.judge({"general": 10, "tests": nine("T1")}).code == 1


# Areas ------------------------------------------------------------------------


def test_an_area_covers_a_folder_or_a_file():
    areas = [
        ([loop.area_path("claude/hooks/")], {"security"}),
        ([loop.area_path("app.py")], {"tests"}),
    ]
    whole = set(loop.EXTRA_ROLES)
    assert loop.roles_of("claude/hooks/x.py", areas) == {"security"} | whole
    assert loop.roles_of("claude/hooks/sub/y.py", areas) == {"security"} | whole
    assert loop.roles_of("claude/hooksx.py", areas) == set(loop.ALL_ROLES)
    assert loop.roles_of("app.py", areas) == {"tests"} | whole
    assert loop.roles_of("app.py.bak", areas) == set(loop.ALL_ROLES)
    assert loop.roles_of("app.py", None) == set(loop.ALL_ROLES)


def test_lines_of_map_md_that_are_read_or_ignored(sb):
    sb.start_build()
    write_map(
        sb,
        "# areas\n\n a | b , c/ | general \nno bars here\none | bar\n"
        "three | bars | x | y\n  # c | d | e\nhooks | claude/hooks/ | all\r\n"
        f"long | {'p' * 120} | tests, scope\n",
    )
    run = sb.run("brief")
    assert run.code == 0, run


BAD_LINES = {
    "a double slash": "a | b// | all",
    "an empty path": "a | | all",
    "an empty path entry": "a | b, | all",
    "an empty name": " | b | all",
    "an unknown role": "a | b | nobody",
    "an empty role entry": "a | b | general,",
    "a path over 120 characters": f"a | {'p' * 121} | all",
    "a path out of the repository": "a | ../b | all",
    "an absolute path": "a | /etc/x | all",
}


@pytest.mark.parametrize("line", BAD_LINES.values(), ids=BAD_LINES.keys())
def test_a_line_of_map_md_that_is_not_an_area(sb, line):
    sb.start_build()
    write_map(sb, f"# areas\n{line}\n")
    run = sb.run("brief")
    assert (run.code, run.last) == (2, MAP_LINE.format(n=2))
    assert not sb.state()["pending"]


@pytest.mark.parametrize("role, code", [("security", 0), ("secutiry", 2)])
def test_an_area_of_a_role_that_is_not_on_the_panel(sb, role, code):
    one_round(sb)
    write_map(sb, f"hooks | claude/hooks/ | {role}\n")
    sb.change("app.py", 5, tag="r2")
    run = sb.run("brief")
    assert run.code == code, run
    if code:
        assert run.last == MAP_LINE.format(n=1)


@pytest.mark.parametrize("sub", ["map.md", "changes.md"])
@pytest.mark.parametrize("extra, code", [(0, 0), (1, 2)])
def test_an_area_file_at_the_size_limit(sb, sub, extra, code):
    sb.start_build()
    (sb.loopdir() / sub).write_text("#" * (loop.MAX_AREA_FILE + extra - 1) + "\n")
    run = sb.run("brief")
    assert run.code == code, run
    if code:
        assert run.last == (
            f"Refused: {FOLDER}/{sub} is not a plain file of at most 200 kB. "
            "Next: shorten it, then loop.py brief."
        )
        assert not sb.state()["pending"]


# Area notes -------------------------------------------------------------------

AREA_NOTE = (
    "note: area {name} in map.md has no notes file ({path}); write it before the "
    "next round"
)


def area_note(name):
    return AREA_NOTE.format(name=name, path=f"{FOLDER}/areas/{name}.md")


def area_notes(run):
    return [line for line in run.lines if line.startswith("note: area ")]


def test_status_warns_of_an_area_without_its_notes_file(sb):
    sb.start_build()
    write_map(sb, "code | app.py | tests\nhooks | claude/hooks/ | all\n")
    (sb.loopdir() / "areas").mkdir()
    (sb.loopdir() / "areas" / "hooks.md").write_text("what the hooks need\n")
    run = sb.run("status")
    assert run.code == 0, run
    assert area_notes(run) == [area_note("code")]
    assert run.last.startswith("Open: ")
    run = sb.run("status", "--json")
    assert run.code == 0, run
    assert json.loads(run.out)["warnings"] == [area_note("code")]


def test_brief_prints_the_area_note_once(sb):
    sb.start_build()
    write_map(sb, "code | app.py | tests\ncode | app.py | general\n")
    run = sb.run("brief")
    assert run.code == 0, run
    assert area_notes(run) == [area_note("code")]
    assert sb.state()["pending"]


def test_no_area_note_without_a_map_or_with_every_notes_file(sb):
    sb.start_build()
    assert not area_notes(sb.run("status"))
    assert json.loads(sb.run("status", "--json").out)["warnings"] == []
    write_map(sb, "# areas\ncode | app.py | tests\n")
    (sb.loopdir() / "areas").mkdir()
    (sb.loopdir() / "areas" / "code.md").write_text("what app.py needs\n")
    assert not area_notes(sb.run("status"))
    assert not area_notes(sb.run("brief"))


def test_a_map_status_cannot_read_gives_no_note_and_no_refusal(sb):
    sb.start_build()
    write_map(sb, "a | ../b | all\n")
    run = sb.run("status")
    assert run.code == 0, run
    assert area_notes(run) == [area_note("a")]
    (sb.loopdir() / "map.md").unlink()
    (sb.loopdir() / "map.md").mkdir()
    run = sb.run("status")
    assert run.code == 0, run
    assert not area_notes(run)


NAME_NOTE = (
    "note: area {name} in map.md cannot be a file name (only letters, digits, '.', "
    "'_', '-' and single spaces, at most 80 characters); rename it in map.md, then "
    "write areas/<new name>.md"
)


@pytest.mark.parametrize(
    "name",
    ["a/b", "a\\b", "n" * 81, "a  b", "e\u0301", "a\tb", "caf\u00e9", HOSTILE],
    ids=["slash", "back", "long", "double-space", "combining", "tab", "accent", "next"],
)
def test_an_area_name_that_cannot_be_a_file_name(sb, name):
    sb.start_build()
    write_map(sb, f"{name} | app.py | tests\n", encoding="utf-8")
    note = NAME_NOTE.format(name=loop.shown_value(name))
    run = sb.run("status")
    assert run.code == 0, run
    assert area_notes(run) == [note]
    assert run.last.startswith("Open: ")
    warnings = json.loads(sb.run("status", "--json").out)["warnings"]
    assert warnings == [note]
    run = sb.run("brief")
    assert run.code == 0, run
    assert area_notes(run) == [note]
    for line in [x for x in run.lines if x.startswith("note:")] + warnings:
        assert "Next:" not in line and "loop.py accept" not in line, line


def test_an_area_name_with_single_spaces_is_a_file_name(sb):
    sb.start_build()
    write_map(sb, "app code.v2_x-y | app.py | tests\n")
    path = f"docs/loops/{sb.loopdir().parent.name}/build/areas/app code.v2_x-y.md"
    assert area_notes(sb.run("status")) == [
        AREA_NOTE.format(name="app code.v2_x-y", path=path)
    ]


@pytest.mark.parametrize("end", ["accept", "abandon"])
def test_a_finished_loop_gives_no_area_note(sb, end):
    one_round(sb)
    write_map(sb, "code | app.py | all\n")
    assert area_notes(sb.run("status")) == [area_note("code")]
    if end == "abandon":
        sb.filed()
        sb.published("#99")
    run = sb.run(end, "--note", "the user ends it here")
    assert run.code == 0, run
    run = sb.run("status")
    assert run.code == 0, run
    assert not area_notes(run)
    assert json.loads(sb.run("status", "--json").out)["warnings"] == []


def test_a_plan_loop_names_its_own_notes_path(sb):
    sb.start_plan("p1")
    write_map(sb, "code | app.py | all\n", kind="plan", name="p1")
    note = AREA_NOTE.format(name="code", path="docs/loops/p1/plan/areas/code.md")
    run = sb.run("status")
    assert run.code == 0, run
    assert area_notes(run) == [note]
    assert json.loads(sb.run("status", "--json").out)["warnings"] == [note]


# Skipped judges ---------------------------------------------------------------


def test_no_skip_by_area_in_the_last_round_of_the_budget(sb):
    sb.two_judges()
    sb.start_build()
    sb.set_state(budget=3)
    write_map(sb, "code | app.py | tests\n")
    kept = nine("T1", blocking=("B1",))  # an open blocking item keeps the list open
    assert sb.judge({"general": 10, "tests": kept}).code == 1
    sb.change("app.py", 4, tag="r2")
    # general's 10 next to tests' blocker is a T3 case: the strongest joins
    assert sb.judge({"tests": kept, "strongest": 10}).code == 1
    rnd = sb.state()["rounds"][1]
    assert rnd["modes"] == {
        "general": "skipped",
        "tests": "changes",
        "strongest": "full",
    }
    assert rnd["skipped"] == {"general": 1}
    sb.change("app.py", 5, tag="r3")
    assert sb.run("brief").code == 0
    assert modes(sb)["general"] == "changes"


def test_no_skip_by_area_after_the_base_moved(sb):
    ten_and_nine(sb, "code | app.py, base.txt | tests\n")
    sb.on_base("base.txt", "on the base\n")
    sb.git("merge", "-q", "--no-edit", "origin/main")
    run = sb.run("brief")
    assert run.code == 0, run
    assert modes(sb) == {"general": "full", "tests": "full"}


def test_no_skip_by_area_in_a_plan_loop(sb):
    sb.two_judges()
    sb.start_plan()
    write_map(sb, "code | other.md | tests\n", "plan", "p1")
    assert sb.judge({"general": 10, "tests": nine("T1")}, "plan", "p1").code == 1
    (sb.loopdir("plan", "p1") / "plan.md").write_text("# Plan\n\nstep one\nstep two\n")
    assert sb.run("brief").code == 0
    assert modes(sb, "plan", "p1") == {"general": "changes", "tests": "changes"}


def test_the_guard_when_every_judge_is_skipped(sb):
    ten_and_nine(sb, None)
    st = sb.state()
    rnd = st["rounds"][0]
    rnd["scores"]["tests"] = 10
    rnd["average"] = 10.0
    sb.put_state(st)
    # An explanation allows another brief, but the improvement is still open.
    (sb.loopdir() / "changes.md").write_text("- r1 [tests T1] answered: see app.py\n")
    run = sb.run("brief")
    assert (run.code, run.last) == (
        2,
        "Refused: no judge has anything to read. "
        "Next: tell the user; loop.py abandon, then loop.py start again.",
    )
    assert (
        sb.run("settle", "--done", "tests", "T1", "--note", "fine as it is").code == 0
    )
    run = sb.run("brief")
    assert (run.code, run.last) == (
        2,
        "Refused: every judge is at 10 and no item is open. "
        "Next: ask the user to accept the work, then with their yes, "
        "loop.py accept --note <summary>.",
    )


def test_a_second_brief_keeps_the_modes(sb):
    ten_and_nine(sb, None)
    sb.change("app.py", 4, tag="r2")
    assert sb.run("brief").code == 0
    assert modes(sb) == {"general": "changes", "tests": "changes"}
    assert sb.save("general", 10).code == 0
    write_map(sb, "code | app.py | tests\n")
    run = sb.run("brief")
    assert run.code == 0, run
    assert modes(sb) == {"general": "changes", "tests": "changes"}
    assert "----- brief general r2 -----" not in run.lines
    assert run.last.startswith(
        "Open: round 2 of 4 is briefed already, 1 of 2 results kept (missing: tests)."
    )
    assert sb.save("tests", 10).code == 0
    assert sb.run("round").code == 0
    assert sb.state()["rounds"][1]["modes"] == {
        "general": "changes",
        "tests": "changes",
    }


# The change log ---------------------------------------------------------------


def test_the_rows_that_count_for_each_judge(sb):
    sb.two_judges()
    sb.start_build()
    write_map(sb, "code | app.py | tests\n")
    assert (
        sb.judge(
            {
                "general": result(10, improvements=[item("G1", needed_for_10=False)]),
                "tests": nine("T1"),
            }
        ).code
        == 1
    )
    log = sb.loopdir() / "changes.md"
    log.write_text(
        "- r1 [general G1] owner: the user picks the name\n"
        "- r1 [tests T1] fixed: app.py checks the input\n"
    )
    sb.change("app.py", 4, tag="r2")
    run = sb.run("brief")
    assert run.code == 3, run
    assert run.lines[0] == "waits for the user: owner row [general G1]", run
    sb.filed()
    run = sb.run("brief")
    assert run.code == 0, run
    assert not [line for line in run.lines if line.startswith("note: no changes.md")]
    prompt = brief_of(run, "tests", 2)[1]
    assert f"The author's change log: {FOLDER}/changes.md" in prompt
    assert sb.save("tests", nine("T1")).code == 0
    assert sb.run("round").code == 1
    log.write_text(log.read_text() + "- r2 [tests T1] done: nothing\n")
    counted = sb.stored("general", n=1)
    data = counted.read_bytes()
    counted.write_bytes(data + b" ")
    sb.change("other.py", 2, tag="r3")
    run = sb.run("brief")
    assert (run.code, run.last) == (
        2,
        f"Error: {FOLDER}/judge/r1_general.json is not the result that was counted. "
        "Next: tell the user; loop.py abandon, then loop.py start again.",
    )
    counted.write_bytes(data)
    run = sb.run("brief")
    assert run.code == 0, run
    assert (
        "note: no changes.md row for [tests T1] (a row reads: - r2 [tests T1] "
        "fixed|answered|owner: <text>)"
    ) in run.lines
    assert "note: no changes.md row for [general G1]" not in run.lines
    general = brief_of(run, "general", 3)[1]
    assert (
        f"Your last counted result (round 1): {FOLDER}/judge/r1_general.json" in general
    )
    assert f"The author's change log: {FOLDER}/changes.md" in general
    assert (
        "The author's change log holds claims, not proof. Use only its rows marked r1 "
        "or later: check a `fixed` row in the work, weigh the evidence of an "
        "`answered` row, and do not mark down what an `owner` row leaves to the user."
    ) in general
    tests = brief_of(run, "tests", 3)[1]
    assert f"Your last counted result (round 2): {FOLDER}/judge/r2_tests.json" in tests
    assert not [line for line in tests if "changes.md" in line]
    head = sb.stored("general", ext="delta.diff").read_text().split("\n\n", 1)[0]
    assert "app.py" in head and "other.py" in head


@pytest.mark.parametrize("settle", [False, True])
def test_a_missing_row_and_a_settled_item(sb, settle):
    one_round(sb)
    if settle:
        assert (
            sb.run("settle", "--done", "general", "I1", "--note", "fine as it is").code
            == 0
        )
    sb.change("app.py", 5, tag="r2")
    run = sb.run("brief")
    assert run.code == 0, run
    note = (
        "note: no changes.md row for [general I1] (a row reads: - r1 [general I1] "
        "fixed|answered|owner: <text>)"
    )
    assert (note in run.lines) is not settle
    again = sb.run("brief")
    assert not [line for line in again.lines if line.startswith("note:")]


# The sentences of a brief -----------------------------------------------------


def test_the_sentences_word_for_word():
    assert loop.LABEL_RULE == (
        'Label each item: "blocker" when an acceptance criterion is not met or the '
        'change does not do what it is for; "should" for a real bug that callers will '
        'hit; "nit" for everything else. A blocker goes in "blocking", a should or a '
        'nit in "improvements". Once the list is closed, a security hole, data loss, '
        'a failing test or a regression is a blocker, under "blocking". Each item '
        "says where, what is wrong, the smallest fix and the check that proves it."
    )
    assert loop.NIT_RULE == (
        "A request for a test is a nit unless you name a realistic regression and why "
        "the existing checks miss it. Rare edge cases and polish are always nits."
    )
    assert loop.VERDICT_RULE == (
        'End with "verdict": "APPROVE" when you raise no blocker and no should item, '
        'else "CHANGES".'
    )
    assert (
        loop.EVERY_GAP == "List every gap you can find in this round, not the top few."
    )
    assert loop.NO_MARK_DOWN == (
        "Do not mark down for what waits on the user, needs the host, or stands in "
        "settled.md."
    )
    assert loop.NO_RAISE_AGAIN == (
        "Do not raise a closed item again without showing where it is still wrong."
    )
    assert loop.HALF_STEPS == "Score in steps of 0.5."
    assert loop.READ_FULL == (
        "Read a file you judge whole, once. For a single fact, search first and read "
        "those lines. Read nothing twice."
    )
    assert loop.START_FROM_LAST == (
        "Start from your last result and the delta. Read only what changed and what it "
        'touches. Before you give a 10, read the whole work again and answer "read": '
        '"full".'
    )
    assert loop.READ_CHANGES == (
        "Read the delta once. For a single fact outside it, search first and read "
        "those lines. The full read before a 10 is the one second read."
    )
    assert loop.ONE_OBJECT == "Answer with one compact JSON object and nothing else."
    assert loop.REAL_DEFECT == (
        "From this round on a new item must be a real defect or a gap against "
        "criteria.md or the plan, not something that could be nicer."
    )
    assert '"check"' in loop.SCHEMA_TEXT
    assert '"read"' in loop.SCHEMA_TEXT
    for path in SKILL.glob("loop*.py"):
        assert "Judge only whether" not in path.read_text(), path.name


EVERY_BRIEF = (
    "LABEL_RULE",
    "NIT_RULE",
    "VERDICT_RULE",
    "EVERY_GAP",
    "NO_MARK_DOWN",
    "NO_RAISE_AGAIN",
    "HALF_STEPS",
)


def test_the_sentences_by_round_and_mode(sb):
    sb.start_build()
    prompts = []
    for n in (1, 2, 3):
        if n > 1:
            sb.change("app.py", 3 + n, tag=f"r{n}")
        run = sb.run("brief")
        assert run.code == 0, run
        prompts.append("\n".join(brief_of(run, "general", n)[1]))
        if n < 3:
            assert sb.save("general", nine("I1", blocking=("B1",))).code == 0
            assert sb.run("round").code == 1
    for prompt in prompts:
        for name in (*EVERY_BRIEF, "ONE_OBJECT", "READ_ONLY"):
            assert getattr(loop, name) in prompt, name
    first, second, third = prompts
    assert loop.READ_HUNKS in first and loop.READ_CAP in first
    assert loop.READ_FULL not in first
    assert loop.START_FROM_LAST not in first
    for later in (second, third):
        assert loop.START_FROM_LAST in later
        assert loop.READ_CHANGES in later
        assert "Read nothing twice." not in later
    assert loop.REAL_DEFECT not in first + second
    assert loop.REAL_DEFECT in third


# The size limit and the layout ------------------------------------------------


MAX_LINES, MAX_BYTES = 1500, 50_000


def over_limit(folder):
    """The text files of a folder over 1,500 lines or 50,000 bytes."""
    out = []
    for path in sorted(Path(folder).rglob("*")):
        if "__pycache__" in path.parts or path.suffix not in (".py", ".md", ".json"):
            continue
        if path.is_file():
            data = path.read_bytes()
            if len(data.splitlines()) > MAX_LINES or len(data) > MAX_BYTES:
                out.append(path.relative_to(folder).as_posix())
    return out


def test_no_file_of_the_skill_is_over_the_limit(tmp_path):
    assert over_limit(SKILL) == []
    lines = tmp_path / "lines"
    lines.mkdir()
    (lines / "loop_x.py").write_text("x = 1\n" * 1501)
    assert over_limit(lines) == ["loop_x.py"]
    (lines / "loop_x.py").write_text("x = 1\n" * 1500)
    assert over_limit(lines) == []
    size = tmp_path / "size"
    (size / "__pycache__").mkdir(parents=True)
    (size / "__pycache__" / "a.json").write_bytes(b"x" * 60_000)
    (size / "a.md").write_bytes(b"x" * 50_001)
    assert over_limit(size) == ["a.md"]
    (size / "a.md").write_bytes(b"x" * 50_000)
    assert over_limit(size) == []


def test_no_module_imports_loop():
    parts = sorted(SKILL.glob("loop_*.py"))
    assert parts
    for path in parts:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            assert "loop" not in names, path.name
        assert not os.stat(path).st_mode & 0o111, path.name
    assert os.stat(LOOP_PY).st_mode & 0o100


@pytest.mark.parametrize("safe", [False, True], ids=["plain", "PYTHONSAFEPATH"])
def test_loop_py_finds_its_modules_from_another_folder(tmp_path, safe):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path.parent)
    env["HOME"] = str(tmp_path)
    if safe:
        env["PYTHONSAFEPATH"] = "1"
    proc = subprocess.run(
        [sys.executable, str(LOOP_PY), "status"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == 2, proc
    assert proc.stdout.splitlines()[-1] == loop.NOT_A_REPO, proc


@pytest.mark.parametrize("field", ["pr", "owner_kind"])
def test_save_accepts_null_for_an_unused_item_field(sb, field):
    sb.start_build()
    assert sb.run("brief").code == 0
    data = result(9, blocking=[item("B1", **{field: None})])
    assert sb.save("general", data).code == 0
