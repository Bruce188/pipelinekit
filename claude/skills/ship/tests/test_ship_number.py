"""ship.py merge NUMBER: the number must be the checked-out branch's own."""

import pytest
from ship_fixtures import BRANCH, last_line


@pytest.mark.parametrize("number", ["7", "#7"])
def test_the_number_of_the_checked_out_branch_merges(sb, number):
    sb.passed()
    done = sb.ship("merge", number, "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert [row[:3] for row in sb.calls("pr merge")] == [["pr", "merge", "7"]]
    assert last_line(done).startswith("Merged #7 into main")


@pytest.mark.parametrize(
    "args",
    [
        ("5",),
        ("#5",),
        ("5", "--dry-run"),
        ("--stay", "70"),
        ("77",),
        ("5", "--allow-no-checks"),
        ("5", "--method", "squash"),
        ("--timeout", "7", "5"),
        ("--subject", "7", "5"),
        ("--settle", "0", "--", "5"),
    ],
)
def test_another_number_merges_nothing(sb, args):
    sb.passed()
    done = sb.ship("merge", *args)
    n = next(a.lstrip("#") for a in args if a.lstrip("#") in ("5", "70", "77"))
    assert done.returncode == 1 and done.stderr == ""
    assert done.stdout.splitlines() == [
        f"Not merged: #{n} is not the pull request of the checked-out branch "
        f"{BRANCH}, which is #7. Next: gh pr checkout {n}, then run ship.py "
        f"merge {n} there."
    ]
    assert sb.calls("pr merge") == sb.calls("pr ready") == []


def test_a_number_on_a_branch_without_a_pull_request_merges_nothing(sb):
    sb.state(pr=None)
    done = sb.ship("merge", "7")
    assert done.returncode == 1
    (line,) = done.stdout.splitlines()
    assert f"checked-out branch {BRANCH}, which has none. Next: " in line
    assert sb.calls("pr merge") == []


@pytest.mark.parametrize("bad", ["0", "-5", "7x", "07", "7 5", "x", "٧", "", "##7"])
def test_what_is_no_number_is_a_usage_error(sb, bad):
    sb.passed()
    done = sb.ship("merge", bad)
    assert done.returncode == 2, done.stdout
    assert sb.calls("pr merge") == []


def test_two_numbers_are_a_usage_error(sb):
    sb.passed()
    assert sb.ship("merge", "7", "8").returncode == 2
    assert sb.calls("pr merge") == []


def test_the_number_does_not_lift_a_gate(sb):
    sb.judged()
    done = sb.ship("merge", "7")
    assert done.returncode == 1 and "no test record" in last_line(done)
    assert sb.calls("pr merge") == []


def test_a_branch_that_gets_another_pull_request_during_the_wait(sb):
    """CI is waited for with a fresh view: the number is compared again."""
    sb.passed()
    sb.state(pr_sequence=[sb.pr(), sb.pr(number=8)])
    done = sb.ship("merge", "7")
    assert done.returncode == 1, done.stdout
    assert "which is #8" in last_line(done)
    assert sb.calls("pr merge") == []


def test_implicit_number_cannot_switch_during_ci(sb):
    sb.passed()
    sb.state(pr_sequence=[sb.pr(), sb.pr(number=8)])
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1 and not sb.calls("pr ready")
    assert not sb.calls("pr merge")


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"baseRefName": "release/1"}, "base"),
        ({"number": 8}, "pull request"),
        ({"labels": [{"name": "needs-owner"}]}, "needs-owner"),
    ],
)
def test_watch_honours_the_checked_pull_request(sb, change, reason):
    sb.passed()
    sb.state(after_ready_sequence=[change])
    done = sb.ship("merge", "7", "--stay")
    assert done.returncode and reason in last_line(done)
    assert not sb.calls("pr merge")


def test_ready_can_start_a_new_run_after_passing_checks(sb):
    sb.workflow()
    sb.passed()
    sb.state(after_ready_runs={BRANCH: []})
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1 and "gh workflow run" in last_line(done)
    assert not sb.calls("pr merge")


def test_a_pending_base_names_both_the_retry_and_ci_command(sb):
    sb.workflow()
    sb.passed()
    tip = sb.git("rev-parse", "origin/main")
    sb.state(runs={"main": [{"headSha": tip, "status": "in_progress"}]})
    done = sb.ship("merge")
    assert done.returncode == 1 and not sb.calls("pr merge")
    assert "gh workflow run ci.yml --ref main" in done.stdout
    assert "ship.py merge again" in last_line(done)


def test_skipped_checks_cannot_switch_the_pull_request(sb):
    from ship_fixtures import check

    sb.workflow()
    sb.passed()
    skipped = [check("lint", "SKIPPED")]
    sb.state(
        pr_sequence=[sb.pr(), sb.pr(number=8, statusCheckRollup=skipped)],
        after_ready_sequence=[{"statusCheckRollup": [check("lint")]}],
    )
    done = sb.ship("merge", "--stay")
    assert done.returncode == 1 and "pull request" in last_line(done)
    assert not sb.calls("pr ready") and not sb.calls("pr merge")
