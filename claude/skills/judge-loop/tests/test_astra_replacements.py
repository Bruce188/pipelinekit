"""Follow status through replacements of tracked entries."""

import os
import subprocess

import pytest
from test_astra import box, build, git, run  # noqa: F401
from test_astra_advice import Action, follow

SECRET = "fictional-only-514"


def track(wt, name):
    path = wt / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text("original\n")
    git(wt, "add", "-f", name)
    git(wt, "commit", "-qm", "test: track path")
    return git(wt, "rev-parse", "HEAD")


def replace(name, kind):
    script = f'import subprocess\np = {name!r}\nos.unlink(p)\n'
    if kind in ("repo", "unborn"):
        script += 'subprocess.run(["git", "init", "-q", p], check=True)\n'
        if kind == "repo":
            script += 'subprocess.run(["git", "-C", p, "commit", "--allow-empty", "-qm", "start"], check=True)\n'
    if kind in ("secret", "ignored"):
        script += f'write(p + "/.env", {SECRET!r})\n'
        if kind == "ignored":
            script += 'write(p + "/.gitignore", ".env\\n")\n'
    return script + 'write(p + "/work", "payload")\n'


def private(box, out):
    assert SECRET not in out
    for folder in ("wt/.astra", "state", "home"):
        for path in (box["tmp"] / folder).rglob("*"):
            if path.is_file() and not path.is_symlink():
                assert SECRET.encode() not in path.read_bytes(), path
    objects = subprocess.check_output(
        ["git", "cat-file", "--batch-all-objects", "--batch"], cwd=box["wt"]
    )
    assert SECRET.encode() not in objects


@pytest.mark.parametrize("root", [".claude", ".github", ".githooks"])
@pytest.mark.parametrize("kind", ["repo", "unborn", "secret", "ignored", "folder"])
def test_directory(box, root, kind):  # noqa: F811
    wt = box["wt"]
    name = root + "/a"
    head = track(wt, name)
    code, out = build(box, FAKE_SCRIPT=replace(name, kind))
    private(box, out)
    assert code == 5 and name in out and "move each" in out, out
    assert git(wt, "rev-parse", "HEAD") == head
    away = box["tmp"] / "away"
    follow(Action.MOVE, wt / name, away)
    assert (away / "work").read_text() == "payload"
    if kind in ("secret", "ignored"):
        assert (away / ".env").read_text() == SECRET
    code, out = run(box, "status")
    assert code == 0 and (wt / name).read_text() == "original\n", out
    away.rename(wt / "recovered")
    code, out = run(box, "status")
    assert code == 0, out
    private(box, out)
