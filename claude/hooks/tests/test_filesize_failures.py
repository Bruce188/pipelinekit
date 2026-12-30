"""How the file size check behaves when git or the report fails
(claude/hooks/filesize.py); the repository helpers come from test_filesize.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time

import pytest
from test_filesize import (
    GIT_HOOKS,
    HOOKS,
    copy_never_stage,
    filesize,
    grow_on_both_sides,
    in_repo,
    make_repo,
    merge,
    text,
)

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


DIED = "git cat-file failed (exit 128): fatal: bad object"


@pytest.mark.parametrize(
    "after, code, why",
    [
        ("header", 0, "git cat-file stopped early"),
        ("nothing", 0, "git cat-file stopped early"),
        ("header", 128, DIED),
        ("nothing", 128, DIED),
    ],
    ids=["header", "nothing", "header-then-dies", "dies"],
)
def test_a_cat_file_that_stops_early_lets_the_commit_through(
    repo, tmp_path, after, code, why
):
    real = shutil.which("git", path=repo.env["PATH"])
    stub = tmp_path / "short-git"
    stub.mkdir()
    header = 'read -r name; echo "$name blob 20012"; ' if after == "header" else ""
    dies = "echo 'fatal: bad object' >&2; " if code else ""
    (stub / "git").write_text(
        "#!/bin/sh\n"
        f'[ "$1 $2" = "cat-file --batch" ] && {{ {header}{dies}exit {code}; }}\n'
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
        f"pre-commit: file size check failed: {why}",
        FAILED,
    ]


@pytest.mark.parametrize("code, why", [(0, "git cat-file stopped early"), (128, DIED)])
def test_a_broken_pipe_while_writing_keeps_the_cat_file_error(monkeypatch, code, why):
    real = subprocess.Popen

    def exit_before_write(_args, **kw):
        p = real(["sh", "-c", f"echo 'fatal: bad object' >&2; exit {code}"], **kw)
        p.wait(timeout=10)
        write = p.stdin.write

        def write_and_flush(data):
            n = write(data)
            p.stdin.flush()  # Hit the closed pipe during write, before close.
            return n

        p.stdin.write = write_and_flush
        return p

    monkeypatch.setattr(filesize.subprocess, "Popen", exit_before_write)
    with pytest.raises(RuntimeError) as error:
        filesize.read_sizes(["x"])
    assert str(error.value) == why


def test_a_batch_write_error_is_reported(repo, monkeypatch):
    in_repo(repo, monkeypatch)
    real = subprocess.Popen

    def fail_write(data):
        raise OSError("batch write failed")

    def with_bad_input(*args, **kw):
        p = real(*args, **kw)
        p.stdin.write = fail_write
        return p

    monkeypatch.setattr(filesize.subprocess, "Popen", with_bad_input)
    with pytest.raises(OSError, match="batch write failed"):
        filesize.read_sizes(["x"])


def test_a_buffered_batch_does_not_hide_an_early_exit(monkeypatch):
    buffered = threading.Event()
    resume = threading.Event()
    real = subprocess.Popen

    def exit_without_reading(_args, **kw):
        p = real(["true"], **kw)
        write = p.stdin.write

        def write_and_pause(data):
            n = write(data)
            buffered.set()
            resume.wait()
            return n

        p.stdin.write = write_and_pause
        return p

    # Let the reader see EOF with the batch still buffered. Only a join
    # lets the writer close stdin before Popen does it on the reader's thread.
    class Writer(threading.Thread):
        def start(self):
            super().start()
            assert buffered.wait(10)

        def join(self):
            resume.set()
            super().join()

    monkeypatch.setattr(filesize.subprocess, "Popen", exit_without_reading)
    monkeypatch.setattr(filesize.threading, "Thread", Writer)
    try:
        with pytest.raises(RuntimeError, match="^git cat-file stopped early$"):
            filesize.read_sizes(["x"])
    finally:
        resume.set()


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


# ---------------------------------------------------------------- the check failing


@pytest.mark.parametrize("hook", ["pre-commit", "pre-merge-commit"])
def test_a_failing_check_lets_the_commit_through_and_is_logged(tmp_path, hook):
    kit = tmp_path / "kit"
    shutil.copytree(GIT_HOOKS, kit / "git-hooks")
    (kit / "hooks").mkdir()
    names = ("kitlog.py", "bash-guard.py", "shellwords.py", "shellrun.py")
    for name in (*names, "gitconfigguard.py", "mergecheck.py"):
        shutil.copy(HOOKS / name, kit / "hooks" / name)
    copy_never_stage(kit)
    (kit / "hooks" / "filesize.py").write_text("raise SystemExit(5)\n")
    repo = make_repo(tmp_path, kit / "git-hooks")
    if hook == "pre-commit":
        repo.write("big.py", text(2000))
        p = repo.commit()
    else:
        grow_on_both_sides(repo, 150, 150)
        repo.log.unlink(missing_ok=True)
        p = merge(repo)
        assert repo.git("rev-parse", "-q", "--verify", "HEAD^2").returncode == 0
    assert p.returncode == 0, p.stderr
    assert (
        f"{hook}: warning: file size check failed (exit 5), file sizes NOT "
        "checked; run /kit to see what is broken [pre-commit.file-size-failed]"
    ) in p.stderr.splitlines()
    (e,) = repo.events()
    assert (e["hook"], e["kind"], e["rule"]) == (
        hook,
        "error",
        "pre-commit.file-size-failed",
    )


@pytest.mark.parametrize("args", [[], ["pre-push"], ["pre-commit", "extra"]])
def test_a_wrong_argument_is_a_usage_error(repo, args):
    p = subprocess.run(
        [sys.executable, str(HOOKS / "filesize.py"), *args],
        cwd=repo.root,
        env=repo.env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 2
    assert p.stderr == "usage: filesize.py pre-commit|pre-merge-commit\n"
    assert repo.events() == []


@pytest.mark.parametrize(
    "says, shown",
    [
        ("", ""),
        ("printf 'fatal: bad\\033 index\\nmore\\n' >&2; ", ": fatal: bad? index"),
    ],
    ids=["silent", "with-stderr"],
)
def test_a_failing_git_is_reported_and_lets_the_commit_through(
    repo, tmp_path, says, shown
):
    real = shutil.which("git", path=repo.env["PATH"])
    stub = tmp_path / "failing-git"
    stub.mkdir()
    (stub / "git").write_text(
        "#!/bin/sh\n"
        f'for a in "$@"; do [ "$a" = diff-index ] && {{ {says}exit 128; }}; done\n'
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
        f"pre-commit: file size check failed: git diff-index failed (exit 128){shown}",
        "pre-commit: warning: file size check failed (exit 2), file sizes NOT "
        "checked; run /kit to see what is broken [pre-commit.file-size-failed]",
    ]
    (e,) = repo.events()
    assert (e["hook"], e["kind"], e["rule"]) == (
        "pre-commit",
        "error",
        "pre-commit.file-size-failed",
    )


@pytest.mark.parametrize(
    "call, lines, exempt_list",
    [("--batch", 2000, False), ("blob", 6000, False), ("blob", 2000, True)],
    ids=["batch", "stream", "exempt-list"],
)
def test_a_failing_cat_file_names_gits_reason(repo, tmp_path, call, lines, exempt_list):
    real = shutil.which("git", path=repo.env["PATH"])
    stub = tmp_path / "bad-git"
    stub.mkdir()
    (stub / "git").write_text(
        "#!/bin/sh\n"
        f'if [ "$1 $2" = "cat-file {call}" ]; then\n'
        f'  "{real}" "$@"; printf \'fatal: bad\\033 object\\nmore\\n\' >&2; exit 128\n'
        "fi\n"
        f'exec "{real}" "$@"\n'
    )
    (stub / "git").chmod(0o755)
    if exempt_list:
        repo.write(".file-size-exempt", "docs/\n")
    repo.write("big.py", text(lines))
    env = dict(repo.env, PATH=f"{stub}{os.pathsep}{repo.env['PATH']}")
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
        "pre-commit: file size check failed: git cat-file failed (exit 128): "
        "fatal: bad? object",
        FAILED,
    ]


def test_a_git_that_hangs_on_head_is_stopped(repo, tmp_path, monkeypatch, capsys):
    real = shutil.which("git", path=repo.env["PATH"])
    stub = tmp_path / "slow-git"
    stub.mkdir()
    (stub / "git").write_text(
        "#!/bin/sh\n"
        '[ "$1 $4" = "rev-parse HEAD^{commit}" ] && exec sleep 30\n'
        f'exec "{real}" "$@"\n'
    )
    (stub / "git").chmod(0o755)
    repo.write("big.py", text(2000))
    in_repo(repo, monkeypatch)
    monkeypatch.setenv("PATH", f"{stub}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(filesize, "TIMEOUT", 0.5)
    start = time.monotonic()
    assert filesize.main(["pre-commit"]) == 2
    assert time.monotonic() - start < 10
    assert capsys.readouterr().err == (
        "pre-commit: file size check failed: Command '['git', 'rev-parse', "
        "'--verify', '-q', 'HEAD^{commit}']' timed out after 0.5 seconds\n"
    )
