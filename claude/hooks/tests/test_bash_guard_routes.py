"""bash-guard.py: ways around the git checks that the plain forms miss.

Abbreviated long options, shell keywords and wrapper options, the git config
read from the environment, aliases and includes, plumbing that stages or
commits without the hooks, override variables set without an assignment, and
never-stage paths spelled in another case on a repository that ignores case,
and command text the shell reads in ways a plain split of the words misses.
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
for _k in ("PIPELINEKIT_ALLOW_SECRET", "ALLOW_MAIN_PUSH", "GIT_DIR", "GIT_INDEX_FILE"):
    GIT_ENV.pop(_k, None)
EMPTY_BLOB = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, env=GIT_ENV
    )


def make_repo(path: Path) -> Path:
    for rel in (".env", "src/app.ts", "id_rsa"):
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text("x\n")
    git(path, "init", "-q", "-b", "feat")
    return path


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("routes")
    home = root / "claude"
    (home / "config").mkdir(parents=True)
    shutil.copy(NEVER_STAGE, home / "config" / "never-stage.txt")
    repo = make_repo(root / "repo")
    # Aliases a person set up by hand, outside the guard.
    git(repo, "config", "alias.ci", "commit --no-verify")
    git(repo, "config", "alias.yolo", "!git commit --no-verify")
    git(repo, "config", "alias.pm", "push origin main")
    git(repo, "config", "alias.st", "status --short")
    git(repo, "config", "alias.loop", "loop")
    folded = make_repo(root / "folded")
    git(folded, "config", "core.ignorecase", "true")
    git(repo, "config", "core.ignorecase", "false")
    return {"home": home, "repo": repo, "folded": folded}


def verdict(env: dict, cmd: str, cwd: Path | None = None) -> str:
    """'allow', 'ask', or the rule id of the refusal."""
    e = dict(GIT_ENV, CLAUDE_HOME=str(env["home"]), PIPELINEKIT_LOG="0")
    payload = json.dumps(
        {"tool_input": {"command": cmd}, "cwd": str(cwd or env["repo"])}
    )
    p = subprocess.run(
        [str(GUARD)], input=payload, capture_output=True, text=True, env=e
    )
    if p.returncode == 2:
        first = p.stderr.splitlines()[0]
        assert first.startswith("BLOCKED: ") and first.endswith("]"), p.stderr
        return first[first.rindex("[") + 1 : -1]
    assert p.returncode == 0, (p.stdout, p.stderr)
    if p.stdout:
        return json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"]
    return "allow"


# git takes any unambiguous prefix of a long option: `--no-verif` is --no-verify.
ABBREVIATED = [
    ("git commit --no-verif -m x", "git.no-verify"),
    ("git commit --no-veri -m x", "git.no-verify"),
    ("git push --no-ve origin feat", "git.no-verify"),
    ("git merge --no-verif other", "git.no-verify"),
    ("git am --no-verif x.patch", "git.no-verify"),
    ("git push --al origin", "git.push-all"),
    ("git push --mirr origin", "git.push-all"),
    ("git push --bran origin", "git.push-all"),
    ("git push --rep=up", "git.push-remote"),
    ("git push --push-o ci.skip origin main", "git.push-protected"),
    ("git add --al", "git.bulk-staging"),
    ("git add --upd", "git.bulk-staging"),
    ("git add --no-ignore-rem src", "git.bulk-staging"),
    ("git add --pathspec-from=list", "git.pathspec-file"),
    ("git commit --pathspec-from=list -m x", "git.pathspec-file"),
    ("git commit --al -m x", "git.bulk-staging"),
    ("git config --glob user.name x", "git.config-global"),
    ("git config --sys user.name x", "git.config-global"),
    ("git config --glob --unse core.hooksPath", "git.config-hookspath"),
    ("git config --unse core.hooksPath", "git.config-hookspath"),
    ("git config --glob --remove-sec core", "git.config-global"),
]

# `{ }`, `if`, `!` and wrapper options that take an argument hide nothing.
WRAPPED = [
    ("{ git commit --no-verify -m x; }", "git.no-verify"),
    ("if true; then git commit --no-verify -m x; fi", "git.no-verify"),
    ("! git push --no-verify origin feat", "git.no-verify"),
    ("while false; do git push origin main; done", "git.push-protected"),
    ("f() { git push origin main; }; f", "git.push-protected"),
    ("env -u FOO git commit --no-verify -m x", "git.no-verify"),
    ("env -C src git commit --no-verify -m x", "git.no-verify"),
    ("nice -n 5 git commit --no-verify -m x", "git.no-verify"),
    ("timeout -s KILL 10 git push origin main", "git.push-protected"),
    ("timeout --signal=KILL 10 git push origin main", "git.push-protected"),
    ("stdbuf -o L git push origin main", "git.push-protected"),
    ("xargs -I {} git push origin main", "git.push-protected"),
    ("exec -a x git push origin main", "git.push-protected"),
    ("time -o /tmp/t git push origin main", "git.push-protected"),
    ("env -S 'git commit --no-verify -m x'", "git.no-verify"),
    ("env --split-string='git push origin main'", "git.push-protected"),
]

# The global git config holds core.hooksPath: a command that runs git may not
# change where git finds it.
CONFIG_ENV = [
    ("HOME=/tmp/h git commit -m x", "git.config-environment"),
    ("GIT_CONFIG_GLOBAL=/dev/null git commit -m x", "git.config-environment"),
    ("XDG_CONFIG_HOME=/tmp/x git commit -m x", "git.config-environment"),
    ("GIT_CONFIG_NOSYSTEM=1 git push origin feat", "git.config-environment"),
    (
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.c "
        "GIT_CONFIG_VALUE_0='commit --no-verify' git c -m x",
        "git.config-environment",
    ),
    ("env HOME=/tmp/h git commit -m x", "git.config-environment"),
    ("export HOME=/tmp/h; git commit -m x", "git.config-environment"),
    ("HOME=/tmp/h; git commit -m x", "git.config-environment"),
    ("HOME=/tmp/h bash -c 'git commit -m x'", "git.config-environment"),
    ("unset HOME; git commit -m x", "git.config-environment"),
    ("export -n HOME; git commit -m x", "git.config-environment"),
    (
        "declare -x GIT_CONFIG_GLOBAL=/dev/null; git commit -m x",
        "git.config-environment",
    ),
    ("printf -v HOME /tmp; git commit -m x", "git.config-environment"),
    ("read HOME <<< /tmp; git commit -m x", "git.config-environment"),
    ("env -i git commit -m x", "git.config-environment"),
    ("env -u HOME git commit -m x", "git.config-environment"),
    ("env --ignore-environment PATH=/usr/bin git status", "git.config-environment"),
    ("sudo git commit -m x", "git.config-environment"),
    ("sudo -u root git status", "git.config-environment"),
    ("doas git status", "git.config-environment"),
]

# An alias or an include runs what it names: a definition that skips the hooks
# is refused, and so is calling one that already exists.
INDIRECT = [
    ("git -c alias.x='commit --no-verify' x -m y", "git.no-verify"),
    ("git -c alias.x='commit -nm y' x", "git.no-verify"),
    (
        "git -c alias.x='-c core.hooksPath=/dev/null commit' x -m y",
        "git.hookspath-option",
    ),
    ("git -c alias.x='!git commit --no-verify' x", "git.config-indirect"),
    ("git -c alias.x='!true' status", "git.config-indirect"),
    ("git --config-env=alias.x=CMD x", "git.config-indirect"),
    ("git config alias.c 'commit --no-verify'", "git.no-verify"),
    ("git config --add alias.c '!sh -c true'", "git.config-indirect"),
    ("git config set alias.c 'commit -n'", "git.no-verify"),
    ("git config --replace-all alias.c 'push --no-verify'", "git.no-verify"),
    ("git ci -m x", "git.no-verify"),
    ("git CI -m x", "git.no-verify"),
    ("git yolo", "git.no-verify"),
    ("git pm", "git.push-protected"),
    ("git -c include.path=/tmp/x commit -m y", "git.config-indirect"),
    ("git -c includeIf.gitdir:/tmp/.path=/tmp/x status", "git.config-indirect"),
    ("git --config-env=include.path=CFG status", "git.config-indirect"),
    ("git config include.path /tmp/x", "git.config-indirect"),
    (
        "git config --file .git/config includeIf.onbranch:feat.path /tmp/x",
        "git.config-indirect",
    ),
    ("git config --rename-section foo core", "git.config-indirect"),
    ("git config --rename-section foo alias", "git.config-indirect"),
]

GLOBAL = "git.config-global"
REMOTE = "git.remote-change"
# A write to the global config through --file, by any path to it, and one that
# keeps a changed push destination for later pushes.
CONFIG_WRITE = [
    ("git config -f ~/.gitconfig user.name x", GLOBAL),
    ("git config -f~/.gitconfig user.name x", GLOBAL),
    ("git config set -f ~/.gitconfig user.name x", GLOBAL),
    ("git config --file=$HOME/.gitconfig --remove-section core", GLOBAL),
    ("git config -f ~/.gitconfig --unset core.hooksPath", "git.config-hookspath"),
    ("git config --fil ~/.config/git/config user.name x", GLOBAL),
    ("git config --file /etc/../etc/gitconfig user.name x", GLOBAL),
    ("git config -f ~/.gitconfi? user.name x", GLOBAL),
    ("cd ~ && git config -f .gitconfig user.name x", GLOBAL),
    ('cd "$HOME" && git config -f .gitconfig user.name x', GLOBAL),
    ('git -C "$D" config -f .gitconfig user.name x', GLOBAL),
    ("F=~/.gitconfig; git config -f $F user.name x", GLOBAL),
    ("ls | xargs -I{} git config --file={} user.name x", GLOBAL),
    ("ls | xargs -I{} git config -f {} user.name x", GLOBAL),
    # git reads no option after the name, so this one only fails
    ("ls | xargs git config user.name x -f", "allow"),
    ("git config --remove-section core", "git.config-hookspath"),
    ("git config remove-section CORE", "git.config-hookspath"),
    ("git config -f .git/config --remove-section core", "git.config-hookspath"),
    ("git config remote.origin.pushurl elsewhere", REMOTE),
    ("git config --add remote.origin.url elsewhere", REMOTE),
    ("git config --replace-all Remote.origin.PushURL elsewhere", REMOTE),
    ("git config set url.elsewhere.pushInsteadOf origin", REMOTE),
    ("git config url.elsewhere.insteadOf origin", REMOTE),
    ("git config --unset remote.origin.pushurl", REMOTE),
    ('git config "remote.$R.pushurl" elsewhere', REMOTE),
    ("git config remote.origin.push HEAD:main", "git.push-all"),
    ("git config remote.origin.push '+refs/heads/*'", "git.push-all"),
    ("git config remote.origin.push heads/main", "git.push-all"),
    ("git config remote.origin.push HEAD:feat", "git.push-remote"),
    ("git config remote.origin.mirror true", "git.push-all"),
    ("git config branch.feat.pushRemote up", "git.push-remote"),
    ("git config remote.pushDefault up", "git.push-remote"),
    ("git config branch.feat.remote up", "git.push-remote"),
    ("git config --add branch.feat.remote https://h.example/r", "git.push-remote"),
    ('git config branch.feat.remote "$R"', "git.push-remote"),
    ("echo up | xargs git config branch.feat.remote", "git.push-remote"),
    ("git config branch.feat.remote origin", "allow"),
    ("git config branch.feat.remote .", "allow"),
    ("git config branch.feat.remote", "allow"),
    ("git config --unset branch.feat.remote", "allow"),
    ("git commit -m 'git config branch.feat.remote up'", "allow"),
    ("git config push.default matching", "git.push-all"),
    ('git config push.default "$P"', "git.push-all"),
    ("echo matching | xargs git config push.default", "git.push-all"),
    ("git config push.default simple", "allow"),
    ("git config --unset push.default", "allow"),
    ("git config remote.origin.url", "allow"),
    ("git config --get remote.origin.url", "allow"),
    ("git config get remote.origin.pushurl", "allow"),
    ("git config --get-all -f ~/.gitconfig user.name", "allow"),
    ("git config --add remote.origin.fetch '+refs/x/*:refs/y/*'", "allow"),
    ("git config -f .gitmodules submodule.a.url x", "allow"),
    ('git -C "$D" config -f .gitmodules submodule.a.url x', "allow"),
    ("git config --remove-section branch.feat", "allow"),
    ("git ls-files -o", "allow"),
    ("git commit -m 'git config remote.origin.pushurl x'", "allow"),
]

# Plumbing: commits made without `git commit` run no hooks, and an index
# entry is staging.
PLUMBING = [
    ("git commit-tree HEAD^{tree} -m x", "git.hookless-commit"),
    ("git fast-import < /tmp/stream", "git.hookless-commit"),
    ("git update-index --add .env", "git.never-stage"),
    (f"git update-index --add --cacheinfo 100644,{EMPTY_BLOB},.env", "git.never-stage"),
    (
        f"git update-index --add --cacheinfo 100644 {EMPTY_BLOB} id_rsa",
        "git.never-stage",
    ),
    ("git update-index --add --stdin < list", "git.pathspec-file"),
    ("git update-index --index-info < list", "git.pathspec-file"),
]

# The human-only overrides, set any way at all in a command that runs git.
OVERRIDES = [
    (
        "printf -v PIPELINEKIT_ALLOW_SECRET 1; export PIPELINEKIT_ALLOW_SECRET; "
        "git commit -m x",
        "git.override-variable",
    ),
    (
        'printf "PIPELINEKIT_ALLOW_SECRET=1" > /tmp/e; . /tmp/e; '
        "export PIPELINEKIT_ALLOW_SECRET; git commit -m x",
        "git.override-variable",
    ),
    ("export ALLOW_MAIN_PUSH; git push origin feat", "git.override-variable"),
    (
        "read ALLOW_MAIN_PUSH <<< 1; export ALLOW_MAIN_PUSH; git push origin feat",
        "git.override-variable",
    ),
    ("readonly ALLOW_MAIN_PUSH=1; git push origin feat", "git.override-variable"),
    ("n=ALLOW_MAIN_PUSH; git push origin feat", "git.override-variable"),
    ("declare -n r=ALLOW_MAIN_PUSH; git push origin feat", "git.override-variable"),
    ('export "ALLOW_MAIN_$v=1"; git push origin feat', "git.override-variable"),
    ("export ALLOW_MAIN_PUS{H,X}=1; git push origin feat", "git.override-variable"),
    ('eval "$n=1"; git push origin feat', "git.override-variable"),
    ('printf -v "$n" 1; git push origin feat', "git.override-variable"),
]

# A shell, su or a config value that runs a command runs git too.
NESTED = [
    ("bash -lc 'git push origin main'", "git.push-protected"),
    ("sh -ec 'git commit --no-verify -m x'", "git.no-verify"),
    ("bash -o pipefail -c 'git push origin main'", "git.push-protected"),
    ("su -c 'git push origin feat'", "git.config-environment"),
    ("runuser -u root git status", "git.config-environment"),
    ("git -c core.pager='git push --no-verify origin main' log", "git.no-verify"),
    (
        "P='git push origin main' git --config-env=core.pager=P log",
        "git.push-protected",
    ),
    ("git config core.pager 'git push origin main'", "git.push-protected"),
    ("let HOME=5; git status", "git.config-environment"),
    ('env "$x=1" git push origin feat', "git.override-variable"),
    ("git config --edit", "git.config-indirect"),
]

# What runs inside a substitution, a quoted operator and a line continuation
# count as the shell reads them; a git subcommand built at run time cannot be
# checked.
PARSED = [
    ("echo `git push origin main`", "git.push-protected"),
    ('echo x > "$(git push origin main)"', "git.push-protected"),
    ("diff <(git push origin main) x", "git.push-protected"),
    ("cat > >(git push origin main)", "git.push-protected"),
    ("git commit -m x $(true) --no-verify", "git.no-verify"),
    ("git commit -m x `true` --no-verify", "git.no-verify"),
    ("git commit -m x '>' --no-verify", "git.no-verify"),
    ("git commit -m x \\\n--no-verify", "git.no-verify"),
    ("git commit -m x \\\n  --no-verify", "git.no-verify"),
    ("git $(echo push) origin main", "parse.unparsable"),
    ("git $sub origin main", "parse.unparsable"),
    ("git send-pack origin HEAD:refs/heads/main", "git.push-remote"),
    ("git http-push https://example.com/r.git main", "git.push-remote"),
]

# Comments, quotes, set -k, arithmetic and default assignments, aliases, brace
# and glob expansion, coprocesses and here-documents, read as bash reads them.
SHELL_READS = [
    ("echo a#b; git push origin main", "git.push-protected"),
    ("git commit -m x#y --no-verify", "git.no-verify"),
    ("git commit -m x\\\n#y --no-verify", "git.no-verify"),
    (r"git commit -m $'a\'' --no-verify \'", "git.no-verify"),
    (r"git commit -m $'it\'s' --no-verify", "git.no-verify"),
    ("set -k; git push origin feat ALLOW_MAIN_PUSH=1", "git.override-variable"),
    ("set -o keyword; git commit -m x HOME=/tmp/h", "git.config-environment"),
    ("set -a; GIT_CONFIG_GLOBAL=/tmp/x; git commit -m x", "git.config-environment"),
    ("bash -kc 'git push origin feat ALLOW_MAIN_PUSH=1'", "git.override-variable"),
    (": $((HOME=5)); git status", "git.config-environment"),
    ("(( HOME += 5 )); git status", "git.config-environment"),
    (": $(( HOME += 1 )); git status", "git.config-environment"),
    ("echo $[HOME=5]; git status", "git.config-environment"),
    (": ${GIT_CONFIG_GLOBAL:=/tmp/x}; git commit -m x", "git.config-environment"),
    ("[[ 1 -eq HOME=5 ]]; git status", "git.config-environment"),
    ("alias g='git push origin main'", "git.push-protected"),
    ("alias e='env HOME=/tmp/h'", "git.config-environment"),
    (
        "export P='git push origin main'; git --config-env=core.pager=P log",
        "git.push-protected",
    ),
    ("git push origin feat\ue000", "parse.unparsable"),
    ("git commit -m x {--no-verify,}", "git.no-verify"),
    ("{git,commit,--no-verify,-m,x}", "git.no-verify"),
    ("git commit -m x --no-verif{y..y}", "git.no-verify"),
    ("/usr/bin/gi[t] push origin main", "parse.unparsable"),
    ("git push origin 'refs/heads/*:refs/heads/*'", "git.push-all"),
    ("coproc n { git push origin main; }", "git.push-protected"),
    ("git pu?h origin main", "parse.unparsable"),
    ("git commit -m x --no-verif?", "parse.unparsable"),
    ("touch ./--no-verify; git commit -m x [-]-no-verify", "parse.unparsable"),
    ("git commit -m x [!a]-no-verify", "parse.unparsable"),
    ("git commit -m x [^a]-no-verify", "parse.unparsable"),
    ("git commit -m x [[:punct:]]-no-verify", "parse.unparsable"),
    ("git commit --allow-empty -m x ''[-]n", "parse.unparsable"),
    ("git commit -m x ?-no-verify", "parse.unparsable"),
    ("git merge *-no-verif other", "parse.unparsable"),
    ("git -[c] core.hooksPath=/dev/null commit -m x", "parse.unparsable"),
    ("git -c core.hooks[P]ath=/dev/null commit -m x", "parse.unparsable"),
    ("git --exec-pat[h]=/tmp/x status", "parse.unparsable"),
    ("cat <<EOF | git push origin main\nx\nEOF", "git.push-protected"),
    ("cat <<EOF\n$(git push origin main)\nEOF", "git.push-protected"),
    ("echo '<<EOF'\ngit push origin main\nEOF", "git.push-protected"),
]
# A command name or a git argument known only at run time could be git, an
# option such as --no-verify or a refspec to main; only the value of an option
# that takes one may be.
RUNTIME = [
    ("$(echo git) commit --no-verify -m x", "parse.unparsable"),
    ("G=git; $G commit --no-verify -m x", "parse.unparsable"),
    ("`echo git` push origin main", "parse.unparsable"),
    ('"$G" push origin main', "parse.unparsable"),
    ("X=--no-verify; git commit $X -m x", "parse.unparsable"),
    ("git commit $(echo --no-verify) -m x", "parse.unparsable"),
    ("git commit ${X:---no-verify} -m x", "parse.unparsable"),
    ('git commit "$X" -m x', "parse.unparsable"),
    ("git commit -m -m $X", "parse.unparsable"),
    ("git commit -m x -- $F", "parse.unparsable"),
    ("B=main; git push origin $B", "parse.unparsable"),
    ("git push origin HEAD:$(echo main)", "parse.unparsable"),
    ("git push origin $(git branch --show-current)", "parse.unparsable"),
    ("X=--no-verify; B=main; git push $X origin $B", "parse.unparsable"),
    ("git push --repo=$R", "parse.unparsable"),
    ("git merge $X other", "parse.unparsable"),
    ("git pull $X origin feat", "parse.unparsable"),
    ('git rebase -x "$C" main', "parse.unparsable"),
    ("git am $X x.patch", "parse.unparsable"),
    ("git cherry-pick $X HEAD", "parse.unparsable"),
    ("git revert `echo --no-verify` HEAD", "parse.unparsable"),
]

# A config value git runs in a shell, and the command of git rebase --exec.
RUN_BY_GIT = [
    (
        'git -c credential.helper="!git commit --no-verify -m x" push origin feat',
        "git.no-verify",
    ),
    ('git config credential.helper "!git push origin main"', "git.push-protected"),
    ('git rebase -x "git commit --no-verify -m x" main', "git.no-verify"),
    ('git rebase --exec "git push origin main" main', "git.push-protected"),
    ("git rebase --exec='git commit --no-verify -m x' main", "git.no-verify"),
    ("git rebase --exe 'git push origin main' main", "git.push-protected"),
    ("git rebase -x'git push origin main' main", "git.push-protected"),
    ("git rebase -ix 'git push origin main' main", "git.push-protected"),
]

# Programs that run their arguments, or a text they are given, as a command.
RUNNERS = [
    ("setsid git commit --no-verify -m x", "git.no-verify"),
    ("setsid -f git push origin main", "git.push-protected"),
    ("flock /tmp/l git commit --no-verify -m x", "git.no-verify"),
    ("flock -w 5 /tmp/l git push origin main", "git.push-protected"),
    ("flock /tmp/l -c 'git commit --no-verify -m x'", "git.no-verify"),
    ("chroot / git commit --no-verify -m x", "git.no-verify"),
    ("chroot --userspec=u:g / git push origin main", "git.push-protected"),
    ("taskset 0x1 git commit --no-verify -m x", "git.no-verify"),
    ("taskset -c 0 git push origin main", "git.push-protected"),
    ("chrt -f 10 git commit --no-verify -m x", "git.no-verify"),
    ("chrt -T 5 -P 9 10 git push origin main", "git.push-protected"),
    ("unbuffer git commit --no-verify -m x", "git.no-verify"),
    ("strace git commit --no-verify -m x", "git.no-verify"),
    ("strace -f -o /tmp/t git push origin main", "git.push-protected"),
    ("strace -E HOME=/tmp/h git commit -m x", "git.config-environment"),
    ("ltrace -o /tmp/t git commit --no-verify -m x", "git.no-verify"),
    ("watch git commit --no-verify -m x", "git.no-verify"),
    ("watch -n 5 'git push origin main'", "git.push-protected"),
    ("watch -x git push origin main", "git.push-protected"),
    ("script -c 'git commit --no-verify -m x' /dev/null", "git.no-verify"),
    ("script -qc 'git push origin main' /dev/null", "git.push-protected"),
    ("script /tmp/log --command='git push origin main'", "git.push-protected"),
    ("find . -exec git commit --no-verify -m x \\;", "git.no-verify"),
    ("find . -name x -execdir git push origin main {} +", "git.push-protected"),
    ("find . -ok git commit --no-verify -m x ';'", "git.no-verify"),
    ("parallel git commit --no-verify -m x ::: 1", "git.no-verify"),
    ("parallel -j 2 git push origin main ::: 1", "git.push-protected"),
]
ALLOWED = [
    ("git add [a-z]*.zz", "allow"),
    ("git diff -- *.zz src/?.zz", "allow"),
    ("git commit -m x [a-z]*.zz", "allow"),
    ("git push --atomic origin feat", "allow"),
    ("git push --push-o ci.skip origin feat", "allow"),
    ("git config --get core.hooksPath", "allow"),
    ("git config --get-all user.name", "allow"),
    ("git config --get include.path", "allow"),
    ("git config --get alias.ci", "allow"),
    ("git config alias.lg 'log --oneline'", "allow"),
    ("git config alias.p push", "allow"),
    ("git -c alias.lg='log -1' lg", "allow"),
    ("git st", "allow"),
    ("git commit --allow-empty -m x", "allow"),
    ("git log --no-merges -1", "allow"),
    ("{ git status; }", "allow"),
    ("nice -n 5 git status", "allow"),
    ("GIT_PAGER=cat git log -1", "allow"),
    ("GIT_AUTHOR_NAME=x git commit -m x", "allow"),
    ('export PATH="$PATH:/x"; git status', "allow"),
    ("echo $HOME; git status", "allow"),
    ("HOME=/tmp/h npm test", "allow"),
    ("git update-index --refresh", "allow"),
    ("git update-index --add src/app.ts", "allow"),
    ("git update-index --force-remove .env", "allow"),
    ("git commit -m 'docs: explain ALLOW_MAIN_PUSH=1'", "allow"),
    ("git add -- .Env", "allow"),
    ("echo 'git push origin main'; git status", "allow"),
    ("sh -c 'git status'", "allow"),
    ("git config core.pager 'less -R'", "allow"),
    ("git update-index --skip-worktree .env", "allow"),
    ("env -C src git status", "allow"),
    ("timeout 10 git status", "allow"),
    ("git commit -m 'docs: explain `git push origin main`'", "allow"),
    ("echo '$(git push origin main)'; git status", "allow"),
    ('git commit -m "$(printf %s "fix: x")"', "allow"),
    ("git commit -m 'a ; b' -m '>'", "allow"),
    ("git status # git push origin main", "allow"),
    ("git commit -m 'x' # --no-verify", "allow"),
    ("alias ll='ls -la'", "allow"),
    ("alias gp='git push'", "allow"),
    ("echo ${#x}; git status", "allow"),
    ("for i in {1..3}; do git status; done", "allow"),
    ("git add src/*.ts", "allow"),
    ("cat <<'EOF'\n$(git push origin main)\nEOF", "allow"),
    ("[ -f x ] && git status", "allow"),
    ('git commit -m "$MSG"', "allow"),
    ('git commit -F $FILE --author "$A"', "allow"),
    ("git commit --message=$M", "allow"),
    ('git commit -m"$M"', "allow"),
    ("git push -o $OPT origin feat", "allow"),
    ('git merge -m "$(cat msg)" other', "allow"),
    ("git -c credential.helper=store push origin feat", "allow"),
    ("git rebase -x 'npm test' main", "allow"),
    ("echo $(date) $HOME; git status", "allow"),
    ("setsid -f sleep 1", "allow"),
    ("flock /tmp/l -c 'git status'", "allow"),
    ("strace -o /tmp/t ls", "allow"),
    ("watch -n 1 git status", "allow"),
    ("script -qc 'npm test' /dev/null", "allow"),
    ("find . -name '*.py' -exec grep -l x {} +", "allow"),
    ("parallel echo ::: a b", "allow"),
]


@pytest.mark.parametrize(
    "cmd,want",
    ABBREVIATED
    + WRAPPED
    + CONFIG_ENV
    + INDIRECT
    + CONFIG_WRITE
    + PLUMBING
    + OVERRIDES
    + NESTED
    + PARSED
    + SHELL_READS
    + RUNTIME
    + RUN_BY_GIT
    + RUNNERS
    + ALLOWED,
)
def test_route(env, cmd, want):
    assert verdict(env, cmd) == want


def test_a_link_to_the_global_config_is_the_global_config(env, tmp_path, monkeypatch):
    (tmp_path / "dotfiles").write_text("")
    (tmp_path / ".gitconfig").symlink_to("dotfiles")
    monkeypatch.setitem(GIT_ENV, "HOME", str(tmp_path))
    monkeypatch.setitem(GIT_ENV, "XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for name in ("dotfiles", ".gitconfig", "xdg/git/config"):
        assert verdict(env, f"git config -f {tmp_path / name} a.b c") == GLOBAL, name
    assert verdict(env, f"git config -f {tmp_path / 'other'} a.b c") == "allow"


PLAIN = "git push"
TO_MAIN = [("branch.feat.remote", "origin"), ("branch.feat.merge", "refs/heads/main")]
UPSTREAM = [*TO_MAIN, ("push.default", "upstream")]


@pytest.mark.parametrize(
    "config,cmd,want",
    [
        ([], PLAIN, "allow"),
        ([("branch.feat.remote", "origin")], PLAIN, "allow"),
        ([("branch.feat.remote", "up")], PLAIN, "git.push-remote"),
        ([("branch.feat.remote", "up")], "git push -u --tags", "git.push-remote"),
        ([("branch.feat.remote", "up")], "git push origin feat", "allow"),
        ([("branch.feat.remote", "https://h.example/r")], PLAIN, "git.push-remote"),
        ([("branch.other.remote", "up")], PLAIN, "allow"),
        ([("branch.feat.pushRemote", "up")], PLAIN, "git.push-remote"),
        ([("remote.pushDefault", "up")], PLAIN, "git.push-remote"),
        # pushRemote, then pushDefault, then remote.
        (
            [("branch.feat.pushRemote", "origin"), ("remote.pushDefault", "up")],
            PLAIN,
            "allow",
        ),
        (
            [("remote.pushDefault", "origin"), ("branch.feat.remote", "up")],
            PLAIN,
            "allow",
        ),
        # What the command itself sets wins.
        ([], "git -c branch.feat.remote=up push", "git.push-remote"),
        ([], "git -c branch.feat.remote=origin push", "allow"),
        (
            [("branch.feat.remote", "up")],
            "git -c branch.feat.remote=origin push",
            "allow",
        ),
        (
            [("branch.feat.remote", "up")],
            "git -c branch.FEAT.remote=origin push",
            "git.push-remote",
        ),
        # `.` pushes to a branch of the repository itself.
        ([("branch.feat.remote", ".")], PLAIN, "allow"),
        ([*UPSTREAM, ("branch.feat.remote", ".")], PLAIN, "git.push-protected"),
        # One remote with another name is the one git takes.
        ([("remote.origin.url", None)], PLAIN, "git.push-remote"),
        # push.default: only upstream reaches a branch of another name.
        (TO_MAIN, PLAIN, "allow"),
        (TO_MAIN, "git -c push.default=current push origin", "allow"),
        (TO_MAIN, "git -c push.default=simple push origin", "allow"),
        (TO_MAIN, "git -c push.default=nothing push origin", "allow"),
        (TO_MAIN, "git -c push.default=upstream push origin", "git.push-protected"),
        (TO_MAIN, "git -c push.default=tracking push", "git.push-protected"),
        (
            TO_MAIN,
            "git -c push.default=upstream push origin feat",
            "git.push-protected",
        ),
        (UPSTREAM, PLAIN, "git.push-protected"),
        (UPSTREAM, "git push origin feat", "git.push-protected"),
        (UPSTREAM, "git push origin refs/heads/feat", "git.push-protected"),
        (UPSTREAM, "git push origin feat:feat", "allow"),
        (UPSTREAM, "git push origin HEAD", "allow"),
        (UPSTREAM, "git push --delete origin feat", "allow"),
        (UPSTREAM, "git -c push.default=simple push", "allow"),
        ([], "git -c push.default=matching push origin", "git.push-all"),
        ([], 'git -c push.default="$P" push origin', "git.push-all"),
        (
            [],
            "echo matching | xargs -I{} git -c push.default={} push origin",
            "git.push-remote",
        ),
        # The repository named on the command line, or one that is not known.
        (
            [("branch.feat.remote", "up")],
            "cd / && git -C {repo} push",
            "git.push-remote",
        ),
        (
            [("branch.feat.remote", "up")],
            "cd / && git --git-dir={repo}/.git push",
            "git.push-remote",
        ),
        ([], 'git -C "$D" push', "parse.unparsable"),
        ([], 'git -C "$D" -c push.default=upstream push origin', "parse.unparsable"),
        ([], 'git -C "$D" push origin', "allow"),
        ([], "git -C /no/such/folder push", "parse.unparsable"),
    ],
)
def test_where_a_push_goes(env, tmp_path, config, cmd, want):
    repo = make_repo(tmp_path / "repo")
    git(repo, "config", "remote.origin.url", "https://h.example/origin")
    git(repo, "config", "remote.up.url", "https://h.example/up")
    for key, value in config:
        git(repo, "config", *([key, value] if value else ["--unset", key]))
    assert verdict(env, cmd.replace("{repo}", str(repo)), cwd=repo) == want


def test_a_push_of_main_with_a_literal_push_default(env, tmp_path):
    repo = make_repo(tmp_path / "repo")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    for value in ("current", "simple", "upstream", "nothing"):
        cmd = f"git -c push.default={value} push origin"
        assert verdict(env, cmd, cwd=repo) == "git.push-protected", value


def test_an_alias_that_calls_itself_is_refused(env):
    assert verdict(env, "git loop") == "git.config-indirect"


@pytest.mark.parametrize("path", [".Env", ".ENV", "ID_RSA", "Docs/plan.md"])
def test_a_listed_path_in_another_case_is_refused_where_git_ignores_case(env, path):
    assert verdict(env, f"git add -- {path}", cwd=env["folded"]) == "git.never-stage"
    # Where git tells the cases apart, so does the list.
    assert verdict(env, f"git add -- {path}") == "allow"


def test_runtime_option_values(env):
    # Required, attached only, and values the guard must inspect.
    options = {
        "commit": (
            "m F c C t U message file reuse-message reedit-message template author "
            "date fixup squash trailer cleanup unified inter-hunk-context",
            "S u gpg-sign untracked-files",
            "pathspec-from-file",
        ),
        "push": (
            "o push-option recurse-submodules",
            "signed force-with-lease",
            "exec receive-pack repo",
        ),
        "merge": (
            "m F s X message file strategy strategy-option into-name cleanup",
            "S gpg-sign log",
            "",
        ),
        "pull": (
            "s X o strategy strategy-option cleanup depth deepen shallow-since "
            "shallow-exclude refmap server-option negotiation-tip "
            "negotiation-restrict negotiation-include",
            "S r j gpg-sign rebase jobs recurse-submodules log signoff",
            "upload-pack",
        ),
        "rebase": (
            "s X C strategy strategy-option onto trailer whitespace empty",
            "S r gpg-sign rebase-merges",
            "x exec",
        ),
        "am": (
            "C p patch-format directory exclude include whitespace resolvemsg "
            "quoted-cr empty",
            "S gpg-sign show-current-patch",
            "",
        ),
        "cherry-pick": (
            "m X mainline strategy strategy-option cleanup empty",
            "S gpg-sign",
            "",
        ),
        "revert": ("m X mainline strategy strategy-option cleanup", "S gpg-sign", ""),
    }
    for sub, groups in options.items():
        for group, names in enumerate(groups):
            for name in names.split():
                flag = ("-" if len(name) == 1 else "--") + name
                for separate in (False, True):
                    suffix = (
                        ' "$V"' if separate else ("=" if len(name) > 1 else "") + "$V"
                    )
                    cmd = f"git {sub} {flag}{suffix}"
                    allowed = group == 0 or (group == 1 and not separate)
                    # A force push that is not refused still asks the user.
                    ok = "ask" if name == "force-with-lease" else "allow"
                    got = verdict(env, cmd)
                    assert got == ok if allowed else got not in ("allow", "ask"), cmd
    for args in (
        'push -uo "$O" origin feat',
        "commit --mess=$M",
        "pull --jobs=$(nproc)",
    ):
        assert verdict(env, "git " + args) == "allow"
    for args in (
        "rebase -ixs$X",
        'rebase -ixs "$X"',
        "push --rec=$X",
        "pull --upl=$X",
        "push --rep=$X",
        "rebase --exe=$X",
        "push --repo -o $X",
        "commit --am=$X",
    ):
        assert verdict(env, "git " + args) not in ("allow", "ask")


@pytest.mark.parametrize(
    "runner",
    [
        "busybox sh -c '{}'",
        "ash -c '{}'",
        "unshare -r {}",
        "setpriv --reuid 1 {}",
        "setarch x86_64 -R {}",
        "prlimit --nofile=20 {}",
        "systemd-run --user {}",
        "fakeroot {}",
        "faketime yesterday {}",
        "faketime -f -1d {}",
        "hyperfine '{}'",
        "caffeinate -i {}",
        "make -f - <<'END'\nx := $(shell {})\nEND",
        "sem --id job {}",
        "sem '{}'",
        "tmux -c '{}'",
        "make -f - <<'END'\nx:; {}\nEND",
        "ssh-agent {}",
        "sg users -c '{}'",
        "uv run {}",
        "nsenter -t 1 -m {}",
        "linux64 {}",
        "dbus-run-session -- {}",
        "xvfb-run -a {}",
        "mapfile -C '{}' -c 1",
        "complete -C '{}' tool",
        "compgen -C '{}' x",
        "tmux new-session -d '{}'",
        "tmux new-window bash -c '{}'",
        "tmux send-keys '{}' Enter",
        "echo '{}' | at now",
        "ssh host '{}'",
        "ssh -p 22 host {}",
        "make -f - <<'END'\nx:\n\t{}\nEND",
        "git config sendemail.tocmd '{}'",
    ],
)
def test_rare_runner(runner, tmp_path, guard_verdict, env):
    if runner == "uv run {}":
        assert (
            verdict(env, runner.format("git push origin main")) == "git.push-protected"
        )
    assert guard_verdict(runner.format("git status"), tmp_path) == "allow"
    assert guard_verdict(runner.format("git push origin main"), tmp_path).startswith(
        "block "
    )


@pytest.mark.parametrize(
    "bad,good",
    [
        ("hash -p /bin/echo git", "hash -t git"),
        (
            "cd ~/.config/gh && printf x > config.yml; gh m 5",
            "cd docs && printf x >config.yml; gh pr list",
        ),
        (
            "printf x > $HOME/.config/gh/config.yml; gh m 5",
            "printf x > ./config.yml; gh pr list",
        ),
        (
            "git commit -m $(echo x --no-verify) --",
            'git commit -m "$(echo x --no-verify)" --',
        ),
        ('gh alias set x "pr view $CMD"', "gh alias set x 'pr view'"),
        ("GLOBIGNORE=gio; /usr/bin/gi? commit --no-verify", "git commit -m x"),
        ("git commit -m x --no-verif?", "git log -- '*.py'"),
        ('BASH_ALIASES[x]="git commit -m $CMD"', "BASH_ALIASES[x]='git status'"),
        ('gh alias set x "$CMD"', "gh alias set x 'pr list'"),
        (
            "printf x > ~/.config/gh/config.yml >out; gh m 5",
            "printf x >out; gh pr list",
        ),
        ("git commit -m $(echo x) --no-verify", 'git commit -m "$(echo x)"'),
        ("printf x > ~/.config/gh/config.yml", "printf x > docs/gh/config.yml"),
        ("printf x | tee $GH_CONFIG_DIR/config.yml", "cat ~/.config/gh/config.yml"),
        ("git commit -m `printf 'x --no-verify'`", 'git commit -m "`echo x`"'),
        ("git commit -m -- --no-verify", "git commit -m --message"),
        (
            "git config alias.x 'push origin HEAD:master'",
            "git config alias.x 'push origin HEAD:topic'",
        ),
        ("git commit -m --no-verify --no-verify", "git commit -m --no-verify"),
        (
            'M=$(printf "x --no-verify"); git commit -m $M',
            'M=$(printf "x --no-verify"); git commit -m "$M"',
        ),
        (
            "rg ALLOW_MAIN_PUSH=1 | sh; git status",
            "rg -n ALLOW_MAIN_PUSH file; git status",
        ),
        (
            "git -c alias.x='!git push origin' x --all",
            "git -c alias.x='!git push origin' x topic",
        ),
        (
            "git -c alias.x='!git push origin' status",
            "git -c alias.x='!git push origin' x topic",
        ),
        (
            """python3 -c "print('gh pr merge')" >x; sh x""",
            """python3 -c "print('gh pr merge')" """,
        ),
        ("""git clone -c alias.x='!git push origin' url""", "git clone url"),
        (
            "git commit -m $(printf 'x --no-verify')",
            """git commit -m "$(printf 'x --no-verify')" """,
        ),
        (r"git merge $'\x{2d}-no-verify'", r"git commit -m $'\x{2d}x'"),
        ("touch -- --no-verify; git merge *", "touch -- --no-verify; git log -- *"),
        ('alias x="git commit -m $CMD"', "alias x='git commit -m x'"),
        ('git config alias.x "$CMD"', "git config alias.x status"),
        (
            "env -u ALLOW_MAIN_PUSH git push origin topic",
            "env -u OTHER git push origin topic",
        ),
        (
            "git config alias.x 'push origin main'",
            "git config alias.x 'push origin topic'",
        ),
        (
            "A=ALLOW; export ${A}_MAIN_PUSH=1; bash deploy.sh",
            "A=OTHER; export ${A}_MAIN_PUSH=1; bash deploy.sh",
        ),
        (
            "GLOBIGNORE=/usr/bin/gio; /usr/bin/gi? push origin main",
            "/usr/bin/git status",
        ),
        ("/usr/bin/gi[t] commit -m x", "/usr/bin/git commit -m x"),
        (
            "printf x > ~/.config/gh/config.yml; gh m 5",
            "printf x > ./config.yml; gh pr list",
        ),
        ('eval "$(ssh-agent -s; git push origin main)"', 'eval "$(ssh-agent -s)"'),
        (
            '"$VENV/bin/git" push origin main; git status',
            '"$VENV/bin/python" x.py; git status',
        ),
        ("git commit -m x --no-verify", "git commit -m --no-verify"),
        ("export ALLOW_MAIN_PUSH=1; git status", "rg ALLOW_MAIN_PUSH; git status"),
        (
            "git -c alias.x='!git push origin' x main",
            "git -c alias.x='!git push origin' x feat/x",
        ),
        (
            """python3 -c "exec('gh pr merge')" """,
            """python3 -c "print('gh pr merge')" """,
        ),
        (
            'python3 <<EOF\nimport os; os.system("gh pr merge")\nEOF',
            'python3 <<EOF\nprint("never gh pr merge")\nEOF',
        ),
    ],
)
def test_rare_spellings(bad, good, tmp_path, guard_verdict, env):
    if bad.startswith("A=ALLOW;"):
        assert verdict(env, bad) == "git.override-variable"
    assert guard_verdict(good, tmp_path) == "allow"
    assert guard_verdict(bad, tmp_path).startswith("block ")


def test_rare_path(tmp_path):
    subprocess.run(["git", "init", tmp_path], check=True)
    home = tmp_path / ".claude"
    (home / "config").mkdir(parents=True)
    (home / "config" / "never-stage.txt").write_text("private.txt\n")
    for path in ("private.txt", "public.txt"):
        cmd = "git add https://example.invalid/a%3Bid=hidden/" + path
        p = subprocess.run(
            [str(GUARD)],
            input=json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)}),
            capture_output=True,
            text=True,
            env=dict(os.environ, CLAUDE_HOME=str(home)),
        )
        assert p.returncode == (2 if path == "private.txt" else 0)
        assert "hidden" not in p.stderr


def test_rare_section_rename(tmp_path, guard_verdict):
    subprocess.run(["git", "init", tmp_path], check=True)
    assert guard_verdict("git config --rename-section foo core", tmp_path).startswith(
        "block "
    )
    for key, expected in [
        ("foo.color", "allow"),
        ("foo.command", "block git.config-indirect"),
    ]:
        subprocess.run(["git", "-C", tmp_path, "config", key, "x"], check=True)
        assert (
            guard_verdict("git config --rename-section foo bar", tmp_path) == expected
        )
