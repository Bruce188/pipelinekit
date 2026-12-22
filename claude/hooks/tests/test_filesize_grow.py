"""A file already over the limit may not grow (claude/hooks/filesize.py): a
commit that makes it larger in lines or bytes is refused, one that keeps its
size or shrinks it only warns, and a merge keeps the warning when another
parent brings the growth."""

from __future__ import annotations

import pytest
from test_filesize import already_over, branch_commit, make_repo, text

GREW = "move the new code to a new file"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def refused_growth(repo, p, path: str) -> None:
    assert p.returncode != 0, p.stderr
    assert path in p.stderr and GREW in p.stderr, p.stderr
    blocks = [e for e in repo.events() if e.get("kind") == "block"]
    assert len(blocks) == 1 and blocks[0]["rule"] == "pre-commit.file-size", blocks


def test_a_file_already_over_that_grows_in_lines_is_refused(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    head = repo.git("rev-parse", "HEAD").stdout
    repo.write("legacy.py", text(1700))
    p = repo.commit()
    refused_growth(repo, p, "legacy.py")
    line = (
        "  legacy.py: 1,700 lines, 17,012 bytes (was over the limit at 1,600 "
        f"lines, 16,012 bytes and grew: {GREW})"
    )
    assert line in p.stderr.splitlines()
    assert repo.git("rev-parse", "HEAD").stdout == head


def test_a_file_already_over_that_grows_in_bytes_only_is_refused(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    repo.write("legacy.py", text(1600, "value = 12\n"))
    refused_growth(repo, repo.commit(), "legacy.py")


def test_a_renamed_file_that_grows_is_refused_from_its_old_size(repo):
    repo.write("old_name.py", text(1600))
    repo.commit_unchecked()
    assert repo.git("mv", "old_name.py", "new_name.py").returncode == 0
    repo.write("new_name.py", text(1610))
    p = repo.commit()
    refused_growth(repo, p, "new_name.py")
    assert "was over the limit at 1,600 lines, 16,012 bytes" in p.stderr


def test_a_file_already_over_rewritten_at_the_same_size_only_warns(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    repo.write("legacy.py", text(1600, "value = 2\n"))
    p = repo.commit()
    assert p.returncode == 0, p.stderr
    assert p.stderr.splitlines() == [
        already_over("legacy.py", "1,600 lines, 16,012 bytes")
    ]
    assert repo.events() == []


def test_exempt_files_that_grow_stay_exempt(repo):
    repo.write("package-lock.json", text(1600))
    repo.write("data/big.txt", text(1600))
    repo.write(".file-size-exempt", "data/\n")
    repo.commit_unchecked()
    repo.write("package-lock.json", text(1700))
    repo.write("data/big.txt", text(1700))
    p = repo.commit()
    assert p.returncode == 0, p.stderr
    assert p.stderr == ""


def test_concluding_a_merge_that_brings_growth_from_the_other_side_only_warns(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    other = branch_commit(repo, "legacy.py", text(1700))
    repo.write("legacy.py", text(1700))
    (repo.root / ".git" / "MERGE_HEAD").write_text(other + "\n")
    p = repo.commit("feat: merge other")
    assert p.returncode == 0, p.stderr
    assert p.stderr.splitlines() == [
        already_over("legacy.py", "1,700 lines, 17,012 bytes")
    ]


def test_concluding_a_merge_that_grows_a_file_no_side_changed_is_refused(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    other = branch_commit(repo, "side.py", text(10))
    repo.write("side.py", text(10))
    repo.write("legacy.py", text(1700))
    (repo.root / ".git" / "MERGE_HEAD").write_text(other + "\n")
    refused_growth(repo, repo.commit("feat: merge other"), "legacy.py")


def merge_other(repo, other: str) -> None:
    """Leave a merge of `other` for git commit to conclude."""
    repo.write("side.py", text(10))
    (repo.root / ".git" / "MERGE_HEAD").write_text(other + "\n")


def test_a_merge_that_grows_a_file_only_the_first_parent_changed_is_refused(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    other = branch_commit(repo, "side.py", text(10))
    repo.write("legacy.py", text(1600, "value = 2\n"))
    repo.commit_unchecked()
    merge_other(repo, other)
    repo.write("legacy.py", text(1700))
    refused_growth(repo, repo.commit("feat: merge other"), "legacy.py")


def test_a_merge_that_grows_a_file_new_on_the_first_parent_is_refused(repo):
    repo.write("README.md", "start\n")
    repo.commit_unchecked()
    other = branch_commit(repo, "side.py", text(10))
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    merge_other(repo, other)
    repo.write("legacy.py", text(1700))
    refused_growth(repo, repo.commit("feat: merge other"), "legacy.py")


def test_a_merge_that_renames_and_grows_a_file_is_refused(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    other = branch_commit(repo, "side.py", text(10))
    merge_other(repo, other)
    assert repo.git("mv", "legacy.py", "new.py").returncode == 0
    repo.write("new.py", text(1610))
    refused_growth(repo, repo.commit("feat: merge other"), "new.py")


def test_a_merge_that_renames_a_file_the_other_parent_grew_only_warns(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    other = branch_commit(repo, "legacy.py", text(1700))
    merge_other(repo, other)
    repo.write("legacy.py", text(1700))
    assert repo.git("mv", "legacy.py", "new.py").returncode == 0
    p = repo.commit("feat: merge other")
    assert p.returncode == 0, p.stderr
    size = "1,700 lines, 17,012 bytes"
    assert p.stderr.splitlines() == [already_over("new.py", size)]


def test_a_clean_merge_into_a_file_the_first_parent_renamed_only_warns(repo):
    repo.write("legacy.py", text(1600))
    repo.commit_unchecked()
    branch_commit(repo, "legacy.py", text(1700))
    assert repo.git("mv", "legacy.py", "new.py").returncode == 0
    repo.commit_unchecked()
    p = repo.git("merge", "-q", "--no-edit", "other")
    assert p.returncode == 0, p.stderr
    assert "warning: new.py is 1,700 lines" in p.stderr, p.stderr
    assert repo.git("rev-parse", "-q", "--verify", "HEAD^2").returncode == 0
