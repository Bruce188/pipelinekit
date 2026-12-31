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
