"""bash-guard.py asks before any force push, and sees through git aliases (#376).

The `permissions.ask` rules in settings.json match the command text, so
`git push -uf` or `git -C . push --force` pass them; the guard reads the
options instead. A question waits until the whole command is checked, so a
refusal further on in the same command still wins.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GUARD = HOOKS / "bash-guard.py"
NEVER_STAGE = HOOKS.parent / "config" / "never-stage.txt"
GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
for _k in (
    "PIPELINEKIT_ALLOW_SECRET",
    "ALLOW_MAIN_PUSH",
    "GIT_DIR",
    "GIT_INDEX_FILE",
):
    GIT_ENV.pop(_k, None)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, env=GIT_ENV
    )


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("force")
    home = root / "claude"
    (home / "config").mkdir(parents=True)
    shutil.copy(NEVER_STAGE, home / "config" / "never-stage.txt")
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "feat")
    # Aliases a person set up by hand, outside the guard.
    git(repo, "config", "alias.p", "push --no-verify")
    git(repo, "config", "alias.pf", "push --force")
    git(repo, "config", "alias.pu", "push -u")
    return {"home": home, "repo": repo}


def verdict(env: dict, cmd: str) -> str:
    """'allow', 'ask <rule>' or 'block <rule>'."""
    e = dict(GIT_ENV, CLAUDE_HOME=str(env["home"]), PIPELINEKIT_LOG="0")
    payload = json.dumps({"tool_input": {"command": cmd}, "cwd": str(env["repo"])})
    p = subprocess.run(
        [str(GUARD)], input=payload, capture_output=True, text=True, env=e
    )
    if p.returncode == 2:
        if cmd.startswith("git push origin ':/") and cmd.endswith(":main'"):
            assert "direct push to main" in p.stderr and "Next: git switch" in p.stderr
        first = p.stderr.splitlines()[0]
        assert first.startswith("BLOCKED: ") and first.endswith("]"), p.stderr
        return "block " + first[first.rindex("[") + 1 : -1]
    assert p.returncode == 0, p.stderr
    if not p.stdout:
        return "allow"
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "ask", out
    reason = out["permissionDecisionReason"]
    return "ask " + reason[reason.rindex("[") + 1 : -1]


FORCE = "ask git.force-push"
CASES = [
    # every spelling of a force push, to any branch
    ("git push -uf origin feat", FORCE),
    ("git push -fu origin feat", FORCE),
    ("git push -f origin feat", FORCE),
    ("git push origin feat -f", FORCE),
    ("git push -qvf origin feat", FORCE),
    ("git -C . push --force origin feat", FORCE),
    ("git -c color.ui=never push --force origin feat", FORCE),
    ("git push --forc origin feat", FORCE),
    ("git push --force-with-lease origin feat", FORCE),
    ("git push --force-with-lease=feat:abc123 origin feat", FORCE),
    ("git push --force-if-includes --force-with-lease origin feat", FORCE),
    ("git push origin +feat", FORCE),
    ("git push origin +HEAD:feat", FORCE),
    ("git push origin feat +other", FORCE),
    ("git push --force", FORCE),
    ("git push -o ci.skip -f origin feat", FORCE),
    ("nice -n 5 git push -f origin feat", FORCE),
    ("env GIT_TRACE=0 git push -f origin feat", FORCE),
    ("bash -c 'git push -f origin feat'", FORCE),
    ("git pf origin feat", FORCE),
    ("git -c alias.x='push -f' x origin feat", FORCE),
    # stronger rules still win, also later in the same command
    ("git push -f origin main", "block git.push-protected"),
    ("git push origin ':/feat: d:main'", "block git.push-protected"),
    ("git push origin ':/clean:main'", "block git.push-protected"),
    ("git push origin +main", "block git.push-protected"),
    ("git push --mirror origin", "block git.push-all"),
    ("git push -f origin feat; git push origin main", "block git.push-protected"),
    ("git push -f origin feat && git push --no-verify origin x", "block git.no-verify"),
    ("docker run --privileged x; git push origin main", "block git.push-protected"),
    ("git push -f origin x; docker run -v /etc:/e x", "block docker.mount-sensitive"),
    ("git push -f origin feat; docker run --privileged x", FORCE),
    # every value of a loop is checked, whichever comes first
    (
        "for b in fix/a refs/heads/main; do git push -f origin $b; done",
        "block git.push-protected",
    ),
    (
        "for b in refs/heads/main fix/a; do git push -f origin $b; done",
        "block git.push-protected",
    ),
    ("for b in fix/a fix/b; do git push -f origin $b; done", FORCE),
    (
        "for b in fix/a refs/heads/main; do git pf origin $b; done",
        "block git.push-protected",
    ),
    ("echo feat | xargs git push -f origin feat", "block parse.unparsable"),
    # a forced refspec set with -c, beside another setting or the arguments
    ("git -c remote.origin.push=+feat push", FORCE),
    ("git -c remote.origin.push=+feat push origin feat", FORCE),
    (
        "git -c remote.origin.push=+feat push origin main",
        "block git.push-protected",
    ),
    ("git -c remote.origin.push=+feat push other feat", "block git.push-remote"),
    (
        "git -c remote.origin.push=+feat -c remote.origin.push=main push",
        "block git.push-protected",
    ),
    (
        "git -c remote.origin.push=+feat -c remote.origin.mirror=true push",
        "block git.push-all",
    ),
    (
        "git -c remote.origin.push=+feat -c remote.pushDefault=x push",
        "block git.push-remote",
    ),
    ("git -c remote.origin.push=+ push", "block git.push-all"),
    ("git -c 'remote.origin.push= +feat' push", "block git.push-all"),
    # a push refspec or mirror set with -c can push main too
    ("git -c remote.origin.mirror=true push", "block git.push-all"),
    (
        "git -c 'remote.origin.push=+refs/heads/*:refs/heads/*' push",
        "block git.push-all",
    ),
    ("git -c push.default=matching push", "block git.push-all"),
    # and so can one written to the config
    (
        "git config remote.origin.push '+refs/heads/*:refs/heads/*'",
        "block git.push-all",
    ),
    ("git config remote.origin.mirror true", "block git.push-all"),
    ("git config push.default matching", "block git.push-all"),
    ("git config --global Push.Default matching", "block git.push-all"),
    (
        "git config --add remote.origin.push refs/heads/x:refs/heads/main",
        "block git.push-all",
    ),
    ("git config --replace-all remote.origin.push '*'", "block git.push-all"),
    ("git config remote.origin.push :", "block git.push-all"),
    ("git config remote.origin.push :master", "block git.push-all"),
    ("git config remote.origin.push main", "block git.push-all"),
    ("git -c remote.origin.mirror push", "block git.push-all"),
    ("git -c remote.origin.mirror=yes push", "block git.push-all"),
    ("git config push.default $MODE", "block git.push-all"),
    # values that push one named branch, or nothing, without force
    ("git config push.default simple", "allow"),
    ("git config push.default current", "allow"),
    ("git config push.default upstream", "allow"),
    ("git config push.default nothing", "allow"),
    ("git -c push.default=simple push origin feat", "allow"),
    ("git config remote.origin.mirror false", "allow"),
    ("git -c remote.origin.mirror=off push origin feat", "allow"),
    ("git config --add remote.origin.push refs/heads/x", "allow"),
    ("git config --replace-all remote.origin.push feat:feat", "allow"),
    ("git -c remote.origin.push=refs/heads/feat:refs/heads/feat push", "allow"),
    ("git config set remote.origin.mirror true", "block git.push-all"),
    ("git config --get remote.origin.push", "allow"),
    ("git config remote.origin.push", "allow"),
    ("git config -l", "allow"),
    ("git config --unset remote.origin.push", "allow"),
    # not a force push
    ("git push origin feat", "allow"),
    ("git push -u origin feat", "allow"),
    ("git push --set-upstream origin feat", "allow"),
    ("git push", "allow"),
    ("git pu origin feat", "allow"),
    ("git push -ofoo origin feat", "allow"),
    ("git push -o force origin feat", "allow"),
    ("git push --push-option=force origin feat", "allow"),
    ("git push --no-force-with-lease origin feat", "allow"),
    ("git push --follow-tags origin feat", "allow"),
    ("git push -d origin old-feat", "allow"),
    ("git commit -m 'fix: handle git push -f'", "allow"),
    # aliases: a write that skips the hooks is refused, and so is its use
    ('git config alias.p "push --no-verify"', "block git.no-verify"),
    ("git config alias.c 'commit -n'", "block git.no-verify"),
    ("git config alias.h 'config core.hooksPath /tmp/h'", "block git.config-hookspath"),
    ("git -c alias.h='-c core.hooksPath=/h commit' h", "block git.hookspath-option"),
    ("git config alias.s '!sh -c true'", "block git.config-indirect"),
    ("git config alias.st status", "allow"),
    ("git config alias.pf2 'push --force'", "allow"),
    ("git p origin feat", "block git.no-verify"),
]


@pytest.mark.parametrize("cmd,want", CASES, ids=[c[0] for c in CASES])
def test_force_push_and_aliases(env, cmd, want):
    assert verdict(env, cmd) == want


# Only the overrides a hook reads are refused; another ALLOW_ name is plain text.
def test_a_variable_no_hook_reads_is_not_an_override(env):
    assert verdict(env, "ALLOW_FAST_PUSH=1 git push origin feat") == "allow"


# pre-push reads ALLOW_PR_MERGE_PUSH: a push that merges a pull request is the
# human's call, as Claude merges only through ship.py merge.
def test_the_pr_merge_push_override_is_human_only(env):
    want = "block git.override-variable"
    assert verdict(env, "ALLOW_PR_MERGE_PUSH=1 git push origin feat") == want
