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
        warning = already_over(
            name, "1,600 lines, 16,012 bytes", "pre-merge-commit", incoming=True
        )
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
    warning = already_over(
        "shared.py", "1,610 lines, 15,512 bytes", "pre-merge-commit", incoming=True
    )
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


@pytest.fixture(params=["pre-merge-commit", "pre-commit"])
def hook(request):
    return request.param


def prepare_merge(repo, hook, *, old_name=None):
    repo.write("common", "original\n")
    if old_name:
        repo.write(old_name, text(1300))
    repo.commit_unchecked()
    assert repo.git("checkout", "-qb", "other").returncode == 0
    if old_name and old_name != "big.py":
        assert repo.git("mv", old_name, "big.py").returncode == 0
    repo.write("big.py", text(2000))
    repo.write("wide.py", "x" * 60_100)
    if hook == "pre-commit":
        repo.write("common", "theirs\n")
    repo.commit_unchecked()
    assert repo.git("checkout", "-q", "feat").returncode == 0
    repo.write("common", "ours\n")
    repo.commit_unchecked()


def finish_merge(repo, hook):
    p = merge(repo)
    if hook == "pre-merge-commit":
        return p
    assert p.returncode and repo.git("ls-files", "-u").stdout
    repo.write("common", "resolved\n")
    return repo.commit("feat: merge other")


def test_renamed_here_and_grown_there(repo, hook):
    repo.write("old", text(1300))
    repo.commit_unchecked()
    side_branch(repo, "other", {"old": text(2000)})
    assert repo.git("mv", "old", "new").returncode == 0
    repo.commit_unchecked()
    if hook == "pre-commit":
        assert repo.git("merge", "--no-commit", "other").returncode == 0
        result = repo.commit("feat: merge other")
    else:
        result = merge(repo)
    assert result.returncode == 0, result.stderr
    assert "over the limit in a merge parent" in result.stderr


def test_upstream_base(repo, hook):
    repo.write("common", "base")
    repo.commit_unchecked()
    side_branch(repo, "other", {"big": text(2000), ".npmrc": "sample"})
    repo.write("ours", "ours")
    repo.commit_unchecked()
    assert repo.git("update-ref", "refs/remotes/upstream/main", "other").returncode == 0
    if hook == "pre-commit":
        assert repo.git("merge", "--no-commit", "other").returncode == 0
        result = repo.commit("feat: merge other")
    else:
        result = merge(repo)
    assert result.returncode == 0, result.stderr
    assert "[pre-commit.never-stage-base]" in result.stderr
    assert "[pre-commit.file-size-over]" in result.stderr


def test_new_files_from_a_side_branch_without_a_remote_are_refused(repo, hook):
    prepare_merge(repo, hook)
    p = finish_merge(repo, hook)
    assert p.returncode and f"{hook}:" in p.stderr
    assert "[pre-commit.file-size]" in p.stderr
    assert BIG in p.stderr and "wide.py: 1 lines, 60,100 bytes (new file)" in p.stderr


@pytest.mark.parametrize("old_name", ["big.py", "old.py"])
def test_only_the_file_already_in_head_warns(repo, hook, old_name):
    prepare_merge(repo, hook, old_name=old_name)
    p = finish_merge(repo, hook)
    assert p.returncode and "wide.py:" in p.stderr
    assert (
        already_over("big.py", "2,000 lines, 20,012 bytes", hook, incoming=True)
        in p.stderr
    )


def remote(repo, name, revision):
    ref = f"refs/remotes/origin/{name}"
    assert repo.git("update-ref", ref, revision).returncode == 0
    if name == "trunk":
        assert repo.git("symbolic-ref", "refs/remotes/origin/HEAD", ref).returncode == 0


@pytest.mark.parametrize("base", ["main", "master", "release/v1", "trunk"])
def test_same_blob_on_a_base_warns_only_at_the_same_path(repo, hook, base):
    prepare_merge(repo, hook)
    side_branch(repo, "base", {"big.py": text(2000), "copy.py": "x" * 60_100})
    remote(repo, base, "base")
    remote(repo, "feature", "other")
    p = finish_merge(repo, hook)
    assert p.returncode and "wide.py:" in p.stderr
    assert f"{hook}: warning: big.py" in p.stderr and "base" in p.stderr
    assert "[pre-commit.file-size-over]" in p.stderr


@pytest.mark.parametrize("advanced", [True, False])
def test_merging_the_base_warns_even_when_it_has_moved(repo, hook, advanced):
    prepare_merge(repo, hook)
    if advanced:
        assert repo.git("checkout", "-qb", "later", "other").returncode == 0
        repo.write("big.py", text(20))
        repo.write("wide.py", "changed")
        repo.commit_unchecked()
        assert repo.git("checkout", "-q", "feat").returncode == 0
    remote(repo, "trunk", "later" if advanced else "other")
    p = finish_merge(repo, hook)
    assert p.returncode == 0, p.stderr
    assert p.stderr.count("[pre-commit.file-size-over]") == 2
    assert "base" in p.stderr


def test_octopus_only_allows_the_file_from_the_base_parent(repo, hook):
    repo.write("start", "start")
    repo.commit_unchecked()
    side_branch(repo, "a", {"legacy.py": text(2000)})
    side_branch(repo, "b", {"big.py": text(2000)})
    assert repo.git("checkout", "-qb", "later", "a").returncode == 0
    repo.write("legacy.py", text(20))
    repo.commit_unchecked()
    remote(repo, "main", "later")
    assert repo.git("checkout", "-q", "feat").returncode == 0
    repo.write("ours", "ours")
    repo.commit_unchecked()
    option = "--no-commit" if hook == "pre-commit" else "--no-edit"
    p = repo.git("merge", "-q", option, "a", "b")
    if hook == "pre-commit":
        assert p.returncode == 0, p.stderr
        p = repo.commit("feat: merge a and b")
    assert p.returncode and BIG in p.stderr
    assert f"{hook}: warning: legacy.py" in p.stderr
    assert "[pre-commit.file-size]" in p.stderr


def test_a_base_merge_still_checks_for_secrets(repo, hook, tmp_path):
    prepare_merge(repo, hook)
    remote(repo, "main", "other")
    (tmp_path / "stub" / "gitleaks").write_text("#!/bin/sh\nexit 3\n")
    p = finish_merge(repo, hook)
    assert p.returncode and "[pre-commit.secret]" in p.stderr
    assert repo.events()[0]["hook"] == hook


def test_unrelated_merge_warns_for_an_edited_file_already_over_in_head(repo):
    repo.write("big.py", text(1600))
    repo.commit_unchecked()
    assert repo.git("switch", "--orphan", "other").returncode == 0
    repo.write("other.py", "x = 1")
    repo.commit_unchecked()
    assert repo.git("checkout", "feat").returncode == 0
    p = repo.git("merge", "--allow-unrelated-histories", "--no-commit", "other")
    assert p.returncode == 0, p.stderr
    repo.write("big.py", text(2000))
    p = repo.commit("feat: merge other")
    assert p.returncode == 0, p.stderr
    assert already_over("big.py", "2,000 lines, 20,012 bytes") in p.stderr
    assert "file size check failed" not in p.stderr
