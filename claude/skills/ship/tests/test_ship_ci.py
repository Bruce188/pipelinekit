"""Which workflows ship.py counts as CI for a pull request: the `on:` block decides."""

import time

import pytest
import ship_ci
from ship_fixtures import check, gates, last_line

BRANCH = "feat/1-thing"


@pytest.mark.parametrize(
    "text",
    [
        "on: push\n",
        "on: [push]\n",
        "'on': [push, workflow_dispatch]\n",
        '"on":\n  push:\n',
        "on:\n  - push\n",
        "on:\n- push\n",
        "on: {push: {branches: ['feat/**']}}\n",
        "on:\n  push:\n    branches:\n      - main\n      - 'feat/*'\n",
        "on:\n  push:\n    branches: [main,\n      feat/**]\n",
        "on:\n  push:\n    branches-ignore: [main]\n",
        "on:\n  push:\n    paths: ['src/**']\n",
        "on:\n  push:\n    branches: ['**', '!main']\n",
        "name: ci\non:  # every push\n  push:\njobs:\n  test:\n    runs-on: x\n",
        "on: pull_request\n",
        "on:\n  pull_request_target:\n    branches: [main]\n",
        "on:\n  pull_request:\n    types: [opened]\n",
    ],
)
def test_a_workflow_that_runs_for_the_branch(text):
    assert ship_ci.runs_for(text, BRANCH)


@pytest.mark.parametrize(
    "text",
    [
        "# runs on pull_request and push some day\non: workflow_dispatch\n",
        "on: [workflow_dispatch]  # pull_request later\n",
        "on:\n  push:\n    branches: [main]\n",
        "on:\n  push:\n    branches: ['*']\n",  # * stays within one part
        "on:\n  push:\n    branches: ['feat/**', '!feat/1-*']\n",
        "on:\n  push:\n    branches-ignore: ['feat/**']\n",
        "on:\n  push:\n    tags: ['v*']\n",
        "on:\n  schedule:\n    - cron: '0 3 * * *'\n",
        "on: {workflow_dispatch: {inputs: {push: {type: string}}}}\n",
        "on:\n  workflow_dispatch:\n    inputs:\n      pull_request:\n"
        "        type: string\n",
        "on:\n  workflow_dispatch:\njobs:\n  push:\n    steps:\n"
        "      - run: git push\n",
        "name: no trigger at all\n",
        "",
    ],
)
def test_a_workflow_that_does_not_run_for_the_branch(text):
    assert not ship_ci.runs_for(text, BRANCH)


PR_INTO_MAIN = "on:\n  pull_request:\n    branches: [main, 'release/**']\n"
IGNORES_FEAT = "on:\n  pull_request_target:\n    branches-ignore: ['feat/**']\n"


@pytest.mark.parametrize(
    "text, base, runs",
    [
        (PR_INTO_MAIN, "main", True),
        (PR_INTO_MAIN, "release/v1", True),
        (PR_INTO_MAIN, "feat/9-below", False),
        (PR_INTO_MAIN, "release", False),
        (IGNORES_FEAT, "feat/9-below", False),
        (IGNORES_FEAT, "main", True),
        ("on: {pull_request: {branches: ['**', '!feat/**']}}\n", "feat/9-below", False),
        ("on:\n  pull_request:\n    types: [opened]\n", "feat/9-below", True),
        ("on: pull_request\n", "feat/9-below", True),
        # A push trigger for the branch counts whatever the base.
        (PR_INTO_MAIN + "  push:\n", "feat/9-below", True),
        # The base is not known: a pull request trigger counts.
        (PR_INTO_MAIN, None, True),
        (IGNORES_FEAT, "", True),
    ],
)
def test_a_pull_request_trigger_reads_its_branch_filter_on_the_base(text, base, runs):
    assert ship_ci.runs_for(text, BRANCH, base) is runs


def test_a_block_that_cannot_be_read_counts_when_it_names_an_event():
    assert ship_ci.runs_for("on: [push, {\n", BRANCH)
    assert not ship_ci.runs_for("on: [schedule, {\n", BRANCH)
    assert not ship_ci.runs_for("on: [schedule, {  # push\n", BRANCH)


def test_ready_for_review_counts_only_in_the_types_of_a_pull_request_trigger():
    ready = "on:\n  pull_request:\n    types: [opened, ready_for_review]\n"
    assert ship_ci.starts_when_ready(ready)
    assert ship_ci.starts_when_ready("on: {pull_request: {types: ready_for_review}}")
    commented = "on:\n  pull_request:\n    # types: [ready_for_review]\n"
    assert not ship_ci.starts_when_ready(commented)
    assert not ship_ci.starts_when_ready("on: push\n# ready_for_review\n")


def test_a_push_only_workflow_is_expected_ci(sb):
    sb.workflow("on: [push]\n")
    sb.passed()
    sb.state(pr=sb.pr(statusCheckRollup=[]))
    done = sb.ship("status")
    assert "ready to merge" not in done.stdout
    assert "pushes to this branch" in done.stdout
    assert gates(sb.ship("status", "--json"))["ci"]["state"] == "pending"
    done = sb.ship("wait", "--grace", "0")
    assert done.returncode == 1 and "no check has shown up" in done.stdout
    done = sb.ship("merge", "--grace", "0")
    assert done.returncode == 1 and sb.calls("pr merge") == []


def test_a_pull_request_into_a_base_the_filter_leaves_out_expects_no_check(sb):
    sb.workflow(PR_INTO_MAIN)
    sb.passed()
    sb.state(pr=sb.pr(baseRefName="feat/9-below", statusCheckRollup=[]))
    assert gates(sb.ship("status", "--json"))["ci"]["state"] == "pass"
    # Nothing waits for a first check that no workflow starts.
    done = sb.ship("wait", "--timeout", "5")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "no CI checks" in done.stdout
    # Into main the same workflow runs: no check yet is not green.
    sb.state(pr=sb.pr(baseRefName="main", statusCheckRollup=[]))
    assert gates(sb.ship("status", "--json"))["ci"]["state"] == "pending"
    done = sb.ship("wait", "--grace", "0")
    assert done.returncode == 1 and "no check has shown up" in done.stdout


@pytest.mark.parametrize(
    "text", ["on: [push]\n", "on:\n  pull_request:\n    branches: ['release/**']\n"]
)
def test_marking_a_draft_ready_waits_for_a_run_only_where_a_pr_trigger_runs(sb, text):
    # Marking the draft ready starts no run here: the check skipped on the
    # draft is all that comes.
    sb.workflow(text)
    sb.passed()
    sb.state(pr=sb.pr(statusCheckRollup=[check("lint", "SKIPPED")]))
    assert "watch it for 30 s" in last_line(sb.ship("merge", "--dry-run"))
    done = sb.ship("merge", "--settle", "0.5", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(sb.calls("pr merge")) == 1


def test_a_word_in_a_comment_is_not_a_trigger(sb):
    sb.workflow("# pull_request and push: later\non: workflow_dispatch\n")
    sb.passed()
    sb.state(pr=sb.pr(statusCheckRollup=[]))
    assert last_line(sb.ship("status")) == "Result: ready to merge"
    # No first check to wait for: wait answers at once, as status does.
    done = sb.ship("wait", "--timeout", "5")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "no CI checks" in done.stdout


@pytest.mark.parametrize(
    "message, tag",
    [
        ("chore: bump to 1.2.4 [skip ci]", "[skip ci]"),
        ("docs: release titles\n\n- chore: 1.2.0 [ci skip]\n", "[ci skip]"),
        ("fix: thing [no ci]", "[no ci]"),
        ("fix: thing [skip actions]", "[skip actions]"),
        ("fix: thing [actions skip]", "[actions skip]"),
        ("fix: thing\n\nMore words.\n\nskip-checks: true\n", "skip-checks: true"),
        ("fix: thing\n\nskip-checks:true", "skip-checks: true"),
        ("fix: thing\r\n\r\nskip-checks: true\r\n", "skip-checks: true"),
        (
            "fix: thing\n\nSigned-off-by: A <a@example.com>\nskip-checks: true",
            "skip-checks: true",
        ),
    ],
)
def test_a_message_that_asks_github_to_skip_the_workflows(message, tag):
    assert ship_ci.skip_request(message) == tag


@pytest.mark.parametrize(
    "message",
    [
        "fix: skip ci on docs-only changes",
        "fix: thing [skip-ci]",
        "fix: thing\n\nskip-checks: true\n\nA paragraph after it.",
        "fix: thing\n\nskip-checks: false",
        "fix: thing\n\nWe do not use skip-checks: true here.",
        "",
    ],
)
def test_a_message_that_does_not_ask_github_to_skip_them(message):
    assert ship_ci.skip_request(message) == ""


def skip_tagged(sb, message="chore: notes for 1.2.0 [skip ci]"):
    """A head commit whose message holds a skip tag, and no check on it."""
    sb.workflow()
    sb.commit(message)
    sb.passed()
    sb.state(pr=sb.pr(statusCheckRollup=[]))


def test_a_head_commit_that_asks_github_to_skip_the_checks(sb):
    skip_tagged(sb)
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["state"] == "fail", ci
    assert "[skip ci]" in ci["detail"]
    assert "push a commit without the tag" in ci["detail"]
    done = sb.ship("status")
    assert done.returncode == 1
    assert "push a commit without the tag" in done.stdout
    # No run will come: wait answers at once instead of after the grace time.
    done = sb.ship("wait", "--grace", "600", timeout=60)
    assert done.returncode == 1, done.stdout + done.stderr
    lines = done.stdout.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("CI FAIL: "), lines
    assert "[skip ci]" in lines[0] and "push a commit without the tag" in lines[0]
    assert "waiting" not in done.stderr
    done = sb.ship("merge", "--grace", "600", timeout=60)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "push a commit without the tag" in last_line(done)
    assert sb.calls("pr merge") == [] and sb.calls("pr ready") == []


def test_a_skip_checks_trailer_is_named_too(sb):
    skip_tagged(sb, "chore: thing\n\nskip-checks: true")
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["state"] == "fail" and "skip-checks: true" in ci["detail"]


def test_without_the_tag_on_the_head_nothing_changes(sb):
    sb.workflow()
    sb.commit("chore: bump [skip ci]")
    sb.commit("fix: after it")
    sb.passed()
    sb.state(pr=sb.pr(statusCheckRollup=[]))
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["state"] == "pending" and "no check has shown up yet" in ci["detail"]
    done = sb.ship("wait", "--grace", "0")
    assert done.returncode == 1 and "no check has shown up after" in done.stdout
    # A head GitHub names but the checkout does not hold: as before.
    sb.state(pr=sb.pr(headRefOid="0" * 40, statusCheckRollup=[]))
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["state"] == "pending" and "no check has shown up yet" in ci["detail"]


def test_checks_on_a_tagged_head_count_as_usual(sb):
    skip_tagged(sb)
    sb.state(pr=sb.pr())
    assert gates(sb.ship("status", "--json"))["ci"]["state"] == "pass"
    done = sb.ship("wait", "--grace", "600", timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    # --allow-no-checks: no workflow is expected, so no tag is looked for.
    sb.state(pr=sb.pr(statusCheckRollup=[]))
    done = sb.ship("status", "--json", "--allow-no-checks")
    assert gates(done)["ci"]["state"] == "pass"
    assert sb.ship("wait", "--allow-no-checks").returncode == 0


def test_a_trailer_is_called_a_trailer(sb):
    skip_tagged(sb, "chore: thing\n\nskip-checks: true")
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["detail"].endswith("push a commit without the trailer")


@pytest.mark.parametrize(
    "text",
    [
        "﻿on: [push, pull_request]\n",
        "t: &t [push, pull_request]\non: *t\n",
    ],
)
def test_an_on_block_the_reader_cannot_follow_counts_as_running(text):
    """A BOM or an alias must not turn the ci gate's wait off."""
    assert ship_ci.runs_on_prs(text)
    assert ship_ci.runs_for(text, BRANCH)


def test_a_list_as_a_key_falls_back_to_naming_the_event():
    """The reader raises no TypeError for an unhashable key."""
    assert ship_ci.runs_for("on: {[push]: x}\n", BRANCH)
    assert not ship_ci.runs_on_prs("on: {[push]: x}\n")


def test_a_skip_tag_does_not_stop_a_pull_request_target_run(sb):
    """GitHub honours [skip ci] for push and pull_request runs only."""
    skip_tagged(sb)
    sb.workflow("on:\n  pull_request_target:\n")
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["state"] == "pending" and "no check has shown up yet" in ci["detail"]


def test_a_skip_tag_on_a_skipped_draft_is_named(sb):
    """Marking the draft ready starts no run for such a commit either."""
    skip_tagged(sb)
    sb.workflow()
    sb.state(pr=sb.pr(statusCheckRollup=[check("lint", "SKIPPED")]))
    ci = gates(sb.ship("status", "--json"))["ci"]
    assert ci["state"] == "fail" and "[skip ci]" in ci["detail"], ci
    for args in (("merge", "--dry-run"), ("merge",), ("wait",)):
        done = sb.ship(*args)
        assert done.returncode == 1 and "[skip ci]" in last_line(done), done.stdout
    assert sb.calls("pr ready") == []


def test_wait_waits_the_whole_timeout_before_it_says_so(sb):
    sb.state(pr=sb.pr(statusCheckRollup=[check("lint", None, "IN_PROGRESS")]))
    start = time.monotonic()
    done = sb.ship("wait", "--timeout", "2", "--grace", "0")
    assert time.monotonic() - start >= 2
    assert done.returncode == 1 and "still running after 2 s: lint" in done.stdout


def test_wait_gives_github_time_to_show_the_push_without_checks(sb):
    """With --allow-no-checks the first poll can still show the old head."""
    sb.state(pr_sequence=[sb.pr(headRefOid="0" * 40, statusCheckRollup=[]),
                          sb.pr(statusCheckRollup=[])])  # fmt: skip
    done = sb.ship("wait", "--allow-no-checks")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "push first" not in done.stdout


def test_wait_on_a_draft_with_only_skipped_checks_agrees_with_status(sb):
    sb.workflow("on: [pull_request]\n")
    sb.state(pr=sb.pr(statusCheckRollup=[check("lint", "SKIPPED")]))
    done = sb.ship("wait")
    assert done.returncode == 1, done.stdout
    assert last_line(done).startswith("CI wait: only skipped checks on the draft")
    assert "a check is still to come" in last_line(done)
    assert gates(sb.ship("status", "--json"))["ci"]["state"] == "pending"


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ((), "no workflow here runs on pull requests or on pushes to this branch"),
        (("--allow-no-checks",), "--allow-no-checks says none runs for this change"),
    ],
)
def test_wait_says_why_no_check_is_expected(sb, args, why):
    sb.state(pr=sb.pr(statusCheckRollup=[]))
    done = sb.ship("wait", *args)
    assert done.returncode == 0, done.stdout + done.stderr
    assert last_line(done) == f"CI ok: no CI checks on this pull request, and {why}"
