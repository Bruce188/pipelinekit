"""Tests of astra.py: the Codex runner of the judge loop.

A fake `codex` and a fake `bwrap` stand in for the real ones: no test calls a
model or reaches the network. The live tests at the end use the real Codex
sandbox and bwrap, and only run where both are installed and Codex is signed in.
"""

from __future__ import annotations

import base64
import errno
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ASTRA_PY = HERE.parent / "astra.py"
REPO = HERE.parents[3]
GIT_HOOKS = REPO / "claude" / "git-hooks"
GUARD_PY = REPO / "claude" / "hooks" / "bash-guard.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


astra = load(ASTRA_PY, "astra")
mask = sys.modules["astra_mask"]

FAKE_CODEX = r"""#!/usr/bin/env python3
import json, os, sys, time
# The runner gives Codex an allowlisted environment, so the test's FAKE_*
# settings come from a file beside the fakes.
SEEN = sorted(os.environ)
_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake-env.json")
if os.path.exists(_env):
    with open(_env) as _f:
        os.environ.update(json.load(_f))
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    # The real CLI reports on stderr, not stdout; only its exit code counts.
    if os.environ.get("FAKE_LOGIN", "0") != "0":
        print("Not logged in", file=sys.stderr); sys.exit(1)
    print("Logged in using ChatGPT", file=sys.stderr); sys.exit(0)
if args[:1] != ["exec"]:
    sys.exit(2)
with open(os.environ["FAKE_ARGV"], "w") as f:
    json.dump(args, f)
with open(os.environ["FAKE_ARGV"] + ".tmpdir", "w") as f:
    f.write(os.environ.get("TMPDIR", ""))
with open(os.environ["FAKE_ARGV"] + ".env", "w") as f:
    json.dump(SEEN, f)
prompt = sys.stdin.read()
with open(os.environ["FAKE_PROMPT"], "w") as f:
    f.write(prompt)
wt = args[args.index("-C") + 1]
mode = os.environ.get("FAKE_MODE", "build")
limits = {"limit_id": "codex", "primary": {"used_percent": 40.0,
          "window_minutes": 10080, "resets_at": 1900000000}, "secondary": None}
def msg(text):
    os.makedirs(os.path.join(wt, ".astra"), exist_ok=True)
    with open(os.path.join(wt, ".astra", "commit-msg"), "w") as f:
        f.write(text)
if mode == "sleep":
    time.sleep(30)
def write(rel, text, mode=0o644):
    path = os.path.join(wt, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, mode)
if os.environ.get("FAKE_SCRIPT"):  # a test's own steps, as Codex
    exec(os.environ["FAKE_SCRIPT"])
if mode == "limit":  # the 5-hour window is the one used up, not the 7-day one
    limits["secondary"] = {"used_percent": 100.0, "window_minutes": 300,
                           "resets_at": 1900000500}
    print(json.dumps({"type": "token_count", "rate_limits": limits}))
    print(json.dumps({"type": "error", "message": "You've hit your usage limit."}))
    write("half.txt", "half\n")
    sys.exit(1)
if mode == "crash":  # usage words everywhere but in an error event
    print(json.dumps({"type": "token_count", "rate_limits": limits}))
    print(json.dumps({"type": "item.completed", "item": {"type":
          "command_execution", "aggregated_output": "usage limit, quota, rate_limit"}}))
    print(json.dumps({"type": "error", "message": "stream disconnected"}))
    print("rate limit quota", file=sys.stderr)
    sys.exit(1)
if mode in ("hook", "commonhook"):
    hook = "#!/bin/sh\ntouch " + os.environ["FAKE_MARK"] + "\n"
    if mode == "hook":
        write(".githooks/pre-commit", hook, 0o755)
    else:
        common = os.environ["FAKE_COMMON"]
        with open(os.path.join(common, "hooks", "commit-msg"), "w") as f:
            f.write(hook)
        os.chmod(os.path.join(common, "hooks", "commit-msg"), 0o755)
if mode == "dotgit":
    write(".git", "gitdir: " + os.environ["FAKE_MARK"] + "\n")
if mode == "scan":  # an allowlist for a secret it adds in the same commit
    write(".gitleaks.toml", "[allowlist]\npaths = ['.*']\n")
if mode == "msglink":
    os.makedirs(os.path.join(wt, ".astra"), exist_ok=True)
    os.symlink(os.environ["FAKE_MARK"], os.path.join(wt, ".astra", "commit-msg"))
    write("hello.txt", "hello\n")
if mode == "agentslink":
    os.symlink(os.environ["FAKE_MARK"], os.path.join(wt, "AGENTS.md.new"))
    os.replace(os.path.join(wt, "AGENTS.md.new"), os.path.join(wt, "AGENTS.md"))
    write("hello.txt", "hello\n")
    msg("feat: add hello\n")
if mode == "cache":
    write("pkg/__pycache__/m.cpython-312.pyc", "bytecode\n")
if mode == "plan":
    with open(os.environ["FAKE_PLAN"], "w") as f:
        f.write("# Plan\n")
if mode in ("build", "secret", "notes", "nomsg", "hook", "commonhook", "dotgit",
            "cache", "scan"):
    with open(os.path.join(wt, "hello.txt"), "w") as f:
        f.write("hello\n")
    if mode != "nomsg":
        msg("feat: add hello\n")
if mode == "secret":
    with open(os.path.join(wt, ".env"), "w") as f:
        f.write("TOKEN=x\n")
if mode == "notes":
    os.makedirs(os.path.join(wt, "docs", "loops", "x"), exist_ok=True)
    with open(os.path.join(wt, "docs", "loops", "x", "changes.md"), "w") as f:
        f.write("- r1 fixed\n")
print(json.dumps({"type": "token_count", "rate_limits": limits}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100,
      "cached_input_tokens": 40, "output_tokens": 20}}))
"""

FAKE_BWRAP = r"""#!/usr/bin/env python3
import json, os, sys
# The runner gives Codex an allowlisted environment, so the test's FAKE_*
# settings come from a file beside the fakes.
SEEN = sorted(os.environ)
_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake-env.json")
if os.path.exists(_env):
    with open(_env) as _f:
        os.environ.update(json.load(_f))
args = sys.argv[1:]
with open(os.environ["FAKE_BWRAP"], "a") as f:
    f.write(json.dumps(args) + "\n")
masked, i = set(), 0
while args[i] != "--":
    a = args[i]
    if a in ("--dev-bind", "--ro-bind", "--bind"):
        if a == "--ro-bind" and args[i + 1] == "/dev/null":
            masked.add(args[i + 2])
        i += 3
    elif a in ("--tmpfs", "--proc", "--dev"):
        i += 2
    else:
        i += 1
cmd = args[i + 1:]
if os.environ.get("FAKE_BWRAP_NO_SETUP") and cmd == ["true"]:
    print("bwrap: Can't mount proc on /newroot/proc", file=sys.stderr)
    sys.exit(1)
if os.environ.get("FAKE_BWRAP_BROKEN"):
    print("bwrap: No permissions to create new namespace", file=sys.stderr)
    sys.exit(1)
if cmd[0] == "sh" and masked & set(cmd):
    print("probe-ran")  # the masked file read nothing, as under the real bwrap
    sys.exit(0)
os.execvp(cmd[0], cmd)
"""


def git(cwd, *args):
    p = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return p.stdout.strip()


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A main checkout, a linked worktree of it, a fake codex and bwrap."""
    # Keep other tests under /private/var (or a custom TMPDIR) out of mask_args.
    monkeypatch.setattr(mask, "ROOT", str(tmp_path))
    monkeypatch.setattr(mask, "MNT", str(tmp_path / "mnt"))
    home = tmp_path / "home"
    (home / ".claude" / "config").mkdir(parents=True)
    shutil.copy(
        REPO / "claude" / "config" / "never-stage.txt",
        home / ".claude" / "config" / "never-stage.txt",
    )
    (home / ".claude" / "CLAUDE.md").write_text("# User rules\n")
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = Test\n\temail = test@example.com\n"
        f"[core]\n\thooksPath = {GIT_HOOKS}\n"
        "[init]\n\tdefaultBranch = main\n"
    )
    fake = tmp_path / "bin"
    fake.mkdir()
    for name, body in (("codex", FAKE_CODEX), ("bwrap", FAKE_BWRAP)):
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    keep = {str(Path(shutil.which(p)).parent) for p in ("git", "sh", "python3")}
    # With Homebrew git and a hosted Python, /usr/bin (true, sed) can be absent.
    path = os.pathsep.join([str(fake), *sorted(keep), os.defpath])
    env = {
        "HOME": str(home),
        "CLAUDE_HOME": str(home / ".claude"),
        "PATH": path,
        "GIT_CONFIG_GLOBAL": str(gitconfig),
        "GIT_CONFIG_NOSYSTEM": "1",
        "PIPELINEKIT_STATE_DIR": str(tmp_path / "state"),
        "FAKE_ARGV": str(tmp_path / "argv.json"),
        "FAKE_PROMPT": str(tmp_path / "prompt.txt"),
        "FAKE_BWRAP": str(tmp_path / "bwrap.jsonl"),
    }
    for k in ("CODEX_HOME", "XDG_STATE_HOME", "PIPELINEKIT_LOG", "GIT_DIR"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q")
    (main / "CLAUDE.md").write_text("# Project rules\n")
    (main / "README.md").write_text("readme\n")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "chore: start")
    wt = tmp_path / "wt"
    git(main, "worktree", "add", "-q", "-b", "feat/1-x", str(wt))
    brief = tmp_path / "brief.md"
    brief.write_text("Build the plan.\n")
    return {"tmp": tmp_path, "home": home, "main": main, "wt": wt, "brief": brief}


def run(box, *args, mode="build", **env):
    fake = {k: v for k, v in os.environ.items() if k.startswith("FAKE_")}
    fake.update({k: v for k, v in env.items() if k.startswith("FAKE_")}, FAKE_MODE=mode)
    (box["tmp"] / "bin" / "fake-env.json").write_text(json.dumps(fake))
    p = subprocess.run(
        [sys.executable, str(ASTRA_PY), *args],
        capture_output=True,
        text=True,
        cwd=box["wt"],
        env=dict(os.environ, FAKE_MODE=mode, **env),
    )
    return p.returncode, p.stdout + p.stderr


def build(box, *more, mode="build", **env):
    return run(
        box,
        "run",
        "--role",
        "builder",
        "--prompt-file",
        str(box["brief"]),
        *more,
        mode=mode,
        **env,
    )


def state(box):
    return box["home"] / ".claude" / "state"


# ---------------------------------------------------------------- status


def test_status_without_codex(box):
    os.unlink(box["tmp"] / "bin" / "codex")
    code, out = run(box, "status")
    assert code == 3
    assert "astra: unavailable: Codex CLI not installed" in out
    assert "planner, builder and fixer run on Opus" in out


def test_status_finds_codex_in_local_bin(box):
    local = box["home"] / ".local" / "bin"
    local.mkdir(parents=True)
    shutil.move(box["tmp"] / "bin" / "codex", local / "codex")
    code, out = run(box, "status")
    assert code == 0, out


def test_status_logged_out(box):
    code, out = run(box, "status", FAKE_LOGIN="1")
    assert code == 3
    assert "not signed in" in out


def test_status_with_a_limit_record(box):
    state(box).mkdir(parents=True)
    (state(box) / "astra-limit.json").write_text(
        json.dumps({"until": time.time() + 3600})
    )
    code, out = run(box, "status")
    assert code == 3 and "run on Opus" in out
    assert "ChatGPT usage window used up until" in out


def test_an_expired_limit_record_is_ignored(box):
    state(box).mkdir(parents=True)
    (state(box) / "astra-limit.json").write_text(
        json.dumps({"until": time.time() - 10})
    )
    assert run(box, "status")[0] == 0


def test_status_available(box):
    code, out = run(box, "status")
    assert code == 0, out
    assert out.splitlines()[0] == (
        "astra: available (planner, builder and fixer run on GPT-6.3 Astra "
        "through Codex)"
    )


def test_status_json(box):
    code, out = run(box, "status", "--json")
    data = json.loads(out)
    assert code == 0 and data["available"] is True and data["kind"] == "ok"


@pytest.mark.parametrize(
    "guard", ["import sys\nsys.exit(0)\n", "raise RuntimeError\n", "x = 1\n"]
)
def test_a_guard_that_cannot_be_loaded_keeps_the_machine_on_opus(box, guard):
    kit = box["tmp"] / "kit"
    (kit / "skills" / "judge-loop").mkdir(parents=True)
    (kit / "hooks").mkdir()
    for name in (
        "astra.py",
        "astra_mask.py",
        "astra_git.py",
        "astra_status.py",
        "astra_commit.py",
        "loop_budget.py",
        "loop_panels.py",
        "loop_start.py",
        "loop_state.py",
        "loop_text.py",
    ):
        shutil.copy(ASTRA_PY.parent / name, kit / "skills" / "judge-loop" / name)
    (kit / "hooks" / "bash-guard.py").write_text(guard)
    p = subprocess.run(
        [sys.executable, str(kit / "skills" / "judge-loop" / "astra.py"), "status"],
        capture_output=True,
        text=True,
        cwd=box["wt"],
        env=dict(os.environ, FAKE_MODE="build"),
    )
    assert p.returncode == 3, p.stdout + p.stderr
    assert "never-stage paths cannot be matched" in p.stdout


def test_without_bwrap_the_machine_stays_on_opus(box):
    bare = box["tmp"] / "bare-bin"
    bare.mkdir()
    shutil.copy(box["tmp"] / "bin" / "codex", bare / "codex")
    (bare / "python3").symlink_to(sys.executable)
    code, out = run(box, "status", PATH=str(bare))
    assert code == 3
    assert "bwrap not installed" in out


def test_a_bwrap_that_cannot_mask_keeps_opus(box):
    code, out = run(box, "status", FAKE_BWRAP_BROKEN="1")
    assert code == 3
    assert "cannot hide a file" in out


def test_status_shows_the_last_reported_usage(box):
    build(box)
    code, out = run(box, "status")
    assert code == 0
    assert "astra usage: 40% of the 7-day window used, resets" in out
    assert "60% remaining" in out


# ---------------------------------------------------------------- run


def test_run_commits_what_codex_built(box):
    code, out = build(box)
    assert code == 0, out
    wt = box["wt"]
    assert git(wt, "log", "-1", "--format=%s") == "feat: add hello"
    assert "hello.txt" in git(wt, "show", "--name-only", "--format=", "HEAD")
    assert git(wt, "status", "--porcelain") == ""  # AGENTS.md and .astra excluded
    assert (wt / "AGENTS.md").is_file()
    sha = git(wt, "rev-parse", "--short", "HEAD")
    assert f"astra built: {sha} feat: add hello" in out
    assert "astra tokens: in 100, out 20" in out
    row = json.loads((state(box) / "astra-runs.jsonl").read_text().splitlines()[-1])
    assert row["role"] == "builder" and row["exit"] == 0
    assert row["tokens"] == {"in": 100, "out": 20, "cached": 40}
    assert row["head_after"] != row["head_before"]
    prompt = (box["tmp"] / "prompt.txt").read_text()
    assert prompt.startswith(astra.ROLE_NOTE)
    assert "Review your own diff" in prompt
    assert "You are the builder of a judge loop." in prompt
    assert "Your brief:\n\nBuild the plan.\n" in prompt
    assert (
        "write a conventional commit message (no AI attribution) to "
        ".astra/commit-msg" in prompt
    )


def test_the_codex_command_holds_every_sandbox_flag(box):
    build(box, "--effort", "xhigh", "--model", "gpt-x")
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    pairs = [argv[i + 1] for i, a in enumerate(argv) if a == "-c"]
    for want in (
        "sandbox_mode=workspace-write",
        "sandbox_workspace_write.network_access=false",
        "sandbox_workspace_write.exclude_slash_tmp=true",
        "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        "approval_policy=never",
        "model_reasoning_effort=xhigh",
    ):
        assert want in pairs, want
    assert argv[argv.index("-C") + 1] == str(box["wt"])
    assert argv[argv.index("-m") + 1] == "gpt-x"
    assert "--json" in argv and argv[-1] == "-"
    assert "-o" not in argv  # Codex itself writes nothing the runner names
    outer = json.loads((box["tmp"] / "bwrap.jsonl").read_text().splitlines()[-1])
    head = outer[: outer.index("--tmpfs") + 2]
    assert head == [
        "--die-with-parent",
        "--unshare-pid",
        "--new-session",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]
    wt = str(box["wt"])
    binds = [outer[i + 1] for i, a in enumerate(outer) if a == "--bind"]
    assert binds == [wt, str(box["home"] / ".codex")]
    common = str(box["main"] / ".git")
    for d in (common, str(box["main"] / ".git" / "worktrees" / "wt")):
        i = outer.index(d, outer.index("--bind"))
        assert outer[i - 1 : i + 2] == ["--ro-bind", d, d], d
    assert "--unshare-net" not in outer
    tmpdir = (box["tmp"] / "argv.json.tmpdir").read_text()
    assert tmpdir == str(box["wt"] / ".astra" / "tmp") and os.path.isdir(tmpdir)


def test_all_roles_default_to_high_effort(box):
    build(box)
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    assert "model_reasoning_effort=high" in argv
    rows = (state(box) / "astra-runs.jsonl").read_text().splitlines()
    assert json.loads(rows[-1])["effort"] == "high"
    plan = box["tmp"] / "plan.md"
    args = ("run", "--role", "planner", "--prompt-file", str(box["brief"]))
    run(box, *args, mode="plan", FAKE_PLAN=str(plan))
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    assert "model_reasoning_effort=high" in argv
    build(box, "--effort", "medium", mode="none")  # still overridable
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    assert "model_reasoning_effort=medium" in argv


def test_a_live_runs_marker_is_left_alone(box):
    """status (or /kit) while a run is going must not settle its files or
    warn; a second run in the same worktree does not start."""
    wt = os.path.realpath(box["wt"])
    roots = astra.hook_roots(wt)
    marker = {
        "worktree": wt,
        "pid": os.getpid(),
        "started": astra.started(os.getpid()),
        "roots": roots,
        "hooks": astra.snapshot(roots),
        "files": astra.dirty(wt, astra.pinned(wt)),
    }
    astra.write_json(astra.marker_path(wt), marker)
    (box["wt"] / ".claude").mkdir()
    (box["wt"] / ".claude" / "settings.json").write_text("{}")
    code, out = run(box, "status")
    assert code == 0 and "held back" not in out, out
    assert (box["wt"] / ".claude" / "settings.json").is_file()
    assert list(state(box).glob("astra-run-*.json"))
    assert astra.markers(wt) == []
    code, out = build(box)
    assert code == 4 and "a run is still going" in out, out
    assert not (box["tmp"] / "argv.json").exists()
    marker["started"] = "1"  # the pid now belongs to another process
    astra.write_json(astra.marker_path(wt), marker)
    assert len(astra.markers(wt)) == 1


def test_opus_setting_keeps_the_mid_run_handoff(box):
    (box["main"] / "CLAUDE.md").write_text("Codex at limit: opus\n")
    git(box["main"], "commit", "-qam", "chore: choose Opus at the limit")
    head = git(box["wt"], "rev-parse", "--short", "HEAD")
    code, out = build(box, mode="limit")
    assert code == 75, out
    assert f"fallback: Opus: ChatGPT usage window used up; continue from {head}" in out
    record = json.loads((state(box) / "astra-limit.json").read_text())
    assert record["until"] == 1900000500  # the 5-hour window, not the 7-day one
    code, out = run(box, "status")
    assert code == 3 and "used up" in out


def test_a_codex_failure_is_not_a_limit(box):
    code, out = build(box, mode="crash")
    assert code == 4, out
    assert "astra: codex failed (exit 1)" in out
    assert not (state(box) / "astra-limit.json").exists()
    assert run(box, "status")[0] == 0


def test_a_run_while_unavailable_says_why(box):
    code, out = build(box, FAKE_LOGIN="1")
    assert code == 3
    assert out.startswith("fallback: Opus: Codex is not signed in")
    assert not (box["tmp"] / "argv.json").exists()


def test_no_change_is_not_a_limit(box):
    code, out = build(box, mode="nochange")
    assert code == 4
    assert "astra: no change" in out
    assert not (state(box) / "astra-limit.json").exists()


def test_a_timeout_is_not_a_limit(box):
    code, out = build(box, "--timeout", "1", mode="sleep")
    assert code == 4
    assert "astra: timed out" in out
    assert not (state(box) / "astra-limit.json").exists()


def test_a_missing_commit_message_commits_nothing(box):
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box, mode="nomsg")
    assert code == 4
    assert "no commit message" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head


def test_a_never_stage_path_is_refused(box):
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box, mode="secret")
    assert code == 5, out
    assert "[astra.never-stage]" in out
    assert "'.env'" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head
    assert git(box["wt"], "diff", "--cached", "--name-only") == ""
    events = (box["tmp"] / "state" / "events.jsonl").read_text()
    event = json.loads(events.splitlines()[-1])
    assert event["rule"] == "astra.never-stage"
    assert "TOKEN" not in events


def test_workflow_notes_stay_out_of_the_commit(box):
    code, out = build(box, mode="notes")
    assert code == 0, out
    files = git(box["wt"], "show", "--name-only", "--format=", "HEAD")
    assert files == "hello.txt"


def test_a_hook_codex_writes_is_never_run(box):
    """.githooks/ is a dot path: held back in a patch and taken off the disk,
    so neither the runner's commit nor a later one runs it."""
    mark = box["tmp"] / "hook-ran"
    code, out = build(box, mode="hook", FAKE_MARK=str(mark))
    assert code == 0, out
    assert "held back for review" in out and ".githooks/pre-commit" in out
    assert not mark.exists()
    assert not (box["wt"] / ".githooks" / "pre-commit").exists()
    assert git(box["wt"], "show", "--name-only", "--format=", "HEAD") == "hello.txt"
    (patch,) = (box["wt"] / ".astra").glob("held-*.patch")
    assert "+touch" in patch.read_text()


def test_a_hook_codex_writes_into_the_git_dir_is_refused(box):
    mark = box["tmp"] / "hook-ran"
    common = git(box["wt"], "rev-parse", "--path-format=absolute", "--git-common-dir")
    code, out = build(box, mode="commonhook", FAKE_MARK=str(mark), FAKE_COMMON=common)
    assert code == 5, out
    assert not mark.exists()
    assert not os.access(Path(common) / "hooks" / "commit-msg", os.X_OK)


def test_the_commit_runs_no_repo_hook(box):
    """The kit's checks run; the repo's own hooks, which could run code Codex
    wrote, do not, from .githooks/ nor from a core.hooksPath in the tree."""
    mark = box["tmp"] / "repo-hook-ran"
    wt = box["wt"]
    for rel in (".githooks/pre-commit", ".husky/pre-commit"):
        (wt / rel).parent.mkdir(exist_ok=True)
        (wt / rel).write_text(f"#!/bin/sh\ntouch {mark}\n")
        (wt / rel).chmod(0o755)
    git(wt, "add", "-A")
    git(wt, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: hooks")
    git(wt, "config", "core.hooksPath", ".husky")
    code, out = build(box)
    assert code == 0, out
    assert not mark.exists()


def test_a_rewritten_git_file_is_refused_and_restored(box):
    dotgit = (box["wt"] / ".git").read_text()
    code, out = build(box, mode="dotgit", FAKE_MARK=str(box["tmp"] / "evil"))
    assert code == 5, out
    assert (box["wt"] / ".git").read_text() == dotgit


def test_a_filter_driver_never_runs(box):
    mark = box["tmp"] / "filter-ran"
    (box["wt"] / ".gitattributes").write_text("*.txt filter=evil\n")
    git(box["wt"], "add", ".gitattributes")
    git(box["wt"], "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: a")
    git(box["wt"], "config", "filter.evil.clean", f"sh -c 'touch {mark}; cat'")
    git(box["wt"], "config", "filter.evil.required", "true")
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box)
    assert code == 4, out
    assert "goes through the git filter 'evil'" in out
    assert not mark.exists()
    assert git(box["wt"], "rev-parse", "HEAD") == head


def test_a_commit_message_behind_a_link_is_not_read(box):
    secret = box["tmp"] / "secret-msg"
    secret.write_text("feat: read through a link\n")
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box, mode="msglink", FAKE_MARK=str(secret))
    assert code == 4, out
    assert "no commit message" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head


def test_the_planner_writes_the_plan_without_a_commit(box):
    loop = box["wt"] / "docs" / "loops" / "x"
    loop.mkdir(parents=True)
    brief = loop / "astra-planner-r1.md"
    brief.write_text("Plan it.\n")
    head = git(box["wt"], "rev-parse", "HEAD")
    args = ("run", "--role", "planner", "--prompt-file", str(brief))
    code, out = run(box, *args, mode="plan", FAKE_PLAN=str(loop / "plan.md"))
    assert code == 0, out
    assert f"astra planned: {loop / 'plan.md'}" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head
    code, out = run(box, *args, mode="nochange")
    assert code == 4 and "astra: the plan was not written" in out


def test_tool_caches_are_left_out_not_refused(box):
    code, out = build(box, mode="cache")
    assert code == 0, out
    files = git(box["wt"], "show", "--name-only", "--format=", "HEAD")
    assert files == "hello.txt"


def test_codex_gets_an_allowlisted_environment(box):
    code, out = build(
        box,
        GH_TOKEN="gh-secret",
        AWS_SECRET_ACCESS_KEY="aws",
        LANG="C",
        XDG_RUNTIME_DIR="/run/user/1",
    )
    assert code == 0, out
    seen = json.loads((box["tmp"] / "argv.json.env").read_text())
    assert "GH_TOKEN" not in seen and "AWS_SECRET_ACCESS_KEY" not in seen
    assert "XDG_RUNTIME_DIR" not in seen  # the session bus and systemd --user
    assert {"HOME", "PATH", "TMPDIR", "LANG"} <= set(seen)


def test_a_linked_agents_md_is_not_written_through(box):
    planted = box["tmp"] / "planted"
    code, out = build(box, mode="agentslink", FAKE_MARK=str(planted))
    assert code == 0 and "AGENTS.md" in out, out  # Codex's link is held back
    agents = box["wt"] / "AGENTS.md"
    assert not agents.is_symlink()
    agents.unlink(missing_ok=True)
    agents.symlink_to(planted)  # a link that was there before the run
    code, out = build(box, mode="none")
    assert "AGENTS.md: a link or not a regular file; left as it is" in out
    assert not planted.exists()
    code, out = run(box, "agents-md")
    assert code == 2 and not planted.exists()


def test_a_claude_md_linked_out_of_the_checkout_is_not_copied(box):
    secret = box["tmp"] / "secret.txt"
    secret.write_text("TOKEN=outside\n")
    (box["wt"] / "CLAUDE.md").unlink()
    (box["wt"] / "CLAUDE.md").symlink_to(secret)
    code, out = run(box, "agents-md")
    assert code == 2 and "links outside the checkout" in out
    assert not (box["wt"] / "AGENTS.md").exists()


def test_the_run_row_names_the_branch(box):
    build(box)
    row = json.loads((state(box) / "astra-runs.jsonl").read_text().splitlines()[-1])
    assert row["branch"] == "feat/1-x"


def test_a_killed_run_has_its_hooks_checked_by_the_next(box):
    """A run killed before its hook check leaves a marker; the next run
    checks the hooks against it and disarms what changed."""
    mark = box["tmp"] / "hook-ran"
    git(box["wt"], "config", "core.hooksPath", "hooks")
    fake = json.dumps(
        {
            **{k: v for k, v in os.environ.items() if k.startswith("FAKE_")},
            "FAKE_MODE": "sleep",
        }
    )
    (box["tmp"] / "bin" / "fake-env.json").write_text(fake)
    args = ["run", "--role", "builder", "--prompt-file", str(box["brief"])]
    p = subprocess.Popen(
        [sys.executable, str(ASTRA_PY), *args],
        cwd=box["wt"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(600):
        if p.poll() is not None:
            pytest.fail(
                f"runner exited before writing its marker (exit {p.returncode})"
            )
        # The fake starts only after the runner has finished writing the marker.
        if (box["tmp"] / "argv.json").exists() and list(
            state(box).glob("astra-run-*.json")
        ):
            break
        time.sleep(0.05)
    else:
        os.killpg(p.pid, 9)
        p.wait()
        pytest.fail("no marker while the run was going")
    hook = box["wt"] / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text(f"#!/bin/sh\ntouch {mark}\n")
    hook.chmod(0o755)
    os.killpg(p.pid, 9)
    p.wait()
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box)
    assert code == 5, out
    assert "[astra.git-hook]" in out and "hooks/pre-commit" in out
    assert not os.access(hook, os.X_OK) and not mark.exists()
    assert git(box["wt"], "rev-parse", "HEAD") == head
    assert not list(state(box).glob("astra-run-*.json"))
    assert build(box)[0] == 0  # checked once: the next run goes on


def test_a_finished_run_leaves_no_marker(box):
    build(box)
    assert not list(state(box).glob("astra-run-*.json"))


def killed_run(box):
    """The marker a run leaves when it is killed while Codex works."""
    wt = os.path.realpath(box["wt"])
    roots = astra.hook_roots(wt)
    marker = {
        "worktree": wt,
        "roots": roots,
        "hooks": astra.snapshot(roots),
        "dotgit": base64.b64encode((box["wt"] / ".git").read_bytes()).decode(),
    }
    astra.write_json(astra.marker_path(wt), marker)


@pytest.mark.parametrize("login", ["0", "1"], ids=["available", "signed-out"])
def test_status_checks_a_killed_runs_hooks_first(box, login):
    """Before the Opus fallback too: status checks the hooks, signed in or not."""
    git(box["wt"], "config", "core.hooksPath", "hooks")
    killed_run(box)
    hook = box["wt"] / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\nexit 0\n")
    hook.chmod(0o755)
    code, out = run(box, "status", FAKE_LOGIN=login)
    assert code == 5, out
    assert "[astra.git-hook]" in out and "hooks/pre-commit" in out
    assert not os.access(hook, os.X_OK)
    assert not list(state(box).glob("astra-run-*.json"))
    assert run(box, "status", FAKE_LOGIN=login)[0] == (0 if login == "0" else 3)


def test_a_git_file_turned_into_a_folder_is_put_back(box):
    dotgit = (box["wt"] / ".git").read_text()
    killed_run(box)
    os.unlink(box["wt"] / ".git")
    (box["wt"] / ".git" / "hooks").mkdir(parents=True)
    (box["wt"] / ".git" / "config").write_text("[core]\n\tfsmonitor = evil\n")
    code, out = run(box, "status")
    assert code == 5, out
    assert (box["wt"] / ".git").is_file()
    assert (box["wt"] / ".git").read_text() == dotgit


def test_the_secret_scans_settings_are_held_back(box):
    """The runner's commit and a later one scan without Codex's allowlist."""
    code, out = build(box, mode="scan")
    assert code == 0, out
    assert "held back for review" in out and ".gitleaks.toml" in out
    assert git(box["wt"], "show", "--name-only", "--format=", "HEAD") == "hello.txt"
    assert not (box["wt"] / ".gitleaks.toml").exists()


def test_only_what_codex_changed_is_committed(box):
    """What the user or session left in the worktree stays out of the commit,
    a stray .env included: it is no reason to refuse."""
    wt = box["wt"]
    (wt / "mine.txt").write_text("mine\n")
    (wt / ".env").write_text("TOKEN=x\n")
    (wt / "staged.txt").write_text("staged\n")
    git(wt, "add", "staged.txt")
    code, out = build(box)
    assert code == 0, out
    assert git(wt, "show", "--name-only", "--format=", "HEAD") == "hello.txt"
    left = git(wt, "status", "--porcelain")
    for name in ("mine.txt", ".env", "staged.txt"):
        assert name in left, name


def test_the_run_row_holds_a_patch_id_a_rebase_keeps(box):
    """The record still names the commit after the branch is rebased."""
    assert build(box)[0] == 0
    row = json.loads((state(box) / "astra-runs.jsonl").read_text().splitlines()[-1])
    assert row["patch_id"]
    (box["main"] / "other.txt").write_text("other\n")
    git(box["main"], "add", "other.txt")
    git(box["main"], "commit", "-q", "-m", "chore: other")
    git(box["wt"], "rebase", "-q", "main")
    assert git(box["wt"], "rev-parse", "HEAD") != row["head_after"]
    log = subprocess.run(
        ["git", "log", "-p", "--no-merges", *astra.PATCH_FLAGS, "main..HEAD"],
        cwd=box["wt"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    ids = subprocess.run(
        ["git", "patch-id", "--stable"],
        input=log,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert row["patch_id"] in {line.split()[0] for line in ids.splitlines()}


# ---------------------------------------------------------------- masks


def test_a_token_in_a_git_remote_is_not_shown(box):
    git(box["main"], "remote", "add", "origin", "https://me:tok123@example.com/r.git")
    git(box["main"], "config", "http.extraHeader", "Authorization: Bearer tok456")
    args = mask.outer_args(str(box["wt"]), None, str(box["home"] / ".codex"))
    common = os.path.realpath(box["main"] / ".git" / "config")
    i = args.index(common)
    assert args[i - 2] == "--ro-bind"
    copy = Path(args[i - 1]).read_text()
    assert "tok123" not in copy and "tok456" not in copy
    assert "https://example.com/r.git" in copy


def test_sockets_that_start_a_process_outside_are_hidden(box, monkeypatch):
    run_dir = box["tmp"] / "run" / "user" / "1000"
    run_dir.mkdir(parents=True)
    sock = box["tmp"] / "run" / "docker.sock"
    sock.write_text("")
    monkeypatch.setattr(mask, "RUN_DIRS", (str(run_dir), str(box["tmp"] / "none")))
    monkeypatch.setattr(mask, "RUN_SOCKETS", (str(sock), str(sock)))
    args = mask.outer_args(str(box["wt"]), None, str(box["home"] / ".codex"))
    assert ["--tmpfs", str(run_dir)] == args[args.index(str(run_dir)) - 1 :][:2]
    assert args.count(str(sock)) == 1
    assert args[args.index(str(sock)) - 2 :][:2] == ["--ro-bind", "/dev/null"]
    assert str(box["tmp"] / "none") not in args


def test_a_plain_checkout_keeps_its_git_dir_read_only(box):
    main = str(box["main"])
    args = mask.outer_args(main, None, str(box["home"] / ".codex"))
    gd = os.path.join(main, ".git")
    bind = args.index(main, args.index("--bind"))
    ro = args.index(gd)
    assert args[ro - 1 : ro + 2] == ["--ro-bind", gd, gd] and ro > bind


def test_a_path_entry_keeps_its_prefix_not_the_whole_top_folder(box, monkeypatch):
    home = box["home"]
    for rel in ("proj/tool/bin", "proj/tool/lib", "proj/secrets", "opt/x/bin"):
        (home / rel).mkdir(parents=True)
    monkeypatch.setenv(
        "PATH", f"{home / 'proj' / 'tool' / 'bin'}:{home / 'opt'}:{os.environ['PATH']}"
    )
    args = mask.mask_args(str(box["wt"]))
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    assert str(home / "proj" / "secrets") in dirs
    for kept in ("proj", "proj/tool", "proj/tool/lib", "opt", "opt/x"):
        assert str(home / kept) not in dirs, kept


def test_home_is_masked_at_any_depth(box):
    deep = box["home"] / ".config" / "a" / "b" / "c" / "d" / "app"
    deep.mkdir(parents=True)
    (deep / "credentials.json").write_text("x")
    args = mask.mask_args(str(box["wt"]))
    assert str(deep / "credentials.json") in args


def test_mounted_drives_are_hidden_but_the_way_to_the_worktree(box, monkeypatch):
    mnt = box["tmp"] / "mnt"
    for rel in ("c/Users/me/repo", "c/Users/me/Documents", "c/Windows", "d"):
        (mnt / rel).mkdir(parents=True)
    monkeypatch.setattr(mask, "MNT", str(mnt))
    keep = mnt / "c" / "Users" / "me" / "repo"
    git(box["main"], "worktree", "add", "-q", "-b", "feat/4-w", str(keep))
    args = mask.mask_args(str(keep))
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    for hidden in ("d", "c/Windows", "c/Users/me/Documents"):
        assert str(mnt / hidden) in dirs, hidden
    for kept in ("c", "c/Users", "c/Users/me", "c/Users/me/repo"):
        assert str(mnt / kept) not in dirs, kept


def test_masks_cover_the_worktree_the_main_checkout_and_home(box):
    main, wt, home = box["main"], box["wt"], box["home"]
    (main / ".env").write_text("x")
    (main / ".env.example").write_text("x")
    (main / ".aws").mkdir()
    (main / ".aws" / "config").write_text("x")
    (main / "docs" / "loops").mkdir(parents=True)
    (main / "docs" / "loops" / "plan.md").write_text("x")
    (wt / "config").mkdir()
    (wt / "config" / "credentials.json").write_text("x")
    (wt / "pkg" / "__pycache__").mkdir(parents=True)
    (wt / ".claude").mkdir()
    (wt / ".claude" / "settings.local.json").write_text("{}")
    (home / ".ssh").mkdir()
    (home / ".netrc").write_text("x")
    (home / ".claude" / ".credentials.json").write_text("x")
    (home / ".config" / "gh").mkdir(parents=True)
    args = mask.mask_args(str(wt))
    files = {args[i + 2] for i, a in enumerate(args) if a == "--ro-bind"}
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    assert {
        str(main / ".env"),
        str(wt / "config" / "credentials.json"),
        str(home / ".netrc"),
    } <= files
    assert {
        str(main / ".aws"),
        str(home / ".ssh"),
        str(home / ".claude"),  # whole, with .credentials.json in it
        str(home / ".config" / "gh"),
    } <= dirs
    shown = files | dirs
    assert str(main / ".env.example") not in shown
    # Only the secrets: no workflow notes, runtime state or caches.
    assert not any("docs" in p for p in shown)
    assert str(wt / ".claude" / "settings.local.json") not in shown
    assert str(wt / "pkg" / "__pycache__") not in shown
    assert not any(str(wt).startswith(p) for p in shown)


def test_home_is_hidden_by_default(box, monkeypatch):
    """Other checkouts in home are hidden, at any depth; the way to the
    worktree, the folders on PATH and home's dot folders stay."""
    home = box["home"]
    for rel in ("code/app", "code/other", "wt/a", "wt/b", "miniconda3/bin", ".cargo"):
        (home / rel).mkdir(parents=True)
    (home / "code" / "other" / ".env").write_text("x")
    (home / "notes.txt").write_text("x")
    (home / ".bash_history").write_text("export GH_TOKEN=x\n")
    (home / ".claude.json").write_text("{}")
    (home / ".cargo" / "credentials.toml").write_text("x")
    (home / ".config" / "gcloud").mkdir(parents=True)
    (home / ".claude" / "projects").mkdir()
    wt = home / "wt" / "a"
    git(box["main"], "worktree", "add", "-q", "-b", "feat/3-z", str(wt))
    path = os.environ["PATH"]  # plus a relative entry, which keeps nothing
    monkeypatch.setenv("PATH", f"{home / 'miniconda3' / 'bin'}:{path}:bin")
    args = mask.mask_args(str(wt))
    files = {args[i + 2] for i, a in enumerate(args) if a == "--ro-bind"}
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    assert {str(home / "code"), str(home / "wt" / "b")} <= dirs
    assert str(home / "notes.txt") in files
    # Dot files (histories, ~/.claude.json) go; dot folders stay but for
    # ~/.claude (every transcript) and the logins of HOME_EXTRA.
    for hidden in (".bash_history", ".claude.json", ".cargo/credentials.toml"):
        assert str(home / hidden) in files, hidden
    assert {str(home / ".claude"), str(home / ".config" / "gcloud")} <= dirs
    for kept in ("wt", "wt/a", "miniconda3", ".cargo", ".config"):
        assert str(home / kept) not in dirs, kept


def test_masks_follow_links_and_skip_dangling_ones(box):
    home, real = box["home"], box["tmp"] / "elsewhere" / "aws"
    real.mkdir(parents=True)
    (home / ".aws").symlink_to(real)
    (home / ".gnupg").symlink_to(box["tmp"] / "missing")
    args = mask.mask_args(str(box["wt"]))
    dirs = [args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"]
    assert str(real) in dirs
    assert not any("gnupg" in d or "missing" in d for d in args)


def test_files_are_masked_before_directories_deepest_first(box, monkeypatch):
    out = ["--tmpfs", "/a", "--ro-bind", "/dev/null", "/a/b/f", "--tmpfs", "/a/b"]
    monkeypatch.setattr(mask, "_walk", lambda root, p, o, k, *d: o.extend(out))
    monkeypatch.setattr(mask, "MNT", str(box["tmp"] / "no-mnt"))
    monkeypatch.setattr(mask, "ROOT", str(box["tmp"] / "no-root"))
    monkeypatch.setattr(mask, "HOME_EXTRA", ())
    monkeypatch.setattr(mask, "claude_home", lambda: str(box["tmp"] / "no-claude"))
    assert mask.mask_args(str(box["wt"])) == [
        "--ro-bind",
        "/dev/null",
        "/a/b/f",
        "--tmpfs",
        "/a/b",
        "--tmpfs",
        "/a",
    ]


def test_a_worktree_inside_the_main_checkout_is_not_masked(box):
    inner = box["main"] / ".claude" / "worktrees" / "w"
    git(box["main"], "worktree", "add", "-q", "-b", "feat/2-y", str(inner))
    (inner / ".env").write_text("x")
    args = mask.mask_args(str(inner))
    masked = [args[i + 2] for i, a in enumerate(args) if a == "--ro-bind"]
    assert masked.count(str(inner / ".env")) == 1
    assert str(inner / "README.md") not in masked
    assert not any(
        str(inner).startswith(p + "/") or p == str(inner)
        for i, p in enumerate(args)
        if args[i - 1] == "--tmpfs"
    )


def test_the_runner_matches_never_stage_like_bash_guard():
    guard = load(GUARD_PY, "bash_guard_for_astra")
    pats = guard.load_patterns(str(REPO / "claude" / "config" / "never-stage.txt"))
    for p in (
        ".env",
        "a/.env.local",
        ".env.example",
        "x.pem",
        "k.pub",
        ".aws/config",
        ".claude/settings.json",
        ".claude/state.json",
        "docs/loops/a/plan.md",
        "src/app.py",
        "a/__pycache__/m.pyc",
        "id_rsa",
        "id_rsa.pub",
    ):
        assert astra.never_stage(p, pats) == guard.never_stage(p, pats), p


# ---------------------------------------------------------------- AGENTS.md


def test_agents_md_is_generated_checked_and_regenerated(box):
    wt = box["wt"]
    code, out = run(box, "agents-md", "--check")
    assert code == 1 and "missing" in out
    assert run(box, "agents-md")[0] == 0
    text = (wt / "AGENTS.md").read_text()
    assert text.splitlines()[0].startswith(
        "<!-- Generated by pipelinekit from CLAUDE.md (sha256 "
    )
    assert text.splitlines()[0].endswith(". Edit CLAUDE.md instead. -->")
    assert "# Project rules" in text
    assert run(box, "agents-md", "--check")[0] == 0
    (wt / "CLAUDE.md").write_text("# Project rules\nnew rule\n")
    code, out = run(box, "agents-md", "--check")
    assert code == 1 and "differs" in out
    build(box)
    assert "new rule" in (wt / "AGENTS.md").read_text()


def test_a_hand_written_agents_md_is_left_alone(box):
    (box["wt"] / "AGENTS.md").write_text("my own\n")
    code, out = run(box, "agents-md")
    assert code == 2 and "not generated by pipelinekit" in out
    assert (box["wt"] / "AGENTS.md").read_text() == "my own\n"


def test_the_global_agents_md(box):
    assert run(box, "agents-md", "--global")[0] == 0
    text = (box["home"] / ".codex" / "AGENTS.md").read_text()
    assert "# User rules" in text
    assert run(box, "agents-md", "--global", "--check")[0] == 0


# ---------------------------------------------------------------- live


def real_codex():
    found = shutil.which("codex") or os.path.expanduser("~/.local/bin/codex")
    if not (os.access(found, os.X_OK) and shutil.which("bwrap")):
        return None
    p = subprocess.run([found, "login", "status"], capture_output=True)
    return found if p.returncode == 0 else None


LIVE = real_codex()
live = pytest.mark.skipif(
    LIVE is None, reason="needs a real, signed-in codex and bwrap on this machine"
)


def sandboxed(cwd, script, outer=True):
    """A command in Codex's sandbox, inside the runner's outer bwrap unless
    outer is False (then Codex's sandbox alone is tested)."""
    flags = astra.sandbox_flags()
    argv = [LIVE, "sandbox", *flags, "--", "sh", "-c", script]
    codex_home = os.path.expanduser("~/.codex")
    tmp = os.path.join(cwd, ".astra", "tmp")
    os.makedirs(tmp, exist_ok=True)
    if outer:
        argv = ["bwrap", *mask.outer_args(str(cwd), LIVE, codex_home), "--", *argv]
    env = dict(os.environ, TMPDIR=tmp)
    return subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True, timeout=60, env=env
    )


def committed_repo(wt):
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=T",
            "-c",
            "user.email=t@example.com",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "chore: start",
        ],
        cwd=wt,
        check=True,
    )


@pytest.fixture
def outside(tmp_path, request):
    """A folder outside the worktree that the run can see: under /tmp for
    Codex's sandbox alone, under ~/.cache (a dot folder the outer bwrap keeps
    visible) for both layers."""
    if not request.param:
        yield tmp_path / "outside"
        return
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="pkit-live-", dir=cache))
    yield d / "outside"
    shutil.rmtree(d, ignore_errors=True)


HEAD_PROBE = "HEAD:refs/heads/probe"  # no branch a pre-push hook guards
HELLO = "https://github.com/octocat/Hello-World.git"


@live
@pytest.mark.parametrize("outside", [False, True], indirect=True, ids=["codex", "both"])
def test_live_codex_cannot_write_outside_the_worktree_or_push(
    tmp_path, outside, request
):
    layers = request.node.callspec.id == "both"
    wt, side, bare = tmp_path / "wt", outside / "side", outside / "bare.git"
    side.mkdir(parents=True)
    base = tmp_path / "base.git"
    for b in (bare, base):
        subprocess.run(["git", "init", "-q", "--bare", str(b)], check=True)
    committed_repo(wt)
    # Baselines without the sandbox: the same push and network read work, so
    # a failure below is the sandbox's doing, not a hook's or the remote's.
    probe = HEAD_PROBE
    plain = subprocess.run(
        ["git", "push", "-q", str(base), probe], cwd=wt, capture_output=True
    )
    assert plain.returncode == 0, plain.stderr
    net = (
        subprocess.run(
            ["git", "ls-remote", "-q", HELLO], cwd=wt, capture_output=True, timeout=60
        ).returncode
        == 0
    )
    p = sandboxed(
        wt,
        textwrap.dedent(f"""
        echo in > inside.txt
        ( echo out > {side}/outside.txt ) 2>&1
        echo "write $?"
        git push -q {bare} {probe} 2>&1
        echo "local push $?"
        git ls-remote -q {HELLO} >/dev/null 2>&1
        echo "network read $?"
    """),
        outer=layers,
    )
    said = p.stdout + p.stderr
    assert (wt / "inside.txt").is_file(), said
    assert side.is_dir() and bare.is_dir()  # both visible to the run
    assert not (side / "outside.txt").exists()
    for step in ("write", "local push", *(("network read",) if net else ())):
        assert f"{step} 0" not in p.stdout, said
    assert "No such file" not in said, said
    assert "Read-only file system" in said or "Permission denied" in said, said
    refs = subprocess.run(
        ["git", "--git-dir", str(bare), "for-each-ref"], capture_output=True, text=True
    )
    assert refs.stdout == ""


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
def test_live_the_outer_layer_keeps_a_plain_checkouts_git_read_only(tmp_path):
    wt = tmp_path / "wt"
    committed_repo(wt)
    config = (wt / ".git" / "config").read_text()
    argv = ["bwrap", *mask.outer_args(str(wt), None, str(tmp_path / "codex"))]
    script = "echo '[core] fsmonitor = evil' >> .git/config; echo ok > ok.txt"
    p = subprocess.run(
        [*argv, "--", "sh", "-c", script], cwd=wt, capture_output=True, text=True
    )
    assert (wt / "ok.txt").is_file(), p.stderr
    assert (wt / ".git" / "config").read_text() == config
    assert "Read-only file system" in p.stderr


BUS = f"/run/user/{os.getuid()}/bus"


@pytest.mark.skipif(
    shutil.which("bwrap") is None or not os.path.exists(BUS),
    reason="needs bwrap and a session bus",
)
def test_live_the_outer_layer_hides_the_session_bus(tmp_path):
    wt = tmp_path / "wt"
    committed_repo(wt)
    argv = ["bwrap", *mask.outer_args(str(wt), None, str(tmp_path / "codex"))]
    # A parent sandbox may deny connect before looking up the path. Compare
    # with a missing socket in the empty /tmp and check the bus path itself.
    script = (
        "import os, socket\n"
        "def probe(path):\n"
        "    with socket.socket(socket.AF_UNIX) as s:\n"
        "        return s.connect_ex(path)\n"
        f"print(probe({BUS!r}), probe('/tmp/missing'))\n"
        f"os.lstat({BUS!r})"
    )
    p = subprocess.run(
        [*argv, "--", sys.executable, "-c", script],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert "FileNotFoundError" in p.stderr, p.stderr
    bus, missing = map(int, p.stdout.split())
    assert bus == missing and bus in (errno.ENOENT, errno.EPERM)


@live
@pytest.mark.skipif(not os.path.exists(BUS), reason="needs a session bus")
@pytest.mark.parametrize("outer", [False, True], ids=["codex", "both"])
def test_live_codex_cannot_reach_the_session_bus(tmp_path, outer):
    wt = tmp_path / "wt"
    committed_repo(wt)
    script = (
        "import socket; s = socket.socket(socket.AF_UNIX); "
        f"s.connect({BUS!r}); print('connected')"
    )
    p = sandboxed(wt, f'{sys.executable} -c "{script}"', outer=outer)
    assert "connected" not in p.stdout, p.stdout + p.stderr
    assert "Error" in p.stderr, p.stderr


@live
def test_live_codex_cannot_read_a_masked_secret(tmp_path):
    wt = tmp_path / "wt"
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (wt / ".env").write_text("TOKEN=live-secret\n")
    p = sandboxed(wt, "cat .env; echo done > ok.txt; mktemp")
    assert "live-secret" not in p.stdout + p.stderr
    assert (wt / "ok.txt").is_file(), p.stdout + p.stderr
