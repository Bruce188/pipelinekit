"""The project section of check.py: the standard checks a repository switched off."""

import importlib
import json
import subprocess
import sys
from types import SimpleNamespace

import check_project  # noqa: E402  (check.py put its folder on the path)
import pytest
from check_fixtures import KIT, check

SHIP = KIT.parent / "ship"
CASES = json.loads((SHIP / "tests" / "switch_line_cases.json").read_text())


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def report(monkeypatch, cwd):
    monkeypatch.chdir(cwd)
    items = []
    c = SimpleNamespace(
        quick=True, add=lambda s, level, msg, fix="": items.append((s, level, msg))
    )
    check_project.check_project(c)
    assert all(s == "project" and level == "info" for s, level, _ in items)
    return [msg for _, _, msg in items]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key, value in {
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CEILING_DIRECTORIES": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    return work


def commit(work, rel, text):
    path = work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(work, "add", rel)
    git(work, "commit", "-q", "-m", "docs: rules")


def test_off_lines_on_the_remote_default_branch(repo, tmp_path, monkeypatch):
    commit(repo, "CLAUDE.md", "# Rules\n\n- Green base: off\n")
    commit(repo, ".claude/CLAUDE.md", "**Combined test:** off\n")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    (repo / "CLAUDE.md").write_text("Acceptance test: off\n")
    assert report(monkeypatch, repo) == [
        "green base is off (CLAUDE.md:3 on main)",
        "combined test is off (.claude/CLAUDE.md:1 on main)",
        "read on main; ship.py reads these lines on the base branch of each pull "
        "request, which can be another branch",
    ]


def test_the_working_tree_without_a_remote(repo, monkeypatch):
    (repo / "CLAUDE.md").write_text("Acceptance test: off\n")
    assert report(monkeypatch, repo) == [
        "acceptance test is off (CLAUDE.md:1 (working tree))"
    ]


def test_slow_base_read_does_not_claim_all_checks_are_on(repo, monkeypatch):
    commit(repo, "CLAUDE.md", "Green base: off")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def timeout(argv, timeout):
        assert timeout <= 1
        if "ls-tree" in argv:
            return 0, "CLAUDE.md\n", ""
        assert "show" in argv
        return None, "", "timed out"

    monkeypatch.setattr(check_project, "run", timeout)
    items = report(monkeypatch, repo)
    assert check_project.ALL_ON not in items
    assert "CLAUDE.md" in items[0] and "could not" in items[0]


def test_no_off_line(repo, monkeypatch):
    commit(repo, "CLAUDE.md", "Green base: on\nWe may write Green base: off later.\n")
    assert report(monkeypatch, repo) == [check_project.ALL_ON]


def test_outside_a_repository(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert report(monkeypatch, tmp_path) == ["not in a git repository"]


@pytest.mark.parametrize(("line", "name"), CASES)
def test_the_same_lines_as_ship(line, name):
    assert check_project.switch_name(line) == name


def test_the_same_patterns_as_ship(monkeypatch):
    monkeypatch.syspath_prepend(str(SHIP))
    ship_checks = importlib.import_module("ship_checks")
    assert check_project.SWITCH.pattern == ship_checks.SWITCH.pattern
    assert check_project.LINE_LEAD.pattern == ship_checks.LINE_LEAD.pattern
    for name in [m for m in sys.modules if m.startswith("ship_")]:
        monkeypatch.delitem(sys.modules, name)


def test_the_report_has_the_section(kit, repo):
    (repo / "CLAUDE.md").write_text("Combined test: off\n")
    _, out = check(kit, "--quick", cwd=repo)
    assert "Standard checks of this repository\n" in out
    assert "  [info] combined test is off (CLAUDE.md:1 (working tree))" in out
