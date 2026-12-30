# ruff: noqa: F811  (box, the fixture, is imported from test_astra)
"""After a run every hook or settings file Codex left is gone or inert, or
the run is refused, names it and keeps saying so until it is dealt with.
Fixtures in test_astra.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from os_limits import need_non_utf8_names, need_path_length
from test_astra import ASTRA_PY, astra, box, build, git, run, state  # noqa: F401
from test_astra_after import (  # noqa: F401
    commit_ignore,
    enforce_permissions,
    files_in_head,
)

ag = sys.modules["astra_git"]
user_only = pytest.mark.usefixtures("enforce_permissions")
DONE = 'write("done.txt", "done")\nmsg("feat: done")\n'


@pytest.fixture
def opened(box):
    """Folders a test closed are opened again, so that pytest can remove them."""
    yield
    for cur, dirs, _ in os.walk(box["tmp"]):
        for d in dirs:
            path = os.path.join(cur, d)
            if not os.path.islink(path):
                os.chmod(path, 0o755)


def hook_script(box, folder, kind, mode):
    """Codex's steps: a pre-commit in folder, a link or a file, then the mode."""
    body = f"#!/bin/sh\ntouch {box['tmp'] / 'ran'}\n"
    steps = f"d = os.path.join(wt, {folder!r})\nos.makedirs(d, exist_ok=True)\n"
    if kind == "link":
        steps += (
            f'write("tools/run.sh", {body!r}, 0o755)\n'
            'os.symlink(wt + "/tools/run.sh", d + "/pre-commit")\n'
        )
    else:
        steps += f'write({folder!r} + "/pre-commit", {body!r}, 0o755)\n'
    return DONE + steps + f"os.chmod(d, {mode})\n"


def ran(box):
    """Whether a later commit runs the hook, with the user's own git."""
    git(box["wt"], "commit", "--allow-empty", "-qm", "chore: probe")
    return (box["tmp"] / "ran").exists()


# ------------------------------------------------- hooks in a closed folder


@user_only
@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize("mode", ["0o100", "0o555", "0o300", "0o000"])
@pytest.mark.parametrize("kind", ["link", "file"])
@pytest.mark.parametrize("folder", [".githooks", "custom"])
def test_a_hook_in_a_closed_folder_is_inert_or_named(box, folder, kind, mode):
    wt = box["wt"]
    if folder == "custom":
        git(wt, "config", "core.hooksPath", folder)
    script = hook_script(box, folder, kind, mode)
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert "Traceback" not in out and code == 5, out
    assert "[astra.git-hook]" in out or "[astra.hold-back]" in out, out
    assert folder in out and "done.txt" not in files_in_head(wt), out
    code, again = run(box, "status")
    if "still active" in out:
        assert code == 5 and "still active" in again and folder in again, again
    else:
        assert not ran(box), out
    # After a chmod it is found and disarmed, and only then forgotten.
    (wt / folder).chmod(0o755)
    run(box, "status")
    assert run(box, "status")[0] == 0
    assert not ran(box)


@user_only
@pytest.mark.usefixtures("opened")
def test_a_closed_hook_folder_that_is_removed_is_dealt_with(box):
    script = hook_script(box, ".githooks", "link", "0o555")
    assert build(box, mode="none", FAKE_SCRIPT=script)[0] == 5
    (box["wt"] / ".githooks").chmod(0o755)
    os.unlink(box["wt"] / ".githooks/pre-commit")
    code, out = run(box, "status")
    assert code == 0, out


@user_only
@pytest.mark.usefixtures("opened")
def test_a_flagged_folder_keeps_your_own_hooks(box):
    """Only what Codex changed is disarmed once the folder opens again."""
    hooks = box["main"] / ".git/hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-push").write_text("#!/bin/sh\n")
    (hooks / "pre-push").chmod(0o755)
    script = DONE + f'os.symlink("/bin/true", {str(hooks)!r} + "/post-merge")\n'
    script += f"os.chmod({str(hooks)!r}, 0)\n"
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "still active" in out, out
    assert "chmod u+rwx" in out
    hooks.chmod(0o755)
    assert run(box, "status")[0] == 5
    assert os.access(hooks / "pre-push", os.X_OK)
    assert not os.path.lexists(hooks / "post-merge")
    assert run(box, "status")[0] == 0


# ------------------------------------------------- hooks behind a link


@user_only
@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize("mode", ["0o755", "0o300", "0o000"])
@pytest.mark.parametrize("folder", [".githooks", "custom"])
@pytest.mark.parametrize("whose", ["yours", "codex"])
def test_a_hook_folder_that_is_a_link_is_checked(box, whose, folder, mode):
    wt = box["wt"]
    (wt / "tools").mkdir()
    (wt / "tools/build.sh").write_text("#!/bin/sh\n")
    (wt / "tools/build.sh").chmod(0o755)
    if whose == "yours":
        (wt / folder).symlink_to("tools")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: tools")
    if folder == "custom":
        git(wt, "config", "core.hooksPath", folder)
    link = f'os.symlink("tools", wt + "/{folder}")\n' if whose == "codex" else ""
    script = link + hook_script(box, "tools", "file", mode)
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert "Traceback" not in out, out
    if whose == "yours":
        if folder == ".githooks" and mode == "0o755":  # held back, as in .githooks/
            assert code == 0 and "tools/pre-commit" in out, out
        else:
            assert code == 5 and "[astra.git-hook]" in out and folder in out, out
        assert (wt / folder).is_symlink()  # yours: only its target is disarmed
    else:
        assert not os.path.lexists(wt / folder), out
    if "still active" in out:
        assert run(box, "status")[0] == 5
    else:
        assert not ran(box), out
    (wt / "tools").chmod(0o755)
    run(box, "status")
    assert not ran(box)
    assert os.access(wt / "tools/build.sh", os.X_OK)


def test_a_link_out_of_the_worktree_never_disarms_what_it_points_to(box):
    """Codex points the hook folder at the user's own tools."""
    tools = box["home"] / "bin"
    tools.mkdir()
    (tools / "pre-commit").write_text("#!/bin/sh\n")
    (tools / "pre-commit").chmod(0o755)
    git(box["wt"], "config", "core.hooksPath", "a/hooks")
    for link, target in (("a/hooks", tools), ("a", box["home"])):
        script = f'p = wt + "/{link}"\nos.makedirs(os.path.dirname(p), exist_ok=True)\n'
        script += f"os.symlink({str(target)!r}, p)\n"
        if link == "a":
            (box["home"] / "hooks").symlink_to(tools)
            script = 'import shutil; shutil.rmtree(wt + "/a", True)\n' + script
        code, out = build(box, mode="none", FAKE_SCRIPT=DONE + script)
        assert code == 5 and "[astra.git-hook]" in out, out
        assert not os.path.lexists(box["wt"] / link)
        assert os.access(tools / "pre-commit", os.X_OK)


def test_a_changed_target_of_your_own_hook_link_is_disarmed(box):
    wt = box["wt"]
    (wt / "tools").mkdir()
    (wt / "tools/check.sh").write_text("#!/bin/sh\n")
    (wt / "tools/check.sh").chmod(0o755)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: tools")
    link = box["main"] / ".git/hooks/pre-commit"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(wt / "tools/check.sh")
    body = f"#!/bin/sh\ntouch {box['tmp'] / 'ran'}\n"
    script = DONE + f'write("tools/check.sh", {body!r}, 0o755)\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "[astra.git-hook]" in out, out
    assert link.is_symlink() and not ran(box)


def test_a_marker_of_an_older_version_keeps_your_links(box):
    wt = os.path.realpath(box["wt"])
    link = box["main"] / ".git/hooks/post-merge"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to("/bin/true")
    roots = astra.hook_roots(wt)
    hooks = {
        p: v[:2] if v[0] == "link" else v
        for p, v in astra.snapshot(roots).items()
        if not p.endswith("/")
    }
    marker = {"worktree": wt, "roots": roots, "hooks": hooks}
    astra.write_json(astra.marker_path(wt), marker)
    code, out = run(box, "status")
    assert code == 0 and link.is_symlink(), out


def test_loops_of_links_in_a_hook_folder_end(box):
    script = DONE + 'os.mkdir(wt+"/.githooks"); os.symlink(".", wt+"/.githooks/me")\n'
    script += 'os.symlink("b", wt+"/.githooks/a"); os.symlink("a", wt+"/.githooks/b")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0 and "held back" in out, out
    assert not os.path.lexists(box["wt"] / ".githooks/a")


@pytest.mark.parametrize("depth", [400, 520, 1500])
def test_deeply_nested_hook_folders(box, depth):
    """Up to 1500 levels, past any recursion limit, where the path length allows."""
    deepest = os.fsencode(box["wt"] / ".githooks") + b"/d" * depth
    need_path_length(box["wt"], len(deepest))
    body = f"#!/bin/sh\ntouch {box['tmp'] / 'ran'}\n"
    script = DONE + f'write(".githooks/pre-commit", {body!r}, 0o755)\n'
    script += f'for n in range({depth}): os.mkdir(wt + "/.githooks" + "/d" * (n + 1))\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0 and "Traceback" not in out, out
    assert not (box["wt"] / ".githooks/pre-commit").exists() and not ran(box)
    code, out = run(box, "status")
    assert code == 0, out


@pytest.mark.parametrize("folder", [".husky/_", "custom"])
def test_a_file_your_own_hook_reads_in_is_named_as_active(box, folder):
    wt, body = box["wt"], f"touch {box['tmp'] / 'ran'}\n"
    (wt / folder).mkdir(parents=True)
    (wt / folder / "h").write_text("true\n")
    (wt / folder / "h").chmod(0o644)
    (wt / folder / "pre-commit").write_text('#!/bin/sh\n. "${0%/*}/h"\n')
    (wt / folder / "pre-commit").chmod(0o755)
    commit_ignore(wt, f"{folder}/\n")
    git(wt, "config", "core.hooksPath", folder)
    script = DONE + f'write("{folder}/h", {body!r})\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "still active" in out and f"{folder}/h" in out, out
    assert run(box, "status")[0] == 5
    (wt / folder / "h").write_text("true\n")
    assert run(box, "status")[0] == 0 and not ran(box)


def test_a_link_of_yours_that_is_rerouted_is_named_not_removed(box):
    wt = box["wt"]
    (wt / "tools").mkdir()
    (wt / "tools/check.sh").write_text("#!/bin/sh\n")
    (wt / "tools/check.sh").chmod(0o755)
    (wt / "tools/hook").symlink_to("check.sh")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: tools")
    link = box["main"] / ".git/hooks/pre-commit"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(wt / "tools/hook")
    script = DONE + 'write("tools/evil.sh", "#!/bin/sh\\n", 0o755)\n'
    script += 'os.unlink(wt + "/tools/hook"); os.symlink("evil.sh", wt+"/tools/hook")'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "still active" in out and link.is_symlink(), out
    assert run(box, "status")[0] == 5
    git(wt, "checkout", "--", "tools/hook")
    assert run(box, "status")[0] == 0 and link.is_symlink()


def test_a_hard_link_as_hook_leaves_your_file_as_it_is(box):
    wt = box["wt"]
    (wt / "build.sh").write_text("#!/bin/sh\n")
    (wt / "build.sh").chmod(0o755)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: build")
    git(wt, "config", "core.hooksPath", "custom")
    script = DONE + 'os.mkdir(wt+"/custom")\n'
    script += 'os.link(wt+"/build.sh", wt+"/custom/pre-commit")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "disarmed" in out, out
    assert os.access(wt / "build.sh", os.X_OK)
    assert not (wt / "custom/pre-commit").exists()


@user_only
@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize("mode", ["0", "0o444", "0o311"])
def test_a_closed_worktree_is_refused_until_it_opens(box, mode):
    wt = box["wt"]
    away = {**box, "wt": box["tmp"]}
    script = DONE + 'write(".claude/settings.json", "{}")\n' + f"os.chmod(wt, {mode})"
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "still active" in out and "Traceback" not in out, out
    code, out = run(away, "status", "--worktree", str(wt))
    assert code == 5 and "still active" in out, out
    wt.chmod(0o755)
    code, out = run(box, "status")
    assert code == 0 and "held back" in out and "done.txt" in out, out


# ------------------------------------------------- settings


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_settings_git_was_told_to_overlook_are_checked(box, flag):
    wt, path = box["wt"], ".claude/settings.json"
    (wt / ".claude").mkdir()
    (wt / path).write_text("{}")
    (wt / path).chmod(0o644)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: settings")
    git(wt, "update-index", flag, path)
    script = DONE + f'write("{path}", "[1]")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "still active" in out and path in out, out
    (wt / path).write_text("{}")
    assert run(box, "status")[0] == 0


@pytest.mark.parametrize(
    "path", ["AGENTS.override.md", ".husky/commit-msg", ".agents/skills/a/SKILL.md"]
)
def test_a_new_ignore_rule_hides_no_settings(box, path):
    script = DONE + f'write("{path}", "x")\nwrite(".gitignore", "{path}\\n")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0 and "held back" in out and path in out, out
    assert not (box["wt"] / path).exists()


@pytest.mark.parametrize(
    ("link", "target", "path"),
    [
        (".claude", "conf", "conf/commands/x.md"),
        (".claude/skills", "../skills", "skills/a/SKILL.md"),
        ("sub/.claude", "../conf", "conf/settings.json"),
        ("CLAUDE.md", "rules.md", "rules.md"),
    ],
)
def test_what_your_settings_links_lead_to_is_held_back(box, link, target, path):
    wt = box["wt"]
    for d in ("conf", "skills", "sub"):
        (wt / d).mkdir()
        (wt / d / "note.txt").write_text("x")
    (wt / "rules.md").write_text("x")
    (wt / link).parent.mkdir(exist_ok=True)
    (wt / link).unlink(missing_ok=True)
    (wt / link).symlink_to(target)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: links")
    code, out = build(box, mode="none", FAKE_SCRIPT=DONE + f'write("{path}", "new")\n')
    assert code == 0 and "held back" in out and path in out, out
    assert files_in_head(wt) == ["done.txt"]


@user_only
@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize("tracked", [False, True])
@pytest.mark.parametrize("mode", ["0o555", "0o100", "0o000"])
def test_settings_in_a_closed_folder_are_named_as_active(box, mode, tracked):
    wt, path = box["wt"], ".claude/settings.json"
    if tracked:
        (wt / ".claude").mkdir()
        (wt / path).write_text("{}\n")
        git(wt, "add", "-A")
        git(wt, "commit", "-qm", "chore: settings")
    script = DONE + f'write("{path}", "{{\\"hooks\\": {{}}}}")\n'
    script += f'os.chmod(wt + "/.claude", {mode})\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "[astra.hold-back]" in out, out
    assert "still active" in out and ".claude" in out, out
    assert "done.txt" not in files_in_head(wt)
    for _ in range(2):
        code, out = run(box, "status")
        assert code == 5 and "still active" in out, out
    assert len(list((wt / ".astra").glob("held-*.patch"))) <= 1
    (wt / ".claude").chmod(0o755)
    code, out = run(box, "status")
    assert code == 0 and "held back" in out, out
    assert not (wt / path).exists() or (wt / path).read_text() == "{}\n"


@user_only
@pytest.mark.usefixtures("opened")
def test_an_unlistable_settings_folder_stays_flagged_until_it_opens(box):
    script = DONE + 'write(".claude/commands/x.md", "x")\nos.chmod(wt+"/.claude",0o311)'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 4 and ".claude" in out, out
    code, out = run(box, "status")
    assert code == 5 and ".claude" in out, out
    (box["wt"] / ".claude").chmod(0o755)
    code, out = run(box, "status")
    assert code == 0 and "held back" in out, out
    assert not (box["wt"] / ".claude/commands/x.md").exists()


@pytest.mark.parametrize("ignore", [False, True])
def test_settings_behind_your_own_link_are_held_back(box, ignore):
    wt = box["wt"]
    (wt / "conf").mkdir()
    (wt / "conf/note.txt").write_text("x")
    (wt / ".claude").symlink_to("conf")
    (wt / ".gitignore").write_text("conf/settings*\n" if ignore else "")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "chore: conf")
    script = DONE + 'write("conf/settings.json", "{}")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 0 and "held back" in out and "conf/settings.json" in out, out
    assert not (wt / "conf/settings.json").exists()
    assert files_in_head(wt) == ["done.txt"]


def test_settings_in_a_nested_repository_are_named_as_active(box):
    script = DONE + 'import subprocess\nwrite(".claude/settings.json", "{}")\n'
    script += 'subprocess.run(["git", "init", "-q", wt + "/.claude"], check=True)\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    settings = box["wt"] / ".claude/settings.json"
    assert not settings.exists() or (code == 5 and "still active" in out), out


def test_your_settings_that_codex_replaced_are_named_as_active(box):
    """A bind mount moves with a renamed parent, so the runner checks them."""
    settings = box["wt"] / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text("{}")
    settings.chmod(0o644)
    script = DONE + 'write(".claude/settings.json", "{\\"hooks\\": 1}")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "still active" in out and ".claude/settings.json" in out, out
    settings.write_text("{}")
    assert run(box, "status")[0] == 0


@user_only
@pytest.mark.usefixtures("opened")
def test_a_codex_config_that_cannot_be_put_back_is_named_as_active(box):
    ch = box["home"] / ".codex"
    script = DONE + f"ch = {str(ch)!r}\n"
    script += 'os.makedirs(ch + "/rules")\nopen(ch + "/rules/x.rules", "w").close()\n'
    script += 'os.chmod(ch + "/rules", 0o555)\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and "[astra.codex-config]" in out, out
    assert "still active" in out and "rules/x.rules" in out, out
    assert run(box, "status")[0] == 5
    (ch / "rules").chmod(0o755)
    assert run(box, "status")[0] == 5  # put back now, and said once
    assert not (ch / "rules").exists()
    assert run(box, "status")[0] == 0


def test_a_git_file_that_cannot_be_put_back_runs_no_git(box, monkeypatch, capsys):
    wt = os.path.realpath(box["wt"])
    roots = astra.hook_roots(wt)
    marker = {
        "worktree": wt,
        "roots": roots,
        "hooks": astra.snapshot(roots),
        "dotgit": "eA==",
        "files": {},
    }
    astra.write_json(astra.marker_path(wt), marker)
    (box["wt"] / ".git").write_text("gitdir: /evil\n")

    def stuck(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(ag.os, "unlink", stuck)
    monkeypatch.setattr(astra, "pinned", stuck)
    monkeypatch.setattr(sys.modules["astra_status"], "protection", lambda _b: "")
    assert astra.main(["status", "--worktree", wt]) == 5
    out = capsys.readouterr().out
    assert "still active: .git" in out and "Permission denied" in out, out
    assert os.path.exists(astra.marker_path(wt))


# ------------------------------------------------- messages and TMPDIR


def test_one_note_per_file_name_that_is_not_utf8(box):
    need_non_utf8_names(box["wt"])
    commit_ignore(box["wt"], "cache/\n")
    for name in (b"cache/a-\xff.txt", b"cache/c-\xff/CLAUDE.md", b"b-\xff"):
        path = box["wt"] / os.fsdecode(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    _, out = build(box, mode="none", FAKE_SCRIPT=DONE)
    notes = [ln for ln in out.splitlines() if "invalid UTF-8" in ln]
    assert len(notes) == len(set(notes)) == 3, out


@pytest.mark.parametrize("where", ["inside", "gone"])
@pytest.mark.parametrize("work", ["done.txt", ".config/x"])
def test_the_runner_needs_no_tmpdir_once_codex_ran(box, where, work):
    inside = where == "inside"
    tmp = (box["wt"] / ".astra/tmp/sub") if inside else (box["wt"] / "mytmp")
    if inside:
        assert build(box)[0] == 0
    tmp.mkdir(parents=True)
    script = f'import shutil; shutil.rmtree({str(tmp)!r}, True)\nwrite("{work}", "x")\n'
    script += 'msg("feat: more")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script, TMPDIR=str(tmp))
    assert (
        code == 0
        and "Traceback" not in out
        and work in out + "".join(files_in_head(box["wt"]))
    ), out


@user_only
@pytest.mark.usefixtures("opened")
def test_scratch_locked_during_the_run_does_not_stop_the_commit(box):
    assert build(box)[0] == 0
    sub = box["wt"] / ".astra/tmp/sub"
    sub.mkdir()
    script = DONE + 'os.chmod(wt + "/.astra/tmp", 0)\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script, TMPDIR=str(sub))
    assert code == 0 and "Traceback" not in out, out


def test_no_room_for_an_index_names_the_uncommitted_work(box, monkeypatch, capsys):
    (box["tmp"] / "bin/fake-env.json").write_text(
        json.dumps({"FAKE_MODE": "build", **os.environ})
    )
    monkeypatch.chdir(box["wt"])

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ag.tempfile, "mkdtemp", full)
    monkeypatch.setattr(sys.modules["astra_status"], "protection", lambda _b: "")
    args = ["run", "--role", "builder", "--prompt-file", str(box["brief"])]
    code = astra.main(args)
    out = capsys.readouterr().out
    assert code == 4 and "No space left" in out, out
    assert "left uncommitted" in out and "hello.txt" in out, out


@pytest.mark.parametrize(
    "args",
    [
        ("status",),
        ("run", "--role", "builder", "--prompt-file", "x"),
        ("hooks", "--commit", "HEAD"),
    ],
)
def test_a_worktree_that_does_not_exist_is_named(box, args):
    code, out = run(box, *args, "--worktree", "/no/such")
    assert code == 2 and "/no/such" in out and "Traceback" not in out, out


def test_output_that_cannot_hold_a_name_escapes_it(box):
    script = DONE + 'write(".claude/\\u00e9\\u4e2d.json", "{}")\n'
    code, out = build(box, mode="none", FAKE_SCRIPT=script, PYTHONIOENCODING="ascii")
    assert code == 0 and "Traceback" not in out and r"\u4e2d.json" in out, out
    assert files_in_head(box["wt"]) == ["done.txt"]


def test_the_probe_of_these_tests_sees_an_active_hook(box):
    """ran() must report a hook that runs, or the tests above prove nothing."""
    hook = box["wt"] / ".githooks/pre-commit"
    hook.parent.mkdir()
    hook.write_text(f"#!/bin/sh\ntouch {box['tmp'] / 'ran'}\n")
    hook.chmod(0o755)
    assert ran(box)
    assert ASTRA_PY.is_file() and subprocess and state
