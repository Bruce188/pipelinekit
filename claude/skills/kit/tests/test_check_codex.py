"""Tests of the Codex section of check.py: availability, usage, roles, AGENTS.md."""

import json
import os
import subprocess
import time
from datetime import datetime

import check_codex
import pytest
from check_fixtures import check, check_py


def lines(tmp_path, monkeypatch, st, cwd=None, quick=False, remote=True):
    monkeypatch.setattr(check_codex.astra, "status", lambda *a, **k: st)
    monkeypatch.chdir(cwd or tmp_path)
    c = check_py.Check(str(tmp_path / ".claude"), quick=quick)
    c.remote = remote
    check_codex.check_codex(c)
    return [(i["level"], i["msg"]) for i in c.items if i["section"] == "codex"]


def state(kind, reason="", usage="", codex="/bin/codex"):
    return {
        "available": kind == "ok",
        "kind": kind,
        "reason": reason,
        "usage": usage,
        "codex": codex if kind != "missing" else None,
    }


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".claude"))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    (tmp_path / ".claude").mkdir()


SCOPE = (
    "Codex can read the system folders (/usr, /etc, /var, /opt) and your "
    "home's dot folders, and sends what it reads, ~/.claude/CLAUDE.md "
    "included, to OpenAI; other folders, home's dot files, ~/.claude and the "
    "never-stage secrets are hidden"
)


def test_available_names_the_roles_on_astra(tmp_path, monkeypatch):
    got = lines(
        tmp_path, monkeypatch, state("ok", usage="40% of the 7-day window used")
    )
    assert (
        "info",
        "Codex available: planner, builder and fixer run on GPT-6.3 Astra "
        "through Codex; judges stay on Claude",
    ) in got
    assert ("info", "Codex usage: 40% of the 7-day window used") in got
    assert ("info", SCOPE) in got


def test_a_setup_failure_is_named_as_info(tmp_path, monkeypatch):
    st = dict(state("ok"), setup="bwrap: no permissions")
    got = lines(tmp_path, monkeypatch, st)
    assert ("info", "the last run here fell back to Opus: bwrap: no permissions") in got
    assert all(level != "warn" or "fell back" not in m for level, m in got)


@pytest.mark.parametrize(
    "kind,reason",
    [
        ("missing", "Codex CLI not installed"),
        ("login", "Codex is not signed in (codex login)"),
    ],
)
def test_unavailable_says_why_and_stays_info(tmp_path, monkeypatch, kind, reason):
    got = lines(tmp_path, monkeypatch, state(kind, reason))
    assert got[0] == (
        "info",
        f"Codex unavailable: {reason}; planner, builder and fixer run on Opus",
    )
    assert all(level == "info" for level, _ in got)


@pytest.mark.parametrize("policy", ["wait", "opus"])
def test_limit_reports_policy_and_usage_without_inventing_work(
    tmp_path, monkeypatch, policy
):
    reason = "ChatGPT usage window used up until 2026-12-21 10:00 UTC"
    st = dict(state("limit", reason, "100% of the 7-day window used"), at_limit=policy)
    got = lines(tmp_path, monkeypatch, st)
    assert ("info", "Codex usage: 100% of the 7-day window used") in got
    assert reason in got[0][1]
    assert ("run on Opus" in got[0][1]) == (policy == "opus")
    assert ("wait for" in got[0][1]) == (policy == "wait")
    assert not any("waiting" in msg for _, msg in got)


def test_codex_lists_each_waiting_task_and_bad_setting(tmp_path, monkeypatch):
    st = dict(
        state("limit", "used up"),
        at_limit="wait",
        setting_note="unknown Codex at limit value 'typo', using wait",
        until=time.time() + 3600,
        waiting=[
            dict(
                worktree="/project",
                role="fixer",
                branch="feat/1-x",
                prompt_file="/project/fix.md",
            ),
            dict(
                worktree="/other",
                role="planner",
                branch="main",
                prompt_file="/other/plan.md",
            ),
        ],
    )
    got = lines(tmp_path, monkeypatch, st)
    messages = [msg for level, msg in got if level == "info"]
    assert st["setting_note"] in messages
    waiting = [line for line in messages if "waiting" in line]
    assert len(waiting) == 2
    for job in st["waiting"]:
        assert any(
            all(word in line for word in (*job.values(), "UTC")) for line in waiting
        )


def test_no_read_protection_keeps_the_machine_on_opus(tmp_path, monkeypatch):
    got = lines(tmp_path, monkeypatch, state("protect", "bwrap not installed"))
    assert got[0] == ("info", "this machine stays on Opus: bwrap not installed")


def test_a_stale_agents_md_is_a_warning(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    (proj / "CLAUDE.md").write_text("rules\n")
    check_codex.astra.agents_md(str(proj / "CLAUDE.md"), str(proj / "AGENTS.md"))
    assert not [
        x for x in lines(tmp_path, monkeypatch, state("ok"), proj) if x[0] == "warn"
    ]
    (proj / "CLAUDE.md").write_text("rules\nmore\n")
    warns = [
        x for x in lines(tmp_path, monkeypatch, state("ok"), proj) if x[0] == "warn"
    ]
    assert warns == [("warn", "AGENTS.md differs from CLAUDE.md in this project")]


def test_an_agents_md_whose_claude_md_is_gone_is_a_warning(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    (proj / "CLAUDE.md").write_text("rules\n")
    check_codex.astra.agents_md(str(proj / "CLAUDE.md"), str(proj / "AGENTS.md"))
    (proj / "CLAUDE.md").unlink()
    got = lines(tmp_path, monkeypatch, state("ok"), proj)
    assert (
        "warn",
        "AGENTS.md is left from a CLAUDE.md in this project that is gone",
    ) in got
    check_codex.astra.agents_md(str(proj / "CLAUDE.md"), str(proj / "AGENTS.md"))
    assert not (proj / "AGENTS.md").exists()
    (proj / "AGENTS.md").write_text("hand-written\n")  # never removed
    check_codex.astra.agents_md(str(proj / "CLAUDE.md"), str(proj / "AGENTS.md"))
    assert (proj / "AGENTS.md").read_text() == "hand-written\n"
    assert not [
        x for x in lines(tmp_path, monkeypatch, state("ok"), proj) if x[0] == "warn"
    ]


def test_no_remote_never_asks_codex(tmp_path, monkeypatch):
    """The installer's verify.sh runs check.py --no-remote: no codex login call."""

    def asked(*a, **k):
        raise AssertionError("status() ran")

    got = lines(tmp_path, monkeypatch, state("ok"), remote=False)
    monkeypatch.setattr(check_codex.astra, "status", asked)
    c = check_py.Check(str(tmp_path / ".claude"), quick=False)
    c.remote = False
    check_codex.check_codex(c)
    assert got[0] == (
        "info",
        "Codex not asked (--no-remote); /kit says if it can build",
    )


def test_the_skill_always_reports_the_codex_section():
    """A healthy report still says whether Codex is available, the roles, the
    usage and the reason it is not: the user asked /kit for them."""
    text = check_codex.__file__.rsplit("/", 1)[0] + "/SKILL.md"
    with open(text, encoding="utf-8") as f:
        doc = " ".join(f.read().split())
    assert "the `Codex` section: always" in doc
    assert (
        "always give the `Codex` section in one or two sentences: whether Codex "
        "is available (and if not, the reason it gives, such as why read "
        "protection failed), which roles run on Astra and which on Opus, and the "
        "usage line when there is one"
    ) in doc
    assert "each task waiting" in doc


def test_a_stale_global_agents_md_is_a_warning(tmp_path, monkeypatch):
    (tmp_path / ".claude" / "CLAUDE.md").write_text("user rules\n")
    codex = tmp_path / ".codex"
    codex.mkdir()
    (codex / "AGENTS.md").write_text(
        check_codex.astra.HEADER.format("0" * 64) + "\n\nold\n"
    )
    got = lines(tmp_path, monkeypatch, state("ok"))
    assert ("warn", "~/.codex/AGENTS.md differs from ~/.claude/CLAUDE.md") in got


@pytest.mark.parametrize("kind", ["ok", "login"])
def test_a_killed_runs_marker_is_a_warning(tmp_path, monkeypatch, kind):
    """Signed in or not: the session must run status before it commits."""
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    real = str(proj.resolve())
    check_codex.astra.write_json(
        check_codex.astra.marker_path(real), {"worktree": real}
    )
    warns = [
        x for x in lines(tmp_path, monkeypatch, state(kind), proj) if x[0] == "warn"
    ]
    assert warns == [
        (
            "warn",
            "a Codex run in this worktree was stopped before its git hook check; "
            "commit nothing here before it runs",
        )
    ]
    assert not [x for x in lines(tmp_path, monkeypatch, state(kind)) if x[0] == "warn"]


def test_the_quick_check_warns_of_a_killed_run_too(tmp_path, monkeypatch):
    """The session-start check is where the user sees it before committing."""
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    real = str(proj.resolve())
    check_codex.astra.write_json(
        check_codex.astra.marker_path(real), {"worktree": real}
    )
    got = lines(tmp_path, monkeypatch, state("ok"), proj, quick=True)
    assert [x[0] for x in got] == ["warn"]
    assert lines(tmp_path, monkeypatch, state("ok"), quick=True) == []


def test_status_is_asked_about_this_project(tmp_path, monkeypatch):
    """A project run sends to Opus is reported so, not as available."""
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    seen = []
    st = state("project", reason="the repository has submodules")
    monkeypatch.setattr(
        check_codex.astra, "status", lambda wt=None: seen.append(wt) or st
    )
    monkeypatch.chdir(proj)
    c = check_py.Check(str(tmp_path / ".claude"), quick=False)
    check_codex.check_codex(c)
    assert seen == [str(proj.resolve())]
    msgs = [i["msg"] for i in c.items if i["section"] == "codex"]
    assert any("Codex unavailable: the repository has submodules" in m for m in msgs)


def test_a_running_codex_run_is_not_a_warning(tmp_path, monkeypatch):
    """The marker of a run that is still going (this process) is no warning."""
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    real = str(proj.resolve())
    astra = check_codex.astra
    marker = {
        "worktree": real,
        "pid": os.getpid(),
        "started": astra.started(os.getpid()),
    }
    astra.write_json(astra.marker_path(real), marker)
    got = lines(tmp_path, monkeypatch, state("ok"), proj)
    assert not [x for x in got if x[0] == "warn"]


def test_a_missing_agents_md_is_only_noted_with_codex(tmp_path, monkeypatch):
    (tmp_path / ".claude" / "CLAUDE.md").write_text("user rules\n")
    assert lines(tmp_path, monkeypatch, state("missing")) == [
        ("info", "Codex unavailable: ; planner, builder and fixer run on Opus")
    ]
    got = lines(tmp_path, monkeypatch, state("ok"))
    assert any(
        level == "info" and "the next Astra run writes it" in msg for level, msg in got
    )


def test_the_report_has_a_codex_section(kit):
    rc, out = check(kit)
    assert rc == 0, out
    assert "\nCodex\n" in out
    assert "[warn]" not in out


def test_offline_report_includes_last_usage_and_waiting_work(tmp_path, monkeypatch):
    astra = check_codex.astra
    usage = {"primary": {"used_percent": 100, "window_minutes": 10080}}
    astra.write_json(astra.state_path("astra-usage.json"), {"rate_limits": usage})
    astra.write_json(
        astra.state_path("astra-limit.json"), {"until": time.time() + 3600}
    )
    brief = tmp_path / "brief.md"
    brief.write_text("Make the change")
    job = dict(
        worktree=str(tmp_path), role="builder", branch="x", prompt_file=str(brief)
    )
    astra.write_json(astra.wait_path(job), job)
    got = lines(tmp_path, monkeypatch, state("ok"), remote=False)
    assert ("info", "Codex usage: 100% of the 7-day window used, 0% remaining") in got
    assert any("waiting" in msg and "builder" in msg for _, msg in got)


@pytest.mark.parametrize(
    "retry, day, hour, minute, source",
    [
        ("or try again at Dec 26th, 2026 1:15 PM.", 26, 13, 15, "reported by Codex"),
        ("Try again at 12:05 PM.", 21, 12, 5, "reported by Codex"),
        ("Try again later.", 21, 16, 45, "5-hour guess"),
    ],
)
def test_codex_message_to_limit_record_and_report(
    tmp_path, monkeypatch, retry, day, hour, minute, source
):
    astra = check_codex.astra
    now = datetime(2026, 12, 21, 11, 45).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    error = {"message": f"You've hit your usage limit. {retry}"}
    event = json.dumps({"type": "turn.failed", "error": error})
    _, windows, exhausted, reset = astra.parse_events(event)
    assert exhausted
    astra.record_limit(windows, reset)
    until = datetime(2026, 12, day, hour, minute).timestamp()
    record = astra.read_json(astra.state_path("astra-limit.json"))
    assert record == {"until": until, "estimated": source == "5-hour guess"}
    got = lines(tmp_path, monkeypatch, state("ok"), remote=False)
    assert any(astra.when(until) in msg and source in msg for _, msg in got)
    monkeypatch.setattr(time, "time", lambda: until + 60)
    got = lines(tmp_path, monkeypatch, state("ok"), remote=False)
    assert any(astra.when(until) in msg and source in msg for _, msg in got)
    if source == "5-hour guess":
        assert not any("cleared" in msg for _, msg in got)


def test_last_limit_visible_offline_even_without_usage_counts(tmp_path, monkeypatch):
    astra = check_codex.astra
    until = time.time() + 86400
    astra.write_json(astra.state_path("astra-limit.json"), {"until": until})
    got = lines(tmp_path, monkeypatch, state("ok"), remote=False)
    assert (
        "info",
        f"Codex limit: usage window used up until {astra.when(until)} "
        "(reported by Codex)",
    ) in got
    assert not any("waiting" in msg for _, msg in got)


def limit_state(at_limit="opus"):
    return dict(
        state("limit", "ChatGPT usage window used up until 2026-12-23 13:15 UTC"),
        at_limit=at_limit,
        settings=f"Codex at limit: {at_limit}",
        until=time.time() + 3600,
        waiting=[],
    )


@pytest.mark.parametrize("at_limit", ["opus", "wait"])
def test_status_shows_the_setting_in_force(tmp_path, monkeypatch, at_limit):
    got = lines(tmp_path, monkeypatch, limit_state(at_limit))
    messages = [msg for _, msg in got]
    on_opus = at_limit == "opus"
    assert ("run on Opus" in messages[0]) == on_opus, messages
    assert ("wait for the reset" in messages[0]) != on_opus, messages
    assert f"Codex settings: Codex at limit: {at_limit}" in messages
    assert not any("waiting for Codex" in msg for msg in messages)
    assert not any("Claude" in msg and "usage" in msg for msg in messages)


def test_offline_report_shows_the_default_and_a_cleared_limit(tmp_path, monkeypatch):
    astra = check_codex.astra
    until = time.time() - 60
    astra.write_json(astra.state_path("astra-limit.json"), {"until": until})
    got = lines(tmp_path, monkeypatch, state("ok"), remote=False)
    assert ("info", "Codex settings: Codex at limit: opus (default)") in got
    assert (
        "info",
        f"Codex limit: last reached, cleared {astra.when(until)} (reported by Codex)",
    ) in got
    assert not any("waiting" in msg for _, msg in got)


def test_the_setting_comes_from_the_open_loops_base(tmp_path, monkeypatch):
    """Where pull requests target another branch, the loop's base decides."""
    proj = tmp_path / "proj"
    proj.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(proj), *args], check=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "T")
    git("config", "core.hooksPath", "/dev/null")
    (proj / "CLAUDE.md").write_text("# Project\n")
    git("add", "CLAUDE.md")
    git("commit", "-qm", "chore: start")
    git("switch", "-qc", "release/v1")
    (proj / "CLAUDE.md").write_text("Codex at limit: wait\n")
    git("commit", "-qam", "chore: wait for Codex")
    git("switch", "-qc", "feat/1-x")
    loop = proj / "docs" / "loops" / "1-x" / "build"
    loop.mkdir(parents=True)
    st = {"outcome": "open", "branch": "feat/1-x", "base": "release/v1"}
    (loop / "state.json").write_text(json.dumps(st))
    got = lines(tmp_path, monkeypatch, state("ok"), cwd=proj, remote=False)
    assert ("info", "Codex settings: Codex at limit: wait") in got
