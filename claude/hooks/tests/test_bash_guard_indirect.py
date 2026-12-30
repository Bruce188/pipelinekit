"""bash-guard.py: aliases a line sets and then uses, variables set by a builtin
or a construct that takes their name, the programs in git's exec path, commands
that git and trap run, and a refusal that nobody can read. Each list holds the
refused forms and the ordinary commands next to them."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys

import pytest
from test_bash_guard_routes import GIT_ENV, GUARD, HOOKS, env, verdict

__all__ = ["env"]  # the fixture

PROTECTED = "git.push-protected"
NO_VERIFY = "git.no-verify"
UNREADABLE = "parse.unparsable"
CONFIG = "git.config-environment"
OVERRIDE = "git.override-variable"
EXPANSION = "git.add-expansion"
CORE = "/usr/lib/git-core"

SHELL_ALIASES = [
    ("BASH_ALIASES[g]='git push origin main'", PROTECTED),
    ('BASH_ALIASES["g"]="git push origin main"', PROTECTED),
    ("declare BASH_ALIASES[g]='git push origin main'", PROTECTED),
    ("BASH_ALIASES[g]='git push'; BASH_ALIASES[g]+=' origin main'", PROTECTED),
    ("BASH_ALIASES=(g 'git push origin main')", UNREADABLE),
    ("BASH_ALIASES[$n]='git push'", UNREADABLE),
    ("printf -v 'BASH_ALIASES[g]' 'git push origin main'", UNREADABLE),
    ("read 'BASH_ALIASES[g]' <<< 'git push origin main'", UNREADABLE),
    ("alias g='git push'; g origin main", PROTECTED),
    ("alias g='git push'; eval 'g origin main'", PROTECTED),
    ("BASH_ALIASES[g]='git commit'; g -n -m x", NO_VERIFY),
    ("alias git='git commit'; git -n -m x", NO_VERIFY),
    ("alias gc='git commit'; gc $OPT -m x", UNREADABLE),
    ("BASH_ALIASES[g]='git push'", "allow"),
    ('echo "${!BASH_ALIASES[@]}"; unset "BASH_ALIASES[g]"', "allow"),
    ("alias gs='git status' gp='git push'; gs -s; gp origin feat", "allow"),
    ("alias gc='git commit'; gc -m \"fix: use $M here\"", "allow"),
    ("alias ls='ls --color=auto'; ls -a", "allow"),
    ("alias a=b b=a; a", "allow"),
]

GIT_ALIASES = [
    ("git config alias.q push; git q origin main", PROTECTED),
    ("git config --global alias.q commit && git q -n -m x", "git.config-global"),
    ("git config set alias.q commit; git q -n -m x", NO_VERIFY),
    ("git config --add alias.Q commit; git q -n -m x", NO_VERIFY),
    ("git config --local alias.q commit; bash -c 'git q -n -m x'", NO_VERIFY),
    ('git config alias.q "$V"; git q -m x', UNREADABLE),
    ('git config "alias.$n" commit; git q -n -m x', UNREADABLE),
    ("git config alias.q commit; git q -m x", "allow"),
    ("git config alias.lg 'log --oneline' && git lg -5", "allow"),
    ('git config "branch.$b.remote" origin', "allow"),
]

# Whatever sets a variable by its name: {0} is the name.
SETS = [
    "exec {{{0}}}>f",
    "{{{0}}}>f",
    "{{ :; }} {{{0}}}<f",
    "wait -n -p {0}",
    "wait -np {0} $p",
    "wait -p{0}",
    "command wait -p {0}",
    "coproc {0} {{ cat; }}",
    "coproc {0} (cat)",
    "coproc {0} while read x; do echo; done",
    "printf -v {0} x",
    "printf -v{0}[0] x",
    "compgen -V {0} -c gi",
    "read -r {0}",
    "mapfile -t {0}",
    "getopts ab {0}",
    "getopts -- ab {0}",
    "for {0} in a; do :; done",
    "let {0}=1",
    "let '{0} = 1'",
    "(( {0}=1 ))",
    "true\n(({0}=1))",
    "(( {0} |= 1 ))",
    "(( {0} <<= 1 ))",
    "(({0}++))",
    "for ((i=0;i<3;{0}++)); do :; done",
    ": $(({0}=1))",
    "[[ 1 -eq {0}=1 ]]",
    ": ${{{0}:=1}}",
    ': "${{{0}=1}}"',
    "trap 'let {0}=1' DEBUG",
]
# The same with the name made at run time.
MADE = [
    "n=HOME; let $n=5",
    'let "${n}_PUSH = 1"',
    "let $(echo HOME)=1",
    "(( $n = 1 ))",
    "(( ${n}_PUSH=1 ))",
    "(( ++$n ))",
    ": $(( ${n}_PUSH=1 ))",
    "[[ ${n}_PUSH=1 -eq 1 ]]",
    ": ${!n:=/dev/null}",
    ": ${!n=1}",
]
NAMED = [(f"{s.format('HOME')}; git commit -m x", CONFIG) for s in SETS]
NAMED += [(f"set -a; {s.format('ALLOW_MAIN_PUSH')}; bash r.sh", OVERRIDE) for s in SETS]
NAMED += [
    *((f"{s}; git push origin feat", OVERRIDE) for s in MADE),
    ("while (( $i < 3 )); do git status; i=$((i+1)); done", "allow"),
    ("(( $n == 3 || $n != 4 && $n <= $m )) && git log -1", "allow"),
    ("for ((i=$a; i<=$b; i++)); do git log -1; done", "allow"),
    ("[[ $n -eq 3 && $a == b=c ]] && git log -1", "allow"),
    ('let i=$n+1; echo "${!n} ${a}=1"; git log -1', "allow"),
    ("exec {XDG_CONFIG_HOME}>f; git commit -m x", CONFIG),
    ("wait -p GIT_CONFIG_GLOBAL; git commit -m x", CONFIG),
    ("wait -p PIPELINEKIT_ALLOW_SECRET; bash release.sh", OVERRIDE),
    ("exec -c git commit -m x", CONFIG),
    ("exec -cl git commit -m x", CONFIG),
    ("exec -a x -c git commit -m x", CONFIG),
    ("exec {HOME[0]}>f; git commit -m x", CONFIG),
    (": ${x:-${ALLOW_MAIN_PUSH:=1}}; bash r.sh", OVERRIDE),
    ("exec -a x git commit -m x", "allow"),
    ("exec {fd}>log; echo hi >&$fd; exec {fd}>&-; git status", "allow"),
    ("exec {HOME}>f; ls", "allow"),
    ("echo {HOME}; git status", "allow"),
    ("npm test & wait -n -p done_pid $!; git status", "allow"),
    ("coproc P { cat; }; git status", "allow"),
    ("if [[ $HOME == /root ]]; then git status; fi", "allow"),
    ("(( n < 5 )) && git log -1", "allow"),
    ("echo $ALLOW_MAIN_PUSH", "allow"),
    ('echo "${ALLOW_MAIN_PUSH:-unset}"', "allow"),
    ("(( ALLOW_MAIN_PUSH == 1 )) && echo set", "allow"),
    ("grep ALLOW_MAIN_PUSH file", "allow"),
    ("rg 'ALLOW_MAIN_PUSH='", "allow"),
    ("grep -F '${ALLOW_MAIN_PUSH:=1}' README.md", "allow"),
]

# `((` starts one arithmetic command, unless it opens two subshells.
ARITHMETIC = [
    ("(( x << 2 ))\ngit push origin main", PROTECTED),
    ("for ((i=0;i<3;i++)); do git push origin main; done", PROTECTED),
    ("for ((;;)) { git push origin main; }", PROTECTED),
    ("(( $(git push origin main; echo 1) ))", PROTECTED),
    ("((git commit -n -m x); true)", NO_VERIFY),
    ("((echo a) | (git push origin main))", PROTECTED),
    ("((a = 1 << 3)); echo $a; git status", "allow"),
    ("echo $((1<<4)) $(( (2+3)*4 )); git status", "allow"),
]

PROGRAMS = [
    (f"{CORE}/git-commit-tree abc -m x", "git.hookless-commit"),
    (f"{CORE}/git-commit --no-verify -m x", NO_VERIFY),
    (f"{CORE}/git-push origin main", PROTECTED),
    ("git-push origin main", PROTECTED),
    ("./x/git-push origin main", PROTECTED),
    ("bash -c 'git-push origin main'", PROTECTED),
    ("find . -exec git-push origin main \\;", PROTECTED),
    (f"{CORE}/git-config --global a.b c", "git.config-global"),
    (f"{CORE}/git-add .env", "git.never-stage"),
    ("HOME=/x git-commit -m x", CONFIG),
    ("git-push origin feat", "allow"),
    ("git-lfs push origin main", "allow"),
    ("git-filter-repo --analyze; git-cliff -o CHANGELOG.md", "allow"),
    ("man git-commit; which git-push", "allow"),
]

INDEX = [
    ("F=.env; git update-index --add $F", EXPANSION),
    ('git update-index --ad -- "$F"', EXPANSION),
    ("git update-index --add `ls`", EXPANSION),
    ("git update-index --add --cacheinfo 100644,abc,$F", EXPANSION),
    ('git update-index --cacheinfo 100644 abc "$F"', EXPANSION),
    ('git update-index --add --cacheinfo "$INFO"', EXPANSION),
    ("git ls-files -o | xargs git update-index --add", EXPANSION),
    ("find . -exec git update-index --add {} \\;", EXPANSION),
    ("git update-index --add src/app.ts", "allow"),
    ("git update-index --add --cacheinfo 100644,$sha,src/app.ts", "allow"),
    ("git update-index --add --cacheinfo 100644 $sha src/app.ts", "allow"),
    ('git update-index --chmod=+x "$F"', "allow"),
    ('git update-index --assume-unchanged "$F"', "allow"),
]

RUN_BY_GIT = [
    (f"{name}='git push origin main' git log", PROTECTED)
    for name in (
        *("GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "EDITOR", "VISUAL", "GIT_PAGER"),
        *("PAGER", "GIT_EXTERNAL_DIFF", "GIT_SSH_COMMAND", "GIT_SSH", "GIT_ASKPASS"),
    )
]
RUN_BY_GIT += [
    ("export VISUAL='git commit --no-verify'; git commit", NO_VERIFY),
    ("GIT_PAGER='git push origin main'; export GIT_PAGER; git log", PROTECTED),
    ("env PAGER='git push origin main' git log", PROTECTED),
    ("GIT_EDITOR='sh -c \"git push origin main\"' git commit", PROTECTED),
    ("GIT_EDITOR=$X git commit", UNREADABLE),
    ("git difftool -x 'git push origin main'", PROTECTED),
    ("git difftool -yx'git push origin main'", PROTECTED),
    ("git difftool --extcmd='git push origin main' HEAD", PROTECTED),
    ("git difftool -t vimdiff --ext 'git push origin main'", PROTECTED),
    ("GIT_PAGER=cat git log -1", "allow"),
    ("GIT_EDITOR=true git rebase --continue", "allow"),
    ("GIT_SEQUENCE_EDITOR='sed -i s/pick/reword/' git rebase -i main", "allow"),
    ('GIT_SSH_COMMAND="ssh -i $KEY" git fetch', "allow"),
    ("GIT_ASKPASS= git fetch", "allow"),
    ("export EDITOR=$(which vim)", "allow"),
    ("git difftool -y -t vimdiff HEAD~1", "allow"),
    ("git difftool -x 'diff -u' HEAD", "allow"),
]

TRAPS = [
    ("trap 'git push origin main' EXIT", PROTECTED),
    ("trap -- 'git commit -n -m x' EXIT INT", NO_VERIFY),
    ("bash -c \"trap 'git push origin main' EXIT\"", PROTECTED),
    ('trap "$X" EXIT', UNREADABLE),
    ("trap 'rm -rf \"$T\"' EXIT", "allow"),
    ('trap "kill $pid" EXIT; git status', "allow"),
    ("trap - EXIT", "allow"),
    ("trap '' INT", "allow"),
    ("trap 2 3; trap -p; trap INT", "allow"),
    ("trap cleanup EXIT INT TERM; git status", "allow"),
]


@pytest.mark.parametrize(
    "cmd,want",
    SHELL_ALIASES
    + GIT_ALIASES
    + NAMED
    + ARITHMETIC
    + PROGRAMS
    + INDEX
    + RUN_BY_GIT
    + TRAPS,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want


def run_with(env, redirect, script, args, text, cwd):
    line = shlex.join([sys.executable, str(script), *args]) + " " + redirect
    e = dict(GIT_ENV, CLAUDE_HOME=str(env["home"]), PIPELINEKIT_LOG="0")
    return subprocess.run(
        ["bash", "-c", line], input=text, text=True, env=e, cwd=cwd
    ).returncode


UNWRITABLE = ["2>&-", "2>&- >&-"]
if sys.platform.startswith("linux"):
    UNWRITABLE.append("2>/dev/full")


@pytest.mark.parametrize("redirect", UNWRITABLE)
@pytest.mark.parametrize("text", ["git push origin main", "git push 'x", None])
def test_a_refusal_blocks_without_a_stderr(env, redirect, text):
    data = "no json"
    if text:
        data = json.dumps({"tool_input": {"command": text}, "cwd": str(env["repo"])})
    assert run_with(env, redirect, GUARD, [], data, env["repo"]) == 2


@pytest.mark.parametrize("redirect", UNWRITABLE)
def test_pre_commit_refuses_without_a_stderr(env, redirect, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=GIT_ENV)
    (tmp_path / ".env").write_text("x\n")
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", "-f", ".env"], check=True, env=GIT_ENV
    )
    guard = HOOKS / "bash-guard.py"
    assert run_with(env, redirect, guard, ["pre-commit"], "", tmp_path) == 3


@pytest.mark.parametrize(
    "opener,closer", [("$(echo ", ")"), ("<(cat ", ")"), ("${x:-", "}")]
)
def test_text_nested_too_deep_to_check_is_refused_at_once(env, opener, closer):
    def nested(depth):
        return "echo " + opener * depth + "ls" + closer * depth + "; git status"

    assert verdict(env, nested(20)) == "allow"
    assert verdict(env, nested(3000)) == UNREADABLE
