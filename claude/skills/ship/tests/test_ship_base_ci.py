"""After a merge, CI on the base branch: a red run leaves an issue and a
non-zero exit; a green one leaves nothing."""

from ship_fixtures import last_line

RUN = "https://github.com/o/r/actions/runs/{}"


def run(n, conclusion="success", status="completed"):
    return {
        "databaseId": n,
        "status": status,
        "conclusion": conclusion,
        "url": RUN.format(n),
        "workflowName": "ci",
    }


def merge(sb, *more):
    return sb.ship("merge", "--grace", "0", "--timeout", "1", "--stay", *more)


def setup(sb, runs, **state):
    sb.workflow()
    sb.passed()
    sb.state(merge_oid="a" * 40, base_runs=runs, **state)


def test_a_red_base_opens_an_issue_and_fails(sb):
    setup(sb, [run(1), run(2, "failure")])
    done = merge(sb)
    assert done.returncode == 1, done.stdout + done.stderr
    [created] = sb.calls("issue create")
    title = created[created.index("--title") + 1]
    body = created[created.index("--body") + 1]
    assert title == "CI fails on main after #7"
    assert RUN.format(2) in body and RUN.format(1) not in body
    assert created[created.index("--assignee") + 1] == "@me"
    assert f"  {RUN.format(2)}" in done.stdout
    assert "Opened https://github.com/o/r/issues/99 for it." in done.stdout
    assert last_line(done).startswith("Merged #7 into main ")
    assert last_line(done).endswith(" CI fails on main after the merge.")
    listed = sb.calls("run list")[0]
    assert listed[listed.index("--commit") + 1] == "a" * 40


def test_a_green_base_opens_no_issue(sb):
    setup(sb, [run(1), run(2)])
    done = merge(sb)
    assert done.returncode == 0, done.stdout + done.stderr
    assert sb.calls("issue create") == []
    assert "CI passed on main at aaaaaaa." in done.stdout
    assert last_line(done).startswith("Merged #7 into main ")


def test_an_open_issue_for_the_red_base_is_reused(sb):
    title = "CI fails on main after #7"
    setup(sb, [run(2, "failure")], owner_issues=[{"number": 8, "title": title}])
    done = merge(sb)
    assert done.returncode == 1
    assert sb.calls("issue create") == []
    assert "#8 already holds it." in done.stdout


def test_ci_still_running_is_said_and_not_red(sb):
    setup(sb, [run(1, None, "in_progress")])
    done = merge(sb, "--base-timeout", "0.2")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "CI on main not finished after 0.2 s (1 still running)" in done.stdout
    assert sb.calls("issue create") == []


def test_no_run_at_all_is_said_and_not_red(sb):
    setup(sb, [])
    done = merge(sb, "--base-timeout", "0.2")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "no CI run started on main at aaaaaaa within 0 s." in done.stdout


def test_no_wait_without_a_push_workflow_or_with_a_zero_timeout(sb):
    setup(sb, [run(2, "failure")])
    assert merge(sb, "--base-timeout", "0").returncode == 0
    sb.workflow("on: [pull_request]\n")
    assert merge(sb).returncode == 0
    assert sb.calls("run list") == []


def test_an_unreadable_run_list_is_said_and_not_red(sb):
    setup(sb, [], run_list_error="HTTP 502")
    done = merge(sb)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "cannot read the CI runs on main: HTTP 502" in done.stdout


def test_the_dry_run_reads_no_runs(sb):
    setup(sb, [run(2, "failure")])
    assert merge(sb, "--dry-run").returncode == 0
    assert sb.calls("run list") == []


def test_a_run_that_shows_up_late_is_waited_for(sb):
    setup(sb, [], base_runs_seq=[[run(1)], [run(1), run(2, "failure")]])
    done = merge(sb)
    assert done.returncode == 1, done.stdout + done.stderr
    assert RUN.format(2) in done.stdout
    assert len(sb.calls("run list")) >= 3


def test_the_checkout_moves_to_the_base_before_the_wait(sb):
    setup(sb, [run(2, "failure")], note_branch=True)
    done = sb.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode == 1, done.stdout + done.stderr
    line = last_line(done)
    assert line.startswith("Merged #7 into main ")
    assert "Now on main" in line
    assert done.stdout.index("Now on main") < done.stdout.index("Waiting for CI")
    assert line.endswith(" CI fails on main after the merge.")
    seen = (sb.fake / "branch_at_run_list").read_text().split()
    assert seen and set(seen) == {"main"}


def test_previous_merge_issue_for_the_same_base_is_reused(sb):
    issues = [
        {"number": 9, "title": "CI fails on main-next after #5"},
        {"number": 8, "title": "CI fails on main after #6"},
    ]
    setup(sb, [run(2, "failure")], owner_issues=issues)
    done = merge(sb)
    assert done.returncode == 1
    assert "#8 already holds it." in done.stdout
    assert not sb.calls("issue create")
    assert "--author" not in sb.calls("issue list")[0]


def test_empty_workflow_label_uses_fallback(sb):
    setup(sb, [dict(run(2, "failure"), workflowName="` `")])
    merge(sb)
    [created] = sb.calls("issue create")
    assert f"- `workflow`: {RUN.format(2)}" in created[created.index("--body") + 1]


def test_replacement_run_needs_a_second_read(sb):
    setup(sb, [], base_runs_seq=[[run(1)], [run(2, "failure")], [run(2)]])
    done = merge(sb)
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(sb.calls("run list")) == 3


def test_issue_search_checks_beyond_200_and_stops_at_github_limit():
    import json

    from ship_base_ci import red_issue

    class Repo:
        def gh(self, *args):
            assert args[:2] == ("issue", "list")
            limit = int(args[args.index("--limit") + 1])
            return 0, json.dumps(issues[:limit]), ""

    pr = {"number": 7, "baseRefName": "main"}
    other = [
        {"number": n, "title": f"CI fails on main during build {n}"}
        for n in range(2, 1002)
    ]
    issues = other[:200] + [{"number": 1, "title": "CI fails on main after #6"}]
    assert red_issue(Repo(), pr, "a" * 40, []) == ("#1 already holds it", "")

    issues = other
    where, error = red_issue(Repo(), pr, "a" * 40, [])
    assert not where and "limit" in error
