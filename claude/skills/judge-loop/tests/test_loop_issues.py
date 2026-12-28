"""Tests of loop.py: what a loop leaves open needs an issue number before it ends."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from loop_closed import hide_local
from loop_fixtures import BRANCH, nine, plan_stage, result
from loop_issues import LOOP_ISSUE

FAKE_GH = """#!PYTHON
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(here, "gh.log"), "a") as fh:
    fh.write(json.dumps(args) + "\\n")
if os.path.exists(os.path.join(here, "gh.fail")):
    sys.stderr.write("HTTP 502\\n")
    sys.exit(1)
if args[:2] == ["api", "repos/{owner}/{repo}"]:
    print(json.dumps({"login": "Owner"}))
elif args[:2] == ["pr", "list"]:
    path = os.path.join(here, "gh.prs")
    print(open(path).read() if os.path.exists(path) else "[]")
elif args[:2] == ["issue", "view"]:
    gone = os.path.join(here, "gh.gone")
    if os.path.exists(gone) and args[2] in open(gone).read().split():
        sys.stderr.write("Could not resolve to an issue\\n")
        sys.exit(1)
    labels = [] if os.path.exists(os.path.join(here, "gh.unlabelled")) else [
        {"name": "enhancement"}
    ]
    path = os.path.join(here, "gh.assignees")
    logins = open(path).read().split() if os.path.exists(path) else ["owner"]
    print(json.dumps({"number": int(args[2]), "labels": labels,
                      "assignees": [{"login": name} for name in logins]}))
elif args[:2] == ["issue", "create"]:
    path = os.path.join(here, "gh.next")
    n = int(open(path).read()) if os.path.exists(path) else 100
    open(path, "w").write(str(n + 1))
    reply = os.path.join(here, "gh.reply")
    if os.path.exists(reply):
        print(open(reply).read())
    else:
        print(f"https://github.com/o/r/issues/{n}")
"""


def pr(number, state="OPEN", body=""):
    return {"number": number, "state": state, "body": body}


def fake_gh(sb, prs=None, fail=False):
    """A gh that logs its calls, opens numbered issues and lists the given pull
    requests."""
    path = sb.bin / "gh"
    path.write_text(FAKE_GH.replace("PYTHON", sys.executable, 1))
    path.chmod(0o755)
    sb.gh = str(path)
    if prs is not None:
        (sb.bin / "gh.prs").write_text(json.dumps(prs))
    if fail:
        (sb.bin / "gh.fail").write_text("")


def gh_calls(sb):
    log = sb.bin / "gh.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def creates(sb):
    return [c for c in gh_calls(sb) if c[:2] == ["issue", "create"]]


def pushed_with_pr(sb, body=""):
    sb.git("push", "-q", "-u", "origin", BRANCH)
    fake_gh(sb, prs=[pr(7, body=body)])


def done_build(sb):
    sb.start_build()
    run = sb.judge({"general": 10})
    assert run.code == 0, run
    return run


def owner_round(sb):
    """Round 1 raises general I1; the fixer leaves it to the owner."""
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    (sb.loopdir() / "changes.md").write_text(
        "- r1 [general I1] owner: the user picks\n"
    )
    sb.change("app.py", 4, tag="r1")


def later_entry(role="general", item_id="L1"):
    return {
        "round": 1,
        "judge": role,
        "role": role,
        "id": item_id,
        "problem": "p",
        "evidence": "e at app.py:1",
        "fix": "f",
        "check": "c",
    }


# owner rows ----------------------------------------------------------------------


def test_brief_stops_on_an_owner_row_without_a_decision(sb):
    owner_round(sb)
    run = sb.run("brief")
    assert run.code == 3, run
    assert "owner row [general I1]" in run.out
    assert run.last.startswith("STOP: ")
    assert "loop.py settle" in run.last
    assert sb.pending() == 0


def test_an_owner_row_settled_with_an_issue_lets_the_round_go_on(sb):
    owner_round(sb)
    fake_gh(sb)
    run = sb.run("settle", "general", "I1", "--note", "later", "--issue", "12")
    assert run.code == 0, run
    assert sb.state()["items"]["general:I1"]["issue"] == 12
    assert "issue #12" in (sb.loopdir() / "settled.md").read_text()
    run = sb.run("brief")
    assert run.code == 0, run
    assert "ask the user" not in run.last


def test_a_later_fixed_row_answers_the_owner_row(sb):
    owner_round(sb)
    with (sb.loopdir() / "changes.md").open("a") as fh:
        fh.write("- r1 [general I1] fixed: built the way the user picked\n")
    assert sb.run("brief").code == 0


def test_finish_reads_an_owner_row_of_an_item_the_judges_dropped(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    sb.change("app.py", 4, tag="r2")
    assert sb.run("brief").code == 0
    (sb.loopdir() / "changes.md").write_text("- r1 [general I1] owner: decide\n")
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert run.code == 0 and "loop.py leftovers --file" in run.last, run
    assert not sb.state()["items"]["general:I1"]["open"]
    pushed_with_pr(sb)
    run = sb.run("finish")
    assert run.code == 3, run
    assert "owner row [general I1]" in run.out
    assert sb.run("settle", "general", "I1", "--note", "x", "--done").code == 0
    assert sb.run("finish").code == 0


# questions.md --------------------------------------------------------------------


def test_brief_stops_on_a_question_without_an_answer_or_issue(sb):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text(
        "Q: which way?\n\nQ: how fast?\nA: fast\n"
    )
    run = sb.run("brief")
    assert run.code == 3, run
    assert "question 1 (questions.md line 1)" in run.out
    assert "question 2" not in run.out
    assert "question tool" in run.last


def test_a_question_with_an_issue_or_an_answer_passes_brief(sb):
    sb.start_build()
    fake_gh(sb)
    text = "Q: which way?\nIssue: #4\n- Q2: how fast?\n- A2: fast\n"
    (sb.loopdir() / "questions.md").write_text(text)
    assert sb.run("brief").code == 0


def test_questions_without_the_form_fail_the_check(sb):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text("# Questions\n\nwhich way?\n")
    run = sb.run("brief")
    assert run.code == 3, run
    assert "question 1 (questions.md line 3)" in run.out


# settle --------------------------------------------------------------------------


def test_settle_needs_done_or_an_issue(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    run = sb.run("settle", "general", "I1", "--note", "fine")
    assert run.code == 2, run
    assert "--done" in run.last and "--issue N" in run.last
    both = sb.run("settle", "general", "I1", "--note", "x", "--done", "--issue", "3")
    assert both.code == 2, both
    assert sb.run("settle", "general", "I1", "--note", "fine", "--done").code == 0
    assert sb.state()["items"]["general:I1"]["settled"]["done"] is True


def test_leftovers_lists_a_settled_item_without_done_or_issue(sb):
    sb.start_build()
    sb.judge({"general": nine("I1", "I2")})
    st = sb.state()
    st["items"]["general:I1"]["settled"] = {
        "round": 1,
        "user_ok": False,
        "note": "later",
        "raised_again": 0,
    }
    st["outcome"] = "accepted"
    sb.put_state(st)
    run = sb.run("leftovers")
    assert "No issue yet: settled item [general I1]" in run.out, run
    run = sb.run("settle", "general", "I1", "--note", "later", "--issue", "8")
    assert run.code == 0, run
    assert "No issue yet: settled item" not in sb.run("leftovers").out


def test_a_later_item_takes_an_issue_through_settle(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    sb.set_state(later=[later_entry()], outcome="accepted")
    assert "No issue yet: later item [general L1]" in sb.run("leftovers").out
    run = sb.run("settle", "general", "L1", "--note", "x", "--issue", "9")
    assert run.code == 0, run
    assert sb.state()["later"][0]["issue"] == 9


# start build --plan-loop -----------------------------------------------------------


def test_a_build_after_a_plan_loop_gets_its_settled_and_questions_files(sb):
    plan_stage(sb, "p1")
    folder = sb.loopdir("plan", "p1")
    (folder / "settled.md").write_text("- [general I9] raised in round 1: x\n")
    (folder / "questions.md").write_text("Q: which way?\nA: left\n")
    sb.change("app.py", 3)
    run = sb.run("start", "build", "--plan-loop", "p1")
    assert run.code == 0, run
    build = sb.loopdir()
    assert (build / "questions.md").read_text() == "Q: which way?\nA: left\n"
    assert "[general I9]" in (build / "settled.md").read_text()
    sb.criteria()
    assert sb.run("brief").code == 0
    assert "[general I9]" in (build / "settled.md").read_text()


def test_a_build_waits_for_its_plan_loop_to_finish(sb):
    sb.start_plan("p2")
    assert sb.judge({"general": 10}, "plan", "p2").code == 0
    sb.change("app.py", 3)
    run = sb.run("start", "build", "--plan-loop", "p2")
    assert run.code == 2, run
    assert "Next: loop.py finish --kind plan --name p2," in run.last
    assert sb.run("finish", "--kind", "plan", "--name", "p2").code == 0
    assert sb.run("start", "build", "--plan-loop", "p2").code == 0


# abandon -------------------------------------------------------------------------


def test_abandon_with_open_items_stops_until_each_has_an_issue(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    run = sb.run("abandon", "--note", "drop it")
    assert run.code == 3, run
    assert "open item [general I1]" in run.out
    assert "loop.py leftovers --file" in run.last
    assert sb.state()["outcome"] == "open"
    assert sb.run("settle", "general", "I1", "--note", "x", "--issue", "5").code == 0
    pushed_with_pr(sb, "#5")
    run = sb.run("abandon", "--note", "drop it")
    assert run.code == 0, run
    assert "loop.py leftovers" in run.last


# finish --------------------------------------------------------------------------


def test_finish_fails_on_an_approved_but_unbuilt_decision_until_it_has_an_issue(sb):
    done_build(sb)
    pushed_with_pr(sb, "Follow-up #21")
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: build the export now or after?\nLater: after, approved\n")
    run = sb.run("finish")
    assert run.code == 3, run
    assert "decision for later: question 1" in run.out
    questions.write_text(questions.read_text() + "Issue: #21\n")
    run = sb.run("finish")
    assert run.code == 0, run
    assert "Follow-up: #21 decision for later: question 1" in run.out
    assert sb.state()["finished"]["issues"] == [21]
    assert "followups.md" not in run.out
    assert "followups.md" not in (sb.loopdir() / "stop-report.md").read_text()


def test_finish_names_a_branch_that_is_not_pushed_or_has_no_pull_request(sb):
    done_build(sb)
    fake_gh(sb, prs=[])
    run = sb.run("finish")
    assert run.code == 3, run
    assert f"branch {BRANCH}: not pushed" in run.out
    sb.git("push", "-q", "-u", "origin", BRANCH)
    sb.change("app.py", 5, tag="more")
    run = sb.run("finish")
    assert f"branch {BRANCH}: 1 commit not pushed" in run.out, run
    sb.git("push", "-q")
    run = sb.run("finish")
    assert run.code == 3, run
    assert f"branch {BRANCH}: no pull request" in run.out
    (sb.bin / "gh.prs").write_text(json.dumps([pr(3, "MERGED")]))
    assert sb.run("finish").code == 0


def test_finish_without_gh_fails_closed(sb):
    done_build(sb)
    sb.git("push", "-q", "-u", "origin", BRANCH)
    run = sb.run("finish")
    assert run.code == 3, run
    assert f"branch {BRANCH}: cannot check its pull request" in run.out


def test_finish_refuses_an_unfinished_loop(sb):
    sb.start_build()
    run = sb.run("finish")
    assert run.code == 2, run


def test_the_closing_line_names_finish(sb):
    run = done_build(sb)
    assert "loop.py finish" in run.last, run
    assert "followups.md" not in run.last


# leftovers --file ----------------------------------------------------------------


def test_leftovers_file_opens_an_issue_for_each_and_records_it(sb):
    sb.start_build()
    sb.judge({"general": nine("I1", "I2")})
    assert sb.run("accept", "--note", "good enough").code == 0
    (sb.loopdir() / "questions.md").write_text("Q: which way?\n")
    fake_gh(sb)
    run = sb.run("leftovers", "--file")
    assert run.code == 0, run
    st = sb.state()
    issues = [st["items"][k]["issue"] for k in ("general:I1", "general:I2")]
    assert issues == [100, 101]
    assert "Issue: #102" in (sb.loopdir() / "questions.md").read_text()
    made = creates(sb)
    assert len(made) == 3
    assert all("--label=enhancement" in c for c in made)
    assert "--assignee=Owner" in made[2]
    assert "problem I1" in made[0][3] and "problem I2" in made[1][3]
    assert "which way?" in made[2][3]
    body = made[0][made[0].index("--body-file") + 1]
    with open(body) as fh:
        assert "Follow-up of #1." in fh.read()
    assert sb.run("leftovers", "--file").code == 0
    assert len(creates(sb)) == 3
    sb.git("push", "-q", "-u", "origin", BRANCH)
    (sb.bin / "gh.prs").write_text(json.dumps([pr(3, body="#100 #101 #102")]))
    run = sb.run("finish")
    assert run.code == 0, run
    assert [line for line in run.lines if line.startswith("Follow-up: ")] == [
        "Follow-up: #100 open item [general I1]",
        "Follow-up: #101 open item [general I2]",
        "Follow-up: #102 question 1 (questions.md line 1)",
    ]


def test_leftovers_file_fails_with_the_list_when_gh_fails(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    assert sb.run("accept", "--note", "good enough").code == 0
    fake_gh(sb, fail=True)
    run = sb.run("leftovers", "--file")
    assert run.code == 3, run
    assert "open item [general I1]" in run.out
    assert "issue" not in sb.state()["items"]["general:I1"]


def test_two_questions_each_get_their_issue_line_under_them(sb):
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    (sb.loopdir() / "questions.md").write_text("Q: which way?\n\nQ: how fast?\n")
    fake_gh(sb)
    assert sb.run("leftovers", "--file").code == 0
    text = (sb.loopdir() / "questions.md").read_text()
    assert text == "Q: which way?\nIssue: #100\n\nQ: how fast?\nIssue: #101\n"
    body = creates(sb)[1]
    with open(body[body.index("--body-file") + 1]) as fh:
        assert "how fast?" in fh.read()


def test_the_settled_note_is_quoted_in_the_issue(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    st = sb.state()
    st["items"]["general:I1"]["settled"] = {
        "round": 1,
        "user_ok": False,
        "note": f"ask @someone, see {sb.root}/notes",
        "raised_again": 0,
    }
    st["outcome"] = "accepted"
    sb.put_state(st)
    fake_gh(sb)
    assert sb.run("leftovers", "--file").code == 0
    body = creates(sb)[0]
    with open(body[body.index("--body-file") + 1]) as fh:
        text = fh.read()
    assert "\n    ask @someone" in text
    assert str(sb.root) not in text


def test_the_loop_issue_comes_only_from_a_branch_with_a_type():
    assert LOOP_ISSUE.match("feat/395-open").group(1) == "395"
    assert LOOP_ISSUE.match("fix-12-x").group(1) == "12"
    assert LOOP_ISSUE.match("2026-12-export") is None


def test_a_merged_branch_passes_without_its_remote_branch(sb):
    done_build(sb)
    fake_gh(sb, prs=[pr(3, "MERGED")])
    assert sb.run("finish").code == 3  # No tracking ref or PR head to check.
    fake_gh(sb, prs=[dict(pr(3, "MERGED"), headRefOid=sb.head())])
    assert sb.run("finish").code == 0


def test_a_remote_off_github_skips_the_pull_request_check(sb):
    done_build(sb)
    sb.git("push", "-q", "-u", "origin", BRANCH)
    sb.git("remote", "set-url", "origin", "git@gitlab.example.com:o/r.git")
    run = sb.run("finish")
    assert run.code == 0, run
    assert "not on GitHub" in run.out


def test_finish_names_an_issue_number_gh_cannot_find(sb):
    done_build(sb)
    pushed_with_pr(sb, "#21")
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: which way?\nIssue: #21\n")
    (sb.bin / "gh.gone").write_text("21\n")
    run = sb.run("finish")
    assert run.code == 3, run
    assert "issue #21: not found" in run.out
    (sb.bin / "gh.gone").write_text("")
    assert sb.run("finish").code == 0


def test_settle_replaces_an_issue_number_gh_cannot_find(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    assert sb.run("accept", "--note", "good enough").code == 0
    assert sb.run("settle", "general", "I1", "--note", "x", "--issue", "21").code == 0
    pushed_with_pr(sb, "#22")
    (sb.bin / "gh.gone").write_text("21\n")
    run = sb.run("finish")
    assert run.code == 3, run
    assert "issue #21: not found" in run.out
    run = sb.run("settle", "general", "I1", "--note", "typo", "--issue", "22")
    assert run.code == 0, run
    assert sb.state()["items"]["general:I1"]["issue"] == 22
    assert "note: typo | issue #22" in (sb.loopdir() / "settled.md").read_text()
    assert sb.run("finish").code == 0


def test_leftovers_after_abandon_ends_with_the_closing_report(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    assert sb.run("settle", "general", "I1", "--note", "x", "--issue", "5").code == 0
    pushed_with_pr(sb, "#5")
    assert sb.run("abandon", "--note", "drop it").code == 0
    run = sb.run("leftovers")
    assert "loop.py finish" not in run.last, run
    assert "closing report" in run.last


def test_leftovers_file_on_an_open_loop_leads_to_abandon(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    fake_gh(sb)
    run = sb.run("leftovers", "--file")
    assert run.code == 0, run
    assert run.last.endswith("Next: loop.py abandon."), run


def test_local_paths_are_hidden_in_their_share_and_url_forms():
    places = [("/home/u/repo", "<repo>"), ("/home/u", "~")]
    text = (
        "see \\\\wsl.localhost\\Ubuntu\\home\\u\\repo\\a.py, "
        "//wsl.localhost/Ubuntu/home/u/b.py and file:///home/u/c.py"
    )
    assert hide_local(text, places) == "see <repo>/a.py, ~/b.py and ~/c.py"


def test_finish_asks_to_fix_gh_when_gh_cannot_check_a_number(sb):
    done_build(sb)
    pushed_with_pr(sb)
    (sb.loopdir() / "questions.md").write_text("Q: which way?\nIssue: #21\n")
    (sb.bin / "gh.fail").write_text("")
    run = sb.run("finish")
    assert run.code == 3, run
    assert "issue #21: gh cannot check it" in run.out
    assert "fix gh (gh auth status)" in run.last
    assert "correct each issue number" not in run.last


def test_a_failed_recheck_revokes_finish_and_stops_the_build(sb):
    plan_stage(sb)
    folder = sb.loopdir("plan", "p1")
    (folder / "questions.md").write_text("Q: export?\nLater: approved\n")
    run = sb.run("finish", "--kind", "plan", "--name", "p1")
    assert run.code == 3 and "decision for later: question 1" in run.out
    sb.change()
    build = sb.run("start", "build", "--plan-loop", "p1")
    assert "finished" not in sb.state("plan", "p1")
    assert build.code == 2 and "loop.py finish" in build.last, build


def test_a_new_gap_invalidates_a_plan_even_before_rechecking(sb):
    plan_stage(sb)
    folder = sb.loopdir("plan", "p1")
    (folder / "questions.md").write_text("Q: publish it?\n")
    sb.change()
    build = sb.run("start", "build", "--plan-loop", "p1")
    assert build.code == 2 and "loop.py finish" in build.last, build


def report_hook(sb, path, **fields):
    hook = Path(__file__).resolve().parents[3] / "hooks" / "block-bare-repo-markers.py"
    payload = {
        "cwd": str(sb.root),
        "tool_name": "Edit" if "old_string" in fields else "Write",
        "tool_input": {"file_path": str(path), **fields},
    }
    return subprocess.run(
        [sys.executable, hook],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
    )


def test_the_write_hook_checks_the_live_loop_and_report(sb):
    plan_stage(sb)
    folder = sb.loopdir("plan", "p1")
    path = folder / "stop-report.md"
    questions = folder / "questions.md"
    questions.write_text("Q: publish?\nLater: yes\n")
    assert report_hook(sb, sb.root / path.name, content="Other").returncode == 0
    blocked = report_hook(sb, path, content="Done")
    assert blocked.returncode == 2 and "[loop.report]" in blocked.stderr
    assert sb.run("finish").code == 3
    assert report_hook(sb, path, content="Done").returncode == 2
    questions.write_text("Q: publish?\nLater: yes\nIssue: #19\n")
    fake_gh(sb)
    assert sb.run("finish").code == 0
    assert report_hook(sb, path, content="See #190").returncode == 2
    assert report_hook(sb, path, content="See #19").returncode == 0
    edit = report_hook(sb, path, old_string="#19", new_string="removed")
    assert edit.returncode == 2


@pytest.mark.parametrize("flags", [("--file",)])
def test_numeric_plan_name_on_main_files_labelled_linked_issues(sb, flags):
    sb.git("checkout", "-q", "main")
    name = "395-demo"
    plan_stage(sb, name)
    folder = sb.loopdir("plan", name)
    (folder / "questions.md").write_text("Q: export?\nLater: approved\n")
    fake_gh(sb)
    run = sb.run("leftovers", *flags)
    assert run.code == 0, run
    [call] = creates(sb)
    assert "--label=enhancement" in call
    body = Path(call[call.index("--body-file") + 1])
    assert body.read_text().startswith("Follow-up of #395.")
    assert "Issue: #100" in (folder / "questions.md").read_text()
    assert "finished" not in sb.state("plan", name)
    assert sb.run("leftovers", *flags).code == 0
    assert len(creates(sb)) == 1


@pytest.mark.parametrize("name", ["2026-12-export", "unnumbered", "395-demo"])
def test_filing_without_a_parent_or_labels_stops_with_the_list(sb, name):
    sb.git("checkout", "-q", "main")
    plan_stage(sb, name)
    folder = sb.loopdir("plan", name)
    (folder / "questions.md").write_text("Q: publish?\nQ: ship?\n")
    fake_gh(sb)
    (sb.bin / "gh.unlabelled").touch()
    run = sb.run("leftovers", "--file")
    assert run.code == 3, run
    assert "question 1" in run.out and "question 2" in run.out
    assert not creates(sb)
    if name != "395-demo":
        assert not gh_calls(sb)


@pytest.mark.parametrize("assignees", ["", "someone-else"])
def test_owner_issues_require_the_repository_owner_at_each_gate(sb, assignees):
    owner_round(sb)
    assert sb.run("settle", "general", "I1", "--note", "ask", "--issue", "11").code == 0
    (sb.loopdir() / "questions.md").write_text("Q: how fast?\nIssue: #12\n")
    pushed_with_pr(sb, "See #11, #12")
    users = sb.bin / "gh.assignees"
    users.write_text(assignees)
    brief = sb.run("brief")
    abandon = sb.run("abandon", "--note", "stop")
    sb.set_state(outcome="accepted", pending={})
    finish = sb.run("finish")
    for run in (brief, abandon, finish):
        assert run.code == 3, run
        assert "#11" in run.out and "#12" in run.out and "assign" in run.out
    assert "finished" not in sb.state()
    users.write_text("other owner")
    assert sb.run("finish").code == 0


def test_owner_row_filing_assigns_the_owner(sb):
    owner_round(sb)
    fake_gh(sb)
    run = sb.run("leftovers", "--file")
    assert run.code == 0, run
    [call] = creates(sb)
    assert "--assignee=Owner" in call


def test_finish_checks_the_pr_and_writes_all_five_follow_ups(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1", "I2")}).code == 1
    sb.change("app.py", 4, tag="r2")
    data = result(9, improvements=["I1", "I2"], later=["L1"])
    assert sb.judge({"general": data}).code == 1
    run = sb.run("accept", "--note", "good enough")
    later = "docs/loops/feat-1-x/build/followups.md"
    assert run.code == 0 and later in run.last, run
    assert "loop.py leftovers --file" in run.last
    folder = sb.loopdir()
    (folder / "changes.md").write_text("- r2 [general I2] owner: ask the user\n")
    (folder / "questions.md").write_text("Q: where?\nQ: export?\nLater: approved\n")
    pushed_with_pr(sb, "Closes #1. See #5010")
    report = folder / "stop-report.md"
    run = sb.run("finish")
    assert run.code == 3 and not report.exists(), run
    assert [line for line in run.lines if line.startswith("No issue yet:")] == [
        "No issue yet: open item [general I1]",
        "No issue yet: owner row [general I2]",
        "No issue yet: later item [general L1]",
        "No issue yet: question 1 (questions.md line 1)",
        "No issue yet: decision for later: question 2 (questions.md line 2)",
    ]
    (sb.bin / "gh.next").write_text("501")
    assert sb.run("leftovers", "--file").code == 0
    refs = [f"#{n}" for n in range(501, 506)]
    run = sb.run("finish")
    assert run.code == 3 and "pull request" in run.out, run
    assert all(ref in run.out for ref in refs)
    assert "finished" not in sb.state() and not report.exists()
    fake_gh(sb, prs=[pr(7, body="Follow-ups " + ", ".join(refs))])
    report.write_text("Owner's notes\n")
    run = sb.run("finish")
    assert run.code == 0, run
    text = report.read_text()
    assert text.startswith("Owner's notes\n")
    assert later in run.out and later in text
    assert all(ref in text for ref in refs)
    assert sb.state()["finished"]["issues"] == [501, 502, 503, 504, 505]
    assert sb.run("finish").code == 0
    assert report.read_text() == text


def test_a_plan_issue_is_also_required_in_the_build_pr(sb):
    sb.start_plan("395-demo")
    sb.judge({"general": nine("I1")}, "plan", "395-demo")
    assert sb.run("accept", "--note", "build").code == 0
    assert (
        sb.run("settle", "general", "I1", "--note", "later", "--issue", "42").code == 0
    )
    fake_gh(sb)
    assert sb.run("finish").code == 0
    sb.start_build("--plan-loop", "395-demo")
    assert sb.judge({"general": 10}).code == 0
    pushed_with_pr(sb)
    run = sb.run("finish")
    assert run.code == 3 and "#42" in run.out, run
    fake_gh(sb, prs=[pr(7, body="Follow-up #42")])
    assert sb.run("finish").code == 0
    assert "#42" in (sb.loopdir() / "stop-report.md").read_text()


def test_abandon_names_a_branch_that_is_not_pushed_or_has_no_pull_request(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    sb.filed(number=123)
    fake_gh(sb, prs=[])
    report = sb.loopdir() / "stop-report.md"
    state = sb.state()
    run = sb.run("abandon", "--note", "stop")
    assert run.code == 3, run
    assert f"branch {BRANCH}: not pushed" in run.out
    assert "push each branch, open its pull request" in run.last, run
    sb.git("push", "-q", "-u", "origin", BRANCH)
    sb.change("app.py", 5, tag="more")
    run = sb.run("abandon", "--note", "stop")
    assert run.code == 3 and f"branch {BRANCH}: 1 commit not pushed" in run.out, run
    sb.git("push", "-q")
    run = sb.run("abandon", "--note", "stop")
    assert run.code == 3 and f"branch {BRANCH}: no pull request" in run.out, run
    assert sb.state() == state and not report.exists()
    (sb.bin / "gh.prs").write_text(json.dumps([pr(7, body="#123")]))
    assert sb.run("abandon", "--note", "stop").code == 0
    assert "#123" in report.read_text()


@pytest.mark.parametrize("command", ["abandon", "finish"])
def test_closed_pull_request_needs_reopening_after_all_commits_are_pushed(sb, command):
    if command == "finish":
        done_build(sb)
    else:
        sb.start_build()
    args = ("--note", "stop") if command == "abandon" else ()
    sb.git("push", "-q", "-u", "origin", BRANCH)
    fake_gh(sb, prs=[pr(7, "CLOSED")])
    sb.change("app.py", 5, tag="more")
    run = sb.run(command, *args)
    assert run.code == 3 and f"branch {BRANCH}: 1 commit not pushed" in run.out, run

    sb.git("push", "-q")
    state = sb.state()
    run = sb.run(command, *args)
    assert run.code == 3, run
    assert f"branch {BRANCH}: pull request #7 is closed" in run.out
    assert "gh pr reopen 7" in run.out and "no pull request" not in run.out
    assert sb.state() == state and not (sb.loopdir() / "stop-report.md").exists()
    fake_gh(sb, prs=[pr(7)])
    assert sb.run(command, *args).code == 0


def test_abandon_without_a_remote_or_off_github_notes_what_it_skips(sb):
    sb.start_build()
    sb.git("push", "-q", "-u", "origin", BRANCH)
    sb.git("remote", "set-url", "origin", "git@gitlab.example.com:o/r.git")
    run = sb.run("abandon", "--note", "stop")
    assert run.code == 0 and "not on GitHub" in run.out, run


def test_abandon_of_a_plan_needs_no_pull_request(sb):
    sb.start_plan("p1")
    sb.judge({"general": nine("I1")}, "plan", "p1")
    assert sb.run("settle", "general", "I1", "--note", "x", "--issue", "5").code == 0
    assert (
        sb.run("abandon", "--note", "stop", "--kind", "plan", "--name", "p1").code == 0
    )


def test_gh_failure_cannot_turn_an_unverified_owner_issue_into_an_answer(sb):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text("Q: ship?\nIssue: #19\n")
    for failure in ("missing", "offline"):
        if failure == "offline":
            fake_gh(sb, fail=True)
        run = sb.run("brief")
        assert run.code == 3 and "#19" in run.out, run


def test_reprinting_a_brief_checks_new_questions(sb):
    sb.start_build()
    assert sb.run("brief").code == 0
    (sb.loopdir() / "questions.md").write_text("Q: when?\nIssue: #19\n")
    fake_gh(sb)
    (sb.bin / "gh.assignees").write_text("")
    run = sb.run("brief")
    assert run.code == 3 and "#19" in run.out, run


def test_bare_leftovers_lists_gaps_instead_of_filing_during_a_round(sb):
    owner_round(sb)
    fake_gh(sb)
    (sb.loopdir() / "questions.md").write_text("Q: where?\n")
    run = sb.run("leftovers")
    assert run.code == 3, run
    assert "owner row [general I1]" in run.out and "question 1" in run.out
    assert not creates(sb)


@pytest.mark.parametrize("command", ["brief", "abandon", "finish"])
def test_a_pending_owner_response_is_not_an_answer(sb, command):
    sb.start_build()
    if command == "finish":
        assert sb.judge({"general": 10}).code == 0
    if command == "brief":
        fake_gh(sb)
    else:
        pushed_with_pr(sb, "#19")
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: What delimiter?\nA: Pending owner response.\n")
    args = ("--note", "stop") if command == "abandon" else ()
    run = sb.run(command, *args)
    assert run.code == 3 and "question 1" in run.out, run
    questions.write_text(questions.read_text() + "Issue: #19\n")
    (sb.bin / "gh.assignees").write_text("other")
    run = sb.run(command, *args)
    assert run.code == 3 and "not assigned" in run.out, run
    (sb.bin / "gh.assignees").write_text("owner")
    assert sb.run(command, *args).code == 0


@pytest.mark.parametrize("correct", [False, True])
def test_finish_checks_the_recorded_stack_pr_in_either_order(sb, correct):
    done_build(sb)
    sb.set_state(
        stack={"base": "main", "prs": [{"pr": 408, "issue": 1, "branch": BRANCH}]}
    )
    (sb.loopdir() / "questions.md").write_text("Q: when?\nIssue: #805\n")
    sb.git("push", "-q", "-u", "origin", BRANCH)
    other = pr(9, body="" if correct else "#805")
    target = pr(408, body="#805" if correct else "")
    for prs in ([other, target], [target, other]):
        fake_gh(sb, prs=prs)
        run = sb.run("finish")
        if correct:
            assert run.code == 0, run
        else:
            assert run.code == 3 and "pull request #408" in run.out, run
            assert "#805" in run.out
    fake_gh(sb, prs=[pr(9, body="#805")])
    run = sb.run("finish")
    assert run.code == 3 and "#408" in run.out, run


def test_a_corrected_plan_question_replaces_its_old_number_in_the_build(sb):
    sb.start_plan("p1")
    assert sb.judge({"general": 10}, "plan", "p1").code == 0
    question = "Q: when?\nIssue: #41\n"
    (sb.loopdir("plan", "p1") / "questions.md").write_text(question)
    fake_gh(sb)
    assert sb.run("finish").code == 0
    sb.start_build("--plan-loop", "p1")
    assert sb.judge({"general": 10}).code == 0
    pushed_with_pr(sb, "#41 #42")
    (sb.bin / "gh.gone").write_text("41")
    (sb.loopdir() / "questions.md").write_text(question.replace("#41", "#42"))
    run = sb.run("finish")
    assert run.code == 0, run
    assert sb.state()["finished"]["issues"] == [42]
    assert "#41" not in (sb.loopdir() / "stop-report.md").read_text()


@pytest.mark.parametrize("gate", ["report", "build"])
def test_changing_a_plan_item_to_an_owner_row_requires_a_new_check(sb, gate):
    sb.start_plan("p1")
    assert sb.judge({"general": nine("I1")}, "plan", "p1").code == 1
    assert sb.run("accept", "--note", "build").code == 0
    sb.filed("plan", "p1", number=42)
    fake_gh(sb)
    (sb.bin / "gh.assignees").write_text("")
    assert sb.run("finish").code == 0
    folder = sb.loopdir("plan", "p1")
    (folder / "changes.md").write_text("- r1 [general I1] owner: decide\n")
    if gate == "report":
        assert report_hook(sb, folder / "stop-report.md", content="#42").returncode == 2
    else:
        sb.change()
        run = sb.run("start", "build", "--plan-loop", "p1")
        assert run.code == 2 and "loop.py finish" in run.last, run
    assert sb.run("finish").code == 3
    (sb.bin / "gh.assignees").write_text("owner")
    assert sb.run("finish").code == 0
    assert report_hook(sb, folder / "stop-report.md", content="#42").returncode == 0


def test_an_abandoned_report_needs_verification_for_a_new_question(sb):
    sb.start_build()
    pushed_with_pr(sb, "#19")
    assert sb.run("abandon", "--note", "stop").code == 0
    folder = sb.loopdir()
    (folder / "questions.md").write_text("Q: when?\nIssue: #19\n")
    fake_gh(sb)
    (sb.bin / "gh.assignees").write_text("")
    report = folder / "stop-report.md"
    assert report_hook(sb, report, content="#19").returncode == 2
    assert sb.run("finish").code == 3
    (sb.bin / "gh.assignees").write_text("owner")
    assert sb.run("finish").code == 0
    assert report_hook(sb, report, content="#19").returncode == 0
    assert "#19" in report.read_text()
    assert sb.state()["outcome"] == "abandoned"


@pytest.mark.parametrize("gate", ["pr", "report"])
def test_issue_numbers_in_comments_are_hidden(sb, gate):
    done_build(sb)
    (sb.loopdir() / "questions.md").write_text("Q: when?\nIssue: #42\n")
    hidden = "<!-- #42 -->"
    visible = "<!-- other --> Follow-up #42"
    pushed_with_pr(sb, hidden if gate == "pr" else visible)
    if gate == "pr":
        run = sb.run("finish")
        assert run.code == 3 and "#42" in run.out, run
        fake_gh(sb, prs=[pr(7, body=visible)])
    assert sb.run("finish").code == 0
    report = sb.loopdir() / "stop-report.md"
    assert report_hook(sb, report, content=hidden).returncode == 2
    edit = report_hook(sb, report, old_string="#42", new_string="<!--\n#42\n-->")
    assert edit.returncode == 2
    assert report_hook(sb, report, content=visible).returncode == 0


def test_bare_leftovers_lists_other_branch_gaps_without_filing(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    assert sb.run("accept", "--note", "later").code == 0
    sb.git("checkout", "-q", "-b", "feat/9-other")
    fake_gh(sb)
    run = sb.run("leftovers", "--kind", "build", "--name", "feat-1-x")
    assert run.code == 3 and "general I1" in run.out, run
    assert not creates(sb)


def test_filing_lists_previous_and_new_issue_numbers(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    assert sb.run("accept", "--note", "later").code == 0
    (sb.loopdir() / "questions.md").write_text("Q: export?\nLater: yes\nIssue: #42\n")
    fake_gh(sb)
    run = sb.run("leftovers")
    assert run.code == 3 and "Next: loop.py leftovers --file" in run.last, run
    assert creates(sb) == []
    run = sb.run("leftovers", "--file")
    assert run.code == 0 and "#42" in run.out and "#100" in run.out, run
    assert len(creates(sb)) == 1


def test_leftovers_dir_can_recover_items_despite_unreadable_changes(sb):
    from loop_text import MAX_AREA_FILE

    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    (sb.loopdir() / "changes.md").write_bytes(b"x" * (MAX_AREA_FILE + 1))
    run = sb.run("leftovers", "--dir")
    assert run.code == 0, run
    for name in ("general-I1.md", "all.md"):
        assert "problem I1" in (sb.loopdir() / "leftovers" / name).read_text()


def test_a_quoted_report_marker_does_not_consume_notes_on_refresh(sb):
    done_build(sb)
    pushed_with_pr(sb)
    report = sb.loopdir() / "stop-report.md"
    notes = "Example: `<!-- judge-loop report -->`\nOwner notes\n"
    report.write_text(notes)
    assert sb.run("finish").code == 0
    before = report.read_text() + "\nMore notes\n"
    report.write_text(before)
    assert sb.run("finish").code == 0
    assert report.read_text() == before


def test_a_revoked_finish_removes_only_the_generated_report(sb):
    done_build(sb)
    pushed_with_pr(sb)
    report = sb.loopdir() / "stop-report.md"
    report.write_text("Owner notes\n")
    assert sb.run("finish").code == 0
    assert "Outcome: done" in report.read_text()
    (sb.loopdir() / "questions.md").write_text("Q: export?\nLater: approved\n")
    assert sb.run("finish").code == 3
    assert "finished" not in sb.state()
    assert report.read_text().strip() == "Owner notes"


def test_settle_after_abandon_refreshes_the_issue_in_the_report(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    sb.filed(number=42)
    pushed_with_pr(sb, "#42 #43 #44")
    assert sb.run("abandon", "--note", "stop").code == 0
    report = sb.loopdir() / "stop-report.md"
    assert "#42" in report.read_text()
    for number in ("43", "44"):
        run = sb.run("settle", "general", "I1", "--note", "typo", "--issue", number)
        assert run.code == 0, run
        assert f"#{number}" in report.read_text() and "#42" not in report.read_text()
        assert sb.state()["outcome"] == "abandoned"


@pytest.mark.parametrize("command", ["finish", "abandon"])
@pytest.mark.parametrize("notes", [None, "Owner notes\n"])
def test_a_failed_state_write_rolls_back_the_report(sb, monkeypatch, command, notes):
    import loop_state

    if command == "finish":
        done_build(sb)
    else:
        sb.start_build()
    pushed_with_pr(sb)
    state = sb.state()
    report = sb.loopdir() / "stop-report.md"
    if notes is not None:
        report.write_text(notes)
    write = loop_state.write_atomic

    def fail_state(path, data):
        if path.name == "state.json":
            raise OSError("state write failed")
        write(path, data)

    monkeypatch.setattr(loop_state, "write_atomic", fail_state)
    args = ("--note", "stop") if command == "abandon" else ()
    run = sb.run(command, *args)
    assert run.code == 2, run
    assert sb.state() == state
    assert (report.read_text() if report.exists() else None) == notes


@pytest.mark.parametrize("command", ["finish", "abandon"])
def test_report_must_fit_the_read_limit_in_bytes(sb, command):
    from loop_text import MAX_TEXT_FILE

    if command == "finish":
        done_build(sb)
    else:
        sb.start_build()
    pushed_with_pr(sb)
    report = sb.loopdir() / "stop-report.md"
    notes = "é" * ((MAX_TEXT_FILE - 30) // 2)
    report.write_text(notes)
    before = sb.state()
    args = ("--note", "stop") if command == "abandon" else ()
    run = sb.run(command, *args)
    assert run.code == 2 and "stop-report.md" in run.out, run
    assert sb.state() == before and report.read_text() == notes
    report.write_text("Shorter notes\n")
    assert sb.run(command, *args).code == 0


def test_an_unreadable_report_cannot_keep_a_stale_finish_alive(sb):
    plan_stage(sb)
    folder = sb.loopdir("plan", "p1")
    report = folder / "stop-report.md"
    report.unlink()
    report.mkdir()
    run = sb.run("finish")
    assert run.code == 2, run
    assert "finished" not in sb.state("plan", "p1")


def test_filing_a_new_question_after_abandon_checks_and_refreshes_the_report(sb):
    sb.start_build()
    pushed_with_pr(sb, "#100")
    assert sb.run("abandon", "--note", "stop").code == 0
    (sb.loopdir() / "questions.md").write_text("Q: Which delimiter?\n")
    fake_gh(sb)
    (sb.bin / "gh.assignees").write_text("other")
    run = sb.run("leftovers", "--file")
    assert run.code == 3 and "#100" in run.out and "assign" in run.out, run
    assert not (sb.loopdir() / "stop-report.md").exists()
    (sb.bin / "gh.assignees").write_text("owner")
    assert sb.run("finish").code == 0
    assert "#100" in (sb.loopdir() / "stop-report.md").read_text()
    assert len(creates(sb)) == 1


def test_a_settled_note_cannot_hide_the_generated_list(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    assert sb.run("accept", "--note", "later").code == 0
    run = sb.run("settle", "general", "I1", "--note", "keep <!--", "--issue", "42")
    assert run.code == 0, run
    pushed_with_pr(sb, "#42")
    assert sb.run("finish").code == 0
    report = sb.loopdir() / "stop-report.md"
    text = report.read_text()
    assert report_hook(sb, report, content=text).returncode == 0
    assert (
        report_hook(sb, report, content=text.replace("issue #42", "")).returncode == 0
    )


def test_correcting_a_question_keeps_a_plan_owner_item_that_shared_its_issue(sb):
    sb.start_plan("p1")
    assert sb.judge({"general": nine("I1")}, "plan", "p1").code == 1
    assert sb.run("accept", "--note", "build").code == 0
    folder = sb.loopdir("plan", "p1")
    (folder / "changes.md").write_text("- r1 [general I1] owner: decide\n")
    (folder / "questions.md").write_text("Q: when?\nLater: agreed\nIssue: #41\n")
    sb.filed("plan", "p1", number=41)
    fake_gh(sb)
    assert sb.run("finish").code == 0
    sb.start_build("--plan-loop", "p1")
    assert sb.judge({"general": 10}).code == 0
    pushed_with_pr(sb, "#41 #42")
    (sb.loopdir() / "questions.md").write_text("Q: when?\nLater: agreed\nIssue: #42\n")
    (sb.bin / "gh.assignees").write_text("other")
    run = sb.run("finish")
    assert run.code == 3 and "issue #41: not assigned" in run.out, run
    (sb.bin / "gh.assignees").write_text("owner")
    assert sb.run("finish").code == 0
    assert set(sb.state()["finished"]["issues"]) == {41, 42}


def test_each_later_decision_under_one_question_needs_its_own_issue(sb):
    done_build(sb)
    pushed_with_pr(sb, "Follow-ups #21 #22")
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: export?\nLater1: CSV, approved\nLater2: XML, approved\n")
    questions.write_text(questions.read_text() + "Issue1: #21\n")
    report = sb.loopdir() / "stop-report.md"
    run = sb.run("finish")
    assert run.code == 3 and not report.exists(), run
    assert "No issue yet: decision for later 2 of question 1" in run.out
    questions.write_text(questions.read_text() + "Issue2: #22\n")
    run = sb.run("finish")
    assert run.code == 0, run
    assert sb.state()["finished"]["issues"] == [21, 22]


def test_leftovers_files_each_later_decision_of_one_question(sb):
    sb.start_build()
    fake_gh(sb)
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: export?\nLater: CSV\nLater: XML\n")
    assert sb.run("abandon", "--note", "stop").code == 3
    assert sb.run("leftovers", "--file").code == 0
    assert questions.read_text().endswith("Issue: #100\nIssue: #101\n")


def test_every_issue_of_one_question_is_in_the_pr_and_the_report(sb):
    done_build(sb)
    pushed_with_pr(sb, "Follow-up #505")
    questions = sb.loopdir() / "questions.md"
    questions.write_text("Q: export?\nA: yes\nIssue1: #504\nIssue2: #505\n")
    run = sb.run("finish")
    assert run.code == 3 and "#504" in run.out, run
    fake_gh(sb, prs=[pr(7, body="Follow-ups #504 #505")])
    assert sb.run("finish").code == 0
    text = (sb.loopdir() / "stop-report.md").read_text()
    assert "#504" in text and "#505" in text
    assert sb.state()["finished"]["issues"] == [504, 505]


@pytest.mark.parametrize("answer", ["Not asked yet", "not yet asked.", "To ask"])
@pytest.mark.parametrize("command", ["brief", "finish"])
def test_a_question_not_asked_yet_is_not_answered(sb, command, answer):
    sb.start_build()
    if command == "finish":
        assert sb.judge({"general": 10}).code == 0
        pushed_with_pr(sb)
    (sb.loopdir() / "questions.md").write_text(f"Q: What delimiter?\nA: {answer}\n")
    run = sb.run(command)
    assert run.code == 3 and "question 1" in run.out, run


def test_leftovers_file_one_opens_one_checklist_issue_for_all(sb):
    sb.start_build()
    sb.judge({"general": nine("I1", "I2")})
    assert sb.run("accept", "--note", "good enough").code == 0
    fake_gh(sb)
    assert sb.run("leftovers", "--one").code == 2
    run = sb.run("leftovers", "--file", "--one")
    assert run.code == 0, run
    made = creates(sb)
    assert len(made) == 1 and made[0][3] == "Follow-ups of #1: 2 items"
    st = sb.state()
    assert [st["items"][k]["issue"] for k in ("general:I1", "general:I2")] == [100, 100]
    body = made[0][made[0].index("--body-file") + 1]
    with open(body) as fh:
        assert "- [ ] open item [general I2]" in fh.read()


def test_done_with_only_a_question_or_an_old_settlement_to_file(sb):
    sb.start_build()
    assert sb.judge({"general": nine("I1")}).code == 1
    assert sb.run("settle", "general", "I1", "--note", "ok", "--done").code == 0
    st = sb.state()
    del st["items"]["general:I1"]["settled"]["done"]
    sb.put_state(st)
    sb.change("app.py", 5)
    assert "loop.py leftovers --file" in sb.judge({"general": 10}).last
    assert sb.run("settle", "general", "I1", "--note", "done", "--done").code == 0
    assert "leftovers --file" not in sb.run("status").last
    (sb.loopdir() / "questions.md").write_text("Q: Which file?\n")
    assert "loop.py leftovers --file" in sb.run("status").last
    assert "leftovers --file" in json.loads(sb.run("status", "--json").out)["next"]


def test_questions_in_headings_and_bold_get_separate_answers_and_issues(sb):
    sb.start_build()
    fake_gh(sb)
    questions = sb.loopdir() / "questions.md"
    questions.write_text(
        "# Questions\n## Q: Which port?\n**A:** 80\n"
        "### Q2: Which host?\n- **Q3:** When?\n**A3:** Pending\n"
        "**Q4: Which task?**\n**Issue:** #18\n"
    )
    run = sb.run("brief")
    assert run.code == 3 and "2 decisions" in run.last, run
    assert "question 2 (questions.md line 4)" in run.out
    assert "question 3 (questions.md line 5)" in run.out
    assert sb.run("leftovers", "--file").code == 0
    assert "Which host?\nIssue: #100\n- **Q3:**" in questions.read_text()
    assert sb.run("brief").code == 0


def test_formatted_questions_without_labels_are_separate_entries(sb):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text(
        "## Which port?\nA: 80\n- **Which host?**\n**When?**\n**A:** **Pending**\n"
    )
    run = sb.run("brief")
    assert run.code == 3 and "2 decisions" in run.last, run
    assert "question 2 (questions.md line 3)" in run.out
    assert "question 3 (questions.md line 4)" in run.out


@pytest.mark.parametrize("failure", ["", "Unexpected reply at /issues/900", "timeout"])
def test_uncertain_creation_cannot_duplicate_an_issue_on_retry(
    sb, monkeypatch, failure
):
    done_build(sb)
    fake_gh(sb)
    question = sb.loopdir() / "questions.md"
    question.write_text("Q: Which format?\n")
    (sb.bin / "gh.reply").write_text(failure)
    run = subprocess.run

    def timed_out(args, **kwargs):
        if args[1:3] == ["issue", "create"]:
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return run(args, **kwargs)

    if failure == "timeout":
        monkeypatch.setattr(subprocess, "run", timed_out)
    first = sb.run("leftovers", "--file")
    assert first.code == 3 and "may have opened" in first.last, first
    monkeypatch.setattr(subprocess, "run", run)
    (sb.bin / "gh.reply").unlink()
    again = sb.run("leftovers", "--file", "--one")
    assert again.code == 3 and "may have opened" in again.last, again
    assert len(creates(sb)) == (0 if failure == "timeout" else 1)
    question.write_text("Q: When?\nA: Today\n" + question.read_text())
    assert sb.run("leftovers", "--file").code == 3
    question.write_text(question.read_text() + "Issue: #100\nQ: When?\n")
    assert sb.run("leftovers", "--file").code == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"items": {"i": {"settled": {}, "issue": True}}},
        {"items": {"i": {"settled": {"done": 1}}}},
        {"later": [{"done": "yes"}]},
        {"later": [{"issue": 0}]},
        {"later": [{"decided": "no"}]},
        {"finished": {"commit": "", "issues": [0]}},
        {"finished": {"commit": "", "issues": [5], "owners": [6]}},
        {"abandoned_report": {"issues": ["7"]}},
        {"unconfirmed": [False]},
    ],
)
def test_invalid_follow_up_fields_are_rejected(bad):
    from loop_state import issue_fields_ok

    assert not issue_fields_ok({"items": {}, **bad})
