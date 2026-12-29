"""mergecheck.py: the scan rules of a merge, what git attributes hide from the
scan, and listed paths a merge takes from a base branch on origin."""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_precommit_never_stage import HOOKS, RULE, copied_kit, make_repo, merge

sys.path.insert(0, str(HOOKS))
import mergecheck  # noqa: E402

BASE = "[pre-commit.never-stage-base]"
FAKE = "".join(
    random.Random(424).choices(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", k=36
    )
)
TOKEN = "token = ghp_" + FAKE + "\n"


@pytest.fixture
def repo(tmp_path: Path):
    r = make_repo(tmp_path)
    r.env.pop("GITLEAKS_CONFIG", None)
    return r


def run(repo, *args: str) -> str:
    p = repo.git(*args)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def record(repo, **files: str) -> None:
    """Commit files (`a__b` is a/b, a leading `_` a dot) past the hooks."""
    for name, text in files.items():
        name = name.replace("__", "/")
        name = "." + name[1:] if name[0] == "_" else name
        repo.write(name, text)
        repo.add("-f", "--", name)
    run(repo, "commit", "-qm", "chore: setup", "--no-verify")


def on(repo, branch: str, start: str = "") -> None:
    run(repo, "checkout", "-q", *(["-b", branch, start] if start else [branch]))


def origin(repo, commit: str, branch: str = "main") -> None:
    run(repo, "update-ref", f"refs/remotes/origin/{branch}", commit)


# ---------------------------------------------------------------- never-stage


def base_moves(repo, **files: str) -> None:
    """`other` is origin/main, which changed files after feat forked."""
    record(repo, _npmrc="old\n", f="base\n")
    run(repo, "branch", "other")
    record(repo, ours="ours\n")
    on(repo, "other")
    record(repo, **(files or {"_npmrc": "new\n"}))
    origin(repo, "other")
    on(repo, "feat")


def test_a_listed_file_from_the_base_branch_only_warns(repo):
    base_moves(repo)
    p = merge(repo)
    assert p.returncode == 0, p.stderr
    assert BASE in p.stderr and ".npmrc" in p.stderr and RULE not in p.stderr
    assert repo.events() == []


def test_also_when_the_merge_is_concluded_with_git_commit(repo):
    base_moves(repo, _npmrc="new\n", f="theirs\n")
    record(repo, f="ours\n")
    assert merge(repo).returncode != 0
    repo.write("f", "resolved\n")
    repo.add("f")
    p = repo.commit()
    assert p.returncode == 0 and BASE in p.stderr, p.stderr


def test_what_the_user_adds_or_changes_beyond_the_base_is_refused(repo):
    base_moves(repo)
    assert merge(repo, "--no-commit").returncode == 0
    repo.write(".env")
    repo.add("-f", ".env")
    p = repo.commit()
    assert p.returncode != 0 and RULE in p.stderr
    assert "  .env (pattern" in p.stderr and "  .npmrc (pattern" not in p.stderr
    run(repo, "reset", "-q", "--", ".env")
    repo.write(".npmrc", "mine\n")
    repo.add(".npmrc")
    p = repo.commit()
    assert p.returncode != 0 and "  .npmrc (pattern" in p.stderr


def test_an_identical_file_on_an_unrelated_branch_is_refused(repo):
    base_moves(repo)
    on(repo, "third", "other~1")
    record(repo, _npmrc="new\n", third="third\n")
    on(repo, "feat")
    p = repo.git("merge", "-q", "--no-edit", "third")
    assert p.returncode != 0 and RULE in p.stderr and BASE not in p.stderr


def test_a_base_the_merge_does_not_change_the_file_from(repo):
    """A branch built on the new base: the base's file passes, a listed file of
    the branch itself does not, although it equals a later one of the base."""
    base_moves(repo)
    on(repo, "third", "other")
    record(repo, _env="same\n", third="third\n")
    on(repo, "other")
    record(repo, _env="same\n")
    origin(repo, "other")
    on(repo, "feat")
    p = repo.git("merge", "-q", "--no-edit", "third")
    assert p.returncode != 0
    assert "  .env (pattern" in p.stderr and "  .npmrc (pattern" not in p.stderr


def test_an_ordinary_commit_of_the_base_file_is_refused(repo):
    base_moves(repo)
    run(repo, "checkout", "other", "--", ".npmrc")
    p = repo.commit()
    assert p.returncode != 0 and RULE in p.stderr and BASE not in p.stderr


def test_a_refusal_says_how_to_allow_a_path(repo):
    repo.write(".env")
    repo.add("-f", ".env")
    said = repo.commit().stderr
    assert "Put !/<path> last in that list; it counts for every repository" in said
    page = (HOOKS.parents[1] / "docs-source" / "upgrading.md").read_text()
    note = page[page.index("## Never-stage list in pre-commit") :].split("\n## ")[0]
    assert "`!" in note and "claude/config/never-stage.txt" in note


def test_that_line_allows_the_path_at_the_top_only(tmp_path):
    kit = copied_kit(tmp_path)
    shutil.copytree(HOOKS.parent / "config", kit / "config")
    with open(kit / "config" / "never-stage.txt", "a") as f:
        f.write("\n!/.npmrc\n")
    repo = make_repo(tmp_path, kit)
    repo.write(".npmrc")
    repo.add("-f", ".npmrc")
    assert repo.commit().returncode == 0
    repo.write("sub/.npmrc")
    repo.add("-f", "sub/.npmrc")
    p = repo.commit()
    assert p.returncode != 0 and "  sub/.npmrc (pattern" in p.stderr


@pytest.mark.parametrize("broken", ["missing", "raising"])
def test_a_failed_comparison_with_the_base_refuses_and_says_so(tmp_path, broken):
    kit = copied_kit(tmp_path)
    shutil.copytree(HOOKS.parent / "config", kit / "config")
    repo = make_repo(tmp_path, kit)
    base_moves(repo, _npmrc="new\n", _env="new\n")
    helper = kit / "hooks" / "mergecheck.py"
    if broken == "missing":
        helper.unlink()
        why = "No module named 'mergecheck'"
    else:
        text = helper.read_text()
        start = "def base_commits(heads: list[str]) -> list[tuple[str, str]]:\n"
        assert start in text
        fail = start + '    raise RuntimeError("no\\nbase")\n'
        helper.write_text(text.replace(start, fail))
        why = "no\\x0abase"
    # A clean scan and size check: only the never-stage check is looked at.
    p = merge(repo)
    assert p.returncode != 0 and RULE in p.stderr and BASE not in p.stderr
    assert "  .env (pattern" in p.stderr and "  .npmrc (pattern" in p.stderr
    line = (
        "pre-merge-commit: cannot tell whether these paths come from a base "
        f"branch ({why}); run /kit"
    )
    assert line in p.stderr.splitlines(), p.stderr
    errors = [e for e in repo.events() if e["kind"] == "error"]
    assert [e["rule"] for e in errors] == ["pre-commit.never-stage-base-failed"]


# ---------------------------------------------------------------- scan rules


@pytest.mark.parametrize(
    "text,path",
    [
        ('[extend]\npath = "config/base.toml"\n', "config/base.toml"),
        ("title = 'x'\n[Extend]\n# why\nPath='a.toml' # b\n[[rules]]\n", "a.toml"),
        ("[extend]\nuseDefault = true\n[allowlist]\npath = 'no'\n", ""),
        ("[extend]\nuseDefault = true", ""),
        ("", ""),
    ],
)
@pytest.mark.parametrize("parser", ["tomllib", "none"])
def test_the_path_a_config_extends(monkeypatch, text, path, parser):
    if parser == "none":
        monkeypatch.setattr(mergecheck, "tomllib", None)
    assert mergecheck.extended(text.encode()) == path


OWN = '[[rules]]\nid = "own"\nregex = "OWN-[0-9]{6}"\n'


def scanned_merge(repo, **files: str) -> subprocess.CompletedProcess:
    """Merge a branch with these files, with the gitleaks on PATH."""
    run(repo, "branch", "other")
    record(repo, ours="ours\n")
    on(repo, "other")
    record(repo, **files)
    on(repo, "feat")
    repo.env["PATH"] = os.environ["PATH"]
    return merge(repo)


@pytest.mark.usefixtures("gitleaks")
@pytest.mark.parametrize("secret", [False, True])
def test_a_config_that_extends_files_of_the_repository(repo, secret):
    for name, text in {
        ".gitleaks.toml": '[extend]\npath = "config/one.toml"\n',
        "config/one.toml": '[extend]\npath = "config/two.toml"\n',
        "config/two.toml": OWN,
    }.items():
        repo.write(name, text)
        repo.add(name)
    run(repo, "commit", "-qm", "chore: rules", "--no-verify")
    # The incoming branch cannot take the rule away.
    p = scanned_merge(
        repo, sample="OWN-123456\n" if secret else "clean\n", **{"config/two.toml": ""}
    )
    if secret:
        assert p.returncode != 0 and "[pre-commit.secret]" in p.stderr, p.stderr
    else:
        assert p.returncode == 0, p.stderr


def test_a_config_that_extends_a_missing_file_says_so(repo):
    repo.write(".gitleaks.toml", '[extend]\npath = "../base.toml"\n')
    repo.add(".gitleaks.toml")
    record(repo, base="base\n")
    run(repo, "branch", "other")
    record(repo, ours="ours\n")
    on(repo, "other")
    record(repo, sample="x\n")
    on(repo, "feat")
    p = merge(repo)
    assert p.returncode != 0
    assert "the gitleaks rules extend ../base.toml" in p.stderr
    assert "[pre-commit.scan-not-prepared]" in p.stderr


# ---------------------------------------------------------------- history


def evil_merge(repo) -> None:
    """`other` holds a merge whose resolution adds a token, and a later commit
    that removes it."""
    record(repo, f="base\n")
    on(repo, "third", "feat")
    record(repo, f="third\n")
    on(repo, "other", "feat")
    record(repo, f="other\n")
    assert repo.git("merge", "-q", "third").returncode != 0
    record(repo, f=TOKEN)
    record(repo, f="clean\n")
    on(repo, "feat")
    record(repo, ours="ours\n")


@pytest.mark.usefixtures("gitleaks")
def test_a_secret_in_an_incoming_merge_commit_is_found(repo):
    evil_merge(repo)
    repo.env["PATH"] = os.environ["PATH"]
    p = merge(repo)
    assert p.returncode != 0 and "[pre-commit.secret]" in p.stderr, p.stderr
    assert FAKE not in p.stderr


def with_git(repo, body: str) -> subprocess.CompletedProcess:
    """Run pre-commit with a git that behaves as an older one. Git puts its own
    folder first on the PATH of a hook it runs, so the hook is run by hand."""
    git = Path(repo.env["PATH"].split(os.pathsep)[0]) / "git"
    git.write_text(f'#!/bin/bash\n{body}\nexec "{shutil.which("git")}" "$@"\n')
    git.chmod(0o755)
    return subprocess.run(
        [str(HOOKS.parent / "git-hooks" / "pre-commit")],
        cwd=repo.root,
        env=repo.env,
        capture_output=True,
        text=True,
    )


def test_a_git_without_remerge_diff_warns(repo):
    evil_merge(repo)
    run(repo, "merge", "-q", "--no-commit", "other")
    p = with_git(repo, 'case "$*" in *remerge*) exit 128 ;; esac')
    assert p.returncode == 0, p.stderr
    assert "NOT scanned for secrets (needs Git 2.36)" in p.stderr


def test_an_incoming_octopus_merge_warns(repo):
    record(repo, base="base\n")
    for name in ("one", "two"):
        on(repo, name, "feat")
        record(repo, **{name: name})
    on(repo, "other", "feat")
    record(repo, three="three")
    run(repo, "merge", "-q", "--no-edit", "--no-verify", "one", "two")
    on(repo, "feat")
    record(repo, ours="ours\n")
    p = merge(repo)
    assert p.returncode == 0, p.stderr
    assert "NOT scanned for secrets (three or more parents)" in p.stderr


# ---------------------------------------------------------------- attributes


@pytest.mark.parametrize("merging", [False, True])
@pytest.mark.parametrize(
    "attr,hides",
    [("-diff", True), ("binary", True), ("diff=pdf", True), ("diff=lfs", False)],
)
def test_an_older_git_names_what_attributes_hide(repo, merging, attr, hides):
    run(repo, "config", "diff.pdf.textconv", "true")
    record(repo, base="base\n")
    if merging:
        run(repo, "branch", "other")
        record(repo, ours="ours\n")
        on(repo, "other")
    repo.write(".gitattributes", f"*.txt {attr}\n*.png {attr}\n")
    repo.write("s.txt", "hello\n")
    repo.write("i.png", "\0\1")
    repo.add(".gitattributes", "s.txt", "i.png")
    if merging:
        record(repo)
        on(repo, "feat")
        run(repo, "merge", "-q", "--no-commit", "other")
    # A git before 2.43 does not know GIT_ATTR_SOURCE.
    p = with_git(repo, "unset GIT_ATTR_SOURCE")
    assert p.returncode == 0, p.stderr
    said = "hides these staged files from the secret scan, so they were NOT scanned"
    assert (f"{said}: s.txt\n" in p.stderr) == hides, p.stderr
    if not hides:
        assert p.stderr == ""


@pytest.mark.parametrize("attr,hides", [("-diff", True), ("diff=lfs", False)])
@pytest.mark.parametrize("merge_commit", [False, True])
def test_an_older_git_names_what_attributes_hide_in_the_history(
    repo, attr, hides, merge_commit
):
    """The incoming branch takes the files away again: only its history, which
    the scan of incoming commits reads, holds them."""
    record(repo, base="base\n")
    on(repo, "other", "feat")
    record(repo, _gitattributes=f"*.txt {attr}\n*.png {attr}\n", o="o\n")
    if merge_commit:  # only the merge commit itself holds s.txt
        on(repo, "third", "feat")
        record(repo, third="third\n")
        on(repo, "other")
        run(repo, "merge", "-q", "--no-commit", "--no-ff", "third")
    repo.write("i.png", "\0\1")
    repo.add("i.png")
    record(repo, **{"s é.txt": "hello\n"})
    run(repo, "rm", "-q", "s é.txt", "i.png")
    record(repo)
    on(repo, "feat")
    record(repo, ours="ours\n")
    run(repo, "merge", "-q", "--no-commit", "other")
    p = with_git(repo, "unset GIT_ATTR_SOURCE")
    assert p.returncode == 0, p.stderr
    said = (
        "pre-commit: warning: a git attribute hides these files of the incoming "
        "commits from the secret scan, so they were NOT scanned: s é.txt\n"
    )
    assert p.stderr == (said if hides else "")
    # A git that reads the attributes from the empty tree scans them all.
    assert with_git(repo, "").stderr == ""
