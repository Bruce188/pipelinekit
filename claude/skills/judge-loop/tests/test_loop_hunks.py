"""The changed hunks of a build round (hunks.patch) and the brief that names them."""

from __future__ import annotations

import json
import random
import re
import subprocess
import time
from pathlib import Path

import pytest
from loop_fixtures import brief_of, item, loop, nine, result

ALPHA = (
    "def alpha(values):\n"
    "    total_of_values = sum(values)\n"
    "    return total_of_values * 2\n"
)
BETA = (
    "def beta(names):\n"
    "    joined_names = ', '.join(sorted(names))\n"
    "    message_text = 'names: ' + joined_names\n"
    "    print_to_screen = print(message_text)\n"
    "    return message_text\n"
)
GAMMA = (
    "def gamma(count):\n"
    "    doubled_count = count + count\n"
    "    return doubled_count - 1\n"
)
HEAD = "import os\nimport sys\n\n\n"


def unmoved(tmp_path, old, new):
    """The patch of old -> new (each {name: text}) after the move filter."""
    for side, files in (("old", old), ("new", new)):
        folder = tmp_path / side
        folder.mkdir()
        for name, text in files.items():
            (folder / name).write_text(text)
    proc = subprocess.run(
        ["git", "diff", "--no-index", "--no-renames", "-U5", "old", "new"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 1, proc.stderr
    body, kept, total = loop.unmoved(proc.stdout)
    return body.decode(), kept, total


def changed(text):
    """The added and removed lines of a patch, without the file headers."""
    return [
        line
        for line in text.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++ ", "--- "))
    ]


def headers_hold(text):
    """Every hunk header counts the lines under it."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        hit = re.match(r"@@ -(\d+),(\d+) \+(\d+),(\d+) @@", line)
        if not hit:
            continue
        old = new = 0
        for body in lines[i + 1 :]:
            if body.startswith(("@@", "diff --git ")):
                break
            if body[:1] in (" ", "-"):
                old += 1
            if body[:1] in (" ", "+"):
                new += 1
        assert (old, new) == (int(hit[2]), int(hit[4])), line


LOAD = "def load():\n    return 1\n"
ROWS = "A = 1\nB = 2\nC = 3\nD = 4\n"
ADDED = ["setup()\n", "import math\n", "@register\ndef added(): pass\n"]


def rebuild(sb, old, new):
    path = sb.write("sample.py", old)
    base = sb.commit()
    sb.write("sample.py", new)
    head = sb.commit()
    patch = loop.Hunks(loop.Ctx(), base, head, "full.diff").whole()
    path.write_text(old)
    for flags in (["--check"], []):
        subprocess.run(["git", "apply", *flags], input=patch, check=True)
    return patch.decode(), path.read_text()


@pytest.mark.parametrize("added", ADDED)
def test_statement_before_moved_function(sb, added):
    patch, shown = rebuild(sb, LOAD + "\n" + ROWS, added + ROWS + "\n" + LOAD)
    assert "# Moved unchanged" in patch and "load" in patch
    assert all("+" + line in patch for line in added.splitlines())
    assert not any("load" in line or "return 1" in line for line in changed(patch))
    assert shown.startswith(added)


def test_added_call_of_moved_function_stays_visible(sb):
    patch, shown = rebuild(sb, LOAD + "\n" + ROWS, "load()\n" + ROWS + "\n" + LOAD)
    assert "-def load():" in patch and "+def load():" in patch
    assert "+load()" in patch and shown.startswith("load()")


@pytest.mark.parametrize("old_end,new_end", [("", ""), ("", "\n"), ("\n", "")])
@pytest.mark.parametrize("gap", [None, "", "\n\n"])
def test_move_with_missing_final_newline(sb, old_end, new_end, gap):
    if gap is not None:
        cls = "class K:\n    pass\n"
        bob = "def bob():\n    return 2\n"
        ann = "def ann():\n    return 3\n"
        old, new, name = gap.join([cls, bob, ann]), gap.join([ann, bob, cls]), "bob"
    else:
        old, new, name = LOAD + "\n" + ROWS, ROWS + "\n" + LOAD, "load"
    patch, shown = rebuild(sb, old.rstrip("\n") + old_end, new.rstrip("\n") + new_end)
    assert f"# Moved unchanged, not shown: {name} " in patch
    assert name not in patch.split("# Moved unchanged")[1].split("\n", 1)[1]
    if gap is None and not old_end:
        assert "-D = 4\n\\ No newline at end of file\n+D = 4" in patch
    if shown.endswith("\n") != bool(new_end):
        assert "No newline at end of new file" in patch
    else:
        assert "\\ No newline at end of file" in patch


@pytest.mark.parametrize("old_end,new_end", [("", ""), ("", "\n"), ("\n", "")])
def test_move_from_last_line(sb, old_end, new_end):
    old = ROWS + "\n" + LOAD.rstrip("\n") + old_end
    new = LOAD + "\n" + ROWS.rstrip("\n") + new_end
    patch, shown = rebuild(sb, old, new)
    assert "# Moved unchanged, not shown: load " in patch
    assert not any("load" in line or "return 1" in line for line in changed(patch))
    assert "newline at end" in patch.lower()
    assert "D = 4" in shown


def test_old_last_line_needs_a_terminator_before_new_code(sb):
    old = ROWS + "\n" + LOAD.rstrip("\n")
    new = LOAD + "\n" + ROWS + "E = 5\n"
    patch, shown = rebuild(sb, old, new)
    assert "# Moved unchanged, not shown: load " in patch
    assert "+E = 5" in patch
    assert not any("return 1" in line for line in changed(patch))
    assert shown.endswith("return 1") and "E = 5\n" in shown


def test_missing_newline_does_not_hide_unparseable_code(sb):
    new = "if (\n" + ROWS + LOAD.rstrip("\n")
    patch, shown = rebuild(sb, LOAD + ROWS, new)
    assert "# Showing full diff (SyntaxError)" in patch
    assert "-def load():" in patch and "+def load():" in patch
    assert shown == new


def test_random_rebuilt_programs(sb):
    def execute(source):
        events = []
        scope = {}

        def record(value=None):
            events.append("load" in scope)
            return value

        scope.update(setup=record, register=record)
        exec(source, scope)
        return events, scope["load"](), scope["D"]

    rng = random.Random(560)
    for _ in range(24):
        added = "".join(rng.sample(ADDED, rng.randint(1, len(ADDED))))
        rows = ROWS.replace("4", str(rng.randrange(100)))
        new = added + rows + "\n" + LOAD
        old = LOAD + "\n" + rows
        if rng.randrange(2):
            old = old.rstrip("\n")
        if rng.randrange(2):
            new = new.rstrip("\n")
        patch, shown = rebuild(sb, old, new)
        assert "# Moved unchanged" in patch
        assert execute(shown) == execute(new)


def test_a_function_moved_between_files_stays(tmp_path):
    text, kept, total = unmoved(
        tmp_path,
        {"a.py": HEAD + ALPHA + "\n\n" + BETA, "b.py": HEAD + GAMMA},
        {"a.py": HEAD + ALPHA, "b.py": HEAD + GAMMA + "\n\n" + BETA},
    )
    assert kept == total > 10
    assert "-def beta" in text and "+def beta" in text
    assert "+    joined_names" in text


def test_a_changed_line_inside_a_moved_block_stays(tmp_path):
    moved = BETA.replace("'names: '", "'all names: '")
    text, kept, _ = unmoved(
        tmp_path,
        {"a.py": HEAD + ALPHA + "\n\n" + BETA, "b.py": HEAD + GAMMA},
        {"a.py": HEAD + ALPHA, "b.py": HEAD + GAMMA + "\n\n" + moved},
    )
    assert "-    message_text = 'names: ' + joined_names" in changed(text)
    assert "+    message_text = 'all names: ' + joined_names" in changed(text)
    assert kept == len(changed(text)) > 2
    assert "-def beta" in text and "+    print_to_screen" in text
    headers_hold(text)


def test_a_plain_change_stays_with_five_lines_of_context(tmp_path):
    lines = [f"value_number_{i} = {i}\n" for i in range(20)]
    edited = list(lines)
    edited[10] = "value_number_10 = 1000\n"
    text, kept, total = unmoved(
        tmp_path, {"c.py": "".join(lines)}, {"c.py": "".join(edited)}
    )
    assert changed(text) == ["-value_number_10 = 10", "+value_number_10 = 1000"]
    assert (kept, total) == (2, 2)
    context = [line for line in text.splitlines() if line.startswith(" ")]
    assert context == [
        f" value_number_{i} = {i}" for i in (*range(5, 10), *range(11, 16))
    ]
    assert "@@ -6,11 +6,11 @@" in text
    headers_hold(text)


def test_a_short_line_found_elsewhere_still_counts_as_changed(tmp_path):
    text, kept, _ = unmoved(
        tmp_path,
        {"d.py": HEAD + ALPHA + "    pass\n\n\n" + GAMMA},
        {"d.py": HEAD + ALPHA + "\n\n" + GAMMA + "    pass\n"},
    )
    assert "-    pass" in changed(text) and "+    pass" in changed(text)
    assert kept >= 2


def test_a_file_without_hunks_stays():
    patch = (
        b"diff --git a/x.bin b/x.bin\n"
        b"new file mode 100644\n"
        b"index 0000000..1111111\n"
        b"Binary files /dev/null and b/x.bin differ\n"
    )
    body, kept, total = loop.unmoved(patch)
    assert body == patch and (kept, total) == (0, 0)


def test_a_removed_line_that_looks_like_a_header_is_a_line():
    patch = (
        b"diff --git a/n.md b/n.md\n"
        b"--- a/n.md\n"
        b"+++ b/n.md\n"
        b"@@ -1,2 +1,2 @@\n"
        b"---- old rule of the notes\n"
        b"+--- new rule of the notes\n"
        b" end\n"
    )
    body, kept, total = loop.unmoved(patch)
    assert (kept, total) == (2, 2)
    assert b"---- old rule of the notes\n" in body


def test_an_indent_change_in_place_stays(tmp_path):
    body = "".join(f"    total_value_{i} = compute_something(i)\n" for i in range(3))
    deeper = body.replace("    ", "        ")
    text, kept, total = unmoved(
        tmp_path,
        {"e.py": "def f():\n" + body + "    return 1\n"},
        {"e.py": "def f():\n    if ok:\n" + deeper + "    return 1\n"},
    )
    assert (kept, total) == (7, 7)
    assert "+        total_value_2 = compute_something(i)" in changed(text)
    headers_hold(text)


@pytest.mark.parametrize(
    "old, new",
    [
        (
            "x = 1\nreturn compute_the_total_value(x)",
            "x = 1\nreturn compute_the_total_value(x)\n",
        ),
        (
            "".join(f"line_number_{i} = value_{i}\n" for i in range(5)),
            "".join(f"line_number_{i} = value_{i}\r\n" for i in range(5)),
        ),
    ],
    ids=["final newline", "line ends"],
)
def test_a_whitespace_edit_in_place_stays(tmp_path, old, new):
    text, kept, total = unmoved(tmp_path, {"f.py": old}, {"f.py": new})
    assert kept == total > 0
    assert len(changed(text)) == total


def test_a_file_whose_lines_all_moved_keeps_its_header(tmp_path):
    text, kept, _ = unmoved(
        tmp_path,
        {"g.py": BETA, "h.py": HEAD + GAMMA},
        {"h.py": HEAD + GAMMA + "\n\n" + BETA},
    )
    assert kept == len(changed(text)) > 0
    assert "g.py" in text and "deleted file mode" in text
    assert "-    joined_names" in text and "+    joined_names" in text


def test_a_long_run_is_filtered_in_linear_time():
    count = 40000
    lines = [b"+" if i % 2 else b"+value_%d = %d" % (i, i) for i in range(count)]
    patch = (
        b"diff --git a/y.py b/y.py\nnew file mode 100644\n--- /dev/null\n"
        b"+++ b/y.py\n@@ -0,0 +1,%d @@\n" % count + b"\n".join(lines) + b"\n"
    )
    start = time.monotonic()
    _, kept, total = loop.unmoved(patch)
    assert time.monotonic() - start < 10
    assert kept == total == count


# The file a build round writes ---------------------------------------------------

REL = "docs/loops/feat-1-x/build"


def test_every_build_round_writes_hunks_patch(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_text()
    first, rest = patch.split("\n", 1)
    assert first.startswith("# ") and first.endswith(
        f"The full diff: {REL}/judge/r1.diff"
    )
    assert "Moved lines are left out" in first
    assert "+line 0" in rest and rest.startswith("diff --git ")
    assert sb.save("general", nine("I1")).code == 0
    assert sb.run("round").code == 1
    sb.change("app.py", 5, tag="r2")
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_text()
    assert patch.split("\n", 1)[0].endswith(f"The full diff: {REL}/judge/r2.diff")
    assert "+r2 4" in patch


def test_a_plan_round_writes_no_hunks(sb):
    sb.start_plan()
    assert sb.run("brief").code == 0
    assert not (sb.loopdir("plan", "p1") / "hunks.patch").exists()


# The brief --------------------------------------------------------------------


def in_order(prompt, *parts):
    """The index of the first line holding each part; they rise."""
    at = [next(i for i, line in enumerate(prompt) if part in line) for part in parts]
    assert at == sorted(at), (parts, at)


def test_a_normal_round_reads_the_hunks_first(sb):
    sb.start_build()
    (sb.loopdir() / "map.md").write_text("app | app.py | all\n")
    run = sb.run("brief")
    _, prompt = brief_of(run, "general", 1)
    text = "\n".join(prompt)
    order = loop.READ_ORDER.format(hunks="hunks.patch")
    assert order in prompt
    in_order(
        prompt,
        order,
        f"{REL}/hunks.patch",
        f"{REL}/map.md",
        "there is no result of yours before it",
        f"{REL}/criteria.md",
    )
    for name in ("READ_HUNKS", "TEN_READ_WHOLE", "READ_CAP"):
        assert getattr(loop, name) in text, name
    assert loop.READ_FULL not in text and loop.READ_TOUCHED not in text
    assert f"{REL}/judge/r1.diff" in text
    assert sb.save("general", nine("I1", blocking=("B1",))).code == 0
    assert sb.run("round").code == 1
    sb.change("app.py", 4)
    _, prompt = brief_of(sb.run("brief"), "general", 2)
    text = "\n".join(prompt)
    in_order(
        prompt,
        f"{REL}/hunks.patch",
        f"{REL}/map.md",
        f"Your last counted result (round 1): {REL}/judge/r1_general.json",
        f"{REL}/criteria.md",
    )
    assert loop.START_FROM_LAST in text and loop.READ_CAP in text
    assert loop.READ_TOUCHED not in text


def test_a_brief_without_map_md_says_so(sb):
    sb.start_build()
    _, prompt = brief_of(sb.run("brief"), "general", 1)
    assert f"The areas of the change: {REL}/map.md (not written; skip it)" in prompt


def test_a_normal_brief_leaves_the_read_before_a_10_uncapped(sb):
    sb.start_build()
    _, prompt = brief_of(sb.run("brief"), "general", 1)
    text = "\n".join(prompt)
    assert loop.TEN_READ_WHOLE in text and loop.READ_CAP in text
    assert "The whole read before a 10 has no cap." in text


def test_the_final_round_asks_for_every_touched_file_whole(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    assert sb.save("general", nine("I1")).code == 0
    assert sb.run("round").code == 1
    sb.change("app.py", 4)
    sb.set_state(final=True)
    _, prompt = brief_of(sb.run("brief"), "general", 2)
    text = "\n".join(prompt)
    in_order(prompt, f"{REL}/hunks.patch", f"{REL}/map.md", f"{REL}/criteria.md")
    assert loop.READ_FULL in text and loop.READ_TOUCHED in text
    assert loop.READ_HUNKS not in text and loop.READ_CAP not in text


def test_a_plan_brief_keeps_the_full_read(sb):
    sb.start_plan()
    _, prompt = brief_of(sb.run("brief"), "general", 1)
    text = "\n".join(prompt)
    assert loop.READ_FULL in text and "hunks.patch" not in text


def test_a_hunks_read_is_shown_apart_from_a_whole_read(sb):
    sb.start_build()
    _, prompt = brief_of(sb.run("brief"), "general", 1)
    assert 'answer "read": "hunks".' in "\n".join(prompt)
    answer = result(9, improvements=[item("I1")], read="hunks")
    assert sb.save("general", answer).code == 0
    run = sb.run("round")
    assert run.code == 1 and "general 9 full, read hunks" in run.out, run
    assert sb.state()["rounds"][0]["read"] == {"general": "hunks"}


def test_every_role_file_names_each_read():
    folder = Path(__file__).resolve().parents[1] / "roles"
    roles = sorted(p for p in folder.glob("*.md") if p.stem in loop.ALL_ROLES)
    assert len(roles) == 9
    for path in roles:
        text = " ".join(path.read_text().split())
        for read in loop.READS:
            assert f'`"{read}"`' in text, (path.name, read)
        assert '`"unread"`' in text, path.name


# A read that stopped at the cap -----------------------------------------------


def test_a_part_read_counts_below_10_and_brings_a_full_brief(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    answer = result(9, improvements=[item("I1")], read="part", unread="app.py")
    assert sb.save("general", answer).code == 0
    run = sb.run("round")
    assert run.code == 1 and "general 9 full, read part" in run.out, run
    sb.change("app.py", 4)
    _, prompt = brief_of(sb.run("brief"), "general", 2)
    assert loop.START_FROM_LAST not in "\n".join(prompt)


@pytest.mark.parametrize(
    "data, field",
    [
        ({"read": "part"}, "overall"),
        ({"read": "full", "unread": 3}, "unread"),
        ({"read": "part", "unread": " "}, "unread"),
    ],
)
def test_the_part_read_fields(data, field):
    raw = result(10, **data)
    with pytest.raises(loop.NoScore) as caught:
        loop.check_result(raw, "general")
    assert caught.value.field == field


# The tool-call budget ---------------------------------------------------------


def judge_with(sb, role, data, *flags):
    sb.answer(role, data)
    run = sb.run("save", role, *flags)
    assert run.code == 0, run
    return run


@pytest.mark.parametrize("start", ["start_plan", "start_build"])
def test_every_normal_brief_holds_the_budget(sb, start):
    getattr(sb, start)()
    _, prompt = brief_of(sb.run("brief"), "general", 1)
    assert loop.READ_CAP in prompt
    assert f"about {loop.CALL_BUDGET} tool calls" in loop.READ_CAP
    assert '"read": "part"' in loop.READ_CAP


def test_the_final_brief_names_the_budget_it_lifts():
    assert f"about {loop.CALL_BUDGET} tool calls does not hold" in loop.READ_TOUCHED


def test_a_round_counts_the_calls_and_names_a_judge_over_the_budget(sb):
    sb.two_judges("general, tests")
    sb.start_build()
    assert sb.run("brief").code == 0
    judge_with(sb, "general", nine("I1"), "--calls", "31")
    judge_with(sb, "tests", result(10), "--calls", "80")
    run = sb.run("round")
    assert run.code == 1, run
    assert "Tool calls r1: general 31, tests 80" in run.lines, run
    over = (
        "Over the budget of about 30 tool calls in round 1, without "
        '"read": "part": general (31)'
    )
    assert over in run.lines, run
    assert sb.state()["rounds"][0]["calls"] == {"general": 31, "tests": 80}
    status = sb.run("status")
    assert "Tool calls r1: general 31, tests 80" in status.lines
    assert over in status.lines
    data = json.loads(sb.run("status", "--json").out)
    assert data["scores"][0]["calls"] == {"general": 31, "tests": 80}


@pytest.mark.parametrize("calls, read", [("30", "hunks"), ("45", "part")])
def test_a_judge_within_the_budget_or_that_said_part_is_not_named(sb, calls, read):
    sb.start_build()
    assert sb.run("brief").code == 0
    answer = result(9, improvements=[item("I1")], read=read)
    judge_with(sb, "general", answer, "--calls", calls)
    run = sb.run("round")
    assert f"Tool calls r1: general {calls}" in run.lines, run
    assert "Over the budget" not in run.out


def test_the_full_read_round_has_no_budget(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    sb.change("app.py", 4)
    sb.set_state(final=True)
    assert sb.run("brief").code == 0
    judge_with(sb, "general", nine("I2"), "--calls", "90")
    run = sb.run("round")
    assert "Tool calls r2: general 90" in run.lines, run
    assert "Over the budget" not in run.out


def test_calls_not_given_are_unknown_and_kept_on_a_second_save(sb):
    sb.two_judges("general, tests")
    sb.start_build()
    assert sb.run("brief").code == 0
    judge_with(sb, "general", nine("I1"), "--calls", "12")
    judge_with(sb, "general", nine("I1"))
    judge_with(sb, "tests", nine("I1"))
    run = sb.run("round")
    assert "Tool calls r1: general 12, tests unknown" in run.lines, run


def test_calls_are_a_whole_number(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    sb.answer("general", nine("I1"))
    run = sb.run("save", "general", "--calls", "many")
    assert run.code == 2 and "--calls" in run.last, run


def test_a_state_with_calls_that_are_no_count_is_refused(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    st = sb.state()
    st["rounds"][0]["calls"] = {"general": -1}
    sb.put_state(st)
    assert sb.run("status").code == 2


def test_the_docs_describe_the_budget_and_the_count():
    folder = Path(__file__).resolve().parents[1]
    page = folder.parents[2] / "docs-source" / "skills.md"
    for path in (folder / "SKILL.md", page):
        text = path.read_text()
        for words in ("hunks.patch", "about 30 tool calls", "--calls"):
            assert words in text, (path.name, words)


@pytest.mark.parametrize(
    "closed, mode", [(True, "changes"), (False, "changes"), (True, "full")]
)
def test_read_cap_after_round_one(sb, closed, mode):
    sb.start_build()
    answer = nine("I1", blocking=() if closed else ("B1",))
    if mode == "full":
        answer = result(9, improvements=[item("I1")], read="part", unread="app.py")
    assert sb.judge({"general": answer}).code == 1
    sb.change("app.py", 4)
    _, prompt = brief_of(sb.run("brief"), "general", 2)
    assert sb.state()["pending"]["modes"]["general"] == mode
    text = "\n".join(prompt)
    assert "about 30 tool calls" in text and '"read": "part"' in text
    assert '"unread" what you did not finish' in text
    delta = closed and mode == "changes"
    assert ("The whole read before a 10 has no cap." in text) == (not delta)
    assert ("a read that is not full" in text) == (not delta)


def test_methods_with_literal_defaults_can_move(sb):
    first = "    def first(self, x=1):\n        return x\n"
    second = "    def second(self):\n        return 2\n"
    cls = "class Example:\n"
    patch, _ = rebuild(sb, cls + first + second, cls + second + first + "    Y = 4\n")
    assert "# Moved unchanged" in patch
    assert "+    Y = 4" in patch


def test_a_cross_file_move_stays_visible(sb):
    sb.write("old.py", BETA)
    base = sb.commit()
    sb.git("mv", "old.py", "new.py")
    head = sb.commit()
    patch = loop.Hunks(loop.Ctx(), base, head, "full.diff").whole()
    assert b"-def beta" in patch and b"+def beta" in patch


def test_move_across_two_blocks_lists_both_functions(sb):
    last = "def last():\n    return 3\n"
    old = LOAD + ROWS + last + "E = 5\nF = 6\nG = 7\n"
    new = ROWS + LOAD + "E = 5\nF = 6\nG = 7\n" + last + "H = 8\n"
    patch, _ = rebuild(sb, old, new)
    for name in ("load", "last"):
        assert f"# Moved unchanged, not shown: {name} " in patch
    assert changed(patch) == ["+H = 8"]


def test_decorator_using_a_moved_function_stays_visible(sb):
    added = "@load\ndef other(): pass\n"
    patch, shown = rebuild(sb, LOAD + ROWS, added + ROWS + LOAD)
    assert "-def load" in patch and "+def load" in patch
    assert shown == added + ROWS + LOAD


def test_move_rules_are_documented():
    folder = Path(__file__).resolve().parents[1]
    page = (folder.parents[2] / "docs-source" / "skills.md").read_text()
    assert "builtin exception" in page and "literal defaults" in page
    assert "no existing tests changed" in page
    assert "after at least one judged round" in page
    assert "after at least one judged round" in (folder / "SKILL.md").read_text()


@pytest.mark.parametrize(
    "tail,allowed",
    [
        ("class Error(ValueError): pass\n", True),
        ("class C(Base): pass\n", False),
        ("class C(metaclass=Meta): pass\n", False),
        ("class C:\n    def __x(self): pass\n", False),
        ("CONST: int = 2\n", False),
    ],
)
def test_plain_tail_limits(sb, tail, allowed):
    patch, _ = rebuild(sb, LOAD + ROWS + tail, ROWS + LOAD + "Y = 2\n" + tail)
    assert ("# Moved unchanged" in patch) == allowed


def test_pure_move_with_unrelated_edit_is_applicable(sb):
    sb.write("sample.py", LOAD + ROWS)
    sb.write("notes", "old\n")
    base = sb.commit()
    sb.write("sample.py", ROWS + LOAD)
    sb.write("notes", "new\n")
    head = sb.commit()
    patch = loop.Hunks(loop.Ctx(), base, head, "full.diff").whole()
    assert b"# Moved unchanged" in patch
    sb.write("sample.py", LOAD + ROWS)
    sb.write("notes", "old\n")
    subprocess.run(["git", "apply", "--check"], input=patch, check=True)
