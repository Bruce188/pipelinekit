"""Follow the recovery instructions printed after an Astra run."""

import os
import random
import socket
import sys

import pytest
from test_astra import astra, box, build, git, run  # noqa: F401

ordinary = pytest.mark.skipif(os.geteuid() == 0, reason="requires ordinary permissions")
nested = 'import subprocess\nsubprocess.run(["git", "init", "-q", "{}"], check=True)\n'


def test_nested_settings(box):  # noqa: F811
    script = nested.format(".claude/x") + 'write(".claude/x/work.py", "work")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "move" in out and "remove" not in out, out


@ordinary
@pytest.mark.parametrize("folder", [True, False])
def test_closed_settings(box, folder):  # noqa: F811
    path = ".claude/shut" if folder else ".claude/settings.json"
    script = f'write("{path + ("/work" if folder else "")}", "work")\n'
    try:
        code, out = build(box, FAKE_SCRIPT=script + f'os.chmod("{path}", 0)')
        assert code == 5 and "chmod" in out and "remove" not in out, out
    finally:
        (box["wt"] / path).chmod(0o700)


def live_hook(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "scripts")
    (wt / "scripts").mkdir()
    hook = wt / "scripts/pre-push"
    hook.write_text("#!/bin/sh\n")
    hook.chmod(0o755)
    git(wt, "add", "scripts")
    git(wt, "commit", "-qm", "chore: install hook")


def test_reading_a_helper_does_not_clear_it(box):  # noqa: F811
    live_hook(box)
    helper = box["wt"] / "scripts/a0"
    code, out = build(box, FAKE_SCRIPT='write("scripts/a0", "work")')
    assert code == 5 and helper.read_text() == "work"
    again, message = run(box, "status")
    assert again == 5 and "move each" in out and "move each" in message, out
    helper.rename(box["tmp"] / "kept")
    assert run(box, "status")[0] == 0


def test_patch_inventory(box):  # noqa: F811
    script = nested.format(".githooks/mod") + 'write(".githooks/a", "held")'
    code, out = build(box, FAKE_SCRIPT=script)
    patch = next(line for line in out.splitlines() if "held back for review in" in line)
    assert ".githooks/a" in patch and ".githooks/mod" not in patch, out
    assert "left on disk, in no patch: .githooks/mod/" in out


def test_readable_helper_with_pipe(box):  # noqa: F811
    live_hook(box)
    script = 'write("scripts/a0", "work")\nos.mkfifo("scripts/update")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "access" not in out and "move each" in out, out


ag = sys.modules["astra_git"]
Action = ag.Action
# Independent of the renderer: adding a verb or changing its text needs a walk.
TEXT = {
    Action.ACCESS: "restore access to each {} and run status to check again",
    Action.REMOVE: "remove each {} and run status",
    Action.RETRY: (
        "fix the patch error for each {} and run status to retry "
        "without deleting anything"
    ),
    Action.MOVE: (
        "move each {} outside the worktree and its hook folders, run status, "
        "then put back what you want to keep"
    ),
}
CASES = [
    ("common", "pipe", Action.REMOVE),
    ("scripts", "socket", Action.REMOVE),
    (".githooks", "empty", Action.REMOVE),
    ("scripts", "tree", Action.MOVE),
    ("scripts", "new", Action.MOVE),
    ("common", "mine", Action.MOVE),
    (".claude", "nested", Action.MOVE),
    (".claude", "mine", Action.REMOVE),
    (".claude", "link", Action.REMOVE),
    (".githooks", "mine", Action.REMOVE),
    (".claude", "failed", Action.RETRY),
]
PERMISSIONS = [
    (".claude", "closed", Action.ACCESS),
    (".claude", "locked", Action.ACCESS),
    (".claude", "parent", Action.ACCESS),
    ("common", "locked", Action.ACCESS),
    ("scripts", "closed", Action.ACCESS),
    (".githooks", "locked", Action.ACCESS),
]


def mixtures():
    for seed in range(5):
        rng = random.Random(seed)
        yield rng.sample(CASES[:7], 3) + [rng.choice(CASES[7:10])]


def follow(step, path, away):
    if step == Action.ACCESS:
        if not os.access(path.parent, os.W_OK):
            path.parent.chmod(0o755)
        else:
            path.chmod(0o700 if path.is_dir() else 0o600)
    elif step == Action.REMOVE:
        path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()
    elif step == Action.MOVE:
        path.rename(away)
    else:
        assert step == Action.RETRY  # the simulated disk has room again


@pytest.mark.parametrize(
    "states",
    [
        *[[row] for row in CASES],
        *(pytest.param([row], marks=ordinary) for row in PERMISSIONS),
        *mixtures(),
    ],
)
def test_walk_advice(box, states, monkeypatch):  # noqa: F811
    assert {a: a.value for a in Action} == TEXT
    assert {step for _, _, step in CASES + PERMISSIONS} == set(Action)
    wt = box["wt"]
    live_hook(box)
    common = box["main"] / ".git/hooks"
    for folder in (common, wt / ".githooks"):
        folder.mkdir(exist_ok=True)
        hook = folder / "pre-push"
        hook.write_text("#!/bin/sh\n")
        hook.chmod(0o755)
    paths = []
    for i, (root, kind, step) in enumerate(states):
        parent = common if root == "common" else wt / root
        parent.mkdir(exist_ok=True)
        name = {"empty": "update", "tree": "post-merge"}.get(kind, f"item{i}")
        path = parent / name
        if kind in ("mine", "link"):
            path.write_bytes(b"before")
        paths.append((path, kind, step))

    top = str(wt)
    astra.exclude(top, ("AGENTS.md", ".astra/"))
    roots = astra.hook_roots(top)
    pin = astra.pinned(top)
    marker = dict(
        worktree=top,
        roots=roots,
        hooks=astra.snapshot(roots),
        files=astra.dirty(top, pin),
    )
    head = git(wt, "rev-parse", "HEAD")
    copies = []
    for i, (path, kind, _step) in enumerate(paths):
        payload = f"work-{i}".encode()
        target = path
        if kind == "pipe":
            os.mkfifo(path)
            continue
        if kind == "socket":
            with socket.socket(socket.AF_UNIX) as sock:
                with monkeypatch.context() as m:
                    m.chdir(path.parent)
                    sock.bind(path.name)
            continue
        if kind == "empty":
            path.mkdir()
            continue
        if kind in ("tree", "nested", "closed"):
            path.mkdir()
            if kind == "nested":
                git(path, "init", "-q")
            target = path / "work"
        if kind == "link":
            path.unlink()
            path.symlink_to(payload.decode())
        else:
            target.write_bytes(payload)
        if kind in ("closed", "locked"):
            path.chmod(0)
        if kind == "parent":
            path.parent.chmod(0o555)
        copies.append((target, payload))

    def full(*args):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        if any(step == Action.RETRY for _, _, step in paths):
            patch.setattr(ag, "keep_patch", full)
        refusal, _, lines, _ = astra.secure(
            astra.marker_path(top), marker, "Codex", pin
        )
    out = "\n".join([refusal, *lines])
    assert refusal and git(wt, "rev-parse", "HEAD") == head, out
    moved = box["tmp"] / "moved"
    moved.mkdir()
    for path, _kind, step in paths:
        name = os.path.relpath(path, wt)
        line = next(
            (ln for ln in out.splitlines() if name in ln and "run status" in ln), ""
        )
        assert line, out
        verb, tail = TEXT[step].split("{}")
        assert verb in line and tail in line, out
        if step == Action.RETRY:
            assert "No space left" in out
        follow(step, path, moved / path.name)
    for _ in range(3):
        code, message = run(box, "status")
        if code == 0:
            break
        assert code == 5, message
        if "disarmed" not in message:
            assert "move each" in message and len(paths) == 1, message
            path = paths[0][0]
            assert os.path.relpath(path, wt) in message
            follow(Action.MOVE, path, moved / path.name)
    assert code == 0, message
    assert git(wt, "rev-parse", "HEAD") == head
    restored = box["tmp"] / "restored"
    restored.mkdir()
    for held in (wt / ".astra").glob("held-*.patch"):
        git(restored, "apply", str(held))
    for target, payload in copies:
        candidates = [
            target,
            moved / target.name,
            moved / target.parent.name / target.name,
        ]
        if target.is_relative_to(wt):
            candidates.append(restored / target.relative_to(wt))
        assert any(
            os.fsencode(os.readlink(p)) == payload
            if p.is_symlink()
            else p.is_file() and p.read_bytes() == payload
            for p in candidates
        ), (target, out)


@pytest.mark.parametrize("link", [False, True])
def test_an_old_blob_does_not_cover_a_new_edit(box, link):  # noqa: F811
    wt = box["wt"]
    path = wt / "changed"
    path.write_bytes(b"old")
    old = git(wt, "hash-object", "changed")
    if link:
        path.unlink()
        path.symlink_to("new")
    else:
        path.write_bytes(b"new")
    for kept in ({}, {"changed": ""}, {"changed": old}):
        step, _ = ag.action(str(path), "", kept, "changed")
        assert step == Action.MOVE


def test_scratch_hook_path_has_no_file_action(box):  # noqa: F811
    git(box["wt"], "config", "core.hooksPath", ".astra/tmp/hooks")
    for code, out in (build(box), run(box, "status")):
        assert code in (3, 5) and "cannot check git hooks" in out, out
        assert not any(text.partition("{}")[0] in out for text in TEXT.values())


def test_long_git_warnings_keep_the_reason_and_the_full_scan_path(capsys):
    path = "custom/" + "d/" * 1500
    warning = f"warning: could not open directory '{path}': Too many open files"
    pin = {"incomplete": {warning}, "git_notes": [warning] * 1500}
    ag.scan_notes(pin)
    message = capsys.readouterr().err
    assert len(message.encode()) < 4096
    assert "1499 more" in message and "Too many open files" in message
    assert path in message and ag.unlisted(pin) == [path.rstrip("/")]
