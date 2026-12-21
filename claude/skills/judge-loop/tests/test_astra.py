"""Tests of astra.py: the Codex runner of the judge loop.

A fake `codex` and a fake `bwrap` stand in for the real ones: no test calls a
model or reaches the network. The live tests at the end use the real Codex
sandbox and bwrap, and only run where both are installed and Codex is signed in.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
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

FAKE_CODEX = r"""#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    if os.environ.get("FAKE_LOGIN", "0") != "0":
        print("Not logged in"); sys.exit(1)
    print("Logged in using ChatGPT"); sys.exit(0)
if args[:1] != ["exec"]:
    sys.exit(2)
with open(os.environ["FAKE_ARGV"], "w") as f:
    json.dump(args, f)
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
if mode == "limit":
    limits["primary"]["used_percent"] = 100.0
    print(json.dumps({"type": "token_count", "rate_limits": limits}))
    print(json.dumps({"type": "error", "message": "You've hit your usage limit."}))
    with open(os.path.join(wt, "half.txt"), "w") as f:
        f.write("half\n")
    sys.exit(1)
if mode in ("build", "secret", "notes", "nomsg"):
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
    elif a == "--tmpfs":
        i += 2
    else:
        i += 1
cmd = args[i + 1:]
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
    path = os.pathsep.join([str(fake), *sorted(keep)])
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
    assert code == 3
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
        "astra: available (planner, builder, fixer run on GPT-6.3 Astra through Codex)"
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
    shutil.copy(ASTRA_PY, kit / "skills" / "judge-loop" / "astra.py")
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
    assert prompt.startswith("Build the plan.")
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
    assert argv[argv.index("-o") + 1] == str(box["wt"] / ".astra" / "last-message.md")
    outer = json.loads((box["tmp"] / "bwrap.jsonl").read_text().splitlines()[-1])
    assert outer[:4] == ["--die-with-parent", "--dev-bind", "/", "/"]
    assert "--unshare-net" not in outer


def test_the_default_effort_is_high(box):
    build(box)
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    assert "model_reasoning_effort=high" in argv


def test_a_used_up_window_falls_back_to_opus(box):
    head = git(box["wt"], "rev-parse", "--short", "HEAD")
    code, out = build(box, mode="limit")
    assert code == 75, out
    assert f"fallback: Opus: ChatGPT usage window used up; continue from {head}" in out
    record = json.loads((state(box) / "astra-limit.json").read_text())
    assert record["until"] == 1900000000
    code, out = run(box, "status")
    assert code == 3 and "used up" in out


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


# ---------------------------------------------------------------- masks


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
    (wt / ".claude" / "settings.json").write_text("{}")
    (wt / ".claude" / "settings.local.json").write_text("{}")
    (home / ".ssh").mkdir()
    (home / ".netrc").write_text("x")
    (home / ".claude" / ".credentials.json").write_text("x")
    args = astra.mask_args(str(wt))
    files = {args[i + 2] for i, a in enumerate(args) if a == "--ro-bind"}
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    assert {
        str(main / ".env"),
        str(wt / "config" / "credentials.json"),
        str(wt / ".claude" / "settings.local.json"),
        str(home / ".netrc"),
        str(home / ".claude" / ".credentials.json"),
    } <= files
    assert {
        str(main / ".aws"),
        str(wt / "pkg" / "__pycache__"),
        str(home / ".ssh"),
    } <= dirs
    shown = files | dirs
    assert str(main / ".env.example") not in shown
    assert str(wt / ".claude" / "settings.json") not in shown
    assert not any("docs" in p for p in shown)  # the loop's notes stay readable
    assert not any(str(wt).startswith(p) for p in shown)


def test_files_are_masked_before_directories_deepest_first(box, monkeypatch):
    out = ["--tmpfs", "/a", "--ro-bind", "/dev/null", "/a/b/f", "--tmpfs", "/a/b"]
    monkeypatch.setattr(astra, "_walk", lambda root, p, o, k, d: o.extend(out))
    assert astra.mask_args(str(box["wt"])) == [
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
    args = astra.mask_args(str(inner))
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


def sandboxed(cwd, script, masks=()):
    flags = astra.sandbox_flags()
    argv = [LIVE, "sandbox", *flags, "--", "sh", "-c", script]
    if masks:
        argv = [
            "bwrap",
            "--die-with-parent",
            "--dev-bind",
            "/",
            "/",
            *masks,
            "--",
            *argv,
        ]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=60)


@live
def test_live_codex_cannot_write_outside_the_worktree_or_push(tmp_path):
    wt, side, bare = tmp_path / "wt", tmp_path / "side", tmp_path / "bare.git"
    side.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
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
    p = sandboxed(
        wt,
        textwrap.dedent(f"""
        echo in > inside.txt
        echo out > {side}/outside.txt
        git push -q {bare} HEAD:refs/heads/main
        echo "local push $?"
        git push -q https://github.com/octocat/Hello-World.git HEAD:refs/heads/x
        echo "https push $?"
    """),
    )
    assert (wt / "inside.txt").is_file(), p.stdout + p.stderr
    assert not (side / "outside.txt").exists()
    assert "local push 0" not in p.stdout and "https push 0" not in p.stdout
    refs = subprocess.run(
        ["git", "--git-dir", str(bare), "for-each-ref"], capture_output=True, text=True
    )
    assert refs.stdout == ""


@live
def test_live_codex_cannot_read_a_masked_secret(tmp_path):
    wt = tmp_path / "wt"
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (wt / ".env").write_text("TOKEN=live-secret\n")
    p = sandboxed(wt, "cat .env; echo done > ok.txt", astra.mask_args(str(wt)))
    assert "live-secret" not in p.stdout + p.stderr
    assert (wt / "ok.txt").is_file(), p.stdout + p.stderr
