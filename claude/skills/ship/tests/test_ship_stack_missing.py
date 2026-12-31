"""Stack update with missing or unusually named worktree folders."""

import shlex
import subprocess

import pytest
from test_ship_stack_update import Stack, git, update


@pytest.fixture
def st(tmp_path, monkeypatch):
    return Stack(tmp_path, monkeypatch)


def test_deleted_locked_worktree_can_be_unregistered(st, capsys):
    st.fix_on_main()
    wt = st.tmp / "locked tree"
    git(st.work, "worktree", "add", "--lock", str(wt), "feat/b")
    wt.rename(st.tmp / "away")
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1, out
    assert "\nlocked" in git(st.work, "worktree", "list", "--porcelain")
    command = out.split("deleted for good, run ")[1].split(". Then")[0]
    path = shlex.quote(str(wt))
    assert command == f"git worktree unlock {path} && git worktree remove {path}"
    subprocess.run(["bash", "-c", command], check=True)
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out


def test_missing_worktree_distinct_from_unrelated_path(st, capsys):
    st.fix_on_main()
    wt = st.tmp / "wt\rb"
    git(st.work, "worktree", "add", str(wt), "feat/b")
    wt.rename(st.tmp / "away")
    other = st.tmp / "wt\nb"
    git(st.work, "worktree", "add", "-b", "other", str(other))
    before = st.heads(), st.pushed()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1, out
    assert (st.heads(), st.pushed()) == before, out
    assert "feat/b is checked out in missing folder" in out


def test_control_characters_cannot_add_stop_lines(st, capsys):
    wt = st.tmp / "wt'\nSTOP: fake\x1b[0m"
    git(st.work, "worktree", "add", str(wt), "feat/b")
    wt.rename(st.tmp / "away")
    rc, out = update(capsys, "feat/c")
    assert rc == 1, out
    assert len(out.splitlines()) == 2 and "\x1b" not in out
    command = out.split("deleted for good, run ")[1].split(". Then")[0]
    subprocess.run(["bash", "-c", command], check=True)
    assert "branch refs/heads/feat/b" not in git(
        st.work, "worktree", "list", "--porcelain"
    )
