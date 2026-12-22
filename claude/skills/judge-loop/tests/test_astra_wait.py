# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""With `Codex at limit: wait`, a usage limit pauses just the tasks that
would have used it; without it they go on on Opus."""

import calendar
import json
import os
import shutil
import time
from types import SimpleNamespace

import pytest
from test_astra import astra, box, build, git, run, state  # noqa: F401


def limit(box, until):
    state(box).mkdir(parents=True, exist_ok=True)
    (state(box) / "astra-limit.json").write_text(json.dumps({"until": until}))


def project(box, text):
    (box["main"] / "CLAUDE.md").write_text(text)
    git(box["main"], "commit", "-qam", "chore: configure Codex")


def waiting(box):
    project(box, "Codex at limit: wait\n")


def status(box, expected):
    code, out = run(box, "status", "--json")
    assert code == expected, out
    return json.loads(out)


@pytest.mark.parametrize("role", ["planner", "builder", "fixer"])
def test_known_limit_waits_once_then_runs_the_same_brief(box, role):
    waiting(box)
    until = time.time() + 3600
    limit(box, until)
    args = ("run", "--role", role, "--prompt-file", str(box["brief"]))
    for _ in range(2):
        code, out = run(box, *args)
        assert code == 6 and "waiting" in out and "Opus" not in out, out
    assert not (box["tmp"] / "argv.json").exists()
    st = status(box, 6)
    assert st["at_limit"] == "wait" and st["until"] == until
    (job,) = st["waiting"]
    assert job["role"] == role and job["branch"] == "feat/1-x"
    assert job["prompt_file"] == str(box["brief"])
    assert job["worktree"] == str(box["wt"].resolve())
    limit(box, time.time() - 1)
    assert run(box, "status", "--wait")[0] == 0
    if role == "planner":
        code, out = run(box, *args, mode="plan", FAKE_PLAN=str(box["tmp"] / "plan.md"))
    else:
        code, out = run(box, *args)
    assert code == 0, out
    assert "Build the plan." in (box["tmp"] / "prompt.txt").read_text()
    assert not status(box, 0)["waiting"]


def test_weekly_limit_during_a_run_preserves_work_and_marks_reset(box):
    waiting(box)
    until = int(time.time()) + 6 * 86400
    script = f"""
limits['primary'].update(used_percent=100, resets_at={until})
print(json.dumps({{'type': 'token_count', 'rate_limits': limits}}))
print(json.dumps({{'type': 'turn.failed', 'error': {{'code': 'usage_limit_reached'}}}}))
write("half.txt", "unfinished")
sys.exit(1)
"""
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 6 and "waiting" in out and "Opus" not in out, out
    assert time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(until)) in out
    assert "left uncommitted for review" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head
    assert (box["wt"] / "half.txt").read_text() == "unfinished"
    st = status(box, 6)
    assert "100% of the 7-day" in st["usage"]
    assert st["until"] == until
    assert [job["role"] for job in st["waiting"]] == ["builder"]
    limit(box, time.time() - 1)
    assert build(box)[0] == 0
    assert git(box["wt"], "show", "--format=", "--name-only") == "hello.txt"
    assert not status(box, 0)["waiting"]


def test_limit_without_a_reset_reports_a_retry_not_a_known_reset(box):
    waiting(box)
    script = """
print(json.dumps({'type': 'error', 'message': "You've hit your usage limit."}))
sys.exit(1)
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 6 and "reset unknown" in out and "retry" in out, out
    assert "reset unknown" in status(box, 6)["reason"]


@pytest.mark.parametrize(
    "text", ["", "Codex at limit: opus\n", "Codex at limit: typo\n"]
)
def test_by_default_the_limit_sends_the_work_to_opus(box, text):
    if text:
        project(box, text)
    limit(box, time.time() + 3600)
    code, out = build(box)
    assert code == 3 and "fallback: Opus: ChatGPT usage window used up" in out, out
    assert ("unknown" in out and "typo" in out) == ("typo" in text)
    assert not (box["tmp"] / "argv.json").exists()
    assert not list(state(box).glob("astra-wait-*.json"))
    st = status(box, 3)
    assert st["at_limit"] == "opus" and not st["waiting"]


def test_an_unknown_value_is_reported_by_status_too(box):
    project(box, "Codex at limit: later\n")
    limit(box, time.time() + 3600)
    code, out = run(box, "status")
    assert code == 3 and "unknown Codex at limit value 'later', using opus" in out
    assert "run on Opus" in out


def test_project_switch_uses_only_real_lines_on_the_base_branch(box):
    project(box, "```\nCodex at limit: wait\n```\n")
    (box["wt"] / "CLAUDE.md").write_text("Codex at limit: wait\n")
    (box["home"] / ".claude" / "CLAUDE.md").write_text("Codex at limit: wait\n")
    limit(box, time.time() + 3600)
    assert build(box)[0] == 3
    project(box, "- Codex at limit: WAIT\n")
    code, out = build(box)
    assert code == 6 and "waiting" in out and "Opus" not in out, out
    st = status(box, 6)
    assert st["at_limit"] == "wait" and len(st["waiting"]) == 1


@pytest.mark.parametrize("value", ["wait", "opus"])
@pytest.mark.parametrize("missing", [True, False], ids=["missing", "logged-out"])
def test_missing_or_signed_out_wins_over_the_cached_limit(box, value, missing):
    project(box, f"Codex at limit: {value}\n")
    limit(box, time.time() + 3600)
    env = {"FAKE_LOGIN": "1"}
    if missing:
        # Even if the host has a real codex, only git is on this PATH.
        bare = box["tmp"] / "bare"
        bare.mkdir()
        (bare / "git").symlink_to(shutil.which("git"))
        env = {"PATH": str(bare)}
    code, out = build(box, **env)
    assert code == 3 and "fallback: Opus" in out
    assert ("not installed" if missing else "not signed in") in out
    assert not list(state(box).glob("astra-wait-*.json"))


def test_wait_rechecks_after_reset_without_holding_the_worktree_lock(box, monkeypatch):
    waiting(box)
    wt = str(box["wt"].resolve())
    now = 1900000000
    limit(box, now + 47)
    sleeps = []

    def sleep(seconds):
        nonlocal now

        fd = astra.lock(wt)
        assert fd is not None
        os.close(fd)
        sleeps.append(seconds)
        now += seconds

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(astra, "time", SimpleNamespace(time=time.time, sleep=sleep))
    args = SimpleNamespace(worktree=wt, wait=True, json=False, base=None)
    assert astra.cmd_status(args) == 0
    assert sleeps == [47]


def test_an_error_can_give_a_reset_without_usage_windows(box):
    waiting(box)
    reset = int(time.time()) + 86400
    script = f"""
err = {{"code": "usage_limit_reached", "resets_at": {reset}}}
print(json.dumps({{"type": "turn.failed", "error": err}}))
sys.exit(1)
"""
    assert build(box, FAKE_SCRIPT=script)[0] == 6
    assert status(box, 6)["until"] == reset


def test_a_partial_plan_waiting_for_codex_cannot_reach_the_judges(sb):
    sb.start_plan(plan="# Partial")
    folder = sb.loopdir("plan", "p1")
    brief = folder / "astra-planner-r1.md"
    brief.write_text("Finish the plan.")
    job = dict(
        worktree=str(sb.root),
        branch=sb.branch(),
        role="planner",
        prompt_file=str(brief),
    )
    astra.mark_waiting(job, {"until": time.time() + 3600})
    run = sb.run("brief")
    assert run.code == 3 and "waiting" in run.last and "Astra" in run.last, run
    assert not (folder / "plan.r1.md").exists()
    brief.unlink()  # the session cancelled that pass
    assert sb.run("brief").code == 0


def test_retry_clears_only_the_matching_wait(box):
    waiting(box)
    limit(box, time.time() + 3600)
    assert build(box)[0] == 6
    other = box["tmp"] / "other.md"
    other.write_text("Another build")
    assert run(box, "run", "--role", "builder", "--prompt-file", str(other))[0] == 6
    assert len(status(box, 6)["waiting"]) == 2
    limit(box, time.time() - 1)
    assert build(box)[0] == 0
    (remaining,) = status(box, 0)["waiting"]
    assert remaining["prompt_file"] == str(other)
    other.unlink()
    assert not status(box, 0)["waiting"]


def test_switch_on_a_nondefault_base_applies_to_both_status_and_run(box):
    main = box["main"]
    git(main, "switch", "-qc", "stable")
    (main / ".claude").mkdir()
    (main / ".claude/CLAUDE.md").write_text("Codex at limit: wait\n")
    git(main, "add", ".claude/CLAUDE.md")
    git(main, "commit", "-qm", "chore: configure Codex on stable")
    limit(box, time.time() + 3600)
    assert status(box, 3)["at_limit"] == "opus"
    for command in [
        ("status",),
        ("run", "--role", "fixer", "--prompt-file", str(box["brief"])),
    ]:
        code, out = run(box, *command, "--base", "stable")
        assert code == 6 and "Opus" not in out, out


def test_a_missing_brief_cannot_be_queued(box):
    waiting(box)
    limit(box, time.time() + 3600)
    box["brief"].unlink()
    code, out = build(box)
    assert code == 2 and "prompt file" in out, out
    assert not list(state(box).glob("astra-wait-*.json"))


def utc_text(stamp):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(stamp))


@pytest.mark.parametrize(
    "words", ["Resets at {}", "Try again at {}.", "resets {}"], ids=str
)
def test_a_reset_given_as_text_is_a_known_reset(words):
    stamp = (int(time.time()) // 60 + 2 * 1440) * 60
    message = f"You've hit your usage limit. {words.format(utc_text(stamp))}"
    event = json.dumps({"type": "error", "message": message})
    assert astra.parse_events(event)[2:] == (True, stamp)


def test_the_example_reset_text_parses():
    event = json.dumps(
        {
            "type": "turn.failed",
            "error": {"message": "Usage limit reached. Resets at 2026-12-23 13:15 UTC"},
        }
    )
    expected = calendar.timegm((2026, 12, 23, 13, 15, 0))
    assert astra.parse_events(event)[2:] == (True, expected)


def test_a_text_reset_reaches_the_wait_line(box):
    waiting(box)
    stamp = (int(time.time()) // 60 + 1440) * 60
    script = f"""
print(json.dumps({{'type': 'error',
    'message': "You've hit your usage limit. Resets at {utc_text(stamp)}"}}))
sys.exit(1)
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 6 and f"until {utc_text(stamp)}" in out, out
    assert "reset unknown" not in out
    assert status(box, 6)["until"] == stamp


def submodules(box):
    (box["wt"] / ".gitmodules").write_text('[submodule "x"]\n\tpath = x\n')


def own_astra(box):
    (box["wt"] / ".astra").mkdir()
    (box["wt"] / ".astra" / "notes.txt").write_text("mine\n")


@pytest.mark.parametrize(
    "setup, env, why",
    [
        (submodules, {}, "has submodules"),
        (own_astra, {}, ".astra/ folder"),
        (None, {"FAKE_BWRAP_BROKEN": "1"}, "cannot hide a file"),
    ],
    ids=["submodules", "own-astra", "no-bwrap"],
)
def test_wait_only_when_the_project_could_run_on_codex(box, setup, env, why):
    """A project that can never run on Codex goes to Opus, never waits."""
    waiting(box)
    limit(box, time.time() + 3600)
    if setup:
        setup(box)
    code, out = run(box, "status", **env)
    assert code == 3 and why in out and "run on Opus" in out, out
    code, out = build(box, **env)
    assert code == 3 and "fallback: Opus" in out and why in out, out
    assert not list(state(box).glob("astra-wait-*.json"))


def test_status_and_run_use_the_open_loops_base(box):
    """Without --base, the base the loop was started with decides."""
    main = box["main"]
    git(main, "switch", "-qc", "stable")
    (main / "CLAUDE.md").write_text("Codex at limit: wait\n")
    git(main, "commit", "-qam", "chore: configure Codex on stable")
    git(main, "switch", "-q", "main")
    loop = box["wt"] / "docs" / "loops" / "1-x" / "build"
    loop.mkdir(parents=True)
    st = {"outcome": "open", "branch": "feat/1-x", "base": "stable"}
    (loop / "state.json").write_text(json.dumps(st))
    limit(box, time.time() + 3600)
    assert status(box, 6)["settings"] == "Codex at limit: wait"
    assert build(box)[0] == 6
    st["outcome"] = "done"
    (loop / "state.json").write_text(json.dumps(st))
    assert status(box, 3)["at_limit"] == "opus"
