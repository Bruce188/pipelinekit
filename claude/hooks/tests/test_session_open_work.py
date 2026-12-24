"""session-check.py names the open work a new session would otherwise miss."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
HEALTHY = "import json\nprint(json.dumps({'healthy': True, 'results': []}))\n"
BROKEN = (
    "import json, sys\n"
    "print(json.dumps({'results': [{'level': 'fail', 'msg': 'x'}]}))\n"
    "sys.exit(1)\n"
)


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "claude"
    (root / "hooks").mkdir(parents=True)
    (root / "skills" / "kit").mkdir(parents=True)
    for name in ("session-check.py", "kitlog.py", "openwork.py"):
        shutil.copy(HOOKS / name, root / "hooks" / name)
    (root / "skills" / "kit" / "check.py").write_text(HEALTHY)
    return root


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "feat/1-live")
    git(
        root,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "chore: start",
    )
    return root


def run(home, cwd, start_in=None):
    env = dict(os.environ, PIPELINEKIT_STATE_DIR=str(home.parent / "state"))
    for k in ("PIPELINEKIT_SESSION_CHECK", "PIPELINEKIT_LOG", "CLAUDE_HOME"):
        env.pop(k, None)
    data = {"session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"}
    if cwd is not None:
        data["cwd"] = str(cwd)
    p = subprocess.run(
        [sys.executable, str(home / "hooks" / "session-check.py")],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        env=env,
        cwd=start_in or home.parent,
    )
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return p.stdout


def said(out):
    assert len(out.splitlines()) == 1, out
    data = json.loads(out)
    return data["systemMessage"], data["hookSpecificOutput"]["additionalContext"]


def loop(
    repo, name, kind, outcome, items=None, changes="", questions=None, rounds=None
):
    folder = repo / "docs" / "loops" / name / kind
    folder.mkdir(parents=True)
    state = {"outcome": outcome, "branch": "feat/1-live", "items": items or {}}
    state["rounds"] = rounds or [{"n": 1, "scores": {"judge": 6}}]
    (folder / "state.json").write_text(json.dumps(state))
    (folder / "changes.md").write_text(changes)
    if questions is not None:
        (folder / "questions.md").write_text(questions)
    return folder


def ship(repo, branch, *results):
    uat = repo / "docs" / "uat"
    uat.mkdir(parents=True, exist_ok=True)
    rounds = [{"round": i + 1, "result": r} for i, r in enumerate(results)]
    data = {"schema": 1, "branch": branch, "rounds": rounds}
    (uat / f"{branch.replace('/', '-')}.json").write_text(json.dumps(data))


def item(open_=True, settled=None):
    return {"open": open_, "settled": settled, "kind": "blocking"}


def test_a_blocked_loop_gets_one_line(home, repo):
    loop(repo, "1-live", "build", "blocked")
    message, context = said(run(home, repo))
    assert message == "pipelinekit: 1 judge loop waits for you (loop.py status)."
    assert "loop.py status" in context and "before" in context


def test_nothing_open_prints_nothing(home, repo):
    loop(
        repo,
        "1-done",
        "build",
        "done",
        {"judge:B1": item()},
        "- r1 [judge B1] owner: decide\n",
        "Q: which?\n",
    )
    loop(
        repo,
        "2-busy",
        "plan",
        "open",
        {"judge:B1": item()},
        "- r1 [judge B1] owner: decide\n- r2 [judge B1] fixed: done\n",
        "Q: which?\nA: yes\n",
        [{"n": 1, "scores": {"judge": 6}}, {"n": 2, "scores": {"judge": 9}}],
    )
    loop(repo, "3-idle", "build", "open").joinpath("state.json").write_text(
        json.dumps({"outcome": "open", "waiting": {}, "rounds": []})
    )
    ship(repo, "feat/1-live", "fail", "pass")
    assert run(home, repo) == ""


def test_unrelated_question_and_owner_row_in_one_loop_both_count(home, repo):
    loop(
        repo,
        "1-live",
        "plan",
        "ask",
        {"judge:B1": item()},
        "- r1 [judge B1] owner: Pick a port\n",
        "Q: Which language should we use?\n",
    )
    message, context = said(run(home, repo))
    assert "2 items wait for your answer" in message
    assert "2 items wait for your answer" in context
    assert "port" not in message + context and "language" not in message + context


def test_owner_items_questions_and_failed_ships_are_counted(home, repo):
    items = {
        "judge:B1": item(),
        "judge:B2": item(),
        "judge:B3": item(open_=False),
        "judge:B4": item(settled={"raised_again": False}),
    }
    rows = (
        "- r1 [judge B1] owner: pick a name\n"
        "- r1 [judge B2] owner: pick a port\n"
        "- r2 [judge B2] answered: 8080\n"
        "- r1 [judge B3] owner: closed since\n"
        "- r1 [judge B4] owner: settled since\n"
    )
    loop(repo, "1-live", "build", "open", items, rows, "- Q: pick a name\n")
    one = {"judge:B1": item()}
    asked = "- Q: Q?\n- Q: R?\n"
    loop(repo, "3-plan", "plan", "ask", one, "- r1 [judge B1] owner: Q?\n", asked)
    ship(repo, "feat/1-live", "pass", "fail")
    git(repo, "tag", "feat/1-live")  # the branch is listed by its full name
    ship(repo, "feat/9-gone", "fail")
    message, context = said(run(home, repo))
    assert message == (
        "pipelinekit: 1 judge loop waits for you, 4 items wait for your answer "
        "(loop.py status, questions.md); the last ship round failed on 1 branch "
        "(docs/uat, ship.py status)."
    )
    assert "4 items" in context and "ship.py status" in context
    assert "questions.md" in context and "docs/uat/<branch>.json" in context
    assert "pick a name" not in message + context


def test_owner_rows_count_from_the_roles_last_counted_round(home, repo):
    rounds = [
        {"n": 1, "scores": {"judge": 6, "tests": 6}},
        {"n": 2, "scores": {"judge": 8, "tests": 9}, "modes": {"tests": "skipped"}},
    ]
    items = {
        "judge:B1": item(settled={"raised_again": True}),
        "judge:B2": item(),
        "tests:T1": item(),
    }
    rows = (
        "- r1 [judge B1] owner: old question\n"
        "- r2 [judge B1] fixed: done\n"
        "- r2 [judge B2] owner: new question\n"
        "- r1 [tests T1] owner: tests did not read in r2\n"
    )
    loop(repo, "1-live", "build", "open", items, rows, rounds=rounds)
    message, _ = said(run(home, repo))
    assert message.startswith("pipelinekit: 2 items wait for your answer")


def test_a_kept_waiting_loop_is_on_hold_not_waiting_for_you(home, repo):
    loop(repo, "1-live", "build", "spent")
    for name in ("2-kept", "3-kept"):
        kept = loop(repo, name, "plan", "open")
        state = json.loads((kept / "state.json").read_text())
        state["waiting"] = {"since": "2026-12-24 10:00 UTC", "note": "codex"}
        (kept / "state.json").write_text(json.dumps(state))
    message, context = said(run(home, repo))
    assert message == (
        "pipelinekit: 1 judge loop waits for you, 2 judge loops are on hold "
        "(loop.py status)."
    )
    assert "not for the user" in context


def test_an_answered_row_after_an_owner_row_ends_the_wait(home, repo):
    items = {"judge:B1": item(), "judge:B2": item()}
    rows = (
        "- r1 [judge B1] owner: pick a port\n"
        "- r1 [judge B1] answered: 8080, from the README\n"
        "- r1 [judge B2] fixed: renamed\n"
        "- r1 [judge B2] owner: which name?\n"
    )
    loop(repo, "1-live", "build", "open", items, rows)
    message, _ = said(run(home, repo))
    assert message.startswith("pipelinekit: 1 item waits for your answer")


def test_owner_rows_follow_the_rounds_that_read_for_the_role(home, repo):
    rounds = [
        {"n": 1, "scores": {"correctness": 6, "tests": 6}},
        {"n": 2, "scores": {"correctness+tests": 8}},
    ]
    items = {"correctness:C1": item(), "tests:T1": item(), "tests:T2": item()}
    rows = (
        "- r2 [correctness C1] owner: read by the combined judge\n"
        "- r1 [tests T1] owner: before the last round that read for tests\n"
        "- r3 [tests T2] owner: a round not counted yet\n"
    )
    loop(repo, "1-live", "build", "open", items, rows, rounds=rounds)
    message, _ = said(run(home, repo))
    assert message.startswith("pipelinekit: 1 item waits for your answer")


def test_only_questions_without_a_reply_wait(home, repo):
    questions = (
        "# Questions\n"
        "Some words before the first question.\n"
        "Q: answered?\nA: yes\n"
        "- Q1: still open?\n- A1: pending <!-- asked in the next batch -->\n"
        "Q: filed?\nIssue: #12\n"
        "Q: for later?\nLater: build it in the next release\n"
        "**Q:** in bold is not a Q: line\n"
        "Q: never asked?\n"
    )
    loop(repo, "1-live", "plan", "open", questions=questions)
    message, _ = said(run(home, repo))
    assert message.startswith("pipelinekit: 2 items wait for your answer")


def test_a_record_with_an_odd_branch_does_not_hide_the_rest(home, repo):
    loop(repo, "1-live", "build", "blocked")
    uat = repo / "docs" / "uat"
    uat.mkdir(parents=True)
    record = {"branch": ["feat/1-live"], "rounds": [{"result": "fail"}]}
    (uat / "odd.json").write_text(json.dumps(record))
    message, _ = said(run(home, repo))
    assert message == "pipelinekit: 1 judge loop waits for you (loop.py status)."


def openwork():
    sys.path.insert(0, str(HOOKS))
    try:
        import openwork as module
    finally:
        sys.path.remove(str(HOOKS))
    return module


def role(i):
    letters = ""
    while True:
        letters, i = chr(97 + i % 26) + letters, i // 26
        if not i:
            return "r" + letters


def test_many_roles_and_rounds_are_counted_in_one_pass(repo):
    roles = [role(i) for i in range(5000)]
    rounds = [{"n": 1, "scores": {"judge": 6}}] + [{}] * 200_000
    rows = "".join(f"- r1 [{r} B1] owner: x\n" for r in roles)
    loop(repo, "1-live", "build", "blocked", {}, rows, rounds=rounds)
    began = time.monotonic()
    found = openwork().summary(str(repo), began + 30)
    assert time.monotonic() - began < 3
    assert found[0] == "pipelinekit: 1 judge loop waits for you (loop.py status)."


def test_a_past_deadline_stops_the_count(repo):
    for i in range(3):
        (repo / "docs" / "loops" / f"l{i}" / "x").mkdir(parents=True)
    module = openwork()
    with pytest.raises(module.OutOfTime):
        module.summary(str(repo), time.monotonic() - 1)


def test_a_count_cut_short_still_says_what_it_found(repo, monkeypatch):
    loop(repo, "1-live", "build", "blocked", {}, "x" * 5000)
    ship(repo, "feat/1-live", "fail")
    module = openwork()
    monkeypatch.setattr(module, "MAX_TOTAL", 1000)
    found = module.summary(str(repo))
    assert found[0] == (
        "pipelinekit: 1 judge loop waits for you (loop.py status); "
        "the count stopped early, so more may wait."
    )
    assert module.Budget.late
    monkeypatch.undo()
    module.summary(str(repo))
    assert not module.Budget.late


def test_a_failed_ship_alone_names_only_the_ship_tools(home, repo):
    ship(repo, "feat/1-live", "fail")
    message, context = said(run(home, repo))
    assert message.endswith("failed on 1 branch (docs/uat, ship.py status).")
    assert "ship.py status" in context and "loop.py" not in context


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_named_pipe_does_not_hold_the_hook_up(home, repo):
    loop(repo, "1-live", "build", "blocked")
    uat = repo / "docs" / "uat"
    uat.mkdir(parents=True)
    os.mkfifo(uat / "pipe.json")
    os.mkfifo(repo / "docs" / "loops" / "1-live" / "build" / "questions.md")
    message, _ = said(run(home, repo))
    assert message == "pipelinekit: 1 judge loop waits for you (loop.py status)."


def test_a_subfolder_of_the_checkout_finds_it(home, repo):
    loop(repo, "1-live", "build", "stalled")
    (repo / "src").mkdir()
    message, _ = said(run(home, repo / "src"))
    assert message.startswith("pipelinekit: 1 judge loop waits")


def test_without_cwd_the_hook_uses_its_working_directory(home, repo):
    loop(repo, "1-live", "build", "stalled")
    message, _ = said(run(home, None, start_in=repo))
    assert message.startswith("pipelinekit: 1 judge loop waits")


def test_install_problems_come_first(home, repo):
    (home / "skills" / "kit" / "check.py").write_text(BROKEN)
    loop(repo, "1-live", "build", "blocked")
    message, context = said(run(home, repo))
    first, second = message.split("\n")
    assert first.startswith("pipelinekit: the quick check found 1 problem")
    assert second == "pipelinekit: 1 judge loop waits for you (loop.py status)."
    assert "/kit" in context and "loop.py status" in context


def test_unreadable_and_linked_files_are_left_out(home, repo, tmp_path):
    folder = loop(repo, "1-live", "build", "blocked")
    (folder / "state.json").write_text("{not json")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "state.json").write_text(json.dumps({"outcome": "blocked"}))
    (repo / "docs" / "loops" / "2-link").mkdir()
    (repo / "docs" / "loops" / "2-link" / "build").symlink_to(elsewhere)
    assert run(home, repo) == ""


def test_outside_a_checkout_prints_nothing(home, tmp_path):
    assert run(home, tmp_path) == ""


def test_switched_off_with_the_session_check(home, repo):
    loop(repo, "1-live", "build", "blocked")
    env = dict(os.environ, PIPELINEKIT_SESSION_CHECK="0")
    data = json.dumps({"source": "startup", "cwd": str(repo)})
    p = subprocess.run(
        [sys.executable, str(home / "hooks" / "session-check.py")],
        input=data,
        capture_output=True,
        text=True,
        env=env,
    )
    assert p.stdout == ""
