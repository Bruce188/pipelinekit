"""git config writing an alias that hides core.hooksPath in a git option.

git config reads no option after the key, so a value that starts with `-` is
the value, whatever letters it has."""

import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / "bash-guard.py"
H = "core.hooksPath=/dev/null"
WRITES = [
    "git config {}",
    "git config --add {}",
    "git config --global {}",
    "git config --system {}",
    "git config set {}",
    "git config set --append {}",
    "git config --replace-all {}",
    "git config --file .git/config {}",
    "git config --type=path {}",
    "git config -- {}",
    "git -C . config {}",
]
HIDING = [
    f"-c {H} commit",
    f"-c{H} commit",
    "-c CORE.HOOKSPATH=/x commit",
    '-c core.hooks"Pa"th=/x commit',
    f"-c '{H}' commit",
    "-c core.hooksPa\\th=/x commit",
    f"-C . -p -c user.name=x -c {H} commit",
    "--config-env=core.hooksPath=X commit",
    "--config-env core.hooksPath=X commit",
    "--exec-path=/tmp/x commit",
    "--no-pager --exec-path=/tmp/x status",
    f"-c alias.h='-c {H} commit' h",
    "-c include.path=/x commit",
]


def verdict(cmd, cwd):
    p = subprocess.run(
        [str(GUARD)],
        input=json.dumps({"tool_input": {"command": cmd}, "cwd": str(cwd)}),
        capture_output=True,
        text=True,
        env={**os.environ, "PIPELINEKIT_LOG": "0"},
    )
    if p.returncode == 0:
        assert p.stdout == "", p.stdout
        return "allow"
    head = p.stderr.splitlines()[0]
    return head[head.rindex("[") + 1 : -1]


@pytest.mark.parametrize("write", WRITES)
def test_every_way_to_write_it_is_refused(write, tmp_path):
    cmd = write.format("alias.c " + shlex.quote(HIDING[0]))
    assert verdict(cmd, tmp_path) == "git.config-indirect"
    assert verdict(f"bash -c {shlex.quote(cmd)}", tmp_path) == "git.config-indirect"


@pytest.mark.parametrize("value", HIDING)
def test_every_spelling_of_the_option_is_refused(value, tmp_path):
    cmd = "git config alias.c " + shlex.quote(value)
    assert verdict(cmd, tmp_path) == "git.config-indirect"


@pytest.mark.parametrize(
    "args,want",
    [
        ("alias.st status", "allow"),
        ("alias.lg 'log --oneline'", "allow"),
        ("alias.l '-c color.ui=always log -e'", "allow"),
        ("alias.l '-p log --exec-path'", "allow"),
        ("alias.g 'grep core.hooks'", "allow"),
        ("set alias.st 'status -s'", "allow"),
        ("--add alias.st '--no-pager diff'", "allow"),
        ("--get alias.c", "allow"),
        ("--unset alias.c", "allow"),
        ("core.pager 'less -e'", "allow"),
        ("user.name -e", "allow"),
        ("--global alias.st status", "git.config-global"),
        # git stores the first value; what looks like an option after it is none.
        ("alias.c 'commit --no-verify' --get", "git.no-verify"),
        ("alias.c '-c user.name=x commit -n'", "git.no-verify"),
        ("alias.c 'config core.hooksPath /x'", "git.config-hookspath"),
        ("-e", "git.config-indirect"),
        ("--global --edit", "git.config-indirect"),
    ],
)
def test_other_config_commands_keep_their_answer(args, want, tmp_path):
    assert verdict(f"git config {args}", tmp_path) == want


@pytest.mark.parametrize(
    "bad,good",
    [
        ("git remote rename fork origin", "git remote get-url origin"),
        ("git remote -v remove origin", "git remote -v show origin"),
        ("git remote rm origin", "git remote show rm"),
        ("firejail --quiet git push origin main", "firejail --quiet git status"),
        ("busybox env git commit -n", "busybox env git commit -m x"),
        (
            "printf -v M 'x --no-verify'; git commit -m $M",
            "printf -v M '%s' x; git commit -m $M",
        ),
    ],
)
def test_push_routes(bad, good, tmp_path, guard_verdict):
    if bad.startswith("busybox"):
        assert verdict(bad, tmp_path) == "git.no-verify"
    assert guard_verdict(good, tmp_path) == "allow"
    assert guard_verdict(bad, tmp_path).startswith("block ")


@pytest.mark.parametrize(
    "key,bad,good",
    [
        ("remote.origin.mirror", "true", "false"),
        ("push.default", "matching", "simple"),
        ("remote.origin.push", "HEAD:main", "HEAD:topic"),
    ],
)
def test_saved_push(key, bad, good, tmp_path, monkeypatch, guard_verdict):
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = tmp_path / "proj"
    subprocess.run(["git", "init", "-b", "topic", repo], check=True)
    config = ["git", "-C", repo, "config"]
    subprocess.run([*config, key, good], check=True)
    cmd = "cd $HOME/proj && git push"
    assert guard_verdict(cmd, tmp_path) == "allow"
    subprocess.run([*config, key, bad], check=True)
    if key.endswith(".push"):
        subprocess.run([*config, "--add", key, good], check=True)
    if key == "push.default":
        assert verdict("git push", repo) == "git.push-all"
    for push in (cmd, cmd + " origin", "git push"):
        assert guard_verdict(push, repo).startswith("block ")


@pytest.mark.parametrize("lookup", ["symbolic-ref", "config"])
def test_push_timeout(tmp_path, monkeypatch, guard_verdict, lookup):
    run = subprocess.run

    def timeout(*args, **kwargs):
        if lookup not in args[0]:
            return run(*args, **kwargs)
        raise subprocess.TimeoutExpired("git", 10)

    monkeypatch.setattr(subprocess, "run", timeout)
    for push in ("git push", "git push origin"):
        assert guard_verdict(push, tmp_path) == "block parse.unparsable"


def test_push_guidance(tmp_path):
    subprocess.run(["git", "init", "-b", "topic", tmp_path], check=True)
    subprocess.run(["git", "-C", tmp_path, "remote", "add", "fork", "."], check=True)
    for cmd, wrong in [
        ("git push", "git push origin"),
        ("eval " * 6 + "git status", "simplify the quoting"),
        ("echo " + "$(" * 105 + "git status" + ")" * 105, "simplify the quoting"),
    ]:
        p = subprocess.run(
            [str(GUARD)],
            input=json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)}),
            capture_output=True,
            text=True,
        )
        assert p.returncode == 2 and "Next:" in p.stderr and wrong not in p.stderr
