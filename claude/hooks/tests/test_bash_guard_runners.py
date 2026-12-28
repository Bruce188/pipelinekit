"""bash-guard.py: commands behind a redirection, and commands that a shell, git,
xargs, find or parallel is given to run. Each list holds the refused forms and
the ordinary commands next to them."""

from __future__ import annotations

import pytest
from test_bash_guard_routes import env, verdict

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


@pytest.mark.parametrize(
    "cmd,want",
    CLUSTERED,
)
def test_verdict(env, cmd, want):
    assert verdict(env, cmd) == want
