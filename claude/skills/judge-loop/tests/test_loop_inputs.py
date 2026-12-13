"""Tests of the judges' input: built at brief, rebuilt for a moved branch,
without generated files, and cut per judge past the cap."""

from __future__ import annotations

import pytest
from loop_fixtures import brief_of, ends, loop, result
from test_loop_stack import ROLE, ROOT, nine_on, start_stack, tens

REL = "docs/loops/feat-1-x/build"


def lines_of(tag, size):
    """About size bytes of lines that are each unique, so none counts as moved."""
    line = f"{tag}_{{i}} = {{i}}  # {'x' * 40}\n"
    count = size // len(line.format(i=0))
    return "".join(line.format(i=i) for i in range(count))


# Built at launch --------------------------------------------------------------


def test_a_brief_again_builds_the_hunks_again(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    hunks = sb.loopdir() / "hunks.patch"
    hunks.write_text("old input\n")
    run = sb.run("brief")
    assert run.code == 0, run
    assert "+line 0" in hunks.read_text()
    assert not any(line.startswith("moved since") for line in run.lines), run


def test_a_moved_branch_is_named_and_its_input_built_again(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    old = sb.head()
    new = sb.change("app.py", 4, tag="later")
    run = sb.run("brief")
    assert run.code == 0, run
    moved = f"moved since round 1 was briefed: feat/1-x {old[:7]} -> {new[:7]}"
    assert moved in run.lines, run
    assert "+later 3" in (sb.loopdir() / "hunks.patch").read_text()


def test_a_moved_branch_of_a_stack_is_named(sb):
    start_stack(sb)
    assert sb.run("brief").code == 0
    old = sb.git("rev-parse", "feat/11-a")
    sb.git("checkout", "-q", "feat/11-a")
    new = sb.change("a.py", 5, tag="later")
    sb.git("checkout", "-q", "feat/12-b")
    sb.git("merge", "-q", "--no-edit", "feat/11-a")
    run = sb.run("brief")
    assert run.code == 0, run
    moved = f"moved since round 1 was briefed: feat/11-a {old[:7]} -> {new[:7]}"
    assert moved in run.lines, run
    top_line = "moved since round 1 was briefed: feat/12-b "
    assert any(line.startswith(top_line) for line in run.lines), run
    text = (sb.root / ROOT / "stack.md").read_text()
    top = sb.head()
    assert (
        f"Heads this input was built for: feat/11-a {new[:7]}, feat/12-b {top[:7]}"
        in text
    )


def test_round_refuses_a_branch_of_the_stack_moved_after_the_brief(sb):
    start_stack(sb)
    assert sb.run("brief").code == 0
    for role in loop.FULL_PANEL:
        assert sb.save(role, result(10)).code == 0
    sb.git("checkout", "-q", "feat/11-a")
    sb.change("a.py", 5, tag="later")
    sb.git("checkout", "-q", "feat/12-b")
    run = sb.run("round")
    ends(
        run,
        2,
        "Refused: feat/11-a moved after the judges were briefed",
        "Next: loop.py brief, then judge again.",
    )
    assert sb.rounds() == 0


# Generated files --------------------------------------------------------------


def test_rendered_docs_pages_are_left_out_of_the_hunks(sb):
    sb.write("docs-source/guide.md", "# Guide\n\nsource line\n")
    sb.write("documentation/guide.html", "<p>rendered line</p>\n")
    sb.write("documentation/sub/more.html", "<p>more rendered</p>\n")
    sb.write("documentation/search.json", '{"rendered": 1}\n')
    sb.start_build()
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_text()
    assert "+source line" in patch and "+line 0" in patch
    assert "rendered" not in patch.split("\n", 2)[2], patch
    assert patch.split("\n")[1] == (
        "# Generated files left out (rendered from docs-source/): "
        "documentation/guide.html, documentation/search.json, "
        "documentation/sub/more.html"
    )
    assert "rendered line" in (sb.loopdir() / "judge" / "r1.diff").read_text()


def test_html_without_docs_source_stays_in_the_hunks(sb):
    sb.write("documentation/guide.html", "<p>written by hand</p>\n")
    sb.start_build()
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_text()
    assert "written by hand" in patch
    assert "Generated files" not in patch


def test_a_stack_patch_leaves_rendered_pages_out(sb):
    sb.on_base("docs-source/guide.md", "# Guide\n")
    start_stack(sb)
    sb.judge(tens(**{ROLE: nine_on(21)}))
    sb.git("checkout", "-q", "feat/11-a")
    sb.write("docs-source/guide.md", "# Guide\n\nsource line\n")
    sb.write("documentation/guide.html", "<p>rendered line</p>\n")
    sb.commit("docs: guide")
    sb.git("checkout", "-q", "feat/12-b")
    sb.git("merge", "-q", "--no-edit", "feat/11-a")
    assert sb.run("brief").code == 0
    first = (sb.root / ROOT / "stack" / "pr21.patch").read_text()
    assert first.startswith("# Its own commits since round 1"), first
    assert "+source line" in first and "rendered" not in first


# The cap per judge --------------------------------------------------------------


def big_change(sb, code=150_000, tests=150_000):
    sb.two_judges("security, tests")
    sb.write("big.py", lines_of("code", code))
    sb.write("tests/test_big.py", lines_of("check", tests))
    sb.start_build()


def test_past_the_cap_test_hunks_go_only_to_the_judge_of_the_tests(sb):
    big_change(sb)
    run = sb.run("brief")
    assert run.code == 0, run
    folder = sb.loopdir()
    common = (folder / "hunks.patch").read_bytes()
    tests = (folder / "hunks-tests.patch").read_bytes()
    assert len(common) <= loop.HUNKS_CAP and len(tests) <= loop.HUNKS_CAP
    assert b"tests/test_big.py" not in common and b"+code_0 = 0" in common
    assert common.split(b"\n")[1].startswith(b"# Test files left out: ")
    assert tests.index(b"+check_0 = 0") < tests.index(b"+code_0 = 0")
    assert tests.rstrip(b"\n").endswith(
        f"are only in {REL}/judge/r1.diff -----".encode()
    )
    _, prompt = brief_of(run, "tests", 1)
    assert any(f"{REL}/hunks-tests.patch" in line for line in prompt), prompt
    _, prompt = brief_of(run, "security", 1)
    text = "\n".join(prompt)
    assert f"{REL}/hunks.patch" in text and "hunks-tests.patch" not in text


def test_under_the_cap_every_judge_reads_the_same_hunks(sb):
    big_change(sb, code=20_000, tests=20_000)
    run = sb.run("brief")
    assert run.code == 0, run
    assert not (sb.loopdir() / "hunks-tests.patch").exists()
    _, prompt = brief_of(run, "tests", 1)
    assert "hunks-tests.patch" not in "\n".join(prompt)


def test_the_final_round_reads_the_whole_hunks(sb):
    big_change(sb)
    assert sb.run("brief").code == 0
    for role in ("security", "tests"):
        assert sb.save(role, result(9)).code == 0
    assert sb.run("round").code == 1
    sb.change("app.py", 4, tag="r2")
    sb.set_state(final=True)
    run = sb.run("brief")
    assert run.code == 0, run
    common = (sb.loopdir() / "hunks.patch").read_bytes()
    assert len(common) > loop.HUNKS_CAP
    assert b"tests/test_big.py" in common and b"cut here" not in common
    _, prompt = brief_of(run, "tests", 2)
    assert "hunks-tests.patch" not in "\n".join(prompt)


@pytest.mark.parametrize(
    "path, test",
    [
        ("tests/test_x.py", True),
        ("src/__tests__/a.js", True),
        ("pkg/thing_test.go", True),
        ("web/app.spec.ts", True),
        ("web/app.test.tsx", True),
        ("src/FooTest.java", True),
        ("conftest.py", True),
        ("src/latest.py", False),
        ("contest/app.py", False),
        ("app.py", False),
    ],
)
def test_test_files_are_told_apart(path, test):
    assert loop.is_test(path) is test


def test_the_judges_that_cover_tests():
    covering = [j for j in loop.JUDGES if loop.covers_tests(j)]
    assert covering == ["general", "tests", "correctness+tests"]
