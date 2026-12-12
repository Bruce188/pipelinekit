"""How the file size check behaves when git or the report fails
(claude/hooks/filesize.py); the repository helpers come from test_filesize.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import time

import pytest
from test_filesize import GIT_HOOKS, filesize, in_repo, make_repo, text

FAILED = (
    "pre-commit: warning: file size check failed (exit 2), file sizes NOT "
    "checked; run /kit to see what is broken [pre-commit.file-size-failed]"
)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.mark.parametrize("refused", [True, False], ids=["refused", "passed"])
def test_a_report_that_fails_keeps_the_decision(repo, monkeypatch, capsys, refused):
    repo.write("big.py", text(2000 if refused else 10))
    in_repo(repo, monkeypatch)

    def broken(*_):
        raise OSError("stderr is gone")

    monkeypatch.setattr(filesize, "report", broken)
    assert filesize.main(["pre-commit"]) == (3 if refused else 0)
    fallback = (
        "pre-commit: refused, over the file size limit [pre-commit.file-size]\n"
        "Next: split the file so each part is under the limit, stage the parts, "
        "then commit again.\n"
    )
    assert capsys.readouterr().err == (fallback if refused else "")


@pytest.mark.parametrize("after", ["header", "nothing"])
def test_a_cat_file_that_stops_early_lets_the_commit_through(repo, tmp_path, after):
    real = shutil.which("git", path=repo.env["PATH"])
    stub = tmp_path / "short-git"
    stub.mkdir()
    header = 'read -r name; echo "$name blob 20012"; ' if after == "header" else ""
    (stub / "git").write_text(
        "#!/bin/sh\n"
        f'[ "$1 $2" = "cat-file --batch" ] && {{ {header}exit 0; }}\n'
        f'exec "{real}" "$@"\n'
    )
    (stub / "git").chmod(0o755)
    repo.write("big.py", text(2000))
    env = dict(repo.env, PATH=f"{stub}{os.pathsep}{repo.env['PATH']}")
    # Run the hook itself: git puts its own folder first on a hook's PATH.
    p = subprocess.run(
        [str(GIT_HOOKS / "pre-commit")],
        cwd=repo.root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, p.stderr
    assert p.stderr.splitlines() == [
        "pre-commit: file size check failed: git cat-file stopped early",
        FAILED,
    ]


@pytest.mark.parametrize("read", ["batch", "stream"])
def test_a_cat_file_that_hangs_is_stopped(repo, monkeypatch, read):
    in_repo(repo, monkeypatch)
    real = subprocess.Popen
    monkeypatch.setattr(filesize, "TIMEOUT", 0.3)
    monkeypatch.setattr(
        filesize.subprocess,
        "Popen",
        lambda _args, **kw: real(["sleep", "30"], **kw),
    )
    start = time.monotonic()
    with pytest.raises(RuntimeError, match="^git cat-file timed out after 0.3 s$"):
        if read == "batch":
            filesize.read_sizes(["x"])
        else:
            filesize.stream_size("x")
    assert time.monotonic() - start < 10
