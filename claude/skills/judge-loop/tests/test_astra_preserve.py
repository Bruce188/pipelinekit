"""Recovery from unusual checkout layouts."""

import errno
import json

from test_astra import box, build  # noqa: F401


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
