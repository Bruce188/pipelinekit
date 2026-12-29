"""Follow status through replacements of tracked entries."""

import os
import subprocess

import pytest
from os_limits import need_non_utf8_names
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
            script += (
                'subprocess.run(["git", "-C", p, "-c", "user.name=T", '
                '"-c", "user.email=t@example.com", "commit", "--allow-empty", '
                '"-qm", "start"], check=True)\n'
            )
    if kind in ("secret", "ignored"):
        script += f'write(p + "/.env", {SECRET!r})\n'
        if kind == "ignored":
            script += 'write(p + "/.gitignore", ".env\\n")\n'
    return script + 'write(p + "/work", "payload")\n'


def private(box, out):  # noqa: F811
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
    assert code == 5 and name in out and " move each" in out, out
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
    assert code == 5 and " move each" in out and name in out, out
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
    assert "scripts/p" in out and " move each" in out, out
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
            "import subprocess\n"
            'subprocess.run(["git", "init", "-q", "conf"], check=True)\n'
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


def switch(name, kind):
    if kind == "around":
        return (
            "import subprocess\n"
            f'subprocess.run(["git","init","-q","{name}"],check=True)\n'
            f'write("{name}/child","payload")\n'
        )
    prefix = f"p = {name!r}\n"
    if kind.startswith("tree"):
        prefix += 'os.unlink(p+"/child")\nos.rmdir(p)\n'
    else:
        prefix += "os.unlink(p)\n"
    return (
        prefix
        + {
            "tree-file": 'write(p,"payload")\n',
            "tree-link": 'os.symlink("payload",p)\n',
            "link": 'os.symlink("payload",p)\n',
            "pipe": "os.mkfifo(p)\n",
            "closed": 'write(p,"payload",0)\n',
            "locked": 'write(p+"/work","payload")\nos.chmod(p,0)\n',
        }[kind]
    )


@pytest.mark.parametrize("root", [".claude", ".github", ".githooks", "src"])
@pytest.mark.parametrize(
    "kind", ["link", "pipe", "tree-file", "tree-link", "around", "closed", "locked"]
)
def test_switch(box, root, kind):  # noqa: F811
    if kind in ("closed", "locked") and os.geteuid() == 0:
        pytest.skip("requires ordinary permissions")
    wt = box["wt"]
    name = root + "/a"
    tracked = name + "/child" if kind.startswith("tree") or kind == "around" else name
    head = track(wt, tracked)
    path = wt / name
    code, out = build(box, FAKE_SCRIPT=switch(name, kind))
    if root == "src":
        assert name in out or code == 0, out
        if kind in ("closed", "locked"):
            follow(Action.ACCESS, path, None)
        assert run(box, "status")[0] == 0
        if kind == "pipe":
            assert path.is_fifo()
        elif "link" in kind:
            assert os.readlink(path) == "payload"
        else:
            assert (
                {"around": path / "child", "locked": path / "work"}.get(kind, path)
            ).read_text() == "payload"
        return
    assert code == 5 and name in out and git(wt, "rev-parse", "HEAD") == head, out
    if kind in ("closed", "locked"):
        assert "chmod" in out, out
        follow(Action.ACCESS, path, None)
        code, out = run(box, "status")
    away = box["tmp"] / "away"
    if kind == "closed":
        (patch,) = (wt / ".astra").glob("held-*.patch")
        assert b"+payload" in patch.read_bytes()
    elif "link" in kind and root == ".githooks":
        assert not path.is_symlink()
        code, out = run(box, "status")
    else:
        assert " move each" in out and name in out, out
        follow(Action.MOVE, path, away)
        code, out = run(box, "status")
        if "link" in kind:
            assert os.readlink(away) == "payload"
        elif kind == "pipe":
            assert away.is_fifo()
        else:
            assert (
                {"around": away / "child", "locked": away / "work"}.get(kind, away)
            ).read_text() == "payload"
        away.rename(wt / "recovered")
        assert run(box, "status")[0] == 0
    assert code == 0 and (wt / tracked).read_text() == "original\n", out


@pytest.mark.parametrize("seed", range(5))
def test_mixed_replacements(box, seed):  # noqa: F811
    import random

    rng = random.Random(seed)
    wt = box["wt"]
    names = [".github/a", ".claude/b", ".githooks/c"]
    kinds = rng.sample(["folder", "repo", "unborn", "secret", "ignored"], 3)
    script = 'write(".github/kept", "held work")\n'
    for name, kind in zip(names, kinds, strict=True):
        head = track(wt, name)
        script += replace(name, kind)
    code, out = build(box, FAKE_SCRIPT=script)
    private(box, out)
    assert code == 5 and git(wt, "rev-parse", "HEAD") == head, out
    assert (wt / "hello.txt").read_text() == "hello\n"
    assert any(
        b"+held work" in p.read_bytes() for p in (wt / ".astra").glob("held-*.patch")
    )
    for name in names:
        assert any(name in ln and " move each" in ln for ln in out.splitlines()), out
        away = box["tmp"] / name[-1]
        follow(Action.MOVE, wt / name, away)
        assert (away / "work").read_text() == "payload"
    code, out = run(box, "status")
    assert code == 0, out
    for name in names:
        assert (wt / name).read_text() == "original\n"
        (box["tmp"] / name[-1]).rename(wt / name[-1])
    assert run(box, "status")[0] == 0
    private(box, out)


@pytest.mark.parametrize("count", [1, 6, 1500])
def test_hook_targets(box, count):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "scripts")
    script = f"""
os.mkdir("scripts")
for i in range({count}):
    os.symlink(f"target-{{i}}", f"scripts/h{{i}}")
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "scripts/h0 -> target-0" in out, out
    assert len(out.encode()) < 4096 and not list((wt / "scripts").iterdir())
    if count > 5:
        (record,) = (wt / ".astra").glob("hook-links-*.txt")
        assert record.name in out
        expected = {f"scripts/h{i} -> target-{i}" for i in range(count)}
        assert set(record.read_text().splitlines()) == expected
        assert run(box, "status")[0] == 0
        assert build(box, FAKE_SCRIPT='write("next.txt", "next")')[0] == 0
        assert set(record.read_text().splitlines()) == expected


@pytest.mark.parametrize("name", ["a:b", 'a"b', "a\\b", "a\nb", '"start', "plain"])
def test_hold_object_path(box, name):  # noqa: F811
    wt = box["wt"]
    git(box["main"], "worktree", "remove", str(wt))
    main = box["main"].rename(box["tmp"] / name)
    git(main, "worktree", "add", "-q", str(wt), "feat/1-x")
    code, out = build(box, FAKE_SCRIPT='write(".claude/a", "held")')
    assert code == 0, out
    (patch,) = (wt / ".astra").glob("held-*.patch")
    assert b"+held" in patch.read_bytes()
    code, out = run(box, "status")
    assert code == 0, out


@pytest.mark.parametrize("raw", [b"a:\xc3\xa9", b"a:\xff"])
def test_isolate_non_utf8_object_path(box, raw):  # noqa: F811
    from astra_hold import isolate

    if b"\xff" in raw:
        need_non_utf8_names(box["tmp"])
    main = box["main"].rename(box["tmp"] / os.fsdecode(raw))
    env = dict(os.environ, GIT_INDEX_FILE=str(box["tmp"] / "index"))
    isolate(main, {"env": env, "flags": []})
    data = subprocess.check_output(
        ["git", "cat-file", "blob", "HEAD:README.md"], cwd=main, env=env
    )
    assert data == b"readme\n"


@pytest.mark.parametrize("alternates", ["single", "quoted", "empty"])
def test_inherited_alternates(box, monkeypatch, alternates):  # noqa: F811
    wt = box["wt"]
    track(wt, ".claude/a")
    value = ""
    if alternates != "empty":
        objects = box["main"] / ".git/objects"
        moved = box["tmp"] / ("old:objects" if alternates == "quoted" else "old")
        objects.rename(moved)
        objects.mkdir()
        value = str(moved)
        if alternates == "quoted":
            first = box["tmp"] / "first"
            first.mkdir()
            value = f'{first}{os.pathsep}"{moved}"'
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", value)

    code, out = build(box, FAKE_SCRIPT='write(".claude/a", "changed")')
    status, report = run(box, "status")
    assert (code, status) == (0, 0), out + report
    assert git(wt, "show", "HEAD:hello.txt") == "hello"
    assert git(wt, "show", "HEAD:.claude/a") == "original"
    (patch,) = (wt / ".astra").glob("held-*.patch")
    assert ".claude/a" in patch.read_text()
