"""Tests of the judges' input: built at brief, rebuilt for a moved branch,
without generated files, and cut per judge past the cap."""

from __future__ import annotations

import pytest
from loop_fixtures import brief_of, ends, loop, nine, result
from test_loop_stack import (
    CRITERIA,
    ROLE,
    ROOT,
    nine_on,
    stack_file,
    start_stack,
    tens,
)

REL = "docs/loops/feat-1-x/build"


def lines_of(tag, size, width=40):
    """About size bytes of lines that are each unique, so none counts as moved."""
    line = f"{tag}_{{i}} = {{i}}  # {'x' * width}\n"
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
    sb.on_base("CLAUDE.md", "Judge rules off: docs-only\n")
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


@pytest.mark.parametrize(
    "path, attributes",
    [
        ("gen/api.py", "gen/** linguist-generated\n"),
        ("data/blob.txt", "*.txt -diff\n"),
    ],
)
def test_files_the_base_marks_generated_are_left_out(sb, path, attributes):
    sb.on_base(".gitattributes", attributes)
    sb.git("merge", "-q", "--no-edit", "main")
    sb.write(path, "generated line\n")
    sb.start_build()
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_text()
    assert "generated line" not in patch and "+line 0" in patch
    line = f"# Files marked generated left out: {path}"
    assert line in patch.split("\n"), patch
    assert "generated line" in (sb.loopdir() / "judge" / "r1.diff").read_text()


@pytest.mark.parametrize(
    "path, attributes, on_base",
    [
        ("package-lock.json", "", False),
        ("web/yarn.lock", "", False),
        ("gen/api.py", "gen/** linguist-generated\n", False),
        ("auth/secrets.py", "auth/** linguist-generated\n", True),
        ("package-lock.json", "package-lock.json -diff\n", True),
    ],
    ids=[
        "lockfile",
        "nested lockfile",
        "marked by the work",
        "sensitive",
        "lockfile marked by the base",
    ],
)
def test_lockfiles_and_files_the_work_marks_stay_in_the_hunks(
    sb, path, attributes, on_base
):
    if attributes:
        (sb.on_base if on_base else sb.write)(".gitattributes", attributes)
        if on_base:
            sb.git("merge", "-q", "--no-edit", "main")
    sb.write(path, "generated line\n")
    sb.start_build()
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_text()
    assert "+generated line" in patch and "generated left out" not in patch


def test_a_delta_leaves_rendered_pages_out_and_is_cut(sb):
    sb.on_base("CLAUDE.md", "Judges: security, tests\nJudge rules off: growth\n")
    sb.write("docs-source/guide.md", "# Guide\n")
    sb.start_build()
    assert sb.judge({"security": nine("I1"), "tests": nine("I1")}).code == 1
    sb.write("documentation/guide.html", "<p>rendered line</p>\n")
    sb.write("big.py", lines_of("code", 150_000))
    sb.write("tests/test_big.py", lines_of("check", 150_000))
    sb.commit("feat: more")
    run = sb.run("brief")
    assert run.code == 0, run
    security = sb.stored("security", ext="delta.diff").read_bytes()
    tests = sb.stored("tests", ext="delta.diff").read_bytes()
    assert len(security) <= loop.HUNKS_CAP and len(tests) <= loop.HUNKS_CAP
    assert b"rendered line" not in security + tests
    assert b"tests/test_big.py" not in security and b"+code_0 = 0" in security
    assert tests.index(b"+check_0 = 0") < tests.index(b"+code_0 = 0")


def test_the_estimate_reads_the_hunks(sb):
    sb.write("docs-source/guide.md", "# Guide\n")
    sb.write("documentation/guide.html", lines_of("page", 1_000_000))
    sb.start_build()
    assert sb.state()["token_budget"]["input"] * loop.BYTES_PER_TOKEN < 10_000


def test_the_estimate_counts_the_hunks_up_to_the_cap(sb):
    sb.write("big.py", lines_of("code", 400_000))
    sb.start_build()
    cap = loop.HUNKS_CAP // loop.BYTES_PER_TOKEN
    assert sb.state()["token_budget"]["input"] == cap


# The cap per judge --------------------------------------------------------------


def big_change(sb, code=150_000, tests=150_000, roles="security, tests"):
    sb.two_judges(roles)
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
        f'Read them in {REL}/judge/r1.diff, or answer "read": "part" and name '
        f'them in "unread" -----'.encode()
    )
    _, prompt = brief_of(run, "tests", 1)
    assert any(f"{REL}/hunks-tests.patch" in line for line in prompt), prompt
    assert loop.READ_ORDER.format(hunks="hunks-tests.patch") in prompt
    _, prompt = brief_of(run, "security", 1)
    text = "\n".join(prompt)
    assert f"{REL}/hunks.patch" in text and "hunks-tests.patch" not in text


def test_test_hunks_over_the_cap_still_come_first_for_the_judge_of_the_tests(sb):
    big_change(sb, code=2_000, tests=600_000)
    assert sb.run("brief").code == 0
    folder = sb.loopdir()
    tests = (folder / "hunks-tests.patch").read_bytes()
    assert tests.split(b"\n")[1:3] == [
        loop.TESTS_FIRST.encode(),
        b"diff --git a/tests/test_big.py b/tests/test_big.py",
    ]
    assert b"+code_0" not in tests and b"the hunks of tests/test_big.py" in tests
    assert b"big.py are not all here" in tests
    mixed = (folder / "hunks-with-tests.patch").read_bytes()
    assert mixed.index(b"+code_0 = 0") < mixed.index(b"+check_0 = 0")


def test_past_the_cap_the_general_judge_reads_the_code_first(sb):
    big_change(sb, roles="general, tests")
    run = sb.run("brief")
    assert run.code == 0, run
    mixed = (sb.loopdir() / "hunks-with-tests.patch").read_bytes()
    assert len(mixed) <= loop.HUNKS_CAP
    assert mixed.index(b"+code_0 = 0") < mixed.index(b"+check_0 = 0")
    _, prompt = brief_of(run, "general", 1)
    assert loop.READ_ORDER.format(hunks="hunks-with-tests.patch") in prompt
    assert any(f"{REL}/hunks-with-tests.patch" in line for line in prompt)


def test_past_the_cap_a_file_too_big_gives_way_to_the_small_ones(sb):
    sb.write("a_big.py", lines_of("big", 300_000))
    sb.write("b_small.py", lines_of("small", 2_000))
    sb.start_build()
    assert sb.run("brief").code == 0
    patch = (sb.loopdir() / "hunks.patch").read_bytes()
    assert len(patch) <= loop.HUNKS_CAP
    assert b"+small_0 = 0" in patch and b"+big_0 = 0" in patch
    assert patch.index(b"+small_0 = 0") < patch.index(b"+big_0 = 0")
    cut = patch.rstrip(b"\n").rsplit(b"\n", 1)[-1].decode()
    assert cut == (
        f"----- cut here at {loop.size_text(loop.HUNKS_CAP)}: the hunks of "
        f"a_big.py are not all here. Read them in {REL}/judge/r1.diff, or "
        'answer "read": "part" and name them in "unread" -----'
    )
    assert not (sb.loopdir() / "hunks-tests.patch").exists()


def test_a_stack_patch_past_the_cap_is_cut_and_split(sb):
    sb.git("checkout", "-q", "-b", "feat/11-a", "main")
    sb.write("big.py", lines_of("code", 150_000, width=900))
    sb.write("tests/test_big.py", lines_of("check", 150_000, width=900))
    sb.commit("feat: big")
    sb.git("checkout", "-q", "-b", "feat/12-b", "feat/11-a")
    sb.change("b.py", 3, tag="b")
    run = sb.run("start", "build", "--stack", stack_file(sb))
    assert run.code == 0, run
    sb.criteria(text=CRITERIA)
    assert sb.run("brief").code == 0
    folder = sb.root / ROOT / "stack"
    code = (folder / "pr21.patch").read_bytes()
    tests = (folder / "pr21-tests.patch").read_bytes()
    mixed = (folder / "pr21-with-tests.patch").read_bytes()
    assert max(len(code), len(tests), len(mixed)) <= loop.HUNKS_CAP
    assert b"tests/test_big.py" not in code and b"+code_0 = 0" in code
    assert f"{ROOT}/stack/pr21-tests.patch".encode() in code.split(b"\n")[1]
    assert tests.index(b"+check_0 = 0") < tests.index(b"+code_0 = 0")
    assert mixed.index(b"+code_0 = 0") < mixed.index(b"+check_0 = 0")
    assert not (folder / "pr22-tests.patch").exists()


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
    for name in ("hunks-tests.patch", "hunks-with-tests.patch"):
        assert not (sb.loopdir() / name).exists(), name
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
        ("tests.py", True),
        ("pkg/test.py", True),
        ("pkg/app_tests.py", True),
        ("spec/app_spec.rb", True),
        ("api/openapi.spec.yaml", False),
        ("web/fixture.test.json", False),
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


def test_existing_tests_in_the_build_hunks(sb):
    moved = "def test_move(): assert ok()\n"
    old = (
        "def test_edit(): assert value == 4\n"
        "def test_remove(): assert present\n"
        "def test_old(): assert valid\n"
        "def test_skip(): assert ready\n"
        "def test_same(): pass\n"
    )
    sb.on_base("tests/a.py", old + moved)
    sb.on_base("tests/gone.py", "def test_gone(): pass\n")
    sb.on_base("spec/check.xyz", "check 1\n")
    sb.git("merge", "-q", "--no-edit", "main")
    sb.write(
        "tests/a.py",
        "def test_edit(): assert value\n"
        "def test_new_name(): assert valid\n"
        "@pytest.mark.skip(reason='later')\n"
        "def test_skip(): assert ready\n"
        "def test_same(): pass\n"
        "def test_added(): pass\n",
    )
    sb.write("tests/b.py", moved)
    sb.git("rm", "tests/gone.py")
    sb.write("spec/check.xyz", "check 2\n")
    sb.start_build()
    assert sb.run("brief").code == 0
    header = (sb.loopdir() / "hunks.patch").read_text().split("diff --git")[0]
    assert "edited tests/a.py::test_edit" in header
    assert "deleted tests/a.py::test_remove" in header
    assert "renamed tests/a.py::test_old -> tests/a.py::test_new_name" in header
    assert "skipped tests/a.py::test_skip" in header
    assert "deleted tests/gone.py::test_gone" in header
    assert "moved tests/a.py::test_move -> tests/b.py::test_move" in header
    assert "edited spec/check.xyz (whole file)" in header
    assert "test_added" not in header and "test_same" not in header


def test_only_added_tests_have_an_explicit_empty_list(sb):
    sb.write("tests/new.py", "def test_added(): pass\n")
    sb.start_build()
    assert sb.run("brief").code == 0
    header = (sb.loopdir() / "hunks.patch").read_text().split("diff --git")[0]
    assert "no existing tests changed" in header
    assert "test_added" not in header


@pytest.mark.parametrize(
    "before, after, reason",
    [
        ("def test_x(): pass", "def test_x(:", "SyntaxError"),
        ("def test_x(:", "def test_x(): pass", "SyntaxError"),
        ("def test_x(): pass", "def test_x(): pass\n" * 2, "duplicate"),
        ("def test_x(:", None, "SyntaxError"),
        ("def test_x(): pass", "#" * (loop.MAX_DIFF + 1), "too large"),
    ],
    ids=["broken", "repaired", "duplicate", "deleted", "oversized"],
)
def test_whole_file_when_tests_cannot_be_compared(sb, before, after, reason):
    sb.on_base("test_x.py", before)
    mixed = after is None
    if mixed:
        sb.on_base("test_y.py", "def test_y(): assert ok\n")
    sb.git("merge", "-q", "--no-edit", "main")
    if after is None:
        sb.git("rm", "test_x.py")
    else:
        sb.write("test_x.py", after)
    if mixed:
        sb.write("test_y.py", "def test_y(): pass\n")
        sb.write("test_added.py", "def test_added(:\n")
    sb.start_build()
    run = sb.run("brief")
    assert run.code == 0, run
    header = (sb.loopdir() / "hunks.patch").read_text().split("diff --git")[0]
    action = "deleted" if after is None else "edited"
    line = f"# {action} test_x.py (whole file; cannot be compared per test: "
    [entry] = [row for row in header.splitlines() if row.startswith(line)]
    assert reason in entry and entry.endswith(")") and entry.isprintable()
    assert "test_x.py::" not in header and "test_added.py" not in header
    if mixed:
        assert "edited test_y.py::test_y" in header
    assert "no existing tests changed" not in header


def test_reordered_methods_and_class_skip(sb):
    first = "    def test_one(self): pass\n"
    second = "    def test_two(self): pass\n"
    group = "class TestGroup:\n    async def test_async(self): pass\n"
    sb.on_base("test_x.py", "class TestOrder:\n" + first + second + group)
    sb.git("merge", "-q", "--no-edit", "main")
    sb.write(
        "test_x.py",
        "class TestOrder:\n" + second + first + "@unittest.skip('later')\n" + group,
    )
    sb.start_build()
    assert sb.run("brief").code == 0
    header = (sb.loopdir() / "hunks.patch").read_text().split("diff --git")[0]
    assert "moved test_x.py::TestOrder::test_" in header
    assert "skipped test_x.py::TestGroup::test_async" in header


def test_module_and_runtime_skips(sb):
    sb.on_base("test_mod.py", "def test_mod(): pass\n")
    sb.on_base("test_run.py", "def test_run(): assert ok\n")
    sb.git("merge", "-q", "--no-edit", "main")
    sb.write("test_mod.py", "pytestmark = pytest.mark.skip\ndef test_mod(): pass\n")
    sb.write("test_run.py", "def test_run(): pytest.skip('later')\n")
    sb.start_build()
    assert sb.run("brief").code == 0
    header = (sb.loopdir() / "hunks.patch").read_text().split("diff --git")[0]
    assert "skipped test_mod.py::test_mod" in header
    assert "skipped test_run.py::test_run" in header


def test_annotated_module_skip_lists_existing_tests(sb):
    body = "def test_ready(): assert ready\n"
    sb.on_base("test_mod.py", body)
    sb.git("merge", "-q", "--no-edit", "main")
    sb.write("test_mod.py", "pytestmark: object = pytest.mark.skip\n" + body)
    sb.start_build()
    assert sb.run("brief").code == 0
    header = (sb.loopdir() / "hunks.patch").read_text().split("diff --git")[0]
    assert "skipped test_mod.py::test_ready" in header
