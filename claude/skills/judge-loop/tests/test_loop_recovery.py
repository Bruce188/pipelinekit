"""Regression cases for stop messages, recovery and follow-up checks."""

from pathlib import Path

import pytest
from loop_branches import repo_of
from loop_closed import hide_local
from loop_fixtures import BRANCH
from loop_issues import left_out_lines, marks_only, question_entries
from test_loop_issues import (
    creates,
    done_build,
    fake_gh,
    later_entry,
    pr,
    pushed_with_pr,
)


@pytest.mark.parametrize("state", ["missing", "closed", "failed"])
def test_unpushed_stop_reports_the_pr_problem_too(sb, state):
    done_build(sb)
    fake_gh(
        sb, prs=[pr(7, "CLOSED")] if state == "closed" else [], fail=state == "failed"
    )
    status = sb.run("status")
    finish = sb.run("finish")
    for run in (status, finish):
        assert f"branch {BRANCH}: not pushed" in run.out
        assert {
            "missing": "no pull request",
            "closed": "gh pr reopen 7",
            "failed": "cannot check its pull request",
        }[state] in run.out
        if state != "missing":
            assert "open its pull request" not in run.last


@pytest.mark.parametrize("outcome", ["accepted", "budget", "done"])
def test_already_filed_later_item_needs_no_more_filing(sb, outcome):
    done_build(sb)
    pushed_with_pr(sb, "#15")
    sb.set_state(outcome=outcome, closed=1, later=[dict(later_entry(), issue=15)])
    line = sb.run("status").last
    assert "Next: loop.py finish" in line
    assert "followups.md" in line


@pytest.mark.parametrize("tracked,other", [("pkg/main", "pkg"), ("pkg", "pkg/main")])
def test_checkout_names_file_directory_collisions(sb, tracked, other):
    sb.start_build(rel=tracked)
    sb.git("checkout", "main")
    sb.write(other, "keep me")
    sb.git("switch", BRANCH, check=False)
    assert sb.branch() == "main"
    assert f"move {other} aside" in sb.run("status", "--kind", "build").last


def test_scp_remote_without_username_still_pins_gh():
    assert repo_of("github-work:owner/project.git") == "owner/project"
    assert repo_of("/tmp/repo@work") == ""


def test_repeated_left_out_sections_do_not_share_an_issue():
    text = "## Left out\n- first (#2)\n## Work\n## Left out\n  second\n"
    assert left_out_lines(text) == ["second"]


def test_marks_before_a_period_with_trailing_spaces():
    assert not left_out_lines("## Left out\n- export (#3).  \n")
    assert marks_only("- export.  \n", "- export (#3).  \n")


def test_invalid_issue_does_not_consume_a_decision_slot():
    question = "## Why?\nLater: export\nIssue: #0\nIssue: #12"
    assert question_entries(question)[0]["issues"] == [12]


def test_another_repositorys_url_does_not_confirm_creation(sb):
    done_build(sb)
    sb.git("remote", "set-url", "origin", "git@github-work:o/r")
    fake_gh(sb)
    (sb.loopdir() / "questions.md").write_text("Q: Which file?\n")
    (sb.bin / "gh.reply").write_text("https://github.com/other/r/issues/4")
    for _ in range(2):
        assert sb.run("leftovers", "--file").code == 3
    assert len(creates(sb)) == 1


def test_escaped_windows_path_with_spaces_stays_private():
    text = repr(r"C:\Users\A Person\private\app.py")
    assert "private" not in hide_local(text, [])


def test_skills_page_explains_the_final_read_exception():
    page = Path(__file__).resolve().parents[4] / "docs-source/skills.md"
    assert (
        "The final full read keeps the test hunks with the rest of the change."
        in page.read_text()
    )


def test_path_immediately_after_an_option_is_private():
    assert "private" not in hide_local("use -I/private/include", [])


def test_closed_list_score_rule_in_public_docs():
    page = Path(__file__).resolve().parents[4] / "docs-source/skills.md"
    assert "a 10 counts only when the judge says it read the whole work" not in (
        page.read_text()
    )


@pytest.mark.parametrize(
    "data", [{"state": "OPEN"}, {"number": 7}, {"number": True, "state": "OPEN"}]
)
def test_malformed_pr_data_cannot_confirm_or_deny_a_pr(sb, data):
    done_build(sb)
    pushed_with_pr(sb)
    fake_gh(sb, prs=[data])
    status = sb.run("status")
    assert "cannot check its pull request" in status.last
    assert "open its pull request" not in status.last
    assert sb.run("finish").code == 3
