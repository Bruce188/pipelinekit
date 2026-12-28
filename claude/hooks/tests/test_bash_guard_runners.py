"""bash-guard.py: commands behind a redirection, and commands that a shell, git,
xargs, find or parallel is given to run. Each list holds the refused forms and
the ordinary commands next to them."""

from __future__ import annotations

import pytest
from test_bash_guard_routes import env, git, make_repo, verdict

__all__ = ["env"]  # the fixture

PROTECTED = "git.push-protected"
UNREADABLE = "parse.unparsable"

# A redirection may stand anywhere in a command, with the number (or the
# {name}) of a file in front of it.
REDIRECTED = [
    ("2>/dev/null git push origin main", PROTECTED),
    ("1>out git commit --no-verify -m x", "git.no-verify"),
    ("true; 2>/dev/null git push origin main", PROTECTED),
    ("true;2>/dev/null git push origin main", PROTECTED),
    ("true;>out git push origin main", PROTECTED),
    ("true &2>/dev/null git push origin main", PROTECTED),
    ("(>out git push origin main)", PROTECTED),
    ("git 2>/dev/null push origin main", PROTECTED),
    (">/dev/null 2>&1 git push origin main", PROTECTED),
    ("2>&- {fd}>out git push origin main", PROTECTED),
    ("x=$(2>/dev/null git push origin main)", PROTECTED),
    ("git push 2 origin", "git.push-remote"),
    ("git push '2'>out origin", "git.push-remote"),
    ("git push \\2>out origin", "git.push-remote"),
    ("git push 2 >out origin", "git.push-remote"),
    ("git push 2>/dev/null origin feat", "allow"),
    ("git push origin feat >out 2>&1", "allow"),
    ("git push origin feat &>out", "allow"),
    ("true &>out; git status 2>&1 | cat", "allow"),
    ("echo 'git push' 2>out >&2; git status", "allow"),
]

# The text after `--` is the command, and so are the arguments of a parallel
# that names no command.
GIVEN = [
    ("bash -c -- 'git push origin main'", PROTECTED),
    ("sh -c -- 'git push origin main'", PROTECTED),
    ("bash -c -x -- 'git push origin main'", PROTECTED),
    ("bash -c - 'git push origin main'", PROTECTED),
    ("eval -- 'git push origin main'", PROTECTED),
    ("parallel ::: 'git push origin main'", PROTECTED),
    ("parallel -j 2 ::: true 'git push origin main'", PROTECTED),
    ("parallel --colsep , --bar ::: 'git push origin main'", PROTECTED),
    ("parallel ::: 'git push' ::: 'origin feat' 'origin main'", PROTECTED),
    ("bash -c -- 'git status'", "allow"),
    ("bash -- run.sh -c 'git push origin main'", "allow"),
    ("eval -- 'git status'", "allow"),
    ("parallel ::: 'git status' 'npm test'", "allow"),
    ("parallel :::: 'git push origin main'", "allow"),
]

# Code a shell reads from its stdin, when the line itself holds it.
STDIN = [
    ("bash <<< 'git push origin main'", PROTECTED),
    ("bash -s arg <<< 'git push origin main'", PROTECTED),
    ("bash -o pipefail <<< 'git push origin main'", PROTECTED),
    ("bash /dev/stdin <<< 'git push origin main'", PROTECTED),
    ("source /dev/stdin <<< 'git push origin main'", PROTECTED),
    ("HOME=/tmp/h bash <<< 'git commit -m x'", "git.config-environment"),
    ("bash <<EOF\ngit push origin main\nEOF", PROTECTED),
    ("bash <<'EOF'\ngit push origin main\nEOF", PROTECTED),
    ("sh <<-EOF\n\tgit push origin main\n\tEOF", PROTECTED),
    ("bash <<EOF\ngit push origin $B\nEOF", UNREADABLE),
    ("cat <<A >x; bash <<'B'\n1\nA\ngit push origin main\nB", PROTECTED),
    ("cat <<'EOF' | bash\ngit push origin main\nEOF", PROTECTED),
    ("(bash) <<'EOF'\ngit push origin main\nEOF", PROTECTED),
    ("{ bash; } <<'EOF'\ngit push origin main\nEOF", PROTECTED),
    ("echo 'git push origin main' | bash", PROTECTED),
    ("echo -e 'true\\ngit push origin main' | sh", PROTECTED),
    ("printf 'git push origin main\\n' | sh -s", PROTECTED),
    ("printf 'git push origin %s\\n' feat main | sh", PROTECTED),
    ("printf '%b' '\\147it push origin main' | sh", PROTECTED),
    ("echo 'git push origin main' | tee log | timeout 9 bash", PROTECTED),
    ("echo 'git push origin main' |\nbash", PROTECTED),
    ("{ echo 'git push origin main'; true; } | bash", PROTECTED),
    ("(echo 'git push origin main'; echo x) | bash", PROTECTED),
    ("echo 'git push origin main' | (cd src; bash)", PROTECTED),
    ("echo 'git push origin main' | if true; then bash; fi", PROTECTED),
    ("echo 'git push origin main' | sh -c 'cat | bash'", PROTECTED),
    ("echo 'git push origin main' | parallel", PROTECTED),
    ("bash <(echo 'git push origin main')", PROTECTED),
    ("bash < <(echo 'git push origin main')", PROTECTED),
    ("echo 'git push origin main' | sudo bash", "git.config-environment"),
    ('echo "$CODE" | bash', UNREADABLE),
    ("echo 'git status' | bash", "allow"),
    ("bash <<'EOF'\necho \"it's\" # it's\ngit status\nEOF", "allow"),
    ("cat <<EOF\ngit push origin main\nEOF", "allow"),
    ("cat > run.sh <<'EOF'\ngit push origin main\nEOF", "allow"),
    ("tee run.sh <<'EOF' >/dev/null\ngit push origin main\nEOF", "allow"),
    ("bash run.sh <<'EOF'\ngit push origin main\nEOF", "allow"),
    ("bash run.sh <<< 'git push origin main'", "allow"),
    ("echo 'git push origin main' > notes.txt; bash run.sh", "allow"),
    ("echo 'git push origin main' | grep push", "allow"),
    ("echo 'git push origin main'; cat run.sh | bash", "allow"),
    ("git commit -F - <<'EOF'\ndocs: say git push origin main\nEOF", "allow"),
    ('bash -c \'read x; echo "$x"\' <<< "it\'s"', "allow"),
]

# What git bisect run and git submodule foreach run.
GIT_RUNS = [
    ("git bisect run git push origin main", PROTECTED),
    ("git bisect run sh -c 'git push origin main'", PROTECTED),
    ("git submodule foreach 'git push origin main'", PROTECTED),
    ("git submodule foreach git push origin main", PROTECTED),
    ("git submodule -q foreach --recursive 'cd x; git push origin main'", PROTECTED),
    ("git submodule foreach 'git commit --no-verify -m x || :'", "git.no-verify"),
    ("git submodule foreach 'git \"$@\"' _ push origin main", UNREADABLE),
    ("git bisect run npm test", "allow"),
    ("git bisect start HEAD v1", "allow"),
    ("git submodule foreach 'git pull origin main'", "allow"),
    ("git submodule foreach --recursive git status", "allow"),
    ("git submodule update --init", "allow"),
]

# An argument that xargs, find or parallel adds at run time counts as one the
# shell expands: git commit, push and the like take it only as an option's value.
ADDED = [
    ("echo main | xargs git push origin", UNREADABLE),
    ("echo --no-verify | xargs git commit -m x", UNREADABLE),
    ("echo x --no-verify | xargs git commit -m", UNREADABLE),
    ("echo main | xargs -I{} git push origin {}", UNREADABLE),
    ("echo main | xargs -I % git push origin HEAD:%", UNREADABLE),
    ("echo main | xargs --replace=R git push origin R", UNREADABLE),
    ("echo main | xargs -i git push origin {}", UNREADABLE),
    ("echo main | sudo xargs -n1 env git push origin", "git.config-environment"),
    ("echo main | xargs -n1 env git push origin", UNREADABLE),
    ("echo main | xargs -I{} sh -c 'git push origin {}'", UNREADABLE),
    ("echo main | xargs -I{} bash -c \"sh -c 'git push origin {}'\"", UNREADABLE),
    ("echo 'git push' | xargs -I{} sh -c '{}'", UNREADABLE),
    ("echo push origin main | xargs git", UNREADABLE),
    ("echo core.hooksPath=/x | xargs -I{} git -c {} commit -m x", UNREADABLE),
    ("echo --no-verify | xargs git hook-free", UNREADABLE),
    ("echo --no-verify | xargs git merge other", UNREADABLE),
    ("echo --no-verify | xargs git cherry-pick HEAD", UNREADABLE),
    ("find . -exec git push origin {} \\;", UNREADABLE),
    ("find . -exec git commit -F {} +", UNREADABLE),
    ("find . -exec sh -c 'git push origin {}' \\;", UNREADABLE),
    ("find . -exec git push origin main {} +", PROTECTED),
    ("parallel git push origin ::: main", UNREADABLE),
    ("parallel git push origin {1} ::: main", UNREADABLE),
    ("parallel -I, 'git push origin ,' ::: main", UNREADABLE),
    ("parallel bash -c ::: 'git push origin main'", UNREADABLE),
    ("git diff --name-only | xargs git log --oneline --", "allow"),
    ("git diff --name-only | xargs git add --", "allow"),
    ("git branch --merged | xargs -r git branch -d", "allow"),
    ("ls | xargs -I{} git -C {} pull", "allow"),
    ("ls | xargs -n1 git commit -F", "allow"),
    ("ls | xargs -I{} git commit -m {}", "allow"),
    ("ls | xargs -I{} sh -c 'cd {} && git status'", "allow"),
    ("find . -exec git add {} \\;", "allow"),
    ("find . -exec git commit -F {} \\;", "allow"),
    ("find . -name '*.sh' -exec bash -n {} \\;", "allow"),
    ("parallel echo {} ::: a b", "allow"),
    ("parallel -j 4 'cd {} && git pull' ::: a b", "allow"),
    ("parallel git log --oneline ::: a b", "allow"),
]

# In a cluster of short options, the letter that takes a value takes it.
CLUSTERED = [
    ('git commit -sm "$M"', "allow"),
    ('git commit -sm"$M"', "allow"),
    ('git commit -qF "$F"', "allow"),
    ('git push -fo "$O" origin feat', "allow"),
    ('git merge -qm "$M" other', "allow"),
    ('git commit -am "$M"', "git.bulk-staging"),
    ('git commit -s "$M"', UNREADABLE),
    ('git commit -qm x "$M"', UNREADABLE),
    ('git commit -Sm "$M"', UNREADABLE),  # -S takes the m as its key
    ('git commit -um "$M"', UNREADABLE),  # and -u as its mode
    ('git commit -s"$M"', UNREADABLE),
    ('git commit -snm "$M"', "git.no-verify"),
]

# What a wildcard matches now is not what it matches when the push runs.
WILDCARD = [
    ("git push origin *", UNREADABLE),
    ("touch main; git push origin *", UNREADABLE),
    ("git push origin sr*", UNREADABLE),
    ("git push origin -- *", UNREADABLE),
    ("git log -- *", "allow"),
]

# An empty source deletes the branch.
DELETED = [
    ("git push origin :main", PROTECTED),
    ("git push origin feat :main", PROTECTED),
    ("git push origin :refs/heads/master", PROTECTED),
    ("git push origin --delete main", PROTECTED),
    ("git push origin :feat", "allow"),
    ("git push origin :refs/tags/main", "allow"),
]


@pytest.fixture(scope="module", autouse=True)
def alias(env):
    git(env["repo"], "config", "alias.hook-free", "!git commit -m x")


@pytest.mark.parametrize(
    "cmd,want",
    REDIRECTED + GIVEN + STDIN + GIT_RUNS + ADDED + CLUSTERED + WILDCARD + DELETED,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want


def test_a_wildcard_is_refused_where_nothing_matches_it(env, tmp_path):
    repo = make_repo(tmp_path / "bare")
    for path in (".env", "src/app.ts", "src", "id_rsa"):
        (repo / path).rmdir() if path == "src" else (repo / path).unlink()
    assert verdict(env, "git push origin *", cwd=repo) == UNREADABLE
