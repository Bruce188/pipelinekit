"""bash-guard.py: commands behind a redirection, and commands that a shell, git,
xargs, find or parallel is given to run. Each list holds the refused forms and
the ordinary commands next to them."""

from __future__ import annotations

import pytest
from test_bash_guard_routes import env, make_repo, verdict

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


@pytest.mark.parametrize(
    "cmd,want",
    REDIRECTED + GIVEN + GIT_RUNS + CLUSTERED + WILDCARD + DELETED,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want


def test_a_wildcard_is_refused_where_nothing_matches_it(env, tmp_path):
    repo = make_repo(tmp_path / "bare")
    for path in (".env", "src/app.ts", "src", "id_rsa"):
        (repo / path).rmdir() if path == "src" else (repo / path).unlink()
    assert verdict(env, "git push origin *", cwd=repo) == UNREADABLE
