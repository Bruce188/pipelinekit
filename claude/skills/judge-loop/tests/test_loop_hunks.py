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
    blobs = [
        tuple((name, side.get(name, "").encode()) for side in (old, new))
        for name in sorted(old.keys() | new.keys())
        if old.get(name) != new.get(name)
    ]
    body, kept, total, moves = loop.unmoved(proc.stdout, blobs)
    loop.verify(proc.stdout, body, moves, blobs)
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


def test_a_function_moved_unchanged_is_left_out(tmp_path):
    text, kept, total = unmoved(
        tmp_path,
        {"a.py": HEAD + BETA + "\n\n" + ALPHA + GAMMA},
        {"a.py": HEAD + ALPHA + GAMMA + BETA + "\n\n"},
    )
    assert kept == 0 and total > 10
    assert "beta" not in text and "joined_names" not in text
    assert changed(text) == []


def test_a_changed_line_inside_a_moved_block_stays(tmp_path):
    moved = BETA.replace("'names: '", "'all names: '")
    text, kept, _ = unmoved(
        tmp_path,
        {"a.py": HEAD + ALPHA + "\n\n" + BETA, "b.py": HEAD + GAMMA},
        {"a.py": HEAD + ALPHA, "b.py": HEAD + GAMMA + "\n\n" + moved},
    )
    assert kept == 14
    assert "-def beta(names):" in changed(text)
    assert "+    message_text = 'all names: ' + joined_names" in changed(text)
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
    body, kept, total, _ = loop.unmoved(patch)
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
    body, kept, total, _ = loop.unmoved(patch)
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
    assert kept == 12 and len(changed(text)) == 12
    assert "g.py" in text and "deleted file mode" in text
    assert "joined_names" in text


def test_a_long_run_is_filtered_in_linear_time():
    count = 40000
    lines = [b"+" if i % 2 else b"+value_%d = %d" % (i, i) for i in range(count)]
    patch = (
        b"diff --git a/y.py b/y.py\nnew file mode 100644\n--- /dev/null\n"
        b"+++ b/y.py\n@@ -0,0 +1,%d @@\n" % count + b"\n".join(lines) + b"\n"
    )
    start = time.monotonic()
    _, kept, total, _ = loop.unmoved(patch)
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
    assert at == sorted(at), list(zip(parts, at, strict=True))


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


def test_moved_return_inside_loop(tmp_path):
    original = (
        "def total(values):\n"
        "    subtotal = 0\n"
        "    for value in values:\n"
        "        subtotal += value\n"
        "    return subtotal\n"
    )
    edited = original.replace("    return", "        return")
    patch, kept, total = unmoved(tmp_path, {"a.py": original}, {"b.py": edited})
    assert (kept, total) == (10, 10)
    assert "-    return subtotal" in changed(patch)
    assert "+        return subtotal" in changed(patch)


@pytest.mark.parametrize("suffix", [" ", "\t", "\r", "\n"])
def test_moved_line_end_change(tmp_path, suffix):
    line = "return compute_the_total_value(x)"
    old = line if suffix == "\n" else line + "\n"
    new = line + suffix if suffix == "\n" else line + suffix + "\n"
    _, kept, total = unmoved(tmp_path, {"a.py": old}, {"b.py": new})
    assert kept == total == 2


def test_random_moves_keep_edits(tmp_path):
    rng = random.Random(273)
    for trial in range(40):
        folder = tmp_path / str(trial)
        folder.mkdir()
        old, new, expected = {}, {}, []
        for f in range(rng.randint(1, 5)):
            before, after = [], []
            for i in range(rng.randint(5, 40)):
                line = f"    value_{f}_{i} = calculate_something({i})"
                edit = rng.choice(
                    [
                        line,
                        line,
                        line,
                        line.lstrip(),
                        "\t" + line,
                        line + " ",
                        line + "1",
                    ]
                )
                before.append(line)
                after.append(edit)
                if line != edit:
                    expected.extend(["-" + line, "+" + edit])
            old[f"old{f}.py"] = "\n".join(before) + "\n"
            new[f"new{f}.py"] = "\n".join(after) + "\n"
        patch, _, _ = unmoved(folder, old, new)
        assert set(expected) <= set(changed(patch)), trial


@pytest.mark.parametrize("create", [True, False])
def test_empty_side_header_applies(tmp_path, create):
    files = {"one.txt": "one\n"}
    old, new = ({}, files) if create else (files, {})
    patch, _, _ = unmoved(tmp_path, old, new)
    header = "@@ -0,0 +1,1 @@" if create else "@@ -1,1 +0,0 @@"
    assert header in patch
    subprocess.run(
        ["git", "apply", "--check", "-p2"],
        input=patch.encode(),
        cwd=tmp_path / "old",
        check=True,
    )


def test_opposite_indent_edits(tmp_path):
    def function(name, indent):
        return (
            f"def {name}(x):\n    a = {name}_start(x)\n    b = {name}_next(a)\n"
            f"    c = {name}_end(b)\n    if c:\n" + " " * indent + "return c\n"
        )

    old = function("first", 4) + function("second", 8)
    new = function("first", 8) + function("second", 4)
    patch, _, total = unmoved(tmp_path, {"a.py": old}, {"b.py": new})
    assert total == 24
    assert [row for row in changed(patch) if "return" in row] == [
        "-    return c",
        "-        return c",
        "+        return c",
        "+    return c",
    ]


def test_neighbours_swap_in_one_hunk(tmp_path):
    other = (
        BETA.replace("beta", "other")
        .replace("names", "items")
        .replace("message_text", "other_text")
    )
    _, kept, total = unmoved(tmp_path, {"a.py": BETA + other}, {"a.py": other + BETA})
    assert (kept, total) == (0, 10)


def test_reorder_in_move(tmp_path):
    old = ALPHA.replace("    return", "    print(values)\n    return")
    new = ALPHA.replace("    total", "    print(values)\n    total")
    patch, _, _ = unmoved(tmp_path, {"a.py": old}, {"b.py": new})
    for sign in "+-":
        for row in old.splitlines()[1:3]:
            assert sign + row in changed(patch)


def synthetic(raw, old, new):
    blobs = [
        tuple(
            (name + ".py", "".join(row + "\n" for row in side[name]).encode())
            for side in (old, new)
        )
        for name in old
        if old[name] != new[name]
    ]
    body, kept, _, moves = loop.unmoved(raw.encode(), blobs)
    loop.verify(raw.encode(), body, moves, blobs)
    return body.decode(), kept


def test_random_function_moves():
    """Track edited source positions directly, independently of the filter."""
    import difflib

    rng = random.Random(273334)
    for trial in range(2000):
        size = rng.randint(5, 16)

        def function(name, size=size):
            return [
                f"def {name}():",
                *[f"    {name}_step({i})" for i in range(size - 2)],
                f"    return {name}_result",
            ]

        original = function("work")
        moved = original.copy()
        operation = rng.choice(
            ["move", "swap", "reindent", "reorder", "edit", "duplicate"]
        )
        edits = set()
        i = rng.randrange(1, size)
        if operation == "reorder":
            j = rng.choice([k for k in range(1, size) if k != i])
            moved[i], moved[j] = moved[j], moved[i]
            edits.update([i, j])
        elif operation in ("reindent", "edit"):
            moved[i] = (
                "    " + moved[i] if operation == "reindent" else moved[i] + " # edited"
            )
            edits.add(i)
        same = rng.choice([True, False])
        dest = "a" if same else "b"
        # A longer stationary span keeps the diff aligned to the known move.
        anchor = [f"# anchor {k}" for k in range(size * 3)]
        other = function("other") if operation == "swap" else []
        old = {"a": original + anchor, "b": []}
        old[dest] += other
        new = {"a": other + anchor, "b": []}
        start = len(new[dest])
        new[dest] += moved
        if operation == "duplicate":
            new[dest] += moved
        raw = []
        for name in old:
            if old[name] != new[name]:
                raw.append(f"diff --git a/{name} b/{name}")
                raw.extend(
                    difflib.unified_diff(
                        old[name], new[name], name, name, n=5, lineterm=""
                    )
                )
        patch, kept = synthetic("\n".join(raw) + "\n", old, new)
        headers_hold(patch)
        seen = set()
        for row in patch.splitlines():
            if row.startswith("diff --git "):
                name = row[-1]
            elif row.startswith("@@"):
                a, ac, b, bc = map(int, re.findall(r"\d+", row))
                a -= bool(ac)
                b -= bool(bc)
                assert 0 <= a <= len(old[name]) and 0 <= b <= len(new[name])
            elif not row.startswith(("--- ", "+++ ", "#")):
                if row[0] != "+":
                    assert old[name][a] == row[1:]
                    if row[0] == "-":
                        seen.add(("-", name, a))
                    a += 1
                if row[0] != "-":
                    assert new[name][b] == row[1:]
                    if row[0] == "+":
                        seen.add(("+", name, b))
                    b += 1
        for k in edits:
            assert {("-", "a", k), ("+", dest, start + k)} <= seen, (trial, patch)
        if operation == "duplicate":
            assert kept == 3 * size
        elif not same:
            assert kept == 2 * (size + len(other))
        else:
            assert kept == (2 * size if edits else 0), (trial, patch)


def test_edited_rename_applies_and_keeps_paths_aligned(sb):
    sb.write("before.py", BETA + ALPHA)
    base = sb.commit()
    sb.git("mv", "before.py", "after.py")
    sb.write("after.py", BETA.replace("return message_text", "return 0") + ALPHA)
    sb.write("tests/test_after.py", "pass\n")
    head = sb.commit()
    hunks = loop.Hunks(loop.Ctx(), base, head, "full.diff")
    sb.git("checkout", "--detach", base)
    subprocess.run(["git", "apply", "--check"], input=hunks.whole(), check=True)
    assert [name for name, _ in hunks.blocks] == ["after.py", "tests/test_after.py"]
    assert b"rename from before.py" in hunks.blocks[0][1]
    assert hunks.kept == hunks.total == 3


def test_partial_creation_and_deletion_are_labelled(tmp_path):
    text, _, _ = unmoved(tmp_path, {"a.py": ALPHA + BETA}, {"b.py": ALPHA + GAMMA})
    assert "Moved" not in text
    assert "deleted file mode" in text and "new file mode" in text
    assert "@@ -1,8 +0,0 @@" in text and "@@ -0,0 +1,6 @@" in text


def test_opposite_moves_with_shared_try(tmp_path):
    def function(name, indent):
        rows = [
            f"def {name}():",
            f"    {name}_start()",
            "    try:",
            "        do_shared_work()",
            "    except ValueError:",
            "        recover()",
            f"    return {name}_result",
        ]
        return "".join(" " * indent + row + "\n" for row in rows)

    old = function("first", 0) + function("second", 4)
    new = function("first", 4) + function("second", 0)
    _, kept, total = unmoved(tmp_path, {"a.py": old}, {"b.py": new})
    assert kept == total == 28


def test_duplicate_name_swap_beyond_context(sb):
    anchor = "".join(f"marker_{i} = {i}\n" for i in range(25))
    second = ALPHA.replace("* 2", "* 3")
    sb.write("module.py", ALPHA + anchor + second)
    base = sb.commit()
    sb.write("module.py", second + anchor + ALPHA)
    head = sb.commit()
    hunks = loop.Hunks(loop.Ctx(), base, head, "full.diff")
    assert hunks.kept == hunks.total > 0


def test_decorated_class_and_method_moves(tmp_path):
    cls = "@register\nclass Example:\n    @staticmethod\n    def run():\n        pass\n"
    _, kept, total = unmoved(tmp_path, {"a.py": cls}, {"b.py": cls})
    assert kept == total == 10


@pytest.mark.parametrize("size", range(3, 6))
@pytest.mark.parametrize("move", [False, True])
def test_statement_swap(tmp_path, size, move):
    def statement(name):
        return (
            f"    {name}(\n"
            + "".join(f"        {name}_{i},\n" for i in range(size - 2))
            + f"    )  # {name}\n"
        )

    a, b = statement("first"), statement("second")
    head = "def task():\n" + "    prepare()\n" * 10
    tail = "    return result\n"
    old = head + a + b + tail
    new = head + b + a + tail
    _, kept, total = unmoved(tmp_path, {"a.py": old}, {"b.py" if move else "a.py": new})
    assert kept == total


def test_reorder_spans_equal_middle(tmp_path):
    a, b = "    first_step()\n", "    second_step()\n"
    middle = "    checkpoint()\n"
    head = "def work():\n"
    _, kept, _ = unmoved(
        tmp_path, {"a.py": head + a + middle + b}, {"b.py": head + b + middle + a}
    )
    assert kept == 8


def test_moved_insertion_keeps_only_the_edit(tmp_path):
    edited = BETA.replace("    message_text", "    prepare()\n    message_text", 1)
    text, _, _ = unmoved(tmp_path, {"a.py": BETA}, {"b.py": edited})
    assert len(changed(text)) == 11 and "+    prepare()" in changed(text)


def test_block_between_distant_definitions(sb):
    block = "".join(f"    action_{i}()\n" for i in range(6))
    first = "def first():\n" + "    first_step()\n" * 20
    second = "def second():\n" + "    second_step()\n" * 20
    sb.write("module.py", first + block + second)
    base = sb.commit()
    sb.write("module.py", first + second + block)
    head = sb.commit()
    hunks = loop.Hunks(loop.Ctx(), base, head, "full.diff")
    assert hunks.total == hunks.kept == 12


@pytest.mark.parametrize(
    "reverse,duplicate", [(True, False), (False, True), (False, False)]
)
def test_unique_ordered_blocks(tmp_path, reverse, duplicate):
    a = "".join(f"first_{i}()\n" for i in range(5))
    b = a if duplicate else a.replace("first", "second")
    old = a + "gone()\n" + b
    new = (b if reverse else a) + "added()\n" + (a if reverse else b)
    _, kept, total = unmoved(tmp_path, {"a.py": old}, {"b.py": new})
    assert kept == total == 22


def test_statement_swap_with_full_context(sb):
    head = "def task():\n" + "    prepare()\n" * 10
    a = "".join(f"    first_{i}()\n" for i in range(6))
    b = a.replace("first", "second")
    sb.write("module.py", head + a + b)
    base = sb.commit()
    sb.write("module.py", head + b + a)
    head = sb.commit()
    hunks = loop.Hunks(loop.Ctx(), base, head, "full.diff")
    assert hunks.total == hunks.kept == 12


@pytest.mark.parametrize("edit", [False, True])
def test_move_between_kept_files_applies(sb, edit):
    sb.write("extra.py", "before()\n")
    sb.write("a.py", HEAD + ALPHA + BETA)
    sb.write("b.py", HEAD + GAMMA)
    base = sb.commit()
    sb.write("extra.py", "after()\n")
    sb.write("a.py", HEAD + ALPHA)
    moved = BETA.replace("print(message_text)", "print(0)") if edit else BETA
    sb.write("b.py", HEAD + GAMMA + moved)
    head = sb.commit()
    hunks = loop.Hunks(loop.Ctx(), base, head, "full.diff")
    assert hunks.kept == hunks.total == 12
    sb.git("checkout", "--detach", base)
    subprocess.run(["git", "apply", "--check"], input=hunks.whole(), check=True)


def test_random_definition_ownership():
    """The generator owns the old and new ranges. Compare signed file
    coordinates, so identical lines in two functions cannot trade places."""
    import difflib

    def positions(patch, visible=None):
        seen = set()
        for row in patch.splitlines():
            if row.startswith("diff --git "):
                file = row[-1]
                offset = 0
            elif row.startswith("@@"):
                match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", row)
                old, new = (int(x) - 1 for x in match.groups())
            elif not row.startswith(("--- ", "+++ ", "#")):
                # Omitted removals stay in the base as context. Omitted
                # additions never enter the projected file.
                if row[0] in "+-":
                    pos = (row[0], file, old if row[0] == "-" else new)
                    if visible is not None and pos not in visible:
                        offset += 1 if row[0] == "-" else -1
                    else:
                        seen.add(pos if row[0] == "-" else ("+", file, new + offset))
                old += row[0] != "+"
                new += row[0] != "-"
        return seen

    rng = random.Random(27305)
    for trial in range(2000):
        width, shared = rng.randint(1, 6), rng.randint(1, 8)
        op = rng.choice(["edit", "swap", "move", "reorder", "indent", "duplicate"])
        moving = op in ("swap", "move") or rng.choice([True, False])
        dst = rng.choice("ab") if moving else "a"
        anchor = [f"# stationary {i}" for i in range(80)]
        before, after = {"a": [], "b": []}, {"a": [], "b": []}
        expected = set()
        if moving:
            after["a"].extend(anchor)
        names = ["left", "right"]
        bodies = {}
        for n, name in enumerate(names):
            head = [f"def {name}():", f"    begin_{name}()"]
            one, two = [[f"    {name}_{s}_{i}()" for i in range(width)] for s in "xy"]
            common = [f"    shared_{k}()" for k in range(shared)]
            tail = [f"    return {name}_value"]
            old = head + one + two + common + tail
            new = old.copy()
            edits = []
            if op == "indent":
                start = len(head) + 2 * width
                edits = range(start, start + shared)
                for k in edits:
                    (old if n else new)[k] = "    " + old[k]
            elif not n and op == "reorder":
                new = head + two + one + common + tail
                edits = range(len(head), len(head) + 2 * width)
            elif not n and op == "edit":
                k = rng.randrange(1, len(old))
                new[k] += " # edited"
                edits = [k]
            # Invalid indentation prevents any filtering in either file.
            visible = dst != "a" or op == "indent" or edits or (op == "duplicate" and n)
            shown = range(len(old)) if visible else ()
            bodies[name] = (old, new, shown)
            expected.update(("-", "a", len(before["a"]) + k) for k in shown)
            before["a"].extend(old)
            if not moving and not n:
                before["a"].extend(anchor[:12])
        if moving:
            before["a"].extend(anchor)
        if op == "swap":
            names.reverse()
        for name in names:
            _, new, edits = bodies[name]
            expected.update(("+", dst, len(after[dst]) + k) for k in edits)
            after[dst].extend(new)
            if not moving and name == "left":
                after[dst].extend(anchor[:12])
        if op == "duplicate":
            extra = bodies["right"][1]
            expected.update(("+", dst, len(after[dst]) + k) for k in range(len(extra)))
            after[dst].extend(extra)
        rows = []
        for file in before:
            if before[file] != after[file]:
                rows.append(f"diff --git a/{file} b/{file}")
                rows.extend(
                    difflib.unified_diff(
                        before[file], after[file], file, file, n=5, lineterm=""
                    )
                )
        raw = "\n".join(rows) + "\n"
        expected = positions(raw, expected)
        body, _ = synthetic(raw, before, after)
        assert positions(body) == expected, (trial, op, raw, body)


def test_block_between_unpaired_definitions(tmp_path):
    block = "".join(f"    action_{i}()\n" for i in range(6))
    old = "def retired():\n" + block
    new = "def replacement():\n" + block
    text, _, _ = unmoved(tmp_path, {"a.py": old}, {"b.py": new})
    assert len(changed(text)) == 14


@pytest.mark.parametrize("opposite", [False, True])
def test_shared_calls_stay(sb, opposite):
    def function(name, deep):
        prefix = f"def {name}():\n" + f"    {name}_start()\n" * 10
        if deep is None:
            return prefix
        return (
            prefix
            + ("    if ready:\n" if deep else "")
            + "".join(
                ("        " if deep else "    ") + f"shared_{i}()\n" for i in range(5)
            )
        )

    other = True if opposite else None
    sb.write("calls.py", function("one", False) + function("two", other))
    base = sb.commit()
    sb.write("calls.py", function("one", other) + function("two", False))
    h = loop.Hunks(loop.Ctx(), base, sb.commit(), "full.diff")
    assert h.kept == h.total == (22 if opposite else 10)


@pytest.mark.parametrize("ext", ["py", "js"])
def test_swapped_shared_context(sb, ext):
    def function(name):
        if ext == "js":
            return f"function {name}() {{\n    {name}();\n    return 1;\n}}\n"
        return f"def {name}():\n    {name}()\n    return 1\n"

    a, b = map(function, ("one", "two"))
    sb.write("swap." + ext, a + b)
    base = sb.commit()
    sb.write("swap." + ext, b + a)
    h = loop.Hunks(loop.Ctx(), base, sb.commit(), "full.diff")
    if ext == "py":
        assert h.kept == 0 < h.total
        assert b"# Moved unchanged, not shown: swap." in h.whole()
    else:
        assert h.kept == h.total > 0


@pytest.mark.parametrize("failure", ["drop", "false", "raise", "read", "check", "cut"])
def test_filter_failure_preserves_raw(sb, monkeypatch, failure):
    import loop_inputs

    sb.write("a.py", "old()\n")
    base = sb.commit()
    sb.write("a.py", "new()\nextra()\n")
    head = sb.commit()
    raw = subprocess.check_output(["git", "diff", "--full-index", "-U5", base, head])

    def broken(patch, blobs):
        if failure == "drop":
            return patch.replace(b"+extra()\n", b"").replace(b"+1,2", b"+1,1"), 2, 3, []
        if failure == "false":
            return patch, 3, 3, [((0, 1, 1), (0, 1, 1))]
        raise RuntimeError

    if failure == "cut":
        monkeypatch.setattr(loop_inputs, "MAX_DIFF", len(raw) - 1)
        raw = raw[:-1] + loop.DIFF_CUT
    elif failure in ("read", "check"):

        def fail(*args):
            raise RuntimeError

        monkeypatch.setattr(
            loop_inputs, "context_blob" if failure == "read" else "verify", fail
        )
    else:
        monkeypatch.setattr(loop_inputs, "unmoved", broken)
    h = loop.Hunks(loop.Ctx(), base, head, "full.diff")
    assert (
        h.whole()
        == b"# The full diff: full.diff\n# No moved lines were left out.\n" + raw
    )


@pytest.mark.parametrize("ext", ["js", "jsx", "cjs", "mjs", "ts", "tsx"])
def test_script_moves_stay(tmp_path, ext):
    source = "function task() {\n  go();\n}\n"
    text, kept, total = unmoved(tmp_path, {"a." + ext: source}, {"b." + ext: source})
    assert kept == total > 0
    assert "Moved unchanged" not in text


@pytest.mark.parametrize("ext", ["js", "ts"])
@pytest.mark.parametrize("comment", [False, True])
def test_script_execution_stays(tmp_path, ext, comment):
    a = "const x = (() => {\n  go();\n})();\n"
    b = a.replace("x", "y")
    old, new = a + b, b + a
    if comment:
        fn = "function task() {\n  go();\n}\n"
        anchor = "/*\n" + "comment\n" * 6
        old, new = fn + anchor + "*/\n", anchor + fn + "*/\n"
    path = "a." + ext
    _, kept, total = unmoved(tmp_path, {path: old}, {path: new})
    assert kept == total > 0


def generated_pair(rng, ext, trial):
    """Build files from named pieces. Each line retains its original owner."""
    shared = [f"shared_{i}()" for i in range(rng.randint(1, 8))]
    block = [f"work_{i}()" for i in range(rng.randint(1, 8))]
    op = rng.choice(
        ("move", "swap", "copy", "rename", "edit", "indent", "order", "transfer")
    )
    decoration = ["@wrap"] if ext == "py" and rng.randrange(2) else []

    def function(name, body, indent=4):
        if ext == "py":
            start, end = [*decoration, f"def {name}():"], []
        else:
            start, end = [f"function {name}() {{"], ["}"]
        return name, start + [" " * indent + s for s in [*body, "return 1"]] + end

    one = function("one", block + shared)
    two = function("two", ["start()"] + shared)
    moved, other = one, two
    if op == "rename":
        moved = function("three", block + shared)
    if op == "edit":
        moved = function("one", block + ["extra()"] + shared)
    if op == "indent":
        moved = function("one", block + shared, 8)
    if op == "order":
        moved = function("one", shared + block)
    if op == "transfer":
        moved = function("one", shared)
        other = function("two", ["start()"] + shared + block)
    a, b = "a." + ext, "b." + ext
    cross = rng.choice([True, False])
    suffix = rng.choice(["()", " = 1"])
    anchor = None, [f"anchor_{i}{suffix}" for i in range(rng.randint(1, 12))]
    before = {a: [one, anchor], b: []}
    dest = b if cross else a
    before[dest].append(two)
    after = {a: [anchor], b: []}
    if op == "copy":
        after[a].insert(0, one)
        # Keep the source in the diff so the original counts toward uniqueness.
        after[a].insert(0, (None, [f"tag_{trial}()"]))
    if op == "swap":
        after[a].insert(0, other)
    else:
        after[dest].append(other)
    after[dest].append(moved)
    return before, after


def commit_pairs(cases):
    """Import real Git commits in one process to keep the test under a minute."""
    stream = bytearray()
    for mark, files in enumerate((files for pair in cases for files in pair), 1):
        stream.extend(
            (
                f"commit refs/heads/cases\nmark :{mark}\n"
                "committer Test <test@example.com> 1000000000 +0000\n"
                "data 4\ncase\ndeleteall\n"
            ).encode()
        )
        for path, pieces in files.items():
            body = "".join(line + "\n" for _, rows in pieces for line in rows).encode()
            stream.extend(
                f"M 100644 inline {path}\ndata {len(body)}\n".encode() + body + b"\n"
            )
        stream.extend(b"\n")
    subprocess.run(["git", "fast-import", "--quiet"], input=stream, check=True)
    return subprocess.check_output(
        ["git", "rev-list", "--reverse", "cases"], text=True
    ).splitlines()


def expected_changes(pair, raw, patches):
    """Remove only generator-owned lines of unique identical definitions."""
    from test_loop_moves import apply_shown

    changed_files = [name for name in pair[0] if pair[0][name] != pair[1][name]]
    pieces = [
        [piece for path in changed_files for piece in files[path]] for files in pair
    ]

    def tail(files, path):
        for name, rows in reversed(files[path]):
            if rows[0].startswith("def "):
                yield name, rows
            elif not rows[0].endswith(" = 1"):
                break

    omit = {
        (path, name)
        for path in changed_files
        for name, rows in tail(pair[0], path)
        if (name, rows) in tail(pair[1], path)
        and all(side.count((name, rows)) == 1 for side in pieces)
        and all(sum(n == name for n, _ in files[path]) == 1 for files in pair)
    }
    result, edits, split = {}, {}, {}
    for row in raw.splitlines():
        if row.startswith("diff --git "):
            path = row.split("/")[-1]
            result[path] = []
            edits[path] = []
            split[path] = [], []
            owners = [
                [name for name, rows in side[path] for _ in rows] for side in pair
            ]
        elif row.startswith("@@"):
            coords = [
                int(x) - 1
                for x in re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", row).groups()
            ]
        elif not row.startswith(("--- ", "+++ ", "index ")):
            hidden = [
                (path, side[n] if n < len(side) else None) in omit
                for side, n in zip(owners, coords, strict=True)
            ]
            for side, sign in enumerate("-+"):
                # A line shared with a moved function is a change of its own.
                if not hidden[side] and (
                    row[0] == sign or (row[0] == " " and hidden[1 - side])
                ):
                    split[path][side].append(sign + row[1:])
                if row[0] == sign:
                    result[path].append(row)
                    if (path, owners[side][coords[side]]) not in omit:
                        edits[path].append((coords[0], row))
                coords[side] += row[0] in (" ", sign)

    # Git can align shared lines across functions. Replay visible edits and
    # require every generated piece to survive intact, in an allowed order.
    def intact(path, shown):
        expected = []
        for name, rows in pair[1][path]:
            if (path, name) in omit:
                if rows[0] in shown:
                    pos = shown.index(rows[0])
                    if shown[pos : pos + len(rows)] == rows:
                        del shown[pos : pos + len(rows)]
                        continue
                return False
            expected.extend(rows)
        return shown == expected

    for path in changed_files:
        if len(edits[path]) == len(result[path]):
            continue
        old = [line for _, rows in pair[0][path] for line in rows]
        shown = old.copy()
        for pos, row in reversed(edits[path]):
            if row.startswith("-"):
                del shown[pos]
            else:
                shown.insert(pos, row[1:])
        if intact(path, shown):
            result[path] = [row for _, row in edits[path]]
            continue
        # Otherwise the file is whole, or shows exactly the lines of the other
        # pieces, in an order that gives the new file.
        rows = changed(patches[path])
        if split[path] == tuple([r for r in rows if r[0] == s] for s in "-+"):
            text = "".join(line + "\n" for line in old)
            if intact(path, apply_shown(text, patches[path]).decode().splitlines()):
                result[path] = rows
    return result


def test_seeded_git_moves(sb):
    rng = random.Random(273)
    cases = [
        generated_pair(rng, ext, i)
        for ext, count in (("py", 500), ("js", 100))
        for i in range(count)
    ]
    commits = iter(commit_pairs(cases))
    fallback = 0
    ctx = loop.Ctx()
    for trial, pair in enumerate(cases):
        base, head = next(commits), next(commits)
        h = loop.Hunks(ctx, base, head, "full.diff")
        fallback += h.fallback
        raw = sb.git("diff", "-U5", base, head)
        patches = {path: data.decode() for path, data in h.blocks}
        actual = {path: changed(patch) for path, patch in patches.items()}
        expected = expected_changes(pair, raw, patches)
        assert actual == expected, (trial, raw, h.whole())
    assert fallback == 0


@pytest.mark.parametrize(
    "ext,source",
    [
        ("txt", ALPHA),
        ("py", ALPHA + "invalid syntax\n"),
        ("py", "from module import *\n" + ALPHA),
    ],
)
def test_unrecognized_moves_stay(tmp_path, ext, source):
    _, kept, total = unmoved(tmp_path, {"a." + ext: source}, {"b." + ext: source})
    assert kept == total > 0


def test_move_ambiguity_across_files(tmp_path):
    _, kept, total = unmoved(tmp_path, {"a.py": ALPHA, "b.py": ALPHA}, {"c.py": ALPHA})
    assert kept == total == 9


def test_inner_function_is_never_an_independent_move(tmp_path):
    old = "def outer():\n    def inner():\n        pass\n    return 1\n"
    _, kept, total = unmoved(tmp_path, {"a.py": old}, {"b.py": old.replace("1", "2")})
    assert kept == total == 8


def test_changed_class_scope_stays(tmp_path):
    old = "class First:\n    def task(self):\n        pass\n"
    _, kept, total = unmoved(
        tmp_path, {"a.py": old}, {"b.py": old.replace("First", "Second")}
    )
    assert kept == total == 6


def test_move_notes_follow_new_file(sb):
    prefix = "from __future__ import annotations\n"
    typed = ALPHA.replace("values):", "values: Values):")
    anchor = "X = 1\n" * 30
    sb.write("a.py", "pass\n")
    sb.write("a old.py", prefix + typed + BETA + anchor)
    base = sb.commit()
    sb.write("a.py", "X = 1\n")
    sb.write("tests/new.py", prefix + anchor + BETA + typed)
    sb.git("rm", "a old.py")
    h = loop.Hunks(loop.Ctx(), base, sb.commit(), "full.diff")
    assert [name for name, _ in h.blocks] == ["a.py", "tests/new.py"]
    assert h.kept == 2 < h.total
    assert h.blocks[1][1].startswith(
        b"# Moved unchanged, not shown: a old.py:2-4 -> tests/new.py:37-39\n"
        b"# Moved unchanged, not shown: a old.py:5-9 -> tests/new.py:32-36\n"
        b"diff --git "
    )


def test_blank_lines_in_move_ranges(tmp_path):
    source = "\n \n" + ALPHA + "\n\n"
    anchor = BETA + GAMMA
    old, new = source + anchor, anchor + source
    text, kept, total = unmoved(tmp_path, {"a.py": old}, {"a.py": new})
    assert kept == 0 < total
    match = re.search(r"a.py:(\d+)-(\d+) -> a.py:(\d+)-(\d+)", text)
    a, b, c, d = map(int, match.groups())
    assert (
        old.splitlines(True)[a - 1 : b]
        == new.splitlines(True)[c - 1 : d]
        == source.splitlines(True)
    )


def test_partial_whole_creation_and_deletion(tmp_path):
    text, kept, total = unmoved(tmp_path, {"a.py": ALPHA}, {"b.py": ALPHA})
    assert kept == total > 0
    assert "Moved" not in text
