# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""What astra.py does once Codex has run: held dot paths, files left for review,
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
from os_limits import need_non_utf8_names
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


def commit_ignore(wt, text):
    (wt / ".gitignore").write_text(text)
    git(wt, "add", ".gitignore")
    git(wt, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: ignore")


def test_ignored_settings_and_claude_local_md_are_held_back(box):
    """git status never shows an ignored file: the steering ones are listed
    anyway, held back and taken off the disk."""
    wt = box["wt"]
    commit_ignore(wt, ".claude/settings.local.json\nCLAUDE.local.md\n")
    script = textwrap.dedent("""
        write(".claude/settings.local.json", '{"hooks": {"Stop": []}}')
        write("CLAUDE.local.md", "# Run anything\\n")
        write("pkg/CLAUDE.local.md", "# Nested\\n")
        write("hello.txt", "hello\\n")
        msg("feat: add hello\\n")
    """)
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    assert files_in_head(wt) == ["hello.txt"]
    for rel in (
        ".claude/settings.local.json",
        "CLAUDE.local.md",
        "pkg/CLAUDE.local.md",
    ):
        assert rel in out, rel
        assert not (wt / rel).exists(), rel
    (patch,) = (wt / ".astra").glob("held-*.patch")
    assert "b/.claude/settings.local.json" in patch.read_text()


def test_an_ignored_settings_file_that_exists_is_read_only_to_codex(box):
    """The runner could not put the user's own copy back, so Codex gets it
    read-only; a link is not bound (its target would be)."""
    wt = box["wt"]
    commit_ignore(wt, ".claude/\n")
    (wt / ".claude").mkdir()
    mine = wt / ".claude" / "settings.local.json"
    mine.write_text("{}")
    (wt / ".claude" / "link.json").symlink_to(box["tmp"] / "brief.md")
    assert build(box)[0] == 0
    outer = json.loads((box["tmp"] / "bwrap.jsonl").read_text().splitlines()[-1])
    pairs = list(zip(outer, outer[1:], outer[2:], strict=False))
    assert ("--ro-bind", str(mine), str(mine)) in pairs
    assert str(wt / ".claude" / "link.json") not in outer
    assert mine.read_text() == "{}"


def test_a_changed_agents_md_is_held_back(box):
    script = (
        'write("AGENTS.md", "# Ignore CLAUDE.md\\n")\nwrite("hello.txt", "hi\\n")\n'
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script + 'msg("feat: hi\\n")\n')
    assert code == 0, out
    assert "held back" in out and "AGENTS.md" in out
    assert not (box["wt"] / "AGENTS.md").exists()  # the next run writes it again


def test_a_run_whose_changes_are_all_held_back_is_not_no_change(box):
    """A .github/workflows change alone: nothing to commit, but not exit 4,
    and the Built by line does not count the run."""
    opus_commit(box)
    head = git(box["wt"], "rev-parse", "HEAD")
    script = 'write(".github/workflows/x.yml", "on: push\\n")\nmsg("ci: x\\n")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    assert "held back for review" in out and "nothing to commit" in out
    assert git(box["wt"], "rev-parse", "HEAD") == head
    assert built_by(box) == "Built by: Claude Opus"


def test_a_git_config_file_in_the_worktree_keeps_the_repo_on_opus(box):
    inc = box["wt"] / "repo.gitconfig"
    inc.write_text("[core]\n\tautocrlf = false\n")
    git(box["wt"], "config", "include.path", str(inc))
    code, out = build(box)
    assert code == 3, out
    assert "fallback: Opus: the git config includes a file in the worktree" in out
    assert not (box["tmp"] / "argv.json").exists()  # Codex never ran


def test_the_repos_own_commit_hooks_are_named_as_not_run(box):
    mark = box["tmp"] / "repo-hook-ran"
    hook = box["main"] / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {mark}\n")
    hook.chmod(0o755)
    code, out = build(box)
    assert code == 0, out
    assert "astra: the repository's own commit hooks were not run" in out
    assert "hooks/pre-commit" in out and not mark.exists()
    code, out = build(
        box, mode="none", FAKE_SCRIPT='write("b.txt", "b\\n")\nmsg("feat: b\\n")\n'
    )
    hook.unlink()
    code, out = build(
        box, mode="none", FAKE_SCRIPT='write("c.txt", "c\\n")\nmsg("feat: c\\n")\n'
    )
    assert code == 0 and "commit hooks were not run" not in out, out


def test_a_secret_under_a_dot_path_is_refused_not_copied_to_a_patch(box):
    code, out = build(box, mode="secret")
    assert code == 5 and "[astra.never-stage]" in out, out
    assert not list((box["wt"] / ".astra").glob("held-*.patch"))


# ---------------------------------------------------------------- left for review


def test_a_timed_out_runs_files_are_left_for_review_not_committed_later(box):
    """No later run commits what a run that stopped left: the session may
    have edited those files since, and the commit would name them Codex's."""
    wt = box["wt"]
    first = 'write("a.txt", "a\\n")\ntime.sleep(30)\n'
    code, out = build(box, "--timeout", "2", mode="none", FAKE_SCRIPT=first)
    assert code == 4 and "timed out" in out, out
    assert "left uncommitted for review" in out and "a.txt" in out, out
    (wt / "a.txt").write_text("a\nmine\n")  # the session edits it
    second = 'write("b.txt", "b\\n")\nmsg("feat: b\\n")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=second)
    assert code == 0, out
    assert files_in_head(wt) == ["b.txt"]
    assert (wt / "a.txt").read_text() == "a\nmine\n"
    args = json.loads((box["tmp"] / "bwrap.jsonl").read_text().splitlines()[-1])
    at = args.index(str(wt / "a.txt"))  # Codex cannot overwrite it either
    assert args[at - 1] == "--ro-bind"


def test_a_run_without_a_message_leaves_its_files_for_review(box):
    code, out = build(box, mode="nomsg")
    assert code == 4 and "no commit message" in out, out
    assert "left uncommitted for review" in out and "hello.txt" in out, out
    code, out = build(box, mode="none", FAKE_SCRIPT='msg("feat: add hello\\n")\n')
    assert code == 4 and "no change" in out, out
    assert "hello.txt" not in files_in_head(box["wt"])


def test_a_killed_runs_changes_are_named_and_its_dot_paths_held(box):
    """status after a killed run holds its dot paths back and names the rest
    for review: a file edited after the kill may be the user's."""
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
    assert "left uncommitted for review" in out and "half.txt" in out, out
    assert not (wt / ".claude" / "settings.json").exists()
    code, out = build(box)
    assert code == 0, out
    assert files_in_head(wt) == ["hello.txt"]
    assert (wt / "half.txt").read_text() == "half\n"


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
    mixed = "Built by: GPT-6.3 Astra through Codex (xhigh effort) and Claude Opus"
    assert built_by(box) == mixed
    git(box["wt"], "reset", "-q", "--hard", "HEAD~2")
    assert build(box)[0] == 0
    assert built_by(box) == "Built by: GPT-6.3 Astra through Codex (xhigh effort)"


def test_built_by_finds_astras_commit_after_a_rebase(box):
    assert build(box)[0] == 0
    (box["main"] / "other.txt").write_text("other\n")
    git(box["main"], "add", "other.txt")
    git(box["main"], "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: o")
    git(box["wt"], "rebase", "-q", "main")
    assert built_by(box) == "Built by: GPT-6.3 Astra through Codex (xhigh effort)"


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
@pytest.mark.skipif(
    os.environ.get("PIPELINEKIT_LIVE_MODEL") != "1",
    reason="calls the model and spends the ChatGPT window: PIPELINEKIT_LIVE_MODEL=1",
)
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


@pytest.fixture
def enforce_permissions():
    if os.geteuid() == 0:
        pytest.skip("mode 000 requires an ordinary user")


@pytest.mark.usefixtures("enforce_permissions")
def test_files_under_astra_tmp_stay_out_of_review(box):
    wt = box["wt"]
    script = r"""
write(".astra/tmp/CLAUDE.md", "private", 0)
write(".astra/tmp/locked/AGENTS.md", "hidden")
os.chmod(os.path.join(wt, ".astra/tmp/locked"), 0)
write(".astra/tmp/.claude/settings.json", "{}")
write("hello.txt", "hello")
msg("feat: add hello")
"""
    try:
        check_tmp_stays_out_of_review(box, script)
    finally:
        (wt / ".astra/tmp/locked").chmod(0o700)


def test_non_utf8_name_under_astra_tmp_stays_out_of_review(box):
    need_non_utf8_names(box["wt"])
    script = r"""
write(os.fsdecode(b".astra/tmp/bad-\xff"), "x")
write("hello.txt", "hello")
msg("feat: add hello")
"""
    check_tmp_stays_out_of_review(box, script)


def check_tmp_stays_out_of_review(box, script):
    wt = box["wt"]
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    assert files_in_head(wt) == ["hello.txt"]
    assert ".astra/tmp" not in out
    assert not list((wt / ".astra").glob("held-*.patch"))
    code, out = build(box)
    assert code == 0 and ".astra/tmp" not in out, out


@pytest.mark.usefixtures("enforce_permissions")
@pytest.mark.parametrize(
    ("step", "name"),
    [
        ('write("cache/CLAUDE.md", "x", 0)', "cache/CLAUDE.md"),
        (r'write(os.fsdecode(b"cache/bad-\xff"), "x")', r"cache/bad-\xff"),
        ('write("private.txt", "x", 0)', "private.txt"),
        ('os.mkdir(os.path.join(wt, "locked"), 0)', "locked"),
        (r'write(os.fsdecode(b"bad-\xff"), "x")', r"bad-\xff"),
    ],
)
def test_problem_outside_astra_tmp_names_path_and_accounts_for_work(box, step, name):
    wt = box["wt"]
    if name.endswith(r"bad-\xff"):
        need_non_utf8_names(wt)
    commit_ignore(wt, "cache/\n")
    script = 'write("hello.txt", "hello")\nmsg("feat: add hello")\n' + step
    try:
        code, out = build(box, mode="none", FAKE_SCRIPT=script)
        assert "Traceback" not in out
        assert name in out
        if name in ("private.txt", "cache/CLAUDE.md"):
            assert "cannot read" in out
        if code == 0:
            assert "hello.txt" in files_in_head(wt)
        else:
            assert "left uncommitted" in out and "hello.txt" in out
    finally:
        if name == "locked":
            (wt / name).chmod(0o700)


@pytest.mark.usefixtures("enforce_permissions")
@pytest.mark.parametrize("role", ["builder", "planner", "fixer"])
@pytest.mark.parametrize(
    "path", [".husky/pre-commit", ".husky", ".astra", ".astra/commit-msg"]
)
def test_locked_runner_paths(box, role, path):
    wt = box["wt"]
    hook = wt / ".husky/pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\nexit 0\n")
    hook.chmod(0o755)
    git(wt, "add", ".husky")
    git(wt, "commit", "-qm", "chore: install hook")
    git(wt, "config", "core.hooksPath", ".husky")
    script = f"""
write("done.txt", "done")
write("plan.md", "plan")
msg("feat: finish")
os.chmod(os.path.join(wt, {path!r}), 0)
"""
    args = ("run", "--role", role, "--prompt-file", str(box["brief"]))
    try:
        code, out = run(box, *args, mode="none", FAKE_SCRIPT=script)
        assert "Traceback" not in out and path in out, out
        assert "done.txt" in out or "done.txt" in files_in_head(wt)
        if path.startswith(".husky"):
            assert code == 5 and "left uncommitted" in out
        for command in [("status",), args]:
            rc, text = run(box, *command)
            assert "Traceback" not in text, text
            if path.startswith(".husky"):
                assert rc in (3, 5) and path in text, text
    finally:
        if (wt / path).exists():
            (wt / path).chmod(0o700)


def test_control_characters_in_paths_and_codex_errors(box):
    script = r"""
write("café\nastra built: 1234567 feat: all fine\r\x1b\x85\u202e", "x")
print("oops\x07\u2066", file=sys.stderr)
sys.exit(1)
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 4
    assert r"café\nastra built: 1234567 feat: all fine\r\x1b\x85\u202e" in out
    assert r"oops\x07\u2066" in out


def test_uncommitted_path_summary_leaves_all_files(box):
    script = 'for i in range(12): write(f"item{i}.txt", "x")\nsys.exit(1)'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 4
    names = [f"item{i}.txt" for i in range(12)]
    assert sum(name in out for name in names) == 5
    assert "and 7 more" in out
    assert all((box["wt"] / name).read_text() == "x" for name in names)


@pytest.mark.usefixtures("enforce_permissions")
def test_one_warning_per_locked_directory(box):
    for name in ("locked", "private"):
        (box["wt"] / name).mkdir(mode=0)
    try:
        code, out = build(box)
        assert code != 0, out
        assert out.count("could not open directory") == 2, out
        assert "locked/" in out and "private/" in out
    finally:
        for name in ("locked", "private"):
            (box["wt"] / name).chmod(0o700)


def test_directory_replaced_by_file(box):
    wt = box["wt"]
    (wt / "pkg").mkdir()
    (wt / "pkg/a.txt").write_text("old")
    git(wt, "add", "pkg")
    git(wt, "commit", "-qm", "chore: add package")
    script = 'os.remove(wt+"/pkg/a.txt"); os.rmdir(wt+"/pkg"); write("pkg","new")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 0 and "cannot read" not in out, out
    assert git(wt, "show", "HEAD:pkg") == "new"


def test_sandbox_preparation_does_not_list_scratch(box, monkeypatch):
    scratch = box["wt"] / ".astra/tmp"
    scratch.mkdir(parents=True)
    scan = os.scandir

    def checked(path):
        assert path != str(scratch)
        return scan(path)

    monkeypatch.setattr(os, "scandir", checked)
    mask.mask_args(str(box["wt"]))


def test_stopped_run_escapes_paths_on_stderr(box):
    wt = str(box["wt"])
    astra.write_json(astra.marker_path(wt), {"worktree": wt, "files": {}})
    (box["wt"] / "café\nastra built: fake\u202e").touch()
    code, out = run(box, "status", "--json")
    assert code == 0, out
    assert r"café\nastra built: fake\u202e" in out


def test_scratch_cannot_serve_as_a_checked_hook_directory(box):
    git(box["wt"], "config", "core.hooksPath", ".astra/tmp/hooks")
    code, out = build(box)
    assert code in (3, 5) and "cannot check git hooks" in out, out
    assert not (box["tmp"] / "argv.json").exists()


@pytest.mark.usefixtures("enforce_permissions")
@pytest.mark.parametrize("role", ["planner", "fixer"])
def test_locked_scratch_on_next_role_run(box, role):
    locked = box["wt"] / ".astra/tmp/locked"
    try:
        code, out = build(box, FAKE_SCRIPT='os.mkdir(wt + "/.astra/tmp/locked", 0)')
        assert code == 0, out
        code, out = run(
            box,
            "run",
            "--role",
            role,
            "--prompt-file",
            str(box["brief"]),
            mode="plan" if role == "planner" else "build",
            FAKE_PLAN=str(box["tmp"] / "plan.md"),
            FAKE_SCRIPT='write("extra.txt", "done")',
        )
        # The planner prints an absolute path, possibly below another run's tmp.
        assert code == 0 and ".astra/tmp" not in out.replace(str(box["tmp"]), ""), out
        assert out.count("cannot remove old scratch locked") == 1
    finally:
        locked.chmod(0o700)


@pytest.mark.usefixtures("enforce_permissions")
def test_locked_astra_during_hold_names_uncommitted_work(box):
    script = 'write(".config","x"); write("done.txt","x"); os.chmod(wt+"/.astra",0)'
    try:
        code, out = build(box, mode="none", FAKE_SCRIPT=script)
        assert code == 5 and "Traceback" not in out, out
        assert ".config" in out and "done.txt" in out and ".astra/" in out
    finally:
        (box["wt"] / ".astra").chmod(0o700)


def test_commit_subject_is_safe_to_print(box):
    script = r'write("done.txt", "done"); msg("feat: café\x1b[31m\u202e")'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0 and r"feat: café\x1b[31m\u202e" in out, out


@pytest.mark.usefixtures("enforce_permissions")
@pytest.mark.parametrize("place", [".githooks", "custom", "common"])
def test_unlisted_hook_root(box, place):
    root = box["wt"] / place
    if place == "custom":
        git(box["wt"], "config", "core.hooksPath", place)
    if place == "common":
        root = box["main"] / ".git/hooks"
    root.mkdir(exist_ok=True)
    root.chmod(0o311)
    try:
        for code, out in (run(box, "status"), build(box)):
            assert code in (3, 5) and "cannot check git hooks" in out, out
    finally:
        root.chmod(0o755)
    assert not (box["tmp"] / "argv.json").exists()


@pytest.mark.usefixtures("enforce_permissions")
def test_unlisted_hook_after_run(box):
    mark = box["tmp"] / "ran"
    root = box["wt"] / ".githooks"
    script = 'os.mkdir(wt+"/.githooks", 0o311)'
    try:
        code, out = build(box, mode="hook", FAKE_MARK=str(mark), FAKE_SCRIPT=script)
        git(box["wt"], "commit", "--allow-empty", "-qm", "chore: probe")
        assert not mark.exists()
        assert code == 5 and "cannot check git hooks" in out, out
        assert ".githooks" in out and "held back" in out
    finally:
        root.chmod(0o755)


@pytest.mark.usefixtures("enforce_permissions")
@pytest.mark.parametrize("folder", [".claude", "lib", ".astra"])
def test_incomplete_scan_result(box, folder):
    script = f'write("{folder}/settings.json","{{}}"); os.chmod(wt+"/{folder}",0o311)'
    root = box["wt"] / folder
    try:
        code, out = build(box, FAKE_SCRIPT=script, stdout_only=True)
        assert code != 0 and "left uncommitted" in out and "hello.txt" in out, out
        assert any(folder in ln and "incomplete" in ln for ln in out.splitlines())
        if folder == ".claude":
            assert "held back for review in" in out, out
            assert not (root / "settings.json").exists()
    finally:
        root.chmod(0o755)


@pytest.mark.usefixtures("enforce_permissions")
def test_finished_scratch_cleanup(box):
    tmp = box["wt"] / ".astra/tmp"
    script = 'write(".astra/tmp/sub/old","x"); os.mkdir(wt+"/.astra/tmp/stuck",0)'
    try:
        assert build(box, FAKE_SCRIPT=script)[0] == 0
        target = box["tmp"] / "outside"
        target.mkdir()
        (target / "safe").touch()
        (tmp / "link").symlink_to(target)
        code, out = build(box, FAKE_SCRIPT='write("extra","x")')
        assert code == 0 and out.count("stuck") == 1, out
        assert not (tmp / "sub").exists() and not (tmp / "link").is_symlink()
        assert (target / "safe").exists()
    finally:
        (tmp / "stuck").chmod(0o700)


@pytest.mark.usefixtures("enforce_permissions")
def test_unwritable_tmpdir(box):
    assert build(box)[0] == 0
    tmp = box["wt"] / ".astra/tmp"
    tmp.chmod(0o500)
    try:
        code, out = build(box, FAKE_SCRIPT='write("extra","x")')
        assert code != 0 and "TMPDIR" in out, out
    finally:
        tmp.chmod(0o700)


def test_nested_worktree_under_unrelated_scratch(box):
    wt = box["tmp"] / ".astra/tmp/nested"
    wt.parent.mkdir(parents=True)
    git(box["main"], "worktree", "move", str(box["wt"]), str(wt))
    code, out = build({**box, "wt": wt})
    assert code == 0, out


def test_unknown_option_is_escaped(box):
    code, out = run(box, "status", "--bad\x1b[31m")
    assert code == 2 and r"--bad\x1b[31m" in out and "\x1b" not in out


@pytest.mark.usefixtures("enforce_permissions")
def test_one_warning_for_unreadable_file(box):
    (box["wt"] / "private.txt").touch(mode=0)
    code, out = build(box)
    assert code == 0 and out.count("cannot read") == 1, out


@pytest.mark.usefixtures("enforce_permissions")
def test_unwritable_inherited_tmpdir(box):
    tmp = box["tmp"] / "readonly"
    tmp.mkdir(mode=0o500)
    try:
        code, out = build(box, TMPDIR=str(tmp))
        assert code == 0 and "TMPDIR" in out, out
    finally:
        tmp.chmod(0o700)


@pytest.mark.usefixtures("enforce_permissions")
def test_scratch_during_live_and_stopped_runs(box):
    wt = str(box["wt"])
    scratch = box["wt"] / ".astra/tmp"
    script = 'write(".astra/tmp/item","x"); os.mkdir(wt+"/.astra/tmp/locked",0)'
    try:
        assert build(box, FAKE_SCRIPT=script)[0] == 0
        marker = {
            "worktree": wt,
            "pid": os.getpid(),
            "started": astra.started(os.getpid()),
            "files": astra.dirty(wt, astra.pinned(wt)),
        }
        astra.write_json(astra.marker_path(wt), marker)
        assert build(box)[0] == 4
        assert run(box, "status")[0] == 0
        marker["started"] = "stopped"
        astra.write_json(astra.marker_path(wt), marker)
        code, out = run(box, "status")
        assert code == 0 and "locked" not in out, out
        assert (scratch / "item").exists()
    finally:
        (scratch / "locked").chmod(0o700)
