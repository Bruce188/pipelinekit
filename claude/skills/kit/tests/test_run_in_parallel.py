"""Work runs at the same time unless it depends on other work: the one rule, the
limits, what still waits, and no text of the kit that says otherwise."""

import re

import pytest
from check_fixtures import REPO, check
from test_cloud_sessions import repo_with, session_lines
from test_side_sessions import flat, read, rule, section

HEADING = "At the same time"
FIXERS = (
    "Fixers whose items touch different files run at the same time, each in a "
    "worktree of its own"
)
SAME_FILE = "fixers of the same file run bottom-up and one after another"


def together():
    return flat(section(read("claude/CLAUDE.md.template"), HEADING))


def kit_texts():
    """Every text of the kit an agent or a user reads, tests and vendored left out."""
    found = [REPO / "claude" / "CLAUDE.md.template", REPO / "README.md"]
    found += (REPO / "docs-source").glob("*.md")
    for path in (REPO / "claude").rglob("*.md"):
        if "tests" not in path.parts and "frontend-design" not in path.parts:
            found.append(path)
    return found


# ---------------------------------------------------------------- the one place


def test_independent_work_starts_together():
    text = together()
    for phrase in (
        "Work waits only for a result it needs",
        "starts together, in one message",
        "independent checks",
        "the judges of a round",
        "its CI run, its acceptance test and its judge round",
        "Tests use the cores they can",
        "at most half of them on the user's computer (`pytest -n 4` of 8), all of them "
        "in the cloud",
    ):
        assert phrase in text, phrase


def test_what_protects_quality_still_waits():
    text = together()
    for phrase in (
        "the acceptance test and the judges, for a green base",
        "the last judge round, for green CI on its commit",
        "a merge, for every gate; one merge at a time",
        "the same part of a file, or the same generated file",
    ):
        assert phrase in text, phrase


def test_the_rule_stands_in_one_place():
    phrase = "Work waits only for a result it needs"
    holding = [p for p in kit_texts() if phrase in flat(p.read_text(encoding="utf-8"))]
    assert holding == [REPO / "claude" / "CLAUDE.md.template"]


def test_no_text_of_the_kit_says_otherwise():
    old = (
        "Issues that touch the same files run one after another",
        "issues that touch the same files into one stack",
        "issues that touch the same files go into one stack",
        "one fixer per pull request, bottom-up and one after another",
        "before the next fixer starts",
        "At most 3 sessions at once",
        "through the `ship` skill, one at a time",
        "After the passed test, the build is judged",
        "Two pieces that touch the same files are one piece",
    )
    for path in kit_texts():
        text = flat(path.read_text(encoding="utf-8"))
        for phrase in old:
            assert phrase.lower() not in text.lower(), f"{path.name}: {phrase}"


def test_the_brief_of_a_cloud_session_carries_the_rule():
    # That session does not see the template.
    text = flat(read("claude/skills/kit/cloud-brief.md"))
    assert "run independent ones side by side and tests on every core" in text


# ---------------------------------------------------------------- the full suite


def test_the_whole_suite_runs_once_in_ci():
    text = together()
    assert (
        "Locally, run only the tests of the files you touched: CI runs the whole "
        "suite, once. Without CI, the finishing agent (the one agent that finishes "
        "the work) runs the whole suite once, before the last push."
    ) in text
    for rel in ("ship/SKILL.md", "judge-loop/SKILL.md", "kit/cloud-brief.md"):
        assert "finishing agent" in read(f"claude/skills/{rel}")
    ship = read("claude/skills/ship/SKILL.md")
    assert "run the tests there only without CI" not in ship
    assert "without CI, the whole suite" not in ship


def test_no_text_of_the_kit_orders_a_full_local_run_ci_repeats():
    old = (
        "run the tests again",
        "runs the full suite and watches CI",
        "run the whole suite once at the end, unless your brief says a runner",
        "the project's full test suite, once and in parallel",
        "runs the test suite and the affected path",
        "The test suite plus one run",
        "through the test suite and the affected path",
        "Run the tests or start the app once on the base branch",
        "The project's tests pass after every change",
        "checks (tests, linters, formatters)",
        "full test suites",
        "a test suite on every core",
        "-n auto",
    )
    texts = [*kit_texts(), *(REPO / "claude/skills/ship").glob("*.py")]
    for path in texts:
        text = flat(path.read_text(encoding="utf-8"))
        for phrase in old:
            assert phrase.lower() not in text.lower(), f"{path.name}: {phrase}"


# ---------------------------------------------------------------- sessions


def test_each_place_has_its_own_limit():
    for text in (flat(rule()), flat(read("docs-source/sessions.md"))):
        assert "3 sessions on" in text and "8 in the cloud" in text
        assert "`Side sessions: N`" in text and "`Cloud sessions: N`" in text


def test_cloud_sessions_slow_down_when_the_allowance_runs_low():
    text = flat(rule())
    assert "under a quarter of the usage allowance left, start no new cloud" in text


def test_only_the_same_part_of_a_file_makes_issues_wait():
    text = flat(rule())
    for phrase in (
        "Issues that change the same part of a file, or the same generated file, "
        "run one after another, or as one stack in one session, whose brief names its "
        "branches, and one line says why",
        "All others are built at the same time, also in one file, and merged in order",
    ):
        assert phrase in text, phrase


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        (
            "Side sessions: 5\nCloud sessions: 12\n",
            ("Side sessions: 5 (CLAUDE.md:1)", "Cloud sessions: 12 (CLAUDE.md:2)"),
        ),
        (
            "# P\n",
            (
                "Side sessions: no line, at most 3 at once on this computer",
                "Cloud sessions: no line, at most 8 at once in the cloud",
            ),
        ),
        (
            "Side sessions: many\nCloud sessions: 0\n",
            (
                "Side sessions: CLAUDE.md:1 is not used, its value is not a number "
                "from 1 to 99",
                "Cloud sessions: CLAUDE.md:2 is not used, its value is not a number "
                "from 1 to 99",
                "Side sessions: no valid line, at most 3 at once on this computer",
            ),
        ),
    ],
)
def test_kit_shows_both_limits(kit, tmp_path, text, lines):
    rc, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, text))
    assert rc == 0, out
    for line in lines:
        assert f"[info] {line}" in session_lines(out), line


def test_the_defaults_are_the_same_in_the_rule_and_in_kit():
    source = read("claude/skills/kit/check_sessions.py")
    text = flat(rule())
    local, cloud = re.search(
        r"At most (\d+) sessions on this computer and (\d+) in the cloud", text
    ).groups()
    assert f"at most {local} at once on this computer" in source
    assert f"at most {cloud} at once in the cloud" in source


# ---------------------------------------------------------------- a stack


@pytest.mark.parametrize(
    "rel",
    (
        "claude/CLAUDE.md.template",
        "claude/skills/judge-loop/STACKS.md",
        "docs-source/skills.md",
    ),
)
def test_fixers_of_different_files_run_at_the_same_time(rel):
    text = flat(read(rel))
    assert FIXERS in text
    assert SAME_FILE in text


# ---------------------------------------------------------------- merging


@pytest.mark.parametrize(
    "rel", ("claude/skills/ship/SKILL.md", "docs-source/shipping.md")
)
def test_a_merge_happens_one_at_a_time(rel):
    assert re.search(r"merges bottom-up, one at a time", flat(read(rel)))
