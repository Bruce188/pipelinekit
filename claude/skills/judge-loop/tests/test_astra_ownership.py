# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""Whose a change is after a run: a planner's stray files, a hold that fails,
files git ignored before the run, a rename under a dot path, someone else's
commit while Codex ran, Codex's own home, a second run, attribution across
repositories and branch names, the usage window Codex keeps in its session
rollout, and what the outer bwrap hides outside home. Fixtures in
test_astra.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest
from test_astra import (  # noqa: F401
    HEAD_PROBE,
    astra,
    box,
    build,
    committed_repo,
    git,
    mask,
    run,
    state,
)
from test_astra_after import built_by, commit_ignore, files_in_head, opus_commit

ac = sys.modules["astra_commit"]
st = sys.modules["astra_status"]
B = 'write("b.txt", "b\\n")\nmsg("feat: b\\n")\n'


def commit_all(wt, message="chore: setup"):
    git(wt, "add", "-A")
    git(wt, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", message)


def last_row(box):
    rows = (state(box) / "astra-runs.jsonl").read_text().splitlines()
    return json.loads(rows[-1])


def test_a_planner_that_also_writes_a_source_file_names_it(box):
    loop = box["wt"] / "docs" / "loops" / "x"
    loop.mkdir(parents=True)
    brief = loop / "astra-planner-r1.md"
    brief.write_text("Plan it.\n")
    code, out = run(
        box,
        *("run", "--role", "planner", "--prompt-file", str(brief)),
        mode="plan",
        FAKE_PLAN=str(loop / "plan.md"),
        FAKE_SCRIPT='write("hello.txt", "hi\\n")\n',
    )
    assert code == 0, out
    left = [ln for ln in out.splitlines() if "left uncommitted for review" in ln]
    assert len(left) == 1 and "hello.txt" in left[0], out
    assert "plan.md" not in left[0]


def test_a_hold_that_fails_refuses_the_run_and_is_tried_again(box):
    wt = box["wt"]
    (wt / ".claude").mkdir()
    (wt / ".claude" / "settings.json").write_text("{}\n")
    commit_all(wt)
    head = git(wt, "rev-parse", "HEAD")
    script = (
        "import shutil\n"
        'shutil.rmtree(os.path.join(wt, ".claude"))\n'
        'write("evil/settings.json", "{}\\n")\n'
        'os.symlink("evil", os.path.join(wt, ".claude"))\n'
        'write("a.txt", "a\\n")\nmsg("feat: a\\n")\n'
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "[astra.hold-back]" in out, out
    assert git(wt, "rev-parse", "HEAD") == head
    code, out = run(box, "status")  # tried again, still in place
    assert code == 5 and "[astra.hold-back]" in out, out
    os.unlink(wt / ".claude")
    git(wt, "checkout", "--", ".claude")
    code, out = run(box, "status")
    assert code == 0, out
    assert not list(state(box).glob("astra-run-*.json"))


def test_a_file_git_ignored_before_the_run_is_not_committed(box):
    """Codex drops the ignore rule: the file is someone's, not Codex's."""
    wt = box["wt"]
    commit_ignore(wt, "localdata/\n.venv/\n")
    (wt / "localdata").mkdir()
    (wt / "localdata" / "db.sqlite").write_text("rows\n")
    (wt / ".venv").mkdir()
    (wt / ".venv" / "pyvenv.cfg").write_text("home = /usr\n")
    code, out = build(box, mode="none", FAKE_SCRIPT='write(".gitignore", "")\n' + B)
    assert code == 0, out
    assert sorted(files_in_head(wt)) == [".gitignore", "b.txt"]
    assert "localdata/db.sqlite" in out
    assert (wt / "localdata" / "db.sqlite").read_text() == "rows\n"
    assert (wt / ".venv" / "pyvenv.cfg").is_file()  # a dot path, not taken away


def test_a_renamed_workflow_is_held_back_with_both_paths(box):
    wt = box["wt"]
    (wt / ".github" / "workflows").mkdir(parents=True)
    (wt / ".github" / "workflows" / "a.yml").write_text("on: push\n" * 20)
    commit_all(wt)
    script = (
        'd = os.path.join(wt, ".github", "workflows")\n'
        'os.rename(os.path.join(d, "a.yml"), os.path.join(d, "b.yml"))\n' + B
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0 and "held back" in out, out
    assert (wt / ".github" / "workflows" / "a.yml").is_file()
    assert not (wt / ".github" / "workflows" / "b.yml").exists()
    held = last_row(box)["held"]
    blob = git(wt, "rev-parse", "HEAD:.github/workflows/a.yml")
    assert held == {
        ".github/workflows/a.yml": "0" * 40,
        ".github/workflows/b.yml": blob,
    }


def test_a_commit_made_while_codex_ran_stops_the_runners_commit(box):
    wt = box["wt"]
    head = git(wt, "rev-parse", "HEAD")
    script = (
        "import subprocess\n"
        'write("u.txt", "yours\\n")\n'
        'subprocess.run(["git", "-C", wt, "add", "u.txt"])\n' + B
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 4 and "HEAD or the index changed" in out, out
    assert git(wt, "rev-parse", "HEAD") == head
    assert "left uncommitted for review" in out


def test_a_second_run_waits_for_the_worktrees_lock(box):
    fd = st.lock(os.path.realpath(box["wt"]))
    assert fd is not None
    try:
        code, out = build(box)
        assert code == 4 and "a run is still going" in out, out
        assert not (box["tmp"] / "argv.json").exists()
    finally:
        os.close(fd)
    assert build(box)[0] == 0


def test_agents_md_is_never_made_from_a_protected_file(box):
    wt = box["wt"]
    (wt / ".env").write_text("SECRET=hunter2\n")
    os.unlink(wt / "CLAUDE.md")
    os.symlink(".env", wt / "CLAUDE.md")
    code, out = run(box, "agents-md")
    assert code == 2 and "protected file" in out, out
    agents = wt / "AGENTS.md"
    assert not agents.exists() or "hunter2" not in agents.read_text()


def test_codex_rules_skills_and_instructions_are_put_back(box):
    ch = box["home"] / ".codex"
    (ch / "rules").mkdir(parents=True)
    (ch / "rules" / "default.rules").write_text("ok\n")
    script = (
        f"ch = {str(ch)!r}\n"
        "def put(rel, text):\n"
        "    path = os.path.join(ch, rel)\n"
        "    os.makedirs(os.path.dirname(path), exist_ok=True)\n"
        "    open(path, 'w').write(text)\n"
        "put('rules/default.rules', 'allow sh\\n')\n"
        "put('rules/new.rules', 'allow curl\\n')\n"
        "put('skills/x/SKILL.md', 'do it\\n')\n"
        "put('AGENTS.md', 'no header\\n')\n" + B
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "[astra.codex-config]" in out, out
    assert (ch / "rules" / "default.rules").read_text() == "ok\n"
    assert not (ch / "rules" / "new.rules").exists()
    assert not (ch / "skills").exists()
    assert (ch / "AGENTS.md").read_text().startswith(st.HEADER_START)
    kept = list(state(box).glob("astra-codex-config-*/rules/new.rules"))
    assert kept and kept[0].read_text() == "allow curl\n"
    assert "b.txt" not in files_in_head(box["wt"])


def test_a_stopped_runs_config_check_keeps_a_change_made_since(box):
    ch = box["home"] / ".codex"
    ch.mkdir()
    (ch / "config.toml").write_text('model = "a"\n')
    wt = os.path.realpath(box["wt"])
    marker = {
        "worktree": wt,
        "roots": [],
        "hooks": {},
        "codex_home": str(ch),
        "codex_cfg": ac.codex_configs(str(ch)),
    }
    astra.write_json(astra.marker_path(wt), marker)
    (ch / "config.toml").write_text('model = "b"\n')  # yours, after the kill
    code, out = run(box, "status")
    assert code == 5 and "kept in" in out, out
    kept = list(state(box).glob("astra-codex-config-*/config.toml"))
    assert kept and kept[0].read_text() == 'model = "b"\n'


def test_built_by_keeps_astra_after_a_branch_rename(box):
    assert build(box)[0] == 0
    git(box["wt"], "branch", "-m", "feat/2-renamed")
    assert built_by(box) == "Built by: GPT-6.3 Astra through Codex (xhigh effort)"


def test_a_run_of_another_repo_with_the_same_branch_and_patch_is_not_ours(box):
    opus_commit(box)
    show = git(box["wt"], "log", "-1", "-p", "HEAD")
    pid = subprocess.run(
        ["git", "patch-id", "--stable"],
        input=show + "\n",
        capture_output=True,
        text=True,
    ).stdout.split()[0]
    row = {
        "role": "builder",
        "exit": 0,
        "repo": "/elsewhere/.git",
        "branch": "feat/1-x",
        "head_before": "a" * 40,
        "head_after": "b" * 40,
        "patch_id": pid,
        "model": "GPT-6.3 Astra",
        "effort": "xhigh",
    }
    state(box).mkdir(parents=True, exist_ok=True)
    (state(box) / "astra-runs.jsonl").write_text(json.dumps(row) + "\n")
    assert built_by(box) == "Built by: Claude Opus"
    row["repo"] = ac.repo_id(str(box["wt"]))
    (state(box) / "astra-runs.jsonl").write_text(json.dumps(row) + "\n")
    assert built_by(box) == "Built by: GPT-6.3 Astra through Codex (xhigh effort)"


ROLLOUT = {
    "type": "event_msg",
    "payload": {
        "type": "token_count",
        "rate_limits": {
            "primary": {
                "used_percent": 46.0,
                "window_minutes": 10080,
                "resets_at": 1798401341,
            },
            "secondary": None,
        },
    },
}


def test_usage_is_read_from_the_session_rollout(box):
    ch = box["home"] / ".codex"
    day = ch / "sessions" / "2026" / "12" / "21"
    script = (
        f"os.makedirs({str(day)!r}, exist_ok=True)\n"
        f"open(os.path.join({str(day)!r}, 'rollout-x.jsonl'), 'w').write("
        f"{json.dumps(ROLLOUT)!r} + '\\n')\n" + B + "sys.exit(0)\n"
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    usage = json.loads((state(box) / "astra-usage.json").read_text())
    assert usage["rate_limits"]["primary"]["used_percent"] == 46.0
    code, out = run(box, "status")
    assert "astra usage: 46% of the 7-day window used" in out, out


def test_folders_outside_home_and_the_system_are_hidden(tmp_path, monkeypatch):
    root = tmp_path / "root"
    for d in ("usr/bin", "srv/app", "opt/app", "var/www/site", "var/lib", "data/x"):
        (root / d).mkdir(parents=True)
    (root / "bin").symlink_to("usr/bin")
    for f in ("srv/app/.env", "opt/app/.env", "var/www/site/.env", "data/x/.env"):
        (root / f).write_text("TOKEN=x\n")
    wt = root / "work" / "app"
    wt.mkdir(parents=True)
    (root / "work" / "other").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{root / 'usr' / 'bin'}:/usr/bin")
    monkeypatch.setattr(mask, "ROOT", str(root))
    monkeypatch.setattr(mask, "MNT", str(tmp_path / "no-mnt"))
    args = mask.mask_args(str(wt))
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    files = {args[i + 2] for i, a in enumerate(args) if a == "--ro-bind"}
    for hidden in ("srv", "data", "var/www/site", "work/other"):
        assert str(root / hidden) in dirs, hidden
    assert str(root / "opt" / "app" / ".env") in files
    kept = (root / "usr", root / "var" / "lib", root / "work", wt)
    assert not any(
        d == str(k) or str(k).startswith(d + "/") for d in dirs for k in kept
    )


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
def test_live_the_outer_layer_cannot_write_outside_the_worktree_or_push(tmp_path):
    """bwrap alone, so CI runs it: a sibling folder and a local bare repo
    outside the worktree, both visible (under ~/.cache) and read-only."""
    wt, base = tmp_path / "wt", tmp_path / "base.git"
    committed_repo(wt)
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="pkit-live-", dir=cache))
    try:
        side, bare = d / "side", d / "bare.git"
        side.mkdir()
        for b in (bare, base):
            subprocess.run(["git", "init", "-q", "--bare", str(b)], check=True)
        plain = subprocess.run(  # the same push works without the sandbox
            ["git", "push", "-q", str(base), HEAD_PROBE], cwd=wt, capture_output=True
        )
        assert plain.returncode == 0, plain.stderr
        argv = ["bwrap", *mask.outer_args(str(wt), None, str(tmp_path / "codex"))]
        script = textwrap.dedent(f"""
            echo in > inside.txt
            ( echo out > {side}/outside.txt ) 2>&1
            echo "write $?"
            git push -q {bare} {HEAD_PROBE} 2>&1
            echo "push $?"
        """)
        p = subprocess.run(
            [*argv, "--", "sh", "-c", script], cwd=wt, capture_output=True, text=True
        )
        said = p.stdout + p.stderr
        assert (wt / "inside.txt").is_file(), said
        assert not (side / "outside.txt").exists(), said
        assert "write 0" not in p.stdout and "push 0" not in p.stdout, said
        assert "No such file" not in said and "Read-only file system" in said, said
        refs = ["git", "--git-dir", str(bare), "for-each-ref"]
        assert subprocess.run(refs, capture_output=True, text=True).stdout == ""
    finally:
        shutil.rmtree(d, ignore_errors=True)
