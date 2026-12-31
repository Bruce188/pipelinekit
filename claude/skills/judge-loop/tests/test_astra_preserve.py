"""Recovery from unusual checkout layouts."""

import errno
import json
import subprocess

import pytest
from test_astra import box, build, git  # noqa: F401


def test_pipe_refusal_logged(box):  # noqa: F811
    code, out = build(box, FAKE_SCRIPT='os.mkfifo(".gitignore")')
    assert code == 5 and "astra.hold-back" in out
    events = (box["tmp"] / "state" / "events.jsonl").read_text()
    assert json.loads(events.splitlines()[-1])["rule"] == "astra.hold-back"
    assert ".gitignore" not in events


def test_preserve_across_filesystems(box, monkeypatch, capsys):  # noqa: F811
    import astra_recovery

    wt = box["wt"]
    path = wt / ".git"
    path.unlink()
    path.mkdir()
    (path / "data").write_bytes(b"payload")
    common = box["main"] / ".git"
    rename = astra_recovery.os.rename

    def cross_device(src, dst):
        if str(dst).startswith(str(common)):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        rename(src, dst)

    monkeypatch.setattr(astra_recovery.os, "rename", cross_device)
    astra_recovery.preserve(str(path), [str(path), str(common / "hooks")])
    saved = next(wt.parent.glob("astra-saved-*/.git"))
    assert not path.exists() and (saved / "data").read_bytes() == b"payload"
    assert str(saved) in capsys.readouterr().err


@pytest.mark.parametrize("layout", ["filtered", "sparse"])
def test_hold_recovery_advice(box, layout, monkeypatch):  # noqa: F811
    from test_astra_replacements import track

    wt = box["wt"]
    name = ".claude/a"
    if layout == "filtered":
        git(wt, "config", "filter.case.clean", "tr a-z A-Z")
        git(wt, "config", "filter.case.smudge", "tr A-Z a-z")
        (wt / ".gitattributes").write_text(".claude/a filter=case\n")
        git(wt, "add", ".gitattributes")
    track(wt, name)
    if layout == "sparse":
        git(wt, "sparse-checkout", "set", "--cone", "src")

    code, out = build(box, FAKE_SCRIPT='write(".claude/a", "Mixed\\n")')
    assert code == 0, out
    if layout == "filtered":
        assert (wt / name).read_bytes() == b"original\n"
    else:
        assert not (wt / name).exists()
    (patch,) = (wt / ".astra").glob("held-*.patch")
    monkeypatch.setenv("GIT_INDEX_FILE", str(box["tmp"] / "index"))
    git(wt, "read-tree", "HEAD")
    git(wt, "apply", "--cached", str(patch))
    assert (
        subprocess.check_output(["git", "cat-file", "blob", ":" + name], cwd=wt)
        == b"Mixed\n"
    )
    for step in (
        "GIT_INDEX_FILE",
        "git read-tree HEAD",
        "git apply --cached",
        "git cat-file blob",
    ):
        assert step in out, out
