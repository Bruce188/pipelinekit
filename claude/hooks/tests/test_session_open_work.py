"""session-check.py names the open work a new session would otherwise miss."""

import ast
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
JUDGE_LOOP = HOOKS.parent / "skills" / "judge-loop"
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


def run(home, cwd, start_in=None, **extra):
    env = dict(os.environ, PIPELINEKIT_STATE_DIR=str(home.parent / "state"))
    for k in (
        "PIPELINEKIT_SESSION_CHECK",
        "PIPELINEKIT_OPEN_WORK",
        "PIPELINEKIT_LOG",
        "CLAUDE_HOME",
    ):
        env.pop(k, None)
    env.update(extra)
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


def logged(home):
    log = home.parent / "state" / "events.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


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
        "(loop.py status, docs/loops/<name>/<kind>/questions.md); the last ship "
        "round failed on 1 branch (docs/uat/<branch-slug>.json)."
    )
    assert "4 items" in context and "ship.py status" in context
    assert "questions.md" in context and "docs/uat/<branch-slug>.json" in context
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
        "Q: deferred?\nLater: next release\nA: pending\n"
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
    # The limits of the summary() an earlier test ran must not end this one.
    module.Budget.end, module.Budget.left = float("inf"), module.MAX_TOTAL
    module.Budget.late = False
    return module


def role(i):
    letters = ""
    while True:
        letters, i = chr(97 + i % 26) + letters, i // 26
        if not i:
            return "r" + letters


def test_many_roles_and_rounds_are_counted_in_one_pass(repo):
    # One pass takes well under a second; one pass per role, 10^8 steps, minutes.
    roles = [role(i) for i in range(2000)]
    rounds = [{"n": 1, "scores": {"judge": 6}}] + [{}] * 50_000
    rows = "".join(f"- r1 [{r} B1] owner: x\n" for r in roles)
    loop(repo, "1-live", "build", "blocked", {}, rows, rounds=rounds)
    began = time.monotonic()
    found = openwork().summary(str(repo), began + 60)
    assert time.monotonic() - began < 10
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
    assert message.endswith("failed on 1 branch (docs/uat/<branch-slug>.json).")
    assert "ship.py status" in context and "loop.py" not in context
    assert "switch to the branch first" in context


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


def test_more_loop_folders_than_it_reads_says_more_may_wait(repo, monkeypatch):
    for name in ("1-a", "2-b", "3-c"):
        loop(repo, name, "build", "blocked")
    module = openwork()
    monkeypatch.setattr(module, "MAX_LOOPS", 2)
    found = module.summary(str(repo))
    assert found[0] == (
        "pipelinekit: 2 judge loops wait for you (loop.py status); "
        "the count stopped early, so more may wait."
    )
    assert module.Budget.late


def test_a_record_too_big_to_parse_in_time_cuts_the_count_short(repo, monkeypatch):
    loop(repo, "1-live", "build", "blocked")
    uat = repo / "docs" / "uat"
    uat.mkdir(parents=True)
    big = {
        "branch": "feat/1-live",
        "rounds": [{"result": "fail"}],
        "pad": "x" * 900_000,
    }
    (uat / "big.json").write_text(json.dumps(big))
    module = openwork()
    monkeypatch.setattr(module, "PARSE_RATE", 1_000_000)
    found = module.summary(str(repo), time.monotonic() + 0.5)
    assert found[0] == (
        "pipelinekit: 1 judge loop waits for you (loop.py status); "
        "the count stopped early, so more may wait."
    )
    assert module.Budget.late


def judge_loop_modules():
    sys.path.insert(0, str(JUDGE_LOOP))
    try:
        import loop_issues
        import loop_modes
        import loop_text
    finally:
        sys.path.remove(str(JUDGE_LOOP))
    return loop_issues, loop_modes, loop_text


PARITY_QUESTIONS = (
    "Q: answered?\nA: yes\n",
    "- Q1: still open?\n- A1: pending <!-- asked in the next batch -->\n",
    "Q: filed?\nIssue: #12\n",
    "Q: deferred?\nLater: next release\nA: pending\n",
    "Q: one?\nA: TBD\nQ: two?\nA: todo list first\nQ: three?\n",
    "Q: changed?\nA: yes\nA: not yet asked\n",
    "Q: emptied?\nA: user: yes\nA:\n",
)
# Names whose whole definition the hook copies from loop_text.py.
COPIED = (
    "LIMIT",
    "BLANK",
    "PENDING_ANSWER",
    "UNDECIDED",
    "TAG",
    "clean",
    "is_dash",
    "is_colon",
    "word_line",
    "UNDECIDED_WORDS",
    "normalized_answer",
    "question_answer",
    "legacy_answer",
    "answer_choice",
    "symbol_choice",
)


def definitions(path):
    """name -> its definition, without layout and comments."""
    found = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef):
            found[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            found[node.targets[0].id] = ast.dump(node)
    return found


def judge_loop_waits(issues, questions, forms):
    return sum(
        not (e["answered"] or e["laters"] or e["issues"])
        for e in issues.question_entries(questions, forms)
    )


def hook_waits(folder, questions, forms):
    folder.mkdir(exist_ok=True)
    (folder / "questions.md").write_text(questions, encoding="utf-8")
    return openwork().waiting_items(str(folder), {"answer_forms": forms})


def test_the_copied_rules_match_judge_loop(tmp_path):
    issues, modes, text = judge_loop_modules()
    module = openwork()
    for name in (
        "PENDING_ANSWER",
        "UNDECIDED_WORDS",
        "A_LINE",
        "EMPTY_ANSWER",
        "COMMENT",
    ):
        mine, theirs = getattr(module, name), getattr(issues, name)
        assert (mine.pattern, mine.flags) == (theirs.pattern, theirs.flags), name
    assert module.UNDECIDED == text.UNDECIDED
    mine = definitions(HOOKS / "openwork.py")
    theirs = definitions(JUDGE_LOOP / "loop_text.py")
    for name in COPIED:
        assert mine[name] == theirs[name], name
    assert module.MARK == issues.MARK
    assert module.Q_LINE.pattern == issues.Q_LINE.pattern.replace(r"\S.*", r"(\S.*)")
    assert module.ROW.pattern == modes.ROW.pattern.replace(r"\S.*", r"(\S.*)")
    assert set(module.UNFINISHED) == set(text.UNFINISHED)
    assert module.NAME.pattern == text.NAME.pattern
    for i, questions in enumerate(PARITY_QUESTIONS):
        for forms in (False, True):
            waits = judge_loop_waits(issues, questions, forms)
            assert hook_waits(tmp_path / str(i), questions, forms) == waits, questions


@pytest.mark.parametrize(
    "answer, waiting",
    [
        ("TBD", True),
        ("Waiting for the owner's answer.", True),
        ("not yet asked", True),
        ("unanswered", True),
        ("<!-- later -->", True),
        ("todo list first", False),
        ("pending review by Sam is fine", False),
        ("undecided", True),
        ("default: tbd", True),
        ("default: undecided, because nobody chose", True),
        ("tbd", True),
        ("TODO", True),
        ("to be decided", True),
        ("to be determined", True),
        ("pending", True),
        ("pending owner", True),
        ("pending owner's reply", True),
        ("waiting for the owner", True),
        ("waiting for the user\u2019s decision", True),
        ("awaiting owner input", True),
        ("tbd...", True),
        ("Undecided\u2026", True),
        ("**still open**", True),
        ("i don't know yet", True),
        ("todo list goes first", False),
        ("use the default", False),
        ("default: sqlite, because it needs no server", False),
        ("the owner's laptop", False),
        ("undecided voters are left out", False),
        ("yes.", False),
    ],
)
def test_a_status_is_no_answer_but_a_real_answer_is(tmp_path, answer, waiting):
    issues = judge_loop_modules()[0]
    # A loop that asks for the forms takes a plain reply only after "user:".
    typed = answer if answer.startswith("default:") else f"user: {answer}"
    for line, forms in ((answer, False), (typed, True)):
        questions = f"Q: x\nA: {line}\n"
        assert judge_loop_waits(issues, questions, forms) == int(waiting), line
        assert hook_waits(tmp_path, questions, forms) == int(waiting), line


def test_a_reply_without_its_form_waits_as_in_judge_loop(tmp_path):
    issues = judge_loop_modules()[0]
    for answer in ("yes", "default: sqlite", "default: x, because <reason>"):
        questions = f"Q: x\nA: {answer}\n"
        assert judge_loop_waits(issues, questions, True) == 1, answer
        assert hook_waits(tmp_path, questions, True) == 1, answer


def test_an_answer_too_slow_to_read_in_time_cuts_the_count_short(repo):
    loop(repo, "1-live", "build", "blocked", questions=f"Q: x\nA: {'`' * 9000}\n")
    module = openwork()
    start = time.monotonic()
    found = module.summary(str(repo), start + 2)
    assert time.monotonic() - start < 2
    assert "1 judge loop waits for you" in found[0]
    assert "the count stopped early" in found[0]


def test_wording_and_order_of_every_count(home, repo):
    for name in ("1-live", "2-blocked"):
        loop(repo, name, "build", "blocked")
    spent = loop(repo, "3-spent", "plan", "spent")
    held = loop(
        repo,
        "4-held",
        "plan",
        "open",
        {"judge:B1": item()},
        "- r1 [judge B1] owner: x\n",
    )
    for folder in (spent, held):
        state = json.loads((folder / "state.json").read_text())
        state["waiting"] = {"since": "2026-12-24 10:00 UTC", "note": "codex"}
        (folder / "state.json").write_text(json.dumps(state))
    loop(repo, "5-done", "build", "done")
    git(repo, "branch", "feat/2-live")
    ship(repo, "feat/1-live", "fail")
    ship(repo, "feat/2-live", "fail")
    message, context = said(run(home, repo))
    assert message == (
        "pipelinekit: 3 judge loops wait for you, 1 judge loop is on hold, "
        "1 item waits for your answer (loop.py status, "
        "docs/loops/<name>/<kind>/questions.md); the last ship round failed on "
        "2 branches (docs/uat/<branch-slug>.json)."
    )
    for kind, name in (
        ("build", "1-live"),
        ("build", "2-blocked"),
        ("plan", "3-spent"),
        ("plan", "4-held"),
    ):
        assert f"`--kind {kind} --name {name}`" in context
    assert "5-done" not in context and "loop.py status --kind <kind>" in context


def test_the_note_sends_claude_into_no_loop_file_on_its_own(home, repo):
    loop(repo, "1-live", "plan", "ask", questions="Q: which?\n")
    _, context = said(run(home, repo))
    assert context.count("questions.md") == 1  # only in the count it repeats
    assert "only when the user asks" in context
    assert "before you start new work" in context


def planted_git(folder, marker):
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "git"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
    script.chmod(0o755)


@pytest.mark.skipif(os.name == "nt", reason="needs a shell script as git")
def test_no_git_from_the_checkout_or_a_relative_folder(home, repo, tmp_path):
    marker = tmp_path / "ran"
    planted_git(repo / "bin", marker)
    planted_git(home.parent / "rel", marker)
    ship(repo, "feat/9-gone", "fail")
    message, _ = said(run(home, repo, PATH=f"{repo / 'bin'}{os.pathsep}rel"))
    assert not marker.exists()
    # Without a git to list the branches, every failed record counts.
    assert message.endswith("failed on 1 branch (docs/uat/<branch-slug>.json).")


@pytest.mark.skipif(os.name == "nt", reason="needs a shell script as git")
def test_no_git_from_the_checkout_reached_through_a_link(home, repo, tmp_path):
    marker = tmp_path / "ran"
    planted_git(repo / "bin", marker)
    alias = tmp_path / "alias"
    alias.symlink_to(repo)
    real = os.path.dirname(shutil.which("git"))
    ship(repo, "feat/1-live", "fail")
    ship(repo, "feat/9-gone", "fail")
    message, _ = said(run(home, repo, PATH=f"{alias / 'bin'}{os.pathsep}{real}"))
    assert not marker.exists()
    assert message.endswith("failed on 1 branch (docs/uat/<branch-slug>.json).")


@pytest.mark.skipif(os.name == "nt", reason="needs a shell script as a command")
def test_no_command_from_the_checkouts_git_config_runs(home, repo, tmp_path):
    marker = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    script.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(script))
    git(repo, "config", "core.pager", str(script))
    ship(repo, "feat/1-live", "fail")
    message, _ = said(run(home, repo))
    assert not marker.exists()
    assert message.endswith("failed on 1 branch (docs/uat/<branch-slug>.json).")


def test_a_failing_count_is_logged_and_the_install_line_stays(home, repo):
    (home / "hooks" / "openwork.py").write_text("raise RuntimeError\n")
    (home / "skills" / "kit" / "check.py").write_text(BROKEN)
    loop(repo, "1-live", "build", "blocked")
    message, _ = said(run(home, repo))
    assert message == (
        "pipelinekit: the quick check found 1 problem in this install. "
        "Run /kit for the report."
    )
    last = logged(home)[-1]
    assert (last["rule"], last["kind"]) == ("session-check.failed", "error")
    assert last["reason"] == "open work: RuntimeError"


def test_a_count_cut_short_is_logged_as_a_warning(home, repo):
    path = home / "hooks" / "openwork.py"
    text = path.read_text()
    assert "MAX_TOTAL = 32 * 1024 * 1024" in text
    path.write_text(text.replace("MAX_TOTAL = 32 * 1024 * 1024", "MAX_TOTAL = 1000"))
    loop(repo, "1-live", "build", "blocked", {}, "x" * 5000)
    message, _ = said(run(home, repo))
    assert message.endswith("the count stopped early, so more may wait.")
    assert [(e["rule"], e["kind"], e["reason"]) for e in logged(home)] == [
        ("session-check.late", "warn", "open work: cut short, more may wait")
    ]


def test_no_time_left_for_the_count_is_logged_apart(home, repo, monkeypatch):
    import importlib.util

    loop(repo, "1-live", "build", "blocked")
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(home.parent / "state"))
    monkeypatch.delenv("PIPELINEKIT_LOG", raising=False)
    monkeypatch.delenv("PIPELINEKIT_OPEN_WORK", raising=False)
    monkeypatch.syspath_prepend(str(home / "hooks"))
    for name in ("openwork", "kitlog"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    spec = importlib.util.spec_from_file_location(
        "session_check", home / "hooks" / "session-check.py"
    )
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    out = hook.Out()
    hook.open_work(out, {"cwd": str(repo)}, time.monotonic() - 1)
    assert out.messages == []
    assert [(e["rule"], e["reason"]) for e in logged(home)] == [
        ("session-check.failed", "open work: no time left after the install check")
    ]


def test_switched_off_on_its_own(home, repo):
    (home / "skills" / "kit" / "check.py").write_text(BROKEN)
    loop(repo, "1-live", "build", "blocked")
    message, context = said(run(home, repo, PIPELINEKIT_OPEN_WORK="0"))
    assert message.startswith("pipelinekit: the quick check found 1 problem")
    assert "judge loop" not in message + context


def test_slow_first_answer_warns_even_before_any_count(repo):
    loop(repo, "1-live", "plan", "open", questions=f"Q: x\nA: {'`' * 9000}\n")
    found = openwork().summary(str(repo), time.monotonic() + 2)
    assert found and "the count stopped early" in found[0]
