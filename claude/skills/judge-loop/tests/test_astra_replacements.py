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
    script = f"import subprocess\np = {name!r}\nos.unlink(p)\n"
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


@pytest.mark.parametrize("conversion", ["input", "ident", "text=auto", "true"])
def test_conversion(box, conversion):  # noqa: F811
    wt = box["wt"]
    name = ".github/a"
    head = track(wt, name)
    if conversion in ("true", "input"):
        git(wt, "config", "core.autocrlf", conversion)
        if conversion == "true":
            (wt / name).write_bytes(b"original\r\n")
            git(wt, "add", name)
    else:
        (box["main"] / ".git/info/attributes").write_text("* " + conversion + "\n")
    data = "$Id: made up $\n" if conversion == "ident" else "new\r\n"
    code, out = build(box, FAKE_SCRIPT=f"write({name!r}, {data!r})")
    if conversion == "true":
        assert code == 0 and list((wt / ".astra").glob("held-*.patch")), out
        return
    assert code == 5 and "move each" in out and name in out, out
    assert git(wt, "rev-parse", "HEAD") == head
    assert not list((wt / ".astra").glob("held-*.patch"))
    assert (wt / name).read_bytes() == data.encode()
    objects = subprocess.check_output(
        ["git", "cat-file", "--batch-all-objects", "--batch"], cwd=wt
    )
    assert (b"$Id$" if conversion == "ident" else b"new\n") not in objects
    away = box["tmp"] / "away"
    follow(Action.MOVE, wt / name, away)
    assert run(box, "status")[0] == 0
    assert (wt / name).read_text() == "original\n"
    away.rename(wt / "saved")
    assert run(box, "status")[0] == 0


@pytest.mark.skipif(os.geteuid() == 0, reason="requires ordinary permissions")
def test_hook_access_first(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "scripts")
    folder = wt / "scripts/p"
    item = folder / "x"
    code, out = build(box, FAKE_SCRIPT='write("scripts/p/x", "work", 0)')
    assert code == 5 and "chmod u+rw" in out and "move each" not in out, out
    follow(Action.ACCESS, item, None)
    code, out = run(box, "status")
    assert "scripts/p" in out and "move each" in out, out
    away = box["tmp"] / "away"
    follow(Action.MOVE, folder, away)
    assert run(box, "status")[0] == 0
    away.rename(folder)
    assert item.read_text() == "work"
    item.chmod(0)
    code, out = run(box, "status")
    assert code == 3 and "chmod u+rw" in out and "scripts/p/x" in out, out
    item.chmod(0o600)
    assert run(box, "status")[0] == 0


@pytest.mark.parametrize(
    "kind", ["repo", "unborn", "folder", "ignored", "secret", "around"]
)
def test_ordinary_directory(box, kind):  # noqa: F811
    wt = box["wt"]
    around = kind == "around"
    name = "conf/a" if around else "conf"
    head = track(wt, name)
    script = replace("conf", kind)
    if around:
        script = (
            'import subprocess\nsubprocess.run(["git", "init", "-q", "conf"], check=True)\n'
            'write("conf/a", "payload")'
        )
    code, out = build(box, FAKE_SCRIPT=script)
    private(box, out)
    assert (wt / ("conf/a" if around else "conf/work")).read_text() == "payload"
    if kind == "secret":
        assert code == 5 and "[astra.never-stage]" in out, out
        assert git(wt, "rev-parse", "HEAD") == head
    else:
        assert code == 0 and git(wt, "show", "HEAD:hello.txt") == "hello", out
        if kind in ("repo", "unborn", "around"):
            assert "left uncommitted" in out and name in out and "conf/" in out, out
            assert git(wt, "show", "HEAD:" + name) == "original"
        else:
            assert git(wt, "show", "HEAD:conf/work") == "payload"
    assert run(box, "status")[0] == 0


@pytest.mark.skipif(os.geteuid() == 0, reason="requires ordinary permissions")
def test_closed_source(box):  # noqa: F811
    name = "src/" + "d" * 123
    path = box["wt"] / name
    script = f'write("{name}/x", "work")\nos.chmod("{name}", 0)'
    try:
        for code, out in (build(box, FAKE_SCRIPT=script), run(box, "status")):
            assert code in (4, 5) and name in out and "chmod u+rwx" in out, out
    finally:
        path.chmod(0o700)
    assert run(box, "status")[0] == 0
    assert (path / "x").read_text() == "work"
