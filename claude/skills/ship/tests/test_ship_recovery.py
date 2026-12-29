"""Recovery decisions for every phase and export regressions."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import ship_cloud
import ship_private
from ship_rest import Failed


@pytest.mark.parametrize("phase", ["idle", "checking", "merging"])
@pytest.mark.parametrize("age", [599, 600])
@pytest.mark.parametrize(
    "status, recovery",
    [
        ("open", "expiry"),
        ("closed", "expiry"),
        ("merged", "immediate"),
        ("merged-new-head", "immediate"),
        ("other-base", "expiry"),
        ("merged-elsewhere", "expiry"),
        ("deleted", "inspect"),
        ("unreadable", "inspect"),
        ("incomplete", "inspect"),
        ("off-base", "expiry"),
    ],
)
def test_lock_table(monkeypatch, phase, age, status, recovery):
    tip, head = "a" * 40, "b" * 40
    lock = ship_cloud.MergeLock(SimpleNamespace(root=None), "main", 7, tip)
    message = f"ship {phase} 8 1000 " + "c" * 32
    if phase == "merging":
        message += " " + head
    previous = {"sha": tip, "tree": {"sha": tip}, "message": message}
    merged = status.startswith("merged") or status == "off-base"
    pr = {
        "number": 8,
        "base": {
            "ref": "next" if status in ("other-base", "merged-elsewhere") else "main"
        },
        "head": {"sha": "d" * 40 if status == "merged-new-head" else head},
        "state": "open" if status in ("open", "other-base") else "closed",
        "merged": merged,
        "merged_at": "now" if merged else None,
        "merge_commit_sha": "e" * 40 if status == "off-base" else tip,
    }
    if status == "incomplete":
        del pr["merged_at"]
    answer = {"deleted": Failed("(HTTP 404)"), "unreadable": Failed("(HTTP 500)")}.get(
        status, pr
    )
    lock.rest.one = Mock(side_effect=[previous, answer])
    lock.read = Mock(return_value=tip)
    lock.move = Mock()
    monkeypatch.setattr(ship_cloud, "now", lambda: 1000 + age)
    monkeypatch.setattr(ship_cloud, "base_now", lambda *_: tip)
    monkeypatch.setattr(
        ship_cloud, "on_base", lambda _, base, made, current: made == current
    )
    rule = {"idle": "immediate", "checking": "expiry", "merging": recovery}[phase]
    if rule == "immediate" or (rule == "expiry" and age >= 600):
        lock.acquire()
        lock.move.assert_called_once_with("checking", False)
    else:
        with pytest.raises(Failed, match="1 second" if rule == "expiry" else None):
            lock.acquire()
        lock.move.assert_not_called()


@pytest.mark.parametrize("name", ["quux.nimbo", "quux_nimbo"])
@pytest.mark.parametrize(
    "text",
    [
        "%252Fhome%252Fquux%252Enimbo",
        "quux_nimbo",
        r"quux\x2enimbo",
        "quux.nimbo",
        "prefix%20quux%252Enimbo%20suffix",
    ],
)
def test_private_variants(name, text):
    hider = ship_private.Hider(names=[name])
    hidden = hider.hide(text)
    assert "quux" not in hidden
    if text.startswith("prefix"):
        assert hidden == "prefix%20***%20suffix"
    assert ship_private.left("note", text.encode(), hider=hider)
    assert not ship_private.left("note", hidden.encode(), hider=hider)


@pytest.mark.parametrize("host", ["localhost", "api.example.org", "127.0.0.1", "[::1]"])
def test_bare_host(host):
    text = f"curl {host}:8000/home/a/b"
    assert ship_private.Hider().hide(text) == text
    assert not ship_private.left("note", text.encode())


def owner_lock(monkeypatch, tip, made):
    repo = ship_cloud.Repo()
    lock = ship_cloud.MergeLock(repo, "main", 7, tip)
    lock.rest.one = Mock(
        return_value={
            "number": 8,
            "base": {"ref": "main"},
            "head": {"sha": "b" * 40},
            "state": "closed",
            "merged": True,
            "merged_at": "now",
            "merge_commit_sha": made,
        }
    )
    monkeypatch.setattr(ship_cloud, "base_now", lambda *_: tip)
    return lock


def test_rewound_base(sb, monkeypatch):
    monkeypatch.chdir(sb.work)
    tip = sb.git("rev-parse", "main")
    for made in (sb.head(), "e" * 40):  # removed commit may be absent locally
        lock = owner_lock(monkeypatch, tip, made)
        with pytest.raises(Failed):
            lock.check_owner("8", 1)
        lock.check_owner("8", -300)
        lock.repo.remote = "missing"
        with pytest.raises(Failed):
            lock.check_owner("8", -300)


def test_merge_beyond_shallow_boundary(sb, monkeypatch, tmp_path):
    made = sb.git("rev-parse", "main")
    sb.git("push", "origin", "HEAD:main")
    shallow = tmp_path / "shallow"
    sb.git("clone", "--depth=1", (tmp_path / "origin.git").as_uri(), str(shallow))
    monkeypatch.chdir(shallow)
    lock = owner_lock(monkeypatch, sb.head(), made)
    with pytest.raises(Failed, match="shallow.*git fetch --unshallow"):
        lock.check_owner("8", -300)
    sb.git("fetch", "--unshallow", cwd=shallow)
    lock.check_owner("8", 599)
