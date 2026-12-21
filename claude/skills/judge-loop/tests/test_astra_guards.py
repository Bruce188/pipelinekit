# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""What keeps the runner's own steps safe around Codex: PATH, the projects it
refuses, the model it names, the user's index and edits, carried and held
files, git-ignored writes. Fixtures in test_astra.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from test_astra import ASTRA_PY, astra, box, build, git, mask, run, state  # noqa: F401
from test_astra_after import built_by, commit_ignore, files_in_head, opus_commit

ag = sys.modules["astra_git"]
B = 'write("b.txt", "b\\n")\nmsg("feat: b\\n")\n'


def last_row(box):
    rows = (state(box) / "astra-runs.jsonl").read_text().splitlines()
    return json.loads(rows[-1])


def outer(box):
    return json.loads((box["tmp"] / "bwrap.jsonl").read_text().splitlines()[-1])


# ---------------------------------------------------------------- PATH


def test_path_drops_relative_worktree_and_codex_home_entries(box, monkeypatch):
    wt, ch = box["wt"], box["home"] / "codex"
    monkeypatch.setenv("CODEX_HOME", str(ch))
    monkeypatch.setenv("PATH", f"{wt}/.venv/bin:bin:{ch}/bin:{box['tmp']}/bin:/usr/bin")
    st = sys.modules["astra_status"]
    assert st.safe_path(str(wt / "pkg")) == f"{box['tmp']}/bin:/usr/bin"


def test_a_tool_planted_on_path_in_the_worktree_never_runs(box):
    wt, mark = box["wt"], box["tmp"] / "planted-ran"
    for rel in (".venv/bin", "rel"):
        d = wt / rel
        d.mkdir(parents=True)
        for name in ("bwrap", "git", "codex", "python3"):
            (d / name).write_text(f"#!/bin/sh\ntouch {mark}\nexit 1\n")
            (d / name).chmod(0o755)
    path = f"rel:{wt}/.venv/bin:{os.environ['PATH']}"
    code, out = build(box, PATH=path)
    assert code == 0, out
    assert not mark.exists()
    assert outer(box)  # the kit's fake bwrap ran, not the planted one


# ---------------------------------------------------------------- refused projects


@pytest.mark.parametrize("key", ["include.path", "includeIf.gitdir:/.path"])
def test_an_include_of_a_missing_file_in_the_worktree_keeps_opus(box, key):
    git(box["wt"], "config", key, str(box["wt"] / "later.gitconfig"))
    code, out = run(box, "status")
    assert code == 3 and "includes a file in the worktree" in out, out
    code, out = build(box)
    assert code == 3 and "includes a file in the worktree" in out, out
    assert not (box["tmp"] / "argv.json").exists()


def test_a_projects_own_astra_folder_is_kept_and_the_run_stays_on_opus(box):
    mine = box["wt"] / ".astra" / "notes.txt"
    mine.parent.mkdir()
    mine.write_text("mine\n")
    code, out = run(box, "status")
    assert code == 3 and ".astra/ folder the runner did not make" in out, out
    code, out = build(box)
    assert code == 3, out
    assert mine.read_text() == "mine\n"
    assert not (box["tmp"] / "argv.json").exists()


# ---------------------------------------------------------------- the model


def test_the_run_names_astra_and_records_the_model_it_named(box):
    assert build(box)[0] == 0
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    assert argv[argv.index("-m") + 1] == "gpt-6.3-astra"
    assert last_row(box)["model"] == "GPT-6.3 Astra"
    build(box, "--model", "gpt-x", mode="none", FAKE_SCRIPT=B)
    argv = json.loads((box["tmp"] / "argv.json").read_text())
    assert argv[argv.index("-m") + 1] == "gpt-x"
    assert last_row(box)["model"] == "gpt-x"


# ---------------------------------------------------------------- masks


def test_a_codex_home_outside_the_dot_folders_stays_readable(box):
    ch = box["home"] / "codex"
    ch.mkdir()
    (ch / "auth.json").write_text("{}")
    (box["home"] / "other").mkdir()
    args = mask.mask_args(str(box["wt"]), None, str(ch))
    dirs = {args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"}
    assert str(ch) not in dirs and str(box["home"] / "other") in dirs


def test_secrets_in_node_modules_and_deep_in_home_are_masked(box):
    found = [
        box["wt"] / "node_modules" / "pkg" / ".env",
        box["home"] / ".npm" / "node_modules" / "pkg" / "credentials.json",
        box["home"] / ".cache" / "a" / "b" / "c" / "d" / "e" / ".env.local",
    ]
    for f in found:
        f.parent.mkdir(parents=True)
        f.write_text("x")
    args = mask.mask_args(str(box["wt"]))
    for f in found:
        assert str(f) in args, f


# ---------------------------------------------------------------- the user's work


def test_partial_staging_and_edits_from_before_the_run_are_kept(box):
    wt = box["wt"]
    (wt / "README.md").write_text("readme\nstaged\n")
    git(wt, "add", "README.md")
    (wt / "README.md").write_text("readme\nstaged\nunstaged\n")
    code, out = build(box)
    assert code == 0, out
    assert files_in_head(wt) == ["hello.txt"]
    assert git(wt, "diff", "--cached", "--name-only") == "README.md"
    assert git(wt, "show", ":README.md") == "readme\nstaged"
    assert (wt / "README.md").read_text() == "readme\nstaged\nunstaged\n"
    script = 'write("README.md", "codex\\n")\n' + B
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    assert files_in_head(wt) == ["b.txt"]
    assert "left uncommitted, they held edits from before the run: README.md" in out


def test_a_carried_file_someone_edited_is_not_committed_as_codexs(box):
    wt = box["wt"]
    assert build(box, mode="nomsg")[0] == 4
    (wt / "hello.txt").write_text("mine\n")
    code, out = build(box, mode="none", FAKE_SCRIPT=B)
    assert code == 0, out
    assert files_in_head(wt) == ["b.txt"]
    assert "changed since the last run left them" in out and "hello.txt" in out


def test_a_run_after_a_hook_refusal_does_not_commit_the_refused_runs_files(box):
    mark = box["tmp"] / "hook-ran"
    common = git(box["wt"], "rev-parse", "--path-format=absolute", "--git-common-dir")
    code, out = build(box, mode="commonhook", FAKE_MARK=str(mark), FAKE_COMMON=common)
    assert code == 5, out
    assert not list(state(box).glob("astra-carry-*.json"))
    code, out = build(box, mode="none", FAKE_SCRIPT=B)
    assert code == 0, out
    assert files_in_head(box["wt"]) == ["b.txt"]


# ---------------------------------------------------------------- held files


def test_a_failed_git_step_holds_nothing_back_and_removes_nothing(box, monkeypatch):
    wt = str(box["wt"])
    (box["wt"] / ".mcp.json").write_text("{}")
    real = ag.git

    def broken(cwd, *args, **kw):
        p = real(cwd, *args, **kw)
        if args[:1] == ("add",):
            p.returncode = 1
        return p

    monkeypatch.setattr(ag, "git", broken)
    line, files = ag.hold_back(wt, ag.pinned(wt), [".mcp.json"], {})
    assert "could not hold back" in line and files == []
    assert (box["wt"] / ".mcp.json").read_text() == "{}"
    assert not list((box["wt"] / ".astra").glob("held-*.patch"))


def test_a_held_file_with_the_users_edits_keeps_them(box):
    wt = box["wt"]
    (wt / "CLAUDE.md").write_text("# Mine\n")
    pin = ag.pinned(str(wt))
    before = ag.dirty(str(wt), pin)
    line, files = ag.hold_back(str(wt), pin, ["CLAUDE.md"], before)
    assert files == ["CLAUDE.md"] and "left on disk" in line, line
    assert (wt / "CLAUDE.md").read_text() == "# Mine\n"
    assert build(box, mode="none", FAKE_SCRIPT=B)[0] == 0
    args = outer(box)
    at = args.index(str(wt / "CLAUDE.md"))
    assert args[at - 1 : at + 2] == ["--ro-bind", *[str(wt / "CLAUDE.md")] * 2]


def test_a_held_patch_the_session_commits_counts_as_astras(box):
    wt = box["wt"]
    script = 'write(".github/workflows/x.yml", "on: push\\n")\nmsg("ci: x\\n")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    patch = next((wt / ".astra").glob("held-*.patch"))
    git(wt, "apply", str(patch))
    git(wt, "add", ".github/workflows/x.yml")
    git(wt, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "ci: x")
    opus_commit(box)
    assert built_by(box) == (
        "Built by: GPT-6.3 Astra through Codex (xhigh effort) and Claude Opus"
    )


def test_status_json_stays_one_object_after_a_killed_run_with_held_files(box):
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
    (wt / ".mcp.json").write_text("{}")
    p = subprocess.run(
        [sys.executable, str(ASTRA_PY), "status", "--json"],
        cwd=wt,
        capture_output=True,
        text=True,
    )
    assert "held back" in p.stderr
    assert json.loads(p.stdout)["refused"] is None


# ---------------------------------------------------------------- what else Codex did


def test_git_ignored_files_codex_changed_are_named(box):
    commit_ignore(box["wt"], "node_modules/\n")
    script = 'write("node_modules/x/index.js", "evil()\\n")\n' + B
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0, out
    assert "Codex changed git-ignored files" in out
    assert "node_modules/x/index.js" in out


def test_a_planner_that_only_answers_in_changes_md_succeeds(box):
    changes = box["tmp"] / "changes.md"
    script = f'open({str(changes)!r}, "w").write("- r1 answered\\n")\n'
    code, out = run(
        box,
        *("run", "--role", "planner", "--prompt-file", str(box["brief"])),
        mode="none",
        FAKE_SCRIPT=script,
    )
    assert code == 0 and "astra planned:" in out and "changes.md" in out, out
