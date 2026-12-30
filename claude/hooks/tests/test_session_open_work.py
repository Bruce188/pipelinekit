"""session-check.py names the open work a new session would otherwise miss."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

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


BLOCKED = (
    "pipelinekit: 1 judge loop waits for you "
    "(loop.py status --kind build --name 1-live)"
)


def test_a_blocked_loop_gets_one_line(home, repo):
    loop(repo, "1-live", "build", "blocked")
    loop(repo, "bad name", "plan", "ask")
    message, context = said(run(home, repo))
    assert message == BLOCKED + "."
    assert "loop.py status" in context and "before" in context
    assert "bad name" not in context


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
        "(loop.py status --kind <kind> --name <name>, "
        "docs/loops/<name>/<kind>/questions.md); the last ship round failed on "
        "1 branch (docs/uat/<branch-slug>.json)."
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
        "(loop.py status --kind <kind> --name <name>)."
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
    assert message.startswith("pipelinekit: 3 items wait for your answer")
    assert "loop.py status --kind plan --name 1-live" in message


def test_a_record_with_an_odd_branch_does_not_hide_the_rest(home, repo):
    loop(repo, "1-live", "build", "blocked")
    uat = repo / "docs" / "uat"
    uat.mkdir(parents=True)
    record = {"branch": ["feat/1-live"], "rounds": [{"result": "fail"}]}
    (uat / "odd.json").write_text(json.dumps(record))
    message, _ = said(run(home, repo))
    assert message == BLOCKED + "."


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
    assert found[0] == BLOCKED + "."


def test_a_past_deadline_stops_the_count(repo):
    for i in range(3):
        (repo / "docs" / "loops" / f"l{i}" / "x").mkdir(parents=True)
    module = openwork()
    with pytest.raises(module.OutOfTime):
        module.summary(str(repo), time.monotonic() - 1)


def test_the_deadline_can_pass_inside_one_round(monkeypatch):
    module = openwork()

    class Scores(dict):
        def __iter__(self):
            for i, judge in enumerate(super().__iter__()):
                if i == module.CHECK_EVERY // 2:
                    monkeypatch.setattr(module.Budget, "end", time.monotonic() - 1)
                yield judge
            pytest.fail("read the whole round after the deadline")

    scores = Scores.fromkeys((role(i) for i in range(2 * module.CHECK_EVERY)), 8)
    with pytest.raises(module.OutOfTime):
        module.last_seen({"rounds": [{"n": 1, "scores": scores}]})


def test_a_count_cut_short_still_says_what_it_found(repo, monkeypatch):
    loop(repo, "1-live", "build", "blocked", {}, "x" * 5000)
    ship(repo, "feat/1-live", "fail")
    module = openwork()
    monkeypatch.setattr(module, "MAX_TOTAL", 1000)
    found = module.summary(str(repo))
    assert found[0] == BLOCKED + "; the count stopped early, so more may wait."
    assert "`--kind build --name 1-live`" in found[1]
    assert module.Budget.late
    monkeypatch.undo()
    module.summary(str(repo))
    assert not module.Budget.late


def test_loop_is_named_when_time_runs_out_reading_questions(repo, monkeypatch):
    loop(repo, "1-live", "build", "blocked", questions="Q: which?\n")
    module = openwork()
    read_text = module.read_text

    def expire(path):
        if path.endswith("questions.md"):
            module.Budget.end = time.monotonic() - 1
        return read_text(path)

    monkeypatch.setattr(module, "read_text", expire)
    message, context = module.summary(str(repo))
    assert message == BLOCKED + "; the count stopped early, so more may wait."
    assert "`--kind build --name 1-live`" in context


def test_a_failed_ship_alone_names_only_the_ship_tools(home, repo):
    ship(repo, "feat/1-live", "fail")
    message, context = said(run(home, repo))
    assert message.endswith("failed on 1 branch (docs/uat/<branch-slug>.json).")
    assert "ship.py status" in context and "loop.py" not in context
    assert "switch to the branch first" in context


@pytest.mark.parametrize("with_rounds", [False, True])
def test_combined_checks_count_without_a_local_release_branch(home, repo, with_rounds):
    ship(repo, "feat/1-live", "fail")
    uat = repo / "docs" / "uat"
    path = uat / "combined-release-v1.json"
    record = {"schema": 1, "release": "release/v1"}
    if with_rounds:
        record["rounds"] = [{"result": "pass"}, {"result": "fail"}]
    else:
        record["result"] = "fail"
    path.write_text(json.dumps(record))
    (uat / "other.json").write_text('{"release":"other","result":"fail"}')
    message, context = said(run(home, repo))
    assert "failed on 1 branch" in message
    assert "combined" in message and "1 release" in message
    assert "docs/uat/combined-" in context and "release/v1" not in context
    if with_rounds:
        record["rounds"].append({"result": "pass"})
    else:
        record["result"] = "pass"
    path.write_text(json.dumps(record))
    assert "combined" not in run(home, repo)


@pytest.mark.parametrize("wait", [0, 0.125])
def test_no_unverified_failures_when_git_runs_out_of_time(repo, monkeypatch, wait):
    loop(repo, "1-live", "build", "blocked")
    ship(repo, "feat/1-live", "fail")
    ship(repo, "feat/9-gone", "fail")
    module = openwork()

    def timeout(args, **kwargs):
        assert "for-each-ref" in args and kwargs["timeout"] == wait > 0
        raise subprocess.TimeoutExpired(args, wait)

    # The last slice of time can run out while finding git.
    def find_git(root):
        module.time.monotonic = lambda: 1 - wait
        return "git"

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: 0))
    monkeypatch.setattr(module, "git_program", find_git)
    monkeypatch.setattr(subprocess, "run", timeout)
    message, context = module.summary(str(repo), deadline=1)
    assert module.Budget.late
    assert "1 judge loop waits" in message and "more may wait" in message
    assert "ship" not in message + context


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_named_pipe_does_not_hold_the_hook_up(home, repo):
    loop(repo, "1-live", "build", "blocked")
    uat = repo / "docs" / "uat"
    uat.mkdir(parents=True)
    os.mkfifo(uat / "pipe.json")
    os.mkfifo(repo / "docs" / "loops" / "1-live" / "build" / "questions.md")
    message, _ = said(run(home, repo))
    assert message == BLOCKED + "."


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
    assert second == BLOCKED + "."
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


def test_a_linked_ship_record_is_left_out(repo, tmp_path):
    ship(repo, "feat/1-live", "fail")
    path = repo / "docs" / "uat" / "feat-1-live.json"
    target = path.rename(tmp_path / "elsewhere.json")
    path.symlink_to(target)
    assert openwork().summary(str(repo)) is None


def test_a_windows_junction_is_left_out(repo, monkeypatch):
    folder = loop(repo, "1-live", "build", "blocked")
    module = openwork()
    lstat = os.lstat

    def junction(path, *args, **kwargs):
        info = lstat(path, *args, **kwargs)
        if path == str(folder.parent):
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x410)
        return info

    monkeypatch.setattr(os, "lstat", junction)
    assert module.summary(str(repo)) is None


def test_short_reads_keep_going_to_eof_and_charge_every_byte(repo, monkeypatch):
    module = openwork()
    path = loop(repo, "1-live", "build", "blocked") / "state.json"
    data = json.dumps({"outcome": "blocked", "notes": "x" * 200_000}).encode()
    path.write_bytes(data)
    read = os.read
    monkeypatch.setattr(os, "read", lambda fd, size: read(fd, min(size, 4096)))
    assert module.summary(str(repo))[0] == BLOCKED + "."
    assert module.Budget.left == module.MAX_TOTAL - len(data)
    assert module.read(path, len(data) - 1) is None
    module.Budget.left = 4096
    with pytest.raises(module.OutOfTime):
        module.read(path, module.MAX_STATE)


@pytest.mark.parametrize("suffix", ["", ".5", "e-2"])
def test_long_json_numbers_are_bounded_without_pythons_digit_limit(repo, suffix):
    module = openwork()
    path = loop(repo, "big", "plan", "ask") / "state.json"
    path.write_text('{"outcome":"ask","n":' + "9" * 10_000 + suffix + "}")
    if hasattr(sys, "set_int_max_str_digits"):
        previous = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(0)
    try:
        assert module.read_json(path, module.MAX_STATE) is None
    finally:
        if hasattr(sys, "set_int_max_str_digits"):
            sys.set_int_max_str_digits(previous)


def test_oversized_files_are_left_out_even_when_the_prefix_is_valid(repo):
    module = openwork()
    large = loop(repo, "large", "build", "blocked")
    other = loop(
        repo,
        "other",
        "plan",
        "ask",
        {"judge:B1": item()},
        "- r1 [judge B1] owner: which port?\n",
        "Q: which name?\n",
    )
    ship(repo, "feat/1-live", "fail")
    for path, limit in (
        (large / "state.json", module.MAX_STATE),
        (other / "changes.md", module.MAX_TEXT),
        (other / "questions.md", module.MAX_TEXT),
        (repo / "docs" / "uat" / "feat-1-live.json", module.MAX_RECORD),
    ):
        path.write_bytes(path.read_bytes().ljust(limit + 1))
    message, _ = module.summary(str(repo))
    assert message == (
        "pipelinekit: 1 judge loop waits for you "
        "(loop.py status --kind plan --name other)."
    )
    assert not module.Budget.late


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


def test_more_than_200_finished_loops_are_quiet(home, repo):
    for i in range(201):
        loop(repo, f"loop-{i}", "build", "done")
    assert run(home, repo) == ""
    assert logged(home) == []


def test_more_loop_folders_than_it_reads_says_more_may_wait(repo, monkeypatch):
    for name in ("1-a", "2-b", "3-c"):
        loop(repo, name, "build", "blocked")
    for i, name in enumerate(("2-b", "3-c", "1-a")):
        os.utime(repo / "docs" / "loops" / name, (1000 + i * 10,) * 2)
    module = openwork()
    monkeypatch.setattr(module, "MAX_LOOPS", 2)
    found = module.summary(str(repo))
    assert found[0] == (
        "pipelinekit: 2 judge loops wait for you "
        "(loop.py status --kind <kind> --name <name>); the count stopped early, "
        "so more may wait."
    )
    assert "2-b" not in found[1]
    assert found[1].index("1-a") < found[1].index("3-c")
    assert module.Budget.late


def test_only_the_newest_ship_records_up_to_the_limit_are_read(repo, monkeypatch):
    records = []
    for i, branch in enumerate(("feat/2-gone", "feat/1-live", "feat/3-gone")):
        ship(repo, branch, "fail")
        path = repo / "docs" / "uat" / f"{branch.replace('/', '-')}.json"
        os.utime(path, (1000 + i * 10,) * 2)
        records.append(path)
    module = openwork()
    monkeypatch.setattr(module, "MAX_RECORDS", 2)
    read_json = module.read_json
    seen = []

    def track(path, limit):
        seen.append(Path(path))
        return read_json(path, limit)

    monkeypatch.setattr(module, "read_json", track)
    message, _ = module.summary(str(repo))
    assert seen == [records[2], records[1]]
    assert "failed on 1 branch" in message and "more may wait" in message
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
    assert found[0] == BLOCKED + "; the count stopped early, so more may wait."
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
    "# Questions\nFirst line\nmore text\nQ: next?\n",
    "A: yes\nQ: next?\n",
    "Pick a port\nA: yes\nQ: next?\n",
    "Pick a port\nLater: next time\n",
    "Issue: #12\n",
    "Q: answered?\nA: yes\n",
    "- Q1: still open?\n- A1: pending <!-- asked in the next batch -->\n",
    "Q: filed?\nIssue: #12\n",
    "Q: filed?\nIssue: #12abc\n",
    "Q: filed?\nIssue: #1234567890\n",
    "Q: deferred?\nLater: next release\nA: pending\n",
    "Q: one?\nA: TBD\nQ: two?\nA: todo list first\nQ: three?\n",
    "Q: changed?\nA: yes\nA: not yet asked\n",
)


def test_the_copied_rules_match_judge_loop(tmp_path):
    issues, modes, text = judge_loop_modules()
    module = openwork()
    for name in ("PENDING_ANSWER", "A_LINE", "COMMENT"):
        mine, theirs = getattr(module, name), getattr(issues, name)
        assert (mine.pattern, mine.flags) == (theirs.pattern, theirs.flags), name
    assert module.MARK == issues.MARK
    assert module.Q_LINE.pattern == issues.Q_LINE.pattern.replace(r"\S.*", r"(\S.*)")
    assert module.ROW.pattern == modes.ROW.pattern.replace(r"\S.*", r"(\S.*)")
    assert set(module.UNFINISHED) == set(text.UNFINISHED)
    assert module.NAME.pattern == text.NAME.pattern
    for i, questions in enumerate(PARITY_QUESTIONS):
        folder = tmp_path / str(i)
        folder.mkdir()
        (folder / "questions.md").write_text(questions)
        entries = issues.question_entries(questions)
        open_ = [
            e for e in entries if not (e["answered"] or e["laters"] or e["issues"])
        ]
        assert module.waiting_items(str(folder), {}) == len(open_), questions


def test_last_seen_matches_judge_loop_on_odd_rounds():
    _, modes, _ = judge_loop_modules()
    module = openwork()
    rounds = [
        {"n": 7, "scores": {"tests": 8, "security": 7}},
        {"n": 3, "scores": {"tests": 9}, "modes": {"tests": "skipped"}},
        {"n": 4, "scores": {}},
        {"n": 2, "scores": {"correctness+tests": 10}},
    ]
    for end in range(len(rounds) + 1):
        state = {"rounds": rounds[:end]}
        seen, top = module.last_seen(state)
        assert top == (rounds[end - 1]["n"] if end else 0)
        for name in ("tests", "correctness", "security", "missing"):
            assert seen.get(name, 0) == modes.last_seen(state, name)
            if end < len(rounds):  # before the combined judge
                assert seen.get(name, 0) == modes.last_counted(state, name)
    # Broken entries are ignored even though the helper requires valid rounds.
    assert module.last_seen({"rounds": [None, rounds[0], {}, {"scores": []}]}) == (
        module.last_seen({"rounds": rounds[:1]})
    )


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
    ],
)
def test_a_status_is_no_answer_but_a_real_answer_is(tmp_path, answer, waiting):
    (tmp_path / "questions.md").write_text(f"Q: x\nA: {answer}\n")
    assert openwork().waiting_items(str(tmp_path), {}) == int(waiting)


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
        "1 item waits for your answer (loop.py status --kind <kind> --name <name>, "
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


def test_branch_listing_pins_git_settings_and_turns_off_prompts(repo, monkeypatch):
    module = openwork()
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")

    def listing(args, **kwargs):
        assert args[1 : args.index("for-each-ref")] == [
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.pager=cat",
        ]
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        return SimpleNamespace(returncode=0, stdout=b"feat/1-live\n")

    monkeypatch.setattr(subprocess, "run", listing)
    assert module.branches(str(repo)) == {"feat/1-live"}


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


def test_deadline_between_single_judge_rounds(monkeypatch):
    module = openwork()
    monkeypatch.setattr(module.Budget, "end", time.monotonic() - 1)
    rounds = [{"n": 0, "scores": {}}]
    rounds += [{"n": 1, "scores": {"tests": 8}}] * module.CHECK_EVERY
    with pytest.raises(module.OutOfTime):
        module.last_seen({"rounds": rounds})


def test_empty_interrupted_count_is_logged(home, repo):
    path = home / "hooks" / "openwork.py"
    path.write_text(
        path.read_text().replace("MAX_TOTAL = 32 * 1024 * 1024", "MAX_TOTAL = 1")
    )
    loop(repo, "1-live", "build", "blocked")
    assert run(home, repo) == ""
    assert [event["rule"] for event in logged(home)] == ["session-check.late"]
