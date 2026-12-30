"""`check.py --cloud`: what would stop a cloud session from sending its records."""

import json
import subprocess

import check_cloud
import pytest
from check_fixtures import check


class Lines:
    def __init__(self, home):
        self.home, self.items = home, []

    def path(self, rel):
        return str(self.home / rel)

    def add(self, section, level, msg, fix=""):
        assert section == "cloud"
        self.items.append((level, msg, fix))

    def of(self, level):
        return [m for lv, m, _ in self.items if lv == level]


@pytest.fixture
def work(tmp_path, monkeypatch):
    def git(*args, cwd=tmp_path):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

    for key in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{key}_NAME", "t")
        monkeypatch.setenv(f"GIT_{key}_EMAIL", "t@example.com")
    git("init", "-q", "-b", "main", "origin")
    for n in range(2):
        git("commit", "-q", "--allow-empty", "-m", f"chore: {n}",
            cwd=tmp_path / "origin")  # fmt: skip
    git("clone", "-q", str(tmp_path / "origin"), "work")
    monkeypatch.chdir(tmp_path / "work")
    for rel in check_cloud.HELPERS:
        path = tmp_path / "home/skills" / rel
        path.parent.mkdir(parents=True)
        path.write_text("print('usage')\n")
    return tmp_path


def gh(monkeypatch, tmp_path, answer, code=0):
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    (folder / "gh").write_text(
        f"#!/bin/sh\n[ \"$1\" = api ] || exit 9\nprintf '%s' '{answer}'\nexit {code}\n"
    )
    (folder / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{check_cloud.os.environ['PATH']}")


def report(tmp_path):
    c = Lines(tmp_path / "home")
    check_cloud.check_cloud(c)
    return c


GOOD = json.dumps({"full_name": "o/r", "permissions": {"push": True}})


def test_a_session_that_can_do_it_all(work, monkeypatch):
    gh(monkeypatch, work, GOOD)
    monkeypatch.setenv("CLAUDE_CODE_REMOTE", "true")
    found = report(work)
    assert found.of("fail") == []
    assert found.of("pass") == [
        "the checkout has its whole history",
        "gh api answers about o/r, with write access",
        "ship/ship.py starts",
        "judge-loop/loop.py starts",
    ]
    assert found.of("info")[0] == "a cloud session"
    assert "--agents fallback" in found.of("info")[1]


@pytest.mark.parametrize(
    ("answer", "code", "why"),
    [
        ('{"full_name": "o/r", "permissions": {"push": false}}', 0, "cannot write"),
        ('{"full_name": "o/r"}', 0, "cannot write to o/r"),
        ("", 1, "gh api does not answer"),
        ("nonsense", 0, "gh api does not answer"),
        ('{"full_name": "$(x)"}', 0, "gh api does not answer"),
    ],
)
def test_an_account_that_cannot_send_records_fails(
    work, monkeypatch, answer, code, why
):
    gh(monkeypatch, work, answer, code)
    found = report(work).of("fail")
    assert len(found) == 1
    assert why in found[0]


def test_a_shallow_checkout_fails_with_the_command_that_fixes_it(work, monkeypatch):
    gh(monkeypatch, work, GOOD)
    url = f"file://{work}/origin"
    subprocess.run(["git", "clone", "-q", "--depth", "1", url, "s"], check=True)
    monkeypatch.chdir(work / "work" / "s")
    fails = [i for i in report(work).items if i[0] == "fail"]
    assert [(m[:23], fix) for _, m, fix in fails] == [
        ("the checkout is shallow", "git fetch --unshallow origin")
    ]


def test_outside_a_repository_and_without_a_remote(work, monkeypatch):
    gh(monkeypatch, work, GOOD)
    monkeypatch.chdir(work / "origin")
    assert "no remote origin" in report(work).of("fail")[0]
    monkeypatch.chdir(work)
    assert report(work).of("fail") == ["no git repository here"]


def test_a_helper_that_does_not_start(work, monkeypatch):
    gh(monkeypatch, work, GOOD)
    (work / "home/skills/ship/ship.py").write_text("raise SystemExit(2)\n")
    assert report(work).of("fail") == ["ship/ship.py does not start"]


def test_the_section_shows_only_when_asked_for(kit):
    assert "Cloud session" not in check(kit, "--quick")[1]
    code, out = check(kit, "--quick", "--cloud", "--verbose")
    assert "Cloud session" in out
    assert code == 1  # the test folder is no repository
    assert "[fail] no git repository here" in out
    assert "[pass] ship/ship.py starts" in out


def test_unknown_history_fails_with_a_repair(work, monkeypatch):
    gh(monkeypatch, work, GOOD)
    real = check_cloud.git_value

    def git(*args):
        return "" if "--is-shallow-repository" in args else real(*args)

    monkeypatch.setattr(check_cloud, "git_value", git)
    found = report(work)
    assert "the checkout has its whole history" not in found.of("pass")
    assert any(level == "fail" and fix for level, _, fix in found.items)


def test_access_failures_name_a_fix(work, monkeypatch):
    gh(monkeypatch, work, '{"full_name":"o/r","permissions":{"push":false}}')
    denied = report(work)
    monkeypatch.setattr(check_cloud.shutil, "which", lambda _: None)
    missing = report(work)
    monkeypatch.chdir(work / "origin")
    offline = report(work)
    for found in (denied, missing, offline):
        assert any(level == "fail" and fix for level, _, fix in found.items)
