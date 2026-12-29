"""bash-guard.py: aliases a line sets and then uses, variables set by a builtin
or a construct that takes their name, the programs in git's exec path, commands
that git and trap run, and a refusal that nobody can read. Each list holds the
refused forms and the ordinary commands next to them."""

from __future__ import annotations

import pytest
from test_bash_guard_routes import env, verdict

__all__ = ["env"]  # the fixture

PROTECTED = "git.push-protected"
NO_VERIFY = "git.no-verify"
UNREADABLE = "parse.unparsable"
CONFIG = "git.config-environment"
OVERRIDE = "git.override-variable"
EXPANSION = "git.add-expansion"
CORE = "/usr/lib/git-core"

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
    INDEX + TRAPS,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want
