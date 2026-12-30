"""Drive the prompt and Stop as separate processes in a dirty checkout."""

import json
import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "stop-check.py"


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / ".gitconfig"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("PIPELINEKIT_STOP_CHECK", raising=False)
    monkeypatch.delenv("PIPELINEKIT_LOG", raising=False)
    subprocess.run(["git", "init", "-q"], check=True)
    Path("CLAUDE.md").write_text("Quick check: python3 check.py\n")
    Path("check.py").write_text(
        "from pathlib import Path\n"
        "with open('../runs','a') as f: print('ran', file=f)\n"
        "print('x'*5000, 'FAILED test_sum')\n"
        "raise SystemExit(Path('src').read_text() != 'good')\n"
    )
    Path("src").write_text("old")
    subprocess.run(["git", "add", "."], check=True)
    Path("src").write_text("dirty")
    return tmp_path / "runs"


def hook(event="Stop", **fields):
    data = dict(hook_event_name=event, cwd=os.getcwd(), session_id="s", **fields)
    p = subprocess.run(
        [HOOK],
        input=json.dumps(data),
        text=True,
        capture_output=True,
        check=True,
        timeout=5,
    )
    assert not p.stderr
    if event == "UserPromptSubmit":
        assert not p.stdout
    return json.loads(p.stdout) if p.stdout else {}


def test_failure_then_fix_and_same_content(project):
    assert not hook("UserPromptSubmit")
    Path("src").write_text("wrong")
    out = hook()
    assert out["decision"] == "block"
    assert "FAILED test_sum" in out["reason"] and len(out["reason"]) < 1500
    assert "fix" in out["reason"].lower()
    Path("src").write_text("good")
    assert not hook(stop_hook_active=True)
    subprocess.run(["git", "add", "src"], check=True)
    assert not hook()
    assert project.read_text().splitlines() == ["ran", "ran"]


def test_two_refusals_then_report(project):
    hook("UserPromptSubmit")
    Path("new").touch()
    assert hook()["decision"] == "block"
    second = hook(stop_hook_active=True)
    assert second["decision"] == "block" and "name" in second["reason"].lower()
    assert "FAILED test_sum" in hook(stop_hook_active=True)["systemMessage"]
    log = (project.parent / "state/events.jsonl").read_text().splitlines()
    assert [json.loads(x)["rule"] for x in log] == ["stop.quick-check"] * 2
    assert "test_sum" not in str(log)
    hook("UserPromptSubmit")
    assert not hook()
    Path("new").unlink()
    assert hook()["decision"] == "block"


def test_question_and_subagent(project):
    hook("UserPromptSubmit")
    assert not hook()
    Path("src").unlink()
    assert not hook("SubagentStop", agent_type="kit-judge")
    assert not project.exists()
    assert hook()["decision"] == "block"


def test_inert_without_line_or_disabled(project, monkeypatch):
    Path("CLAUDE.md").write_text(
        "Example Quick check: false\n~~~\nQuick check: false\n~~~"
    )
    for disabled in (False, True):
        if disabled:
            Path("CLAUDE.md").write_text("Quick check: false")
            monkeypatch.setenv("PIPELINEKIT_STOP_CHECK", "0")
        assert not hook("UserPromptSubmit")
        Path("src").write_text(str(disabled))
        assert not hook()
    assert not (project.parent / "state").exists()


def test_recursive_check(project):
    payload = json.dumps(dict(hook_event_name="Stop", cwd=os.getcwd(), session_id="s"))
    Path("check.py").write_text(
        "import subprocess\n"
        "from pathlib import Path\n"
        "Path('../runs').touch(exist_ok=False)\n"
        f"p = subprocess.run([{str(HOOK)!r}], input={payload.encode()!r}, "
        "capture_output=True, check=True)\n"
        "assert not p.stdout and not p.stderr\n"
        "print('recursive test failed')\nraise SystemExit(1)\n"
    )
    hook("UserPromptSubmit")
    Path("src").write_text("new")
    assert "recursive test failed" in hook()["reason"]


def test_cannot_start(project):
    Path("CLAUDE.md").write_text("Quick check: no-such-kit-command")
    hook("UserPromptSubmit")
    Path("src").unlink()
    assert "cannot start" in hook()["systemMessage"]


def test_timeout(project, monkeypatch, capsys):
    import runpy

    monkeypatch.syspath_prepend(str(HOOK.parent))
    run = runpy.run_path(str(HOOK))["run_check"]
    monkeypatch.setitem(run.__globals__, "TIMEOUT", 0)
    assert run("python3 -c 'while True: pass'") is None
    assert "timed out" in json.loads(capsys.readouterr().out)["systemMessage"]


def skipped(project, why):
    out = hook()
    assert set(out) == {"systemMessage"}
    message = out["systemMessage"]
    assert message.startswith("Quick check did not run") and why in message
    assert len(message.splitlines()) == 1 and len(message) < 250
    assert not project.exists()
    assert not (project.parent / "state/events.jsonl").exists()


def test_missing_baseline(project):
    skipped(project, "state")


def test_command_changed_during_turn_is_not_run(project):
    hook("UserPromptSubmit")
    Path("CLAUDE.md").write_text("Quick check: python3 check.py new")
    skipped(project, "command changed")


def test_unreadable_state(project):
    hook("UserPromptSubmit")
    (state,) = (project.parent / "state/stop-check").iterdir()
    state.write_bytes(b"\xff")
    skipped(project, "state")
    hook("UserPromptSubmit")
    assert not state.exists()


@pytest.mark.parametrize("problem", ["git", "protected", "unmerged"])
def test_failed_prompt_drops_old_snapshot(project, problem):
    hook("UserPromptSubmit")
    folder = project.parent / "state/stop-check"
    assert list(folder.iterdir())
    if problem == "git":
        Path(".git/index").write_bytes(b"broken")
    elif problem == "protected":
        Path("credentials.json").touch()
    else:
        oid = subprocess.check_output(["git", "rev-parse", ":src"]).strip()
        subprocess.run(
            ["git", "update-index", "--index-info"],
            input=b"100644 " + oid + b" 1\tconflict\n",
            check=True,
        )
    hook("UserPromptSubmit")
    assert not list(folder.iterdir())
    skipped(project, "state")


def test_git_error_at_stop(project):
    hook("UserPromptSubmit")
    Path(".git/index").write_bytes(b"broken")
    skipped(project, "git ls-files")


@pytest.mark.parametrize("invalid", [True, False])
def test_unreadable_configuration(project, invalid):
    hook("UserPromptSubmit")
    if invalid:
        Path("CLAUDE.md").write_bytes(b"Quick check: \xff")
    else:
        Path("CLAUDE.md").unlink()
        Path("CLAUDE.md").mkdir()
    hook("UserPromptSubmit")
    assert not list((project.parent / "state/stop-check").iterdir())
    skipped(project, "decode" if invalid else "regular file")


def test_submodule_uses_index_commit(project):
    def record(digit):
        subprocess.run(
            [
                "git",
                "update-index",
                "--add",
                "--cacheinfo",
                "160000",
                digit * 40,
                "lib",
            ],
            check=True,
        )

    Path("src").write_text("good")
    record("1")
    hook("UserPromptSubmit")
    assert not hook()
    record("2")
    assert not hook()
    assert project.read_text() == "ran\n"


def test_slow_git(project, monkeypatch, capsys):
    import io
    import runpy
    import sys

    hook("UserPromptSubmit")
    monkeypatch.syspath_prepend(str(HOOK.parent))
    main = runpy.run_path(str(HOOK))["main"]

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 8)

    monkeypatch.setattr(subprocess, "run", timeout)
    for event in ("Stop", "UserPromptSubmit"):
        data = json.dumps(dict(hook_event_name=event, session_id="s"))
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode())))
        main()
        out = capsys.readouterr().out
        if event == "Stop":
            assert json.loads(out) == {
                "systemMessage": "Quick check did not run. git ls-files timed out"
            }
        else:
            assert not out
    assert not list((project.parent / "state/stop-check").iterdir())
    assert not (project.parent / "state/events.jsonl").exists()


def test_safe_python_path(project, monkeypatch):
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    hook("UserPromptSubmit")
    Path("src").write_text("wrong")
    reason = hook()["reason"]
    assert "[stop.quick-check]\nNext: " in reason


def test_stop_rule_documented():
    docs = HOOK.parents[2] / "docs-source"
    hooks = (docs / "hooks.md").read_text("utf-8")
    assert "| `stop.quick-check` | `stop-check` | block |" in hooks
    assert "PIPELINEKIT_STOP_CHECK=0" in hooks
    assert "a base branch of `origin`" not in (docs / "upgrading.md").read_text("utf-8")


def test_return_to_an_earlier_passing_snapshot(project):
    Path("src").write_text("good")
    for value in ("one", "two", "one"):
        hook("UserPromptSubmit")
        Path("other").write_text(value)
        assert not hook()
    assert project.read_text().splitlines() == ["ran", "ran"]
