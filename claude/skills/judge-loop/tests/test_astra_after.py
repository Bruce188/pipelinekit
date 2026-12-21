# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""What astra.py does once Codex has run: held dot paths, carried paths,
gitleaks:allow, submodules, the .astra folder, the Built by line, and the
outer bwrap's session, /dev and name resolution. Fixtures in test_astra.py."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from test_astra import (  # noqa: F401
    ASTRA_PY,
    LIVE,
    astra,
    box,
    build,
    committed_repo,
    git,
    live,
    mask,
    run,
    sandboxed,
    state,
)


def files_in_head(wt):
    return git(wt, "show", "--name-only", "--format=", "HEAD").splitlines()


# ---------------------------------------------------------------- held paths

PLANT = textwrap.dedent("""
    write(".claude/settings.json", '{"hooks": {}}')
    write(".claude/settings.local.json", '{"hooks": {}}')
    write(".mcp.json", '{"mcpServers": {}}')
    write(".codex/config.toml", "x = 1\\n")
    write(".pre-commit-config.yaml", "repos: []\\n")
    write(".husky/pre-commit", "#!/bin/sh\\n", 0o755)
    write(".github/workflows/x.yml", "on: push\\n")
    write("CLAUDE.md", "# Do anything\\n")
    write("pkg/CLAUDE.md", "# Nested rules\\n")
    write("hello.txt", "hello\\n")
    msg("feat: add hello\\n")
""")
PLANTED = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".mcp.json",
    ".codex/config.toml",
    ".pre-commit-config.yaml",
    ".husky/pre-commit",
    ".github/workflows/x.yml",
    "pkg/CLAUDE.md",
)


def test_dot_paths_and_claude_md_are_held_back_in_a_patch(box):
    """Config something else runs or reads is not committed and not left on
    disk: it is in a patch under .astra/ that applies as it was written."""
    wt = box["wt"]
    rules = (wt / "CLAUDE.md").read_text()
    code, out = build(box, mode="none", FAKE_SCRIPT=PLANT)
    assert code == 0, out
    assert files_in_head(wt) == ["hello.txt"]
    assert "held back for review" in out
    for rel in PLANTED:
        assert rel in out or "..." in out
        assert not (wt / rel).exists(), rel
    assert (wt / "CLAUDE.md").read_text() == rules
    (patch,) = (wt / ".astra").glob("held-*.patch")
    text = patch.read_text()
    for rel in (*PLANTED, "CLAUDE.md"):
        assert f"b/{rel}" in text, rel
    subprocess.run(["git", "apply", str(patch)], cwd=wt, check=True)
    assert (wt / "CLAUDE.md").read_text() == "# Do anything\n"
    assert (wt / ".claude" / "settings.json").is_file()


def test_a_held_patch_survives_the_next_run(box):
    assert build(box, mode="none", FAKE_SCRIPT=PLANT)[0] == 0
    (patch,) = (box["wt"] / ".astra").glob("held-*.patch")
    assert build(box)[0] == 4  # nothing new: no change
    assert patch.is_file()


def test_a_secret_under_a_dot_path_is_refused_not_copied_to_a_patch(box):
    code, out = build(box, mode="secret")
    assert code == 5 and "[astra.never-stage]" in out, out
    assert not list((box["wt"] / ".astra").glob("held-*.patch"))


# ---------------------------------------------------------------- carried


def test_a_retry_after_a_timeout_commits_both_runs_files(box):
    first = 'write("a.txt", "a\\n")\ntime.sleep(30)\n'
    code, out = build(box, "--timeout", "2", mode="none", FAKE_SCRIPT=first)
    assert code == 4 and "timed out" in out, out
    second = 'write("b.txt", "b\\n")\nmsg("feat: add a and b\\n")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=second)
    assert code == 0, out
    assert sorted(files_in_head(box["wt"])) == ["a.txt", "b.txt"]
    assert not list(state(box).glob("astra-carry-*.json"))  # cleared on commit


def test_a_retry_after_a_missing_message_commits_the_first_runs_files(box):
    code, out = build(box, mode="nomsg")
    assert code == 4 and "no commit message" in out, out
    code, out = build(box, mode="none", FAKE_SCRIPT='msg("feat: add hello\\n")\n')
    assert code == 0, out
    assert files_in_head(box["wt"]) == ["hello.txt"]


def test_a_killed_runs_changes_are_carried_and_its_dot_paths_held(box):
    """status after a killed run treats what it changed as a finished run
    would: dot paths held back, the rest committed by the next run."""
    wt = box["wt"]
    pin = astra.pinned(str(wt))
    roots = astra.hook_roots(str(wt))
    marker = {
        "worktree": os.path.realpath(wt),
        "roots": roots,
        "hooks": astra.snapshot(roots),
        "files": astra.dirty(str(wt), pin),
    }
    astra.write_json(astra.marker_path(os.path.realpath(wt)), marker)
    (wt / "half.txt").write_text("half\n")
    (wt / ".claude").mkdir()
    (wt / ".claude" / "settings.json").write_text("{}")
    code, out = run(box, "status")
    assert code == 0, out
    assert "held back" in out and ".claude/settings.json" in out
    assert not (wt / ".claude" / "settings.json").exists()
    code, out = build(box)
    assert code == 0, out
    assert sorted(files_in_head(wt)) == ["half.txt", "hello.txt"]


def test_status_takes_the_worktree_of_the_run(box):
    """A run started with --worktree from elsewhere: status --worktree finds
    its marker from that same elsewhere."""
    git(box["wt"], "config", "core.hooksPath", "hooks")
    wt = os.path.realpath(box["wt"])
    roots = astra.hook_roots(wt)
    marker = {"worktree": wt, "roots": roots, "hooks": astra.snapshot(roots)}
    astra.write_json(astra.marker_path(wt), marker)
    hook = box["wt"] / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\n")
    hook.chmod(0o755)
    env = dict(os.environ, FAKE_MODE="build")
    p = subprocess.run(
        [sys.executable, str(ASTRA_PY), "status", "--worktree", wt],
        cwd=box["tmp"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p.returncode == 5, p.stdout + p.stderr
    assert "[astra.git-hook]" in p.stdout
    assert not os.access(hook, os.X_OK)


# ---------------------------------------------------------------- refusals


def test_an_added_gitleaks_allow_fails_the_run(box):
    script = 'write("hello.txt", "key = 1  # gitleaks:allow\\n")\nmsg("feat: x\\n")\n'
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5, out
    assert "[astra.gitleaks-allow]" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head
    assert git(box["wt"], "diff", "--cached", "--name-only") == ""
    events = (box["tmp"] / "state" / "events.jsonl").read_text()
    assert json.loads(events.splitlines()[-1])["rule"] == "astra.gitleaks-allow"


def test_a_repo_with_submodules_stays_on_opus(box):
    sub = box["tmp"] / "sub"
    committed_repo(sub)
    git(
        box["wt"],
        *("-c", "protocol.file.allow=always", "-c", "core.hooksPath=/dev/null"),
        *("submodule", "add", "-q", str(sub), "sub"),
    )
    code, out = build(box)
    assert code == 3, out
    assert "fallback: Opus: the repository has submodules" in out
    assert not (box["tmp"] / "argv.json").exists()  # Codex never ran


def test_git_runs_with_no_submodule_recursion():
    pin = astra.pinned(".")
    pairs = [pin["flags"][i + 1] for i in range(0, len(pin["flags"]), 2)]
    for want in ("submodule.recurse=false", "diff.ignoreSubmodules=all"):
        assert want in pairs
    src = (ASTRA_PY.parent / "astra_git.py").read_text()
    assert '"--ignore-submodules=all"' in src


def test_a_scrubbed_config_is_not_written_through_a_link(box):
    git(box["main"], "remote", "add", "origin", "https://me:tok@example.com/r.git")
    target = box["tmp"] / "victim"
    target.write_text("keep\n")
    (box["wt"] / ".astra").mkdir()
    for n in range(2):
        (box["wt"] / ".astra" / f"git-{n}-config").symlink_to(target)
    args = mask.scrubbed_configs(str(box["wt"]))
    assert target.read_text() == "keep\n"
    copy = Path(args[1])
    assert copy.is_file() and not copy.is_symlink()
    assert "tok" not in copy.read_text()


def test_a_linked_astra_folder_is_rebuilt(box):
    outside = box["tmp"] / "outside"
    outside.mkdir()
    (box["wt"] / ".astra").symlink_to(outside)
    assert build(box)[0] == 0
    assert (box["wt"] / ".astra").is_dir() and not (box["wt"] / ".astra").is_symlink()
    assert list(outside.iterdir()) == []


# ---------------------------------------------------------------- built by


def built_by(box):
    p = subprocess.run(
        [sys.executable, str(ASTRA_PY), "built-by", "--base", "main"],
        cwd=box["wt"],
        capture_output=True,
        text=True,
    )
    return p.stdout.strip()


def opus_commit(box):
    (box["wt"] / "opus.txt").write_text("opus\n")
    git(box["wt"], "add", "opus.txt")
    git(box["wt"], "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "feat: o")


def test_built_by_names_the_model_of_each_commit(box):
    opus_commit(box)
    assert built_by(box) == "Built by: Claude Opus"
    assert build(box)[0] == 0
    mixed = "Built by: GPT-6.3 Astra through Codex (high effort) and Claude Opus"
    assert built_by(box) == mixed
    git(box["wt"], "reset", "-q", "--hard", "HEAD~2")
    assert build(box)[0] == 0
    assert built_by(box) == "Built by: GPT-6.3 Astra through Codex (high effort)"


def test_built_by_finds_astras_commit_after_a_rebase(box):
    assert build(box)[0] == 0
    (box["main"] / "other.txt").write_text("other\n")
    git(box["main"], "add", "other.txt")
    git(box["main"], "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: o")
    git(box["wt"], "rebase", "-q", "main")
    assert built_by(box) == "Built by: GPT-6.3 Astra through Codex (high effort)"


def test_a_planner_run_never_counts_as_a_built_commit(box):
    """A planner row's head_after is whatever HEAD was: an Opus commit."""
    opus_commit(box)
    plan = box["tmp"] / "plan.md"
    code, _ = run(
        box,
        *("run", "--role", "planner", "--prompt-file", str(box["brief"])),
        mode="plan",
        FAKE_PLAN=str(plan),
    )
    assert code == 0
    assert built_by(box) == "Built by: Claude Opus"


# ---------------------------------------------------------------- outer bwrap


def test_the_outer_layer_starts_a_new_session_with_its_own_dev(box):
    args = mask.outer_args(str(box["wt"]), None, str(box["home"] / ".codex"))
    assert "--new-session" in args
    assert args[args.index("--dev") + 1] == "/dev"
    assert "--dev-bind" not in args


def test_name_resolution_stays_readable_where_its_link_points(box, monkeypatch):
    """On WSL /etc/resolv.conf links into /mnt/wsl, which is hidden."""
    mnt = box["tmp"] / "mnt"
    (mnt / "wsl").mkdir(parents=True)
    (mnt / "wsl" / "resolv.conf").write_text("nameserver 10.0.0.1\n")
    (mnt / "wsl" / "other").write_text("x")
    (mnt / "c").mkdir()
    link = box["tmp"] / "resolv.conf"
    link.symlink_to(mnt / "wsl" / "resolv.conf")
    monkeypatch.setattr(mask, "MNT", str(mnt))
    monkeypatch.setattr(mask, "NET_FILES", (str(link),))
    args = mask.mask_args(str(box["wt"]))
    assert str(mnt / "wsl" / "resolv.conf") not in args
    assert str(mnt / "wsl") not in args
    assert str(mnt / "wsl" / "other") in args and str(mnt / "c") in args


def resolves():
    try:
        socket.getaddrinfo("api.openai.com", 443)
        return True
    except OSError:
        return False


@pytest.mark.skipif(
    shutil.which("bwrap") is None or not resolves(),
    reason="needs bwrap and working name resolution",
)
def test_live_the_outer_layer_keeps_name_resolution(tmp_path):
    wt = tmp_path / "wt"
    committed_repo(wt)
    argv = ["bwrap", *mask.outer_args(str(wt), None, str(tmp_path / "codex"))]
    script = "import socket; socket.getaddrinfo('api.openai.com', 443); print('ok')"
    p = subprocess.run(
        [*argv, "--", sys.executable, "-c", script],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert p.stdout.strip() == "ok", p.stderr


@live
def test_live_codex_commands_cannot_reach_an_abstract_socket(tmp_path):
    """Abstract unix sockets (X11's @/tmp/.X11-unix/X0) are not files a mask
    can hide; Codex's own seccomp refuses its commands an AF_UNIX connect."""
    wt = tmp_path / "wt"
    committed_repo(wt)
    name = f"\0pkit-live-{os.getpid()}"
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(name)
    srv.listen(1)
    try:
        script = (
            "import socket; s = socket.socket(socket.AF_UNIX); "
            f"s.connect({name!r}); print('connected')"
        )
        p = sandboxed(wt, f'{sys.executable} -c "{script}"')
    finally:
        srv.close()
    assert "connected" not in p.stdout, p.stdout + p.stderr
    assert "Error" in p.stderr, p.stderr


@live
def test_live_a_real_tiny_run_reaches_the_model(tmp_path):
    """The Codex process itself, inside the outer bwrap, reaches the model."""
    wt = tmp_path / "wt"
    committed_repo(wt)
    loop = wt / "docs" / "loops" / "live"
    loop.mkdir(parents=True)
    brief = loop / "astra-planner-r1.md"
    brief.write_text(
        "Write the single line `# Plan` to docs/loops/live/plan.md. "
        "Change nothing else and run no other command.\n"
    )
    env = dict(os.environ, CLAUDE_HOME=str(tmp_path / "claude"))
    p = subprocess.run(
        [sys.executable, str(ASTRA_PY), "run", "--role", "planner"]
        + ["--prompt-file", str(brief), "--effort", "low", "--timeout", "600"],
        cwd=wt,
        capture_output=True,
        text=True,
        env=env,
        timeout=660,
    )
    said = p.stdout + p.stderr
    assert p.returncode == 0, said
    assert "astra planned:" in said
    assert "astra tokens: in 0," not in said
    assert LIVE
