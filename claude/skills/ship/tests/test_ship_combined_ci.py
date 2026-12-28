"""`ship.py combined` reads the full suite from CI where CI ran it on exactly
the merged files, and runs it here in every other case."""

import pytest
from ship_fixtures import last_line
from test_ship_combined import RELEASE, open_pr, put, record

FLOW = "on:\n  pull_request:\n  workflow_dispatch:\n"
RULES = {
    "CLAUDE.md": "# Rules\n\nChecks: `python3 check.py`\n",
    # fails wherever it runs: a pass shows that it did not run here
    "check.py": "import sys\nsys.exit(1)\n",
    ".github/workflows/ci.yml": FLOW,
}


def linear(sb, runs=None, top_files=None):
    """release/v1 <- #11 <- #12: the top holds all of the stack."""
    rel = put(sb, RELEASE, "main", RULES, "chore: v1")
    a = put(sb, "feat/11-a", RELEASE, {"a.txt": "a\n"}, "feat: a")
    b = put(sb, "feat/12-b", "feat/11-a", {"b.txt": "b\n", **(top_files or {})}, "x")
    prs = [
        open_pr(sb, 11, "feat/11-a", RELEASE, a),
        open_pr(sb, 12, "feat/12-b", "feat/11-a", b),
    ]
    found = {"feat/12-b": [green(b)]} if runs is None else runs(b)
    sb.state(open_prs=prs, runs=found)
    return rel, a, b


def green(sha, **over):
    run = {"databaseId": 5, "headSha": sha, "status": "completed"}
    return {**run, "conclusion": "success", "url": "https://example.test/5", **over}


def test_a_green_run_on_the_same_files_stands_in_for_the_checks(sb):
    _, _, b = linear(sb)
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"CI passed on feat/12-b at {b[:7]}, the same files" in done.stdout
    assert last_line(done).startswith(f"Combined: {RELEASE} + 2 PRs passed (by CI on")
    assert record(sb)["checks"] == [f"by CI on {b[:7]}", "python3 check.py"]


def test_a_release_without_a_stack_reads_its_own_run(sb):
    rel = put(sb, RELEASE, "main", RULES, "chore: v1")
    sb.state(open_prs=[], runs={RELEASE: [green(rel)]})
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"CI passed on {RELEASE} at {rel[:7]}" in done.stdout


def runs(**over):
    return lambda sha: {"feat/12-b": [green(sha, **over)]}


@pytest.mark.parametrize(
    ("found", "why"),
    [
        (lambda sha: {"feat/12-b": []}, "no CI run on"),
        (runs(headSha="f" * 40), "no CI run on"),
        (runs(conclusion="failure"), "failure"),
        (runs(status="in_progress", conclusion=""), "CI still running"),
    ],
)
def test_without_a_green_run_on_it_the_checks_run_here(sb, found, why):
    linear(sb, found)
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 1
    assert "no CI run to use (" in done.stdout and why in done.stdout
    assert "the checks run on this machine" in done.stdout
    assert "check failed" in last_line(done)


def test_a_run_of_a_changed_workflow_does_not_count(sb):
    linear(sb, top_files={".github/workflows/ci.yml": FLOW + "# tests nothing\n"})
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 1
    assert "ci.yml is not the release branch's own on" in done.stdout


def test_two_branches_side_by_side_were_tested_together_by_nobody(sb):
    put(sb, RELEASE, "main", RULES, "chore: v1")
    a = put(sb, "feat/11-a", RELEASE, {"a.txt": "a\n"}, "feat: a")
    b = put(sb, "feat/12-b", RELEASE, {"b.txt": "b\n"}, "feat: b")
    prs = [
        open_pr(sb, 11, "feat/11-a", RELEASE, a),
        open_pr(sb, 12, "feat/12-b", RELEASE, b),
    ]
    both = {"feat/11-a": [green(a)], "feat/12-b": [green(b)]}
    sb.state(open_prs=prs, runs=both)
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 1
    assert "no branch of the stack holds the same files" in done.stdout


def test_without_a_workflow_the_checks_run_here_and_it_says_so(sb):
    rules = {k: v for k, v in RULES.items() if not k.startswith(".github")}
    put(sb, RELEASE, "main", {**rules, "check.py": "print('ok')\n"}, "chore: v1")
    sb.state(open_prs=[])
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 0, done.stdout
    assert "no CI run to use (no CI workflow)" in done.stdout
    assert record(sb)["checks"] == ["python3 check.py"]
