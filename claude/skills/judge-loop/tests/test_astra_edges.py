"""Regression cases for Astra's I/O boundaries."""

import contextlib
import os

import pytest
from os_limits import need_non_utf8_names, need_path_length
from test_astra import box, build, git, run  # noqa: F401

ASCII = dict(
    LC_ALL="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii", PYTHONCOERCECLOCALE="0"
)


def test_accented_commit(box):  # noqa: F811
    script = 'write("done", "ok")\nmsg("fix: caf\\u00e9")'
    code, out = build(box, mode="none", FAKE_SCRIPT=script, **ASCII)
    assert code == 0, out
    assert git(box["wt"], "log", "-1", "--format=%s") == "fix: café"


@pytest.mark.parametrize(
    "raw, expected",
    [(b"caf\xc3\xa9", r"caf\xe9"), (b"caf\xc3\xa9-\xff", r"caf\xe9-\xff")],
)
def test_ascii_locale_round_trip(box, raw, expected):  # noqa: F811
    if b"\xff" in raw:
        need_non_utf8_names(box["tmp"])
    content = b"caf\xc3\xa9-\xff"
    name = os.fsdecode(raw)
    wt = box["tmp"] / name
    git(box["main"], "worktree", "move", str(box["wt"]), str(wt))
    box["wt"] = wt
    status = run(box, "status", **ASCII)
    script = f"""
raw = {raw!r}
content = {content!r}
for prefix in (b"", b".config/"):
    path = os.path.join(os.fsencode(wt), prefix + raw)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)
with open(os.path.join(wt, ".astra", "commit-msg"), "wb") as f:
    f.write(b"fix: caf\\xc3\\xa9\\n\\n" + content)
"""
    code, out = build(box, mode="none", FAKE_SCRIPT=script, **ASCII)
    assert status[0] == 0 and code == 0, status[1] + out
    assert (wt / name).read_bytes() == content
    assert git(wt, "log", "-1", "--format=%s") == "fix: café"
    assert not (wt / ".config" / name).exists()
    assert f".config/{expected}" in out and r"fix: caf\xe9" in out
    refusal = script.replace('b"", b".config/"', 'b"left-",').replace(
        "f.write(content)", 'f.write(b"gitleaks:allow")'
    )
    code, out = build(box, mode="none", FAKE_SCRIPT=refusal, **ASCII)
    assert code == 5 and f"left-{expected}" in out and "Traceback" not in out, out


@pytest.mark.parametrize(
    "create, kind",
    [
        ("os.mkfifo(path)", "named pipe"),
        ("os.mkdir(path)", "folder"),
        ("import socket; socket.socket(socket.AF_UNIX).bind(path)", "socket"),
    ],
)
def test_special_hook(box, create, kind):  # noqa: F811
    script = f"""
write("done", "ok")
msg("fix: done")
os.mkdir(".githooks")
path = ".githooks/pre-commit"
{create}
"""
    code, out = build(box, mode="none", FAKE_SCRIPT=script)
    assert code == 5 and ".githooks/pre-commit" in out and "done" in out, out
    for rc, text in [(code, out), run(box, "status")]:
        assert rc == 5 and ".githooks/pre-commit" in text
        assert kind in text and "remove" in text and "read them" not in text
    hook = box["wt"] / ".githooks/pre-commit"
    hook.rmdir() if hook.is_dir() else hook.unlink()
    assert run(box, "status")[0] == 0


@pytest.mark.parametrize("closed", [False, True])
def test_hook_folder_with_content_is_read_first(box, closed):  # noqa: F811
    """No patch holds a file of a plain hooksPath: do not advise deleting it."""
    if closed and os.geteuid() == 0:
        pytest.skip("mode 000 requires an ordinary user")
    git(box["wt"], "config", "core.hooksPath", "scripts")
    script = 'write("scripts/update/main.py", "work")\n'
    script += 'os.chmod("scripts/update", 0)\n' if closed else ""
    folder = box["wt"] / "scripts/update"
    kind = "unreadable folder (chmod u+rwx)" if closed else "folder with content"
    try:
        for code, out in (build(box, FAKE_SCRIPT=script), run(box, "status")):
            assert code == 5 and f"scripts/update ({kind})" in out, out
            assert (
                "restore access" if closed else "move each folder with content"
            ) in out, out
            assert "; remove" not in out, out
    finally:
        folder.chmod(0o755)
    assert (folder / "main.py").read_text() == "work"
    (folder / "main.py").unlink()
    code, out = run(box, "status")
    assert code == 5 and "scripts/update (empty folder)" in out, out
    assert "; remove each empty folder" in out and "read" not in out, out
    folder.rmdir()
    assert run(box, "status")[0] == 0


def test_entries_to_remove_come_first(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "scripts")
    (wt / "scripts").mkdir()
    (wt / "scripts/pre-push").write_text("#!/bin/sh\n")
    (wt / "scripts/pre-push").chmod(0o755)
    git(wt, "add", "scripts")
    git(wt, "commit", "-qm", "chore: add a hook")
    script = """
for i in range(6):
    write(f"scripts/a{i}", "x")
write("scripts/post-merge/a", "x")
os.mkfifo("scripts/pre-commit")
os.mkdir("scripts/update")
"""
    for code, out in (build(box, FAKE_SCRIPT=script), run(box, "status")):
        line = next(ln for ln in out.splitlines() if "still active" in ln)
        assert code == 5 and "... and 5 more;" in line, out
        order = ("pre-commit (named", "update (empty", "post-merge (folder", "a0 (")
        places = [line.find(f"scripts/{name}") for name in order]
        assert -1 not in places and places == sorted(places), out
        assert "a1 (" in line and "a2 (" not in line, out  # 5 of the 10 entries


def test_folder_left_for_review_has_advice(box):  # noqa: F811
    hooks = box["main"] / ".git/hooks"
    git(box["wt"], "config", "core.hooksPath", "scripts")
    script = f"os.makedirs({str(hooks / 'mything')!r})\n"
    code, out = build(box, FAKE_SCRIPT=script)
    line = next(ln for ln in out.splitlines() if "left for review: " in ln)
    assert code == 5 and "hooks/mything (empty folder); remove each" in line, out
    assert run(box, "status")[0] == 0
    script = 'write("scripts/a/main.py", "work")\nos.makedirs("scripts/b/c")'
    code, out = build(box, FAKE_SCRIPT=script)
    line = next(ln for ln in out.splitlines() if "folder left for review: " in ln)
    assert "scripts/b (empty folder), scripts/a (folder with content); remove" in line
    assert "move each folder with content" in line
    assert run(box, "status")[0] == 0


def test_other_hook_folder_is_named(box):  # noqa: F811
    code, out = build(box, FAKE_SCRIPT='os.makedirs(".githooks/helpers")')
    assert ".githooks/helpers" in out, out


def test_invalid_brief(box):  # noqa: F811
    box["brief"].write_bytes(b"brief\xff")
    code, out = build(box)
    assert code == 2 and "brief.md" in out and "Traceback" not in out, out
    assert not (box["tmp"] / "argv.json").exists()


@pytest.mark.parametrize("depth", [400, 1500])
def test_deep_refusal(box, depth):  # noqa: F811
    deepest = os.fsencode(box["wt"] / "custom") + b"/d" * depth
    need_path_length(box["wt"], len(deepest))
    git(box["wt"], "config", "core.hooksPath", "custom")
    script = f"""
os.mkdir("custom")
for n in range(1, {depth} + 1):
    os.mkdir("custom" + "/d" * n)
"""
    try:
        code, out = build(box, FAKE_SCRIPT=script)
        assert code == 5 and "custom" in out and "hello.txt" in out
        assert f"and {depth + 1 - 5} more" in out and len(out) < 2048
    finally:
        for n in range(depth, 0, -1):
            with contextlib.suppress(FileNotFoundError):
                os.rmdir(str(box["wt"] / "custom") + "/d" * n)


def test_review_hook_dependencies(box):  # noqa: F811
    hook = box["main"] / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\n. lib/x.sh\n")
    hook.chmod(0o755)
    code, out = build(box, FAKE_SCRIPT='write("lib/x.sh", "exit 1")')
    assert code == 0, out
    notice = next(line for line in out.splitlines() if "hooks were not run" in line)
    assert "files they load" in notice and "astra.py hooks --commit" in notice


def test_sibling_folders(box):  # noqa: F811
    script = """
os.mkdir(".githooks")
for i in range(1500):
    os.mkdir(f".githooks/folder{i}")
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 0 and ".githooks/folder0" in out
    assert out.count("hook folder left for review") == 1 and "and 1495 more" in out


def test_many_paths(box):  # noqa: F811
    wt = box["wt"]
    head = git(wt, "rev-parse", "HEAD")
    script = """
os.mkdir(".githooks")
for i in range(1500):
    os.mkdir(f".githooks/folder{i}")
    os.mkdir(f".githooks/folder{i}/nested")
    os.mkfifo(f".githooks/pipe{i}")
    write(f".githooks/file{i}", "held")
    write(f"untracked{i}", "work")
"""
    result = build(box, mode="none", FAKE_SCRIPT=script, **ASCII)
    status = run(box, "status", **ASCII)
    for code, out in (result, status):
        assert code == 5 and ".githooks/pipe0" in out
        assert "and 1495 more" in out and len(out.encode()) < 4096
    assert result[1].count("and 1495 more") == 4
    assert git(wt, "rev-parse", "HEAD") == head
    (patch,) = (wt / ".astra").glob("held-*.patch")
    assert b".githooks/file999" in patch.read_bytes()
    for i in range(1499):
        (wt / f".githooks/pipe{i}").unlink()
    code, out = run(box, "status", **ASCII)
    assert code == 5 and ".githooks/pipe1499" in out
    (wt / ".githooks/pipe1499").unlink()
    assert run(box, "status", **ASCII)[0] == 0


@pytest.mark.parametrize("folder", [".github", ".claude"])
@pytest.mark.parametrize("setup", ["new", "changed", "nested", "checkout"])
def test_crlf(box, folder, setup):  # noqa: F811
    wt = box["wt"]
    name = folder + "/a.x"
    attrs = folder + "/.gitattributes" if setup == "nested" else ".gitattributes"
    if setup == "changed":
        (wt / attrs).write_text("* text eol=lf\n")
        git(wt, "add", attrs)
        git(wt, "commit", "-qm", "test: set LF")
    data = b"hi\r\nyou\r\n"
    script = f"write({name!r}, {data.decode()!r})"
    if setup == "checkout":
        git(wt, "config", "core.autocrlf", "true")
    else:
        script = f'write({attrs!r}, "* text eol=crlf\\n")\n' + script
    code, out = build(box, FAKE_SCRIPT=script)
    if code == 0:
        git(wt, "apply", str(next((wt / ".astra").glob("held-*.patch"))))
    else:
        assert setup != "checkout" and code == 5 and name in out, out
    assert (wt / name).read_bytes() == data


def test_replaced_git_folder(box):  # noqa: F811
    wt = box["wt"]
    head = git(wt, "rev-parse", "HEAD")
    script = 'os.unlink(".git")\nwrite(".git/objects/data", "payload")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and git(wt, "rev-parse", "HEAD") == head, out
    saved = next(box["tmp"].rglob("objects/data"))
    assert saved.read_bytes() == b"payload" and str(saved.parents[1]) in out


def test_lf_checkout(box):  # noqa: F811
    from test_astra_replacements import track

    wt = box["wt"]
    track(wt, ".github/a")
    git(wt, "config", "core.autocrlf", "true")
    code, out = build(box, FAKE_SCRIPT='write(".github/a", "edit\\n")')
    assert code == 0, out
    assert b"+edit" in next((wt / ".astra").glob("held-*.patch")).read_bytes()


def test_linked_hook_copy(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "scripts")
    script = """
write(".astra/tmp/orig", "linked payload", 0o755)
os.mkdir("scripts")
os.link(".astra/tmp/orig", "scripts/pre-push")
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "scripts/pre-push" in out, out
    assert not (wt / "scripts/pre-push").exists()
    assert build(box, FAKE_SCRIPT='write("next", "ok")')[0] == 0
    assert any(
        p.is_file() and str(p) in out and p.read_bytes() == b"linked payload"
        for p in box["tmp"].rglob("*")
    ), out


@pytest.mark.parametrize("name", [".gitattributes", ".gitignore"])
def test_git_pipe(box, name, monkeypatch):  # noqa: F811
    import subprocess

    original = subprocess.run

    def bounded(*args, **kwargs):
        return original(*args, timeout=15, **kwargs)

    monkeypatch.setattr(subprocess, "run", bounded)
    for code, out in (
        build(box, FAKE_SCRIPT=f"os.mkfifo({name!r})"),
        run(box, "status"),
    ):
        assert code == 5 and name in out and "pipe" in out, out
    (box["wt"] / name).unlink()
    assert run(box, "status")[0] == 0


def test_home_link_target(box):  # noqa: F811
    home = box["home"] / ".codex"
    home.mkdir(exist_ok=True)
    script = f'os.symlink("target", {str(home / "new.toml")!r})'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "new.toml -> target" in out, out
    assert not (home / "new.toml").is_symlink()


def test_sparse_hold(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "sparse-checkout", "set", "--cone", "src")
    script = 'write(".claude/n", "one")\nwrite(".claude/settings.json", "two")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 0, out
    patch = next((wt / ".astra").glob("held-*.patch")).read_bytes()
    assert b"+one" in patch and b"+two" in patch


@pytest.mark.parametrize("depth", [5, 6])
def test_alternate_depth(box, depth):  # noqa: F811
    from test_astra_replacements import track

    wt = box["wt"]
    track(wt, ".claude/a")
    objects = box["main"] / ".git/objects"
    store = box["tmp"] / "o:0"
    objects.rename(store)
    for i in range(1, depth + 1):
        parent = objects if i == depth else box["tmp"] / f"o{i}"
        (parent / "info").mkdir(parents=True)
        (parent / "info/alternates").write_text(f"{store}\n")
        store = parent
    assert git(wt, "show", "HEAD:.claude/a") == "original"
    code, out = build(box, FAKE_SCRIPT='write(".claude/a", "changed")')
    assert code == 0, out
    assert git(wt, "show", "HEAD:hello.txt") == "hello"
    assert (wt / ".claude/a").read_bytes() == b"original\n"
    git(wt, "apply", str(next((wt / ".astra").glob("held-*.patch"))))
    assert (wt / ".claude/a").read_bytes() == b"changed"


@pytest.mark.parametrize("refresh", [False, True])
def test_filtered_settings(box, refresh):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "filter.case.clean", "tr a-z A-Z")
    git(wt, "config", "filter.case.smudge", "tr A-Z a-z")
    (wt / ".gitattributes").write_text(".claude/a filter=case\n")
    path = wt / ".claude/a"
    path.parent.mkdir()
    path.write_bytes(b"original\n")
    git(wt, "add", ".gitattributes", ".claude/a")
    git(wt, "commit", "-qm", "test: track filtered file")
    assert git(wt, "show", "HEAD:.claude/a") == "ORIGINAL"
    if refresh:
        git(wt, "update-index", "--refresh")
    else:
        path.write_bytes(b"original\n")
    code, out = build(box, FAKE_SCRIPT='write(".claude/a", "changed")')
    assert code == 0 and path.read_bytes() == b"original\n", out
    assert b"+changed" in next((wt / ".astra").glob("held-*.patch")).read_bytes()


@pytest.mark.parametrize("checkout", ["main", "wt"])
def test_cr_checkout(box, checkout):  # noqa: F811
    new = box["tmp"] / "carriage\rreturn"
    if checkout == "main":
        box["main"].rename(new)
        git(new, "worktree", "repair", str(box["wt"]))
    else:
        git(box["main"], "worktree", "move", str(box["wt"]), str(new))
        box["wt"] = new
    code, out = build(box)
    assert code == 0 and git(box["wt"], "show", "HEAD:hello.txt") == "hello", out


def test_unborn_hold(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "switch", "--orphan", "new")
    code, out = build(box, mode="none", FAKE_SCRIPT='write(".claude/a", "first")')
    assert code == 0, out
    git(wt, "apply", str(next((wt / ".astra").glob("held-*.patch"))))
    assert (wt / ".claude/a").read_bytes() == b"first"
