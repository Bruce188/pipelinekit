# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""How the runner commits and what it checks once Codex ran: the secret
patterns, a failed git step, Codex's own config, the setup probe, the replay
of the repository's hooks, harmless dot files, the role file in the prompt,
a linked worktree's .git file. Fixtures in test_astra.py."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest
from test_astra import (  # noqa: F401
    astra,
    box,
    build,
    committed_repo,
    git,
    mask,
    run,
    state,
)
from test_astra_after import files_in_head

ac = sys.modules["astra_commit"]
B = 'write("b.txt", "b\\n")\nmsg("feat: b\\n")\n'


def test_every_listed_pattern_is_secret_but_notes_and_caches(box):
    """A pattern added anywhere in the list, under any comment, is protected."""
    lst = box["home"] / ".claude" / "config" / "never-stage.txt"
    lst.write_text(lst.read_text() + "\n# Odd things, not secret sounding\n*.pem\n")
    secret = mask.patterns(secret=True)
    assert "*.pem" in secret and "*.key" in secret
    assert not [p for p in secret if p.startswith(("docs/", "!docs/"))]
    assert "__pycache__/" not in secret and "whats-next.md" not in secret
    assert ac.secret("certs/site.pem") == "*.pem"
    assert ac.secret("docs/loops/x/changes.md") is None


def test_a_failed_read_tree_or_add_commits_nothing(box, monkeypatch):
    wt = box["wt"]
    (wt / "x.txt").write_text("x\n")
    head = git(wt, "rev-parse", "HEAD")
    real = ac.git
    for step in ("read-tree", "add"):

        def broken(cwd, *args, _step=step, **kw):
            p = real(cwd, *args, **kw)
            if args[:1] == (_step,):
                p.returncode, p.stderr = 128, f"fatal: {_step} broke\n"
            return p

        monkeypatch.setattr(ac, "git", broken)
        code, line = ac.commit(str(wt), astra.pinned(str(wt)), ["x.txt"])
        assert code == 4 and f"git {step} failed" in line, line
        assert git(wt, "rev-parse", "HEAD") == head


def test_a_failed_index_sync_is_named(box, monkeypatch):
    wt = box["wt"]
    (wt / "x.txt").write_text("x\n")
    (wt / ".astra").mkdir()
    (wt / ".astra" / "commit-msg").write_text("feat: x\n")
    real = ac.git

    def broken(cwd, *args, **kw):
        p = real(cwd, *args, **kw)
        if args[:1] == ("reset",):
            p.returncode = 1
        return p

    monkeypatch.setattr(ac, "git", broken)
    code, line = ac.commit(str(wt), astra.pinned(str(wt)), ["x.txt"])
    assert code == 0 and "your index was not updated" in line, line


def test_codex_changing_its_own_config_is_put_back_and_refused(box):
    ch = box["home"] / ".codex"
    ch.mkdir(exist_ok=True)
    (ch / "config.toml").write_text('model = "x"\n')
    script = (
        f"open({str(ch / 'config.toml')!r}, 'a').write('notify = [\"sh\"]\\n')\n"
        f"open({str(ch / 'evil.toml')!r}, 'w').write('x = 1\\n')\n" + B
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "[astra.codex-config]" in out, out
    assert (ch / "config.toml").read_text() == 'model = "x"\n'
    assert not (ch / "evil.toml").exists()
    assert "b.txt" not in files_in_head(box["wt"])


def test_a_sandbox_that_cannot_be_set_up_falls_back_to_opus(box):
    code, out = build(box, FAKE_BWRAP_NO_SETUP="1")
    assert code == 3 and "fallback: Opus" in out, out
    assert "cannot set up the run's sandbox" in out
    assert not (box["tmp"] / "argv.json").exists()  # Codex never started
    code, out = run(box, "status")  # said, not kept on Opus: the next run probes
    assert code == 0 and "cannot set up the run's sandbox" in out, out
    assert "the next run tries again" in out
    other = run(box, "status", "--worktree", str(box["main"]))[1]
    assert "cannot set up" not in other, other  # this worktree only
    assert build(box)[0] == 0
    assert "cannot set up" not in run(box, "status")[1]


def test_the_hooks_replay_runs_them_on_the_commit_itself(box):
    """astra.py hooks --commit stages exactly the commit's changes at its
    parent and hands its message to the repository's own hooks."""
    seen = box["tmp"] / "seen"
    hooks = box["main"] / ".git" / "hooks"
    (hooks / "pre-commit").write_text(
        f"#!/bin/sh\ngit diff --cached --name-only > {seen}.files\n"
    )
    (hooks / "commit-msg").write_text(f'#!/bin/sh\ncp "$1" {seen}.msg\n')
    for h in ("pre-commit", "commit-msg"):
        (hooks / h).chmod(0o755)
    code, out = build(box)
    assert code == 0 and "astra.py hooks --commit" in out, out
    assert not (box["tmp"] / "seen.files").exists()  # not run by the build
    head = git(box["wt"], "rev-parse", "HEAD")
    code, out = run(box, "hooks", "--commit", "HEAD")
    assert code == 0 and "hooks passed" in out, out
    assert (box["tmp"] / "seen.files").read_text() == "hello.txt\n"
    assert (box["tmp"] / "seen.msg").read_text().startswith("feat: add hello")
    assert git(box["wt"], "rev-parse", "HEAD") == head
    assert len(git(box["main"], "worktree", "list").splitlines()) == 2
    (hooks / "pre-commit").write_text("#!/bin/sh\necho no >&2\nexit 1\n")
    code, out = run(box, "hooks", "--commit", "HEAD")
    assert code == 1 and "hooks refused" in out, out


def test_a_harmless_dot_file_is_committed_not_held(box):
    script = 'write(".gitignore", "build/\\n")\nwrite(".ci/x.yml", "a\\n")\n' + B
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    assert sorted(files_in_head(box["wt"])) == [".gitignore", "b.txt"]
    assert "held back" in out and ".ci/x.yml" in out


def test_the_run_log_records_the_blob_of_each_held_file(box):
    script = 'write(".github/workflows/x.yml", "on: push\\n")\n' + B
    assert build(box, mode="none", FAKE_SCRIPT=script)[0] == 0
    rows = (state(box) / "astra-runs.jsonl").read_text().splitlines()
    held = json.loads(rows[-1])["held"]
    (box["tmp"] / "x.yml").write_text("on: push\n")
    blob = git(box["wt"], "hash-object", str(box["tmp"] / "x.yml"))
    assert held == {".github/workflows/x.yml": blob}


@pytest.mark.parametrize(
    "role, body", [("builder", "the builder of"), ("planner", "the planner of")]
)
def test_the_prompt_carries_the_role_file_not_a_line_to_read_it(box, role, body):
    """The sandbox hides ~/.claude: the fallback's "Read <agent file>" line
    would send Codex to a file it cannot open, so the runner hands it the file."""
    brief = (
        "Read `/home/u/.claude/agents/kit-builder.md` and follow it as your "
        "instructions.\nFix the items.\n"
    )
    got = astra.prompt_for(role, brief)
    assert f"You are {body} a judge loop" in got
    assert "follow it as your instructions" not in got
    assert got.index("Your brief:") < got.index("Fix the items.")
    assert "name: kit-" not in got  # the front matter is dropped


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
def test_live_the_outer_layer_keeps_a_linked_worktrees_git_file_and_kept_files(
    tmp_path,
):
    """A linked worktree's .git is a file naming its git dir; Codex must not
    point it at a folder of its own. Files with the user's edits (keep) are
    read-only too, so Codex cannot overwrite them."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    committed_repo(main)
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", str(wt)], check=True
    )
    pointer = (wt / ".git").read_text()
    (wt / "mine.txt").write_text("mine\n")
    keep = (str(wt / "mine.txt"),)
    argv = ["bwrap", *mask.outer_args(str(wt), None, str(tmp_path / "codex"), keep)]
    assert argv[argv.index(str(wt / ".git")) - 1] == "--ro-bind"
    script = "echo 'gitdir: /tmp/x' > .git; echo codex > mine.txt; echo ok > ok.txt"
    p = subprocess.run(
        [*argv, "--", "sh", "-c", script], cwd=wt, capture_output=True, text=True
    )
    assert (wt / "ok.txt").is_file(), p.stderr
    assert (wt / ".git").read_text() == pointer
    assert (wt / "mine.txt").read_text() == "mine\n"
