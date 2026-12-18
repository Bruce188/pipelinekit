"""Tests of loop.py: what a loop leaves open needs an issue number before it ends."""

from __future__ import annotations

import json
import sys

from loop_closed import hide_local
from loop_fixtures import BRANCH, nine, plan_stage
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
if args[:2] == ["pr", "list"]:
    path = os.path.join(here, "gh.prs")
    print(open(path).read() if os.path.exists(path) else "[]")
elif args[:2] == ["issue", "view"]:
    gone = os.path.join(here, "gh.gone")
    if os.path.exists(gone) and args[2] in open(gone).read().split():
        sys.stderr.write("Could not resolve to an issue\\n")
        sys.exit(1)
    print(json.dumps({"labels": [{"name": "enhancement"}]}))
elif args[:2] == ["issue", "create"]:
    path = os.path.join(here, "gh.next")
    n = int(open(path).read()) if os.path.exists(path) else 100
    open(path, "w").write(str(n + 1))
    print(f"https://github.com/o/r/issues/{n}")
"""


def pr(number, state="OPEN"):
    return {"number": number, "state": state}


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


def pushed_with_pr(sb):
    sb.git("push", "-q", "-u", "origin", BRANCH)
    fake_gh(sb, prs=[pr(7)])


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
    owner_round(sb)
    st = sb.state()
    st["items"]["general:I1"]["open"] = False
    st["outcome"] = "done"
    sb.put_state(st)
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
    run = sb.run("abandon", "--note", "drop it")
    assert run.code == 0, run
    assert "loop.py leftovers" in run.last


# finish --------------------------------------------------------------------------


def test_finish_fails_on_an_approved_but_unbuilt_decision_until_it_has_an_issue(sb):
    done_build(sb)
    pushed_with_pr(sb)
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
    assert "--assignee=@me" in made[2]
    body = made[0][made[0].index("--body-file") + 1]
    with open(body) as fh:
        assert "Follow-up of #1." in fh.read()
    assert sb.run("leftovers", "--file").code == 0
    assert len(creates(sb)) == 3
    sb.git("push", "-q", "-u", "origin", BRANCH)
    (sb.bin / "gh.prs").write_text(json.dumps([pr(3)]))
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
    pushed_with_pr(sb)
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
    pushed_with_pr(sb)
    (sb.bin / "gh.gone").write_text("21\n")
    run = sb.run("finish")
    assert run.code == 3, run
    assert "issue #21: not found" in run.out
    run = sb.run("settle", "general", "I1", "--note", "typo", "--issue", "22")
    assert run.code == 0, run
    assert sb.state()["items"]["general:I1"]["issue"] == 22
    assert sb.run("finish").code == 0


def test_leftovers_after_abandon_ends_with_the_closing_report(sb):
    sb.start_build()
    sb.judge({"general": nine("I1")})
    assert sb.run("settle", "general", "I1", "--note", "x", "--issue", "5").code == 0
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
