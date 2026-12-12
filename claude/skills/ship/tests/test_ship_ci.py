"""Which workflows ship.py counts as CI for a pull request: the `on:` block decides."""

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
