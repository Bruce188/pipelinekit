"""bash-guard.py: commands behind a redirection, and commands that a shell, git,
xargs, find or parallel is given to run. Each list holds the refused forms and
the ordinary commands next to them."""

from __future__ import annotations

import pytest
from test_bash_guard_routes import env, make_repo, verdict

__all__ = ["env"]  # the fixture

PROTECTED = "git.push-protected"
UNREADABLE = "parse.unparsable"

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
    CLUSTERED + WILDCARD + DELETED,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want


def test_a_wildcard_is_refused_where_nothing_matches_it(env, tmp_path):
    repo = make_repo(tmp_path / "bare")
    for path in (".env", "src/app.ts", "src", "id_rsa"):
        (repo / path).rmdir() if path == "src" else (repo / path).unlink()
    assert verdict(env, "git push origin *", cwd=repo) == UNREADABLE
