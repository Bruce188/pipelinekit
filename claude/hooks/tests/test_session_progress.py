"""Fresh-session Stop state across calls."""

import os
import runpy

from test_fresh_session import HOOKS


def test_prune_walks_past_recent_files_and_removes_at_most_100(tmp_path):
    for i in range(1101):
        (tmp_path / f"{i}.json").touch()
    # Keep the first thousand in directory order recent.
    files = list(tmp_path.iterdir())
    for path in files[1000:]:
        os.utime(path, (1, 1))
    prune = runpy.run_path(str(HOOKS / "fresh-session.py"))["prune"]
    prune(tmp_path)
    assert len(list(tmp_path.iterdir())) == 1001
    prune(tmp_path)
    assert set(tmp_path.iterdir()) == set(files[:1000])
