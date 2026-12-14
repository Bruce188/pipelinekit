"""How the file size check reads what git hands it (claude/hooks/filesize.py):
a merge of several heads, a sha256 repository, and a path or an attribute
value that is not UTF-8. The repository helpers come from test_filesize.py."""

from __future__ import annotations

import errno
import os
import shutil

import pytest
from test_filesize import (
    BIG,
    GIT_HOOKS,
    Repo,
    already_over,
    filesize,
    grow_on_both_sides,
    make_repo,
    merge,
    refusal,
    text,
)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def side_branch(repo, name: str, files: dict[str, str]) -> None:
    """Commit files on a new branch `name` made from feat, then go back."""
    assert repo.git("checkout", "-q", "-b", name, "feat").returncode == 0
    for rel, content in files.items():
        repo.write(rel, content)
    repo.commit_unchecked(f"feat: change on {name}")
    assert repo.git("checkout", "-q", "feat").returncode == 0


def test_a_merge_of_several_heads_reads_every_head(repo):
    repo.write("shared.py", text(1300))
    repo.write("one.py", text(1000))
    repo.write("two.py", text(1000))
    repo.commit_unchecked()
    side_branch(
        repo, "a", {"one.py": text(1600), "shared.py": text(1300) + "end = 2\n" * 150}
    )
    side_branch(repo, "b", {"two.py": text(1600)})
    repo.write("shared.py", "start = 3\n" * 150 + text(1300))
    repo.commit_unchecked()
    p = repo.git("merge", "-q", "--no-edit", "a", "b")
    assert p.returncode != 0, p.stderr
    lines = p.stderr.splitlines()
    for name in ("one.py", "two.py"):
        warning = already_over(name, "1,600 lines, 16,012 bytes", "pre-merge-commit")
        assert warning in lines
    line = "  shared.py: 1,600 lines, 15,712 bytes (was 1,450 lines, 14,512 bytes)"
    assert line in lines
    assert repo.git("rev-parse", "-q", "--verify", "HEAD^2").returncode != 0


def sha256_repo(tmp_path) -> Repo:
    repo = make_repo(tmp_path)
    shutil.rmtree(repo.root / ".git")
    if repo.git("init", "-q", "-b", "feat", "--object-format=sha256").returncode:
        pytest.skip("this git cannot make a sha256 repository")
    assert repo.git("config", "core.hooksPath", str(GIT_HOOKS)).returncode == 0
    return repo


def test_a_sha256_repository_with_attributes_is_checked(tmp_path):
    repo = sha256_repo(tmp_path)
    repo.write(".gitattributes", "*.dat binary\n")
    repo.write("big.py", text(2000))
    p = repo.commit()
    assert p.returncode != 0
    assert p.stderr.splitlines() == refusal(BIG)


def test_a_clean_merge_in_a_sha256_repository_reads_the_other_head(tmp_path):
    repo = sha256_repo(tmp_path)
    grow_on_both_sides(repo, 10, 300)
    p = merge(repo)
    assert p.returncode == 0, p.stderr
    warning = already_over("shared.py", "1,610 lines, 15,512 bytes", "pre-merge-commit")
    assert p.stderr.splitlines() == [warning]


def test_a_merge_head_path_that_is_not_utf8_does_not_stop_the_check(monkeypatch):
    real = filesize.git

    def git(*args, **kw):
        if args[:2] == ("rev-parse", "--git-path"):
            return b"/nonexistent/caf\xe9/.git/worktrees/w/MERGE_HEAD\n"
        return real(*args, **kw)

    monkeypatch.setattr(filesize, "git", git)
    monkeypatch.setattr(filesize, "HOOK", "pre-commit")
    assert filesize.merge_heads() == []


def test_a_merge_in_a_worktree_under_a_folder_not_utf8_is_refused(tmp_path):
    top = tmp_path / os.fsdecode(b"caf\xe9")
    try:
        top.mkdir()
    except OSError as e:
        if e.errno != errno.EILSEQ:
            raise
        pytest.skip("the file system refuses a name that is not UTF-8")
    repo = make_repo(top)
    repo.write("base.py", text(10))
    repo.commit_unchecked()
    assert repo.git("checkout", "-q", "-b", "other").returncode == 0
    repo.write("side.py", text(10))
    repo.commit_unchecked()
    other = repo.git("rev-parse", "HEAD").stdout.strip()
    assert repo.git("checkout", "-q", "feat").returncode == 0
    wt = Repo(top / "wt", repo.env, repo.log)
    assert repo.git("worktree", "add", "-q", "-b", "w", str(wt.root)).returncode == 0
    (repo.root / ".git" / "worktrees" / "wt" / "MERGE_HEAD").write_text(other + "\n")
    wt.write("big.py", text(2000))
    p = wt.commit("feat: merge other")
    assert p.returncode != 0, p.stderr
    assert p.stderr.splitlines() == refusal(BIG)


def test_an_attribute_value_that_is_not_utf8_does_not_stop_the_check(repo):
    repo.write(".gitattributes", b"big.py diff=\xe9\n")
    repo.write("big.py", text(2000))
    p = repo.commit()
    assert p.returncode != 0, p.stderr
    assert p.stderr.splitlines() == refusal(BIG)
