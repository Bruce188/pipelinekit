"""The owner hand-off of ship.py: the needs-owner label holds the merge, one
owner issue per piece of work, every failure of the hand-off said, and status
naming what waits; with the other stops and records it touches."""

import json
import os
import shutil

import pytest
from ship_fixtures import gates, last_line, refused, ship

LOOP_DIR = "docs/loops/feat-1-thing/build"
REPORT = "docs/uat/feat-1-thing.md"
PR_TITLE = "Pull request #7 waits for the owner"
BRANCH_TITLE = "Branch feat/1-thing waits for the owner"


def change(sb, **over):
    """Change the fake's state in place, as GitHub would between two runs."""
    path = sb.fake / "state.json"
    state = json.loads(path.read_text())
    state.update(over)
    path.write_text(json.dumps(state))


def park(sb):
    return sb.ship("park", "--reason", "pick the colour", "--open", "F2")


def item(kind="should"):
    return {"open": True, "kind": kind, "settled": {}}


def stop_by_record(sb):
    for n in range(2):
        assert sb.ship("record", "--result", "fail", "--open", "F1").returncode == 0
        sb.commit(f"fix: attempt {n}")
    return sb.ship("record", "--result", "fail", "--open", "F1")


# ---------------------------------------------------------------- the hold


def test_a_parked_pull_request_is_not_merged_until_the_owner_has_decided(sb):
    sb.passed()
    assert park(sb).returncode == 3
    found = gates(sb.ship("status", "--json"))["review"]
    assert found["state"] == "fail"
    assert found["detail"] == (
        "#7 carries the needs-owner label, so it waits for the owner (issue #99): "
        "the owner takes the label off and closes that issue once they have decided"
    )
    done = refused(sb, "review", 3)
    assert not sb.calls("pr merge")
    assert last_line(done).startswith("STOP: review: #7 carries the needs-owner label")
    pr = json.loads((sb.fake / "state.json").read_text())["pr"]
    change(sb, pr={**pr, "labels": []})
    done = refused(sb, "review", 3)
    assert "STOP: review: issue #99 asks the owner about #7" in last_line(done)
    change(sb, owner_issues=[])
    done = sb.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert sb.calls("pr merge")
    assert "close it" not in done.stdout


def unlabelled_stop(sb, how):
    """An owner issue opened without the label on the pull request."""
    sb.passed()
    if how == "before the pull request":
        pr = json.loads((sb.fake / "state.json").read_text())["pr"]
        change(sb, pr=None)
        assert park(sb).returncode == 3
        change(sb, pr=pr)
    else:
        change(sb, label_error="HTTP 403")
        assert park(sb).returncode == 3
        change(sb, label_error="")


@pytest.mark.parametrize("how", ["before the pull request", "label refused"])
def test_an_owner_issue_holds_the_merge_without_the_label(sb, how):
    unlabelled_stop(sb, how)
    done = refused(sb, "review", 3)
    assert "issue #99 asks the owner about #7" in last_line(done)
    assert not sb.calls("pr merge")
    out = sb.ship("status").stdout
    assert "Waiting for the owner: #7 feat/1-thing (issue #99)" in out
    assert json.loads(sb.ship("status", "--json").stdout)["waiting"] == [7]


def test_a_failed_owner_lookup_holds_a_labelled_pull_request(sb):
    sb.passed()
    change(sb, pr=sb.pr(labels=[{"name": "needs-owner"}]), owner_list_error="HTTP 503")
    found = gates(sb.ship("status", "--json"))["review"]
    assert found["state"] == "fail"
    assert "(the owner issue)" in found["detail"] and "HTTP 503" in found["detail"]
    refused(sb, "review", 3)


def test_a_failed_owner_lookup_does_not_let_the_merge_through(sb):
    sb.passed()
    sb.state(owner_list_error="HTTP 503")
    done = refused(sb, "review", 1)
    assert "cannot look for an open owner issue of #7: HTTP 503" in last_line(done)


def test_a_label_no_owner_issue_explains_may_come_from_someone_else(sb):
    sb.passed()
    sb.state(pr=sb.pr(labels=[{"name": "needs-owner"}]))
    found = gates(sb.ship("status", "--json"))["review"]
    assert found["state"] == "fail"
    assert "no open owner issue of ship names it" in found["detail"]
    assert "may have been set by someone else" in found["detail"]


def test_a_waiting_loop_merged_twice_asks_the_owner_once(sb):
    sb.passed()
    sb.judged(outcome="ask", items={"general:B1": item("blocking")})
    refused(sb, "judged", 3)
    done = sb.ship("merge")
    assert done.returncode == 3
    assert len(sb.calls("issue create")) == 1 and not sb.calls("issue comment")
    assert len(sb.calls("label create")) == 1
    assert len(sb.calls("pr edit")) == 1
    assert "Issue #99 already asks the owner about this stop; nothing added." in (
        done.stdout
    )


def test_a_stop_whose_reason_is_part_of_an_earlier_one_is_added(sb):
    sb.ship("park", "--reason", "pick the colour of the logo", "--open", "F2")
    done = sb.ship("park", "--reason", "pick the colour", "--open", "F2")
    assert done.returncode == 3
    [said] = sb.calls("issue comment")
    assert "pick the colour." in said[-1]


def test_a_new_stop_on_the_same_work_is_added_to_the_issue(sb):
    assert park(sb).returncode == 3
    done = sb.ship("park", "--reason", "pick the font", "--open", "F3")
    assert done.returncode == 3
    assert len(sb.calls("issue create")) == 1
    [said] = sb.calls("issue comment")
    assert said[2] == "99" and "pick the font" in said[-1]


@pytest.mark.parametrize("title", [BRANCH_TITLE, PR_TITLE])
def test_the_owner_issue_of_the_branch_or_the_pull_request_is_found(sb, title):
    """A stop before the pull request opened named the branch."""
    sb.state(owner_issues=[{"number": 8, "title": title}])
    done = park(sb)
    assert done.returncode == 3 and not sb.calls("issue create")
    [said] = sb.calls("issue comment")
    assert said[2] == "8"
    [listed] = sb.calls("issue list")
    assert listed[listed.index("--search") + 1] == '"waits for the owner" in:title'


# ---------------------------------------------------------------- nothing filed


def test_a_record_stop_on_someone_elses_pull_request_files_nothing(sb):
    sb.state(pr=sb.pr(author={"login": "someone"}))
    done = stop_by_record(sb)
    assert done.returncode == 3 and last_line(done).startswith("STOP: ")
    assert not sb.calls("issue create") and not sb.calls("label create")
    assert not sb.calls("pr edit")
    assert "opened by someone, not by me. Nothing was filed: tell the user." in (
        done.stdout
    )


def test_a_failed_user_lookup_files_nothing(sb):
    sb.state(user_error="HTTP 401")
    done = park(sb)
    assert done.returncode == 3
    assert "cannot tell whose it is" in done.stdout
    assert not sb.calls("issue create") and not sb.calls("label create")
    assert last_line(done) == "STOP: pick the colour. Ask the user."


def test_without_a_pull_request_the_branch_names_the_issue(sb):
    sb.state(pr_raw="not json")
    done = park(sb)
    assert done.returncode == 3
    assert "Could not read the pull request: " in done.stdout
    [created] = sb.calls("issue create")
    assert created[created.index("--title") + 1] == BRANCH_TITLE
    assert not sb.calls("pr edit")


def test_without_a_pull_request_a_reader_files_nothing(sb):
    sb.state(pr=None, repo=sb.repo(viewerPermission="READ"))
    done = park(sb)
    assert done.returncode == 3
    assert (
        "No owner issue opened: you cannot write to this repository (READ). "
        "Nothing was filed: tell the user."
    ) in done.stdout
    assert not sb.calls("issue create") and not sb.calls("label create")


def test_without_a_pull_request_a_failed_permission_lookup_files_nothing(sb):
    sb.state(pr=None, repo_view_error="HTTP 502")
    done = park(sb)
    assert done.returncode == 3
    assert "cannot tell whether you can write to this repository: HTTP 502" in (
        done.stdout
    )
    assert not sb.calls("issue create") and not sb.calls("label create")


# ---------------------------------------------------------------- failures said


@pytest.mark.parametrize(
    ("state", "said"),
    [
        ({"label_create_error": "HTTP 403"}, "Opened https://github.com/o/r/issues/99"),
        ({"label_error": "HTTP 403"}, "Could not label #7 needs-owner: HTTP 403."),
        (
            {"create_error": "HTTP 502"},
            "Could not open an issue for the owner: HTTP 502. Tell the user.",
        ),
        (
            {
                "comment_error": "HTTP 502",
                "owner_issues": [{"number": 8, "title": PR_TITLE}],
            },
            "Issue #8 already asks the owner; adding to it failed: HTTP 502.",
        ),
    ],
)
def test_each_failure_of_the_hand_off_is_said(sb, state, said):
    sb.state(**state)
    done = park(sb)
    assert done.returncode == 3
    assert said in done.stdout
    assert last_line(done) == "STOP: pick the colour. Ask the user."


def test_without_the_label_the_issue_is_opened_without_it(sb):
    sb.state(label_create_error="HTTP 403")
    park(sb)
    [created] = sb.calls("issue create")
    assert "--label" not in created


def test_the_stop_line_stays_last_when_the_hand_off_raises(sb, monkeypatch, capsys):
    def boom(*_):
        raise RuntimeError("broken")

    for key, value in sb.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(sb.work)
    monkeypatch.setattr(ship, "park", boom)
    for n in range(2):
        assert ship.main(["record", "--result", "fail", "--open", "F1"]) == 0
        sb.commit(f"fix: attempt {n}")
    capsys.readouterr()
    assert ship.main(["record", "--result", "fail", "--open", "F1"]) == 3
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2] == "Could not hand the stop to the owner: broken"
    assert lines[-1].startswith("STOP: ")


def test_a_reason_with_control_characters_is_cleaned(sb):
    done = sb.ship("park", "--reason", "pick\x1b[31m the colour", "--open", "F2")
    assert "\x1b" not in done.stdout
    assert last_line(done).startswith("STOP: pick")


# ---------------------------------------------------------------- status


@pytest.mark.parametrize("stop", ["record", "park"])
def test_status_lists_the_stopped_pull_request_and_its_issue(sb, stop):
    done = stop_by_record(sb) if stop == "record" else park(sb)
    assert done.returncode == 3
    out = sb.ship("status").stdout
    assert "Waiting for the owner: #7 feat/1-thing (issue #99)" in out
    assert "take the needs-owner label off the pull request" in out
    assert json.loads(sb.ship("status", "--json").stdout)["waiting"] == [7]


@pytest.mark.parametrize(
    ("state", "why"),
    [
        ({"waiting_error": "HTTP 502"}, "HTTP 502"),
        ({"waiting_raw": "not json"}, "unreadable answer from gh pr list"),
    ],
)
def test_status_says_when_the_waiting_list_cannot_be_read(sb, state, why):
    sb.state(**state)
    done = sb.ship("status")
    assert last_line(done).startswith("Result: ")
    assert (
        f"Could not list the pull requests that wait for the owner: {why}."
        in done.stdout
    )
    data = json.loads(sb.ship("status", "--json").stdout)
    assert data["waiting"] == [] and data["waiting_error"] == why
    assert data["gates"]


def test_status_json_has_no_error_when_the_list_reads(sb):
    data = json.loads(sb.ship("status", "--json").stdout)
    assert data["waiting"] == [] and data["waiting_error"] == ""


# ---------------------------------------------------------------- records


@pytest.mark.parametrize("kind", ["folder", "fifo", "large"])
def test_a_report_that_is_not_a_plain_file_is_refused(sb, kind):
    sb.judged()
    path = sb.work / REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "folder":
        path.mkdir()
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("no named pipes here")
        os.mkfifo(path)
    else:
        path.write_text("x" * (1024 * 1024 + 1))
    done = sb.ship("record", "--result", "pass", "--release", "no", timeout=30)
    assert done.returncode == 1
    assert "is not a plain file of at most 1 MB" in done.stderr
    assert not (sb.work / REPORT).with_suffix(".json").exists()


@pytest.mark.parametrize("name", ["changes.md", "leftovers/all.md", "questions.md"])
def test_a_note_that_is_not_a_plain_file_fails_the_judged_gate(sb, name):
    sb.judged()
    (sb.work / LOOP_DIR / name).mkdir(parents=True)
    found = gates(sb.ship("status", "--json"))["judged"]
    assert found["state"] == "fail"
    assert f"{LOOP_DIR}/{name} is not a readable file" in found["detail"]


def test_a_follow_up_number_on_a_criterion_keeps_the_pass(sb):
    """The criteria gate asks for #M on the line; the tested gate still holds."""
    sb.passed()
    assert gates(sb.ship("status", "--json"))["tested"]["state"] == "pass"
    sb.state(bodies={"1": "- [ ] it works #12"})
    found = gates(sb.ship("status", "--json"))["tested"]
    assert found["state"] == "pass", found
    sb.state(bodies={"1": "- [ ] it works fast"})
    assert gates(sb.ship("status", "--json"))["tested"]["state"] == "fail"


@pytest.mark.parametrize(
    ("outcome", "why"),
    [
        ("ask", "Its score stopped rising: the owner decides how to go on"),
        ("blocked", "A blocking item was still open after its last round"),
        ("spent", "It used its token budget: the owner resumes or accepts it"),
    ],
)
def test_a_waiting_loop_says_why_it_waits(sb, outcome, why):
    sb.judged(outcome=outcome)
    found = gates(sb.ship("status", "--json"))["judged"]
    assert found["detail"] == (
        f"the judge loop {LOOP_DIR} is waiting for the user. {why} (loop.py status)"
    )


# ---------------------------------------------------------------- prepare


def test_prepare_makes_the_report_folders(sb):
    done = sb.ship("prepare")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (sb.work / "docs/uat/feat-1-thing").is_dir()


def test_prepare_names_the_exclude_file_when_it_cannot_write_it(sb):
    info = sb.work / ".git" / "info"
    shutil.rmtree(info, ignore_errors=True)
    info.write_text("not a folder")
    done = sb.ship("prepare")
    assert done.returncode == 1
    assert "Add the line docs/uat/ to .git/info/exclude by hand." in last_line(done)


def test_prepare_names_the_folder_it_cannot_make(sb):
    folder = sb.work / "docs/uat/feat-1-thing"
    folder.parent.mkdir(parents=True)
    folder.write_text("not a folder")
    done = sb.ship("prepare")
    assert done.returncode == 1
    line = last_line(done)
    assert line.startswith(
        "Not ready: could not make the folder docs/uat/feat-1-thing/"
    )
    assert line.endswith("Make it by hand.") and "exclude" not in line
