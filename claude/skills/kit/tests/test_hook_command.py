"""hook_command.py: which file a hook command in settings.json runs."""

import importlib.util
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("hook_command", KIT / "hook_command.py")
hook_command = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook_command)

KIT_HOOKS = ("bash-guard.py", "session-check.py")


@pytest.mark.parametrize(
    "command, script",
    [
        ("/h/hooks/x.py", "/h/hooks/x.py"),
        ("/h/hooks/x.py git git", "/h/hooks/x.py"),
        ("python3 /h/hooks/x.py", "/h/hooks/x.py"),
        ("/usr/bin/python3.12 -u /h/hooks/x.py", "/h/hooks/x.py"),
        ("/usr/bin/env python3 /h/hooks/x.py", "/h/hooks/x.py"),
        ("env FOO=1 bash /h/hooks/x.sh arg", "/h/hooks/x.sh"),
        # a command string of its own: bash -c, sh -lc, env -S
        ("bash -c '/h/hooks/x.sh arg'", "/h/hooks/x.sh"),
        ("sh -lc '/h/hooks/x.sh || true'", "/h/hooks/x.sh"),
        ("env -S 'python3 -u /h/hooks/x.py'", "/h/hooks/x.py"),
        ("env -S'python3 /h/hooks/x.py'", "/h/hooks/x.py"),
        ("env --split-string='python3 /h/hooks/x.py'", "/h/hooks/x.py"),
        ("bash -c -- '/h/hooks/x.py'", "/h/hooks/x.py"),
        ("bash -eo pipefail -c '/h/hooks/x.py'", "/h/hooks/x.py"),
        ("bash -c 'FOO=1 /h/hooks/x.py'", "/h/hooks/x.py"),
        # an option that takes the next word as its value
        ("env -u FOO /h/hooks/x.py", "/h/hooks/x.py"),
        ("python3 -W ignore /h/hooks/x.py", "/h/hooks/x.py"),
        ("bash -o pipefail /h/hooks/x.sh", "/h/hooks/x.sh"),
        ("'/h/hooks/x.py'", "/h/hooks/x.py"),
        # read as a shell reads it: quotes, and the end of the first command
        ('"/a b/h.py" --x', "/a b/h.py"),
        ("/x/hook.py; echo hi", "/x/hook.py"),
        ("/x/hook.py;echo x", "/x/hook.py"),
        ("/x/hook.py&&true", "/x/hook.py"),
        ("/x/hook.py|cat", "/x/hook.py"),
        ("python3 -u '/x/h.py' arg", "/x/h.py"),
        ('"/x/h.py', "/x/h.py"),  # an open quote: split at spaces
        ("; /x/h.py", ""),
        ("/nonexistent/x\xa0Your\u2003install", "/nonexistent/x"),
        ("echo my-hook", "echo"),
        ("python3", "python3"),
        ("", ""),
    ],
)
def test_the_script_a_command_runs(command, script):
    assert hook_command.program(command) == script


def test_only_a_comment_starts_at_a_hash():
    assert hook_command.words("/a#b '#quoted' arg#1 # ignored") == [
        "/a#b",
        "#quoted",
        "arg#1",
    ]


def group(command, **extra):
    return {"matcher": "startup", "hooks": [{"command": command, **extra}]}


def test_a_kit_hook_started_two_ways_is_wired_twice():
    hooks = {
        "SessionStart": [
            group("/h/hooks/session-check.py", args=[]),
            group("python3 /h/hooks/session-check.py"),
        ],
        "PreToolUse": [
            {
                "matcher": "Bash",
                "hooks": [
                    {"command": "/h/hooks/bash-guard.py", "args": ["git", "git"]},
                    {"command": "/h/hooks/bash-guard.py", "args": ["sql", "psql"]},
                ],
            }
        ],
    }
    assert hook_command.wired_twice(hooks, "/h/hooks", KIT_HOOKS) == [
        ("SessionStart", "session-check.py", 2)
    ]


def test_a_kit_hook_before_a_semicolon_is_the_kit_hook():
    hooks = {
        "SessionStart": [
            group("/h/hooks/session-check.py"),
            group("/h/hooks/session-check.py;echo x"),
        ]
    }
    assert hook_command.wired_twice(hooks, "/h/hooks", KIT_HOOKS) == [
        ("SessionStart", "session-check.py", 2)
    ]


@pytest.mark.parametrize(
    "second",
    [
        "/elsewhere/session-check.py",  # not the kit's file
        "/h/hooks/my-check.py",  # not a kit hook
        "/h/hooks/session-check.py --other",  # other arguments
    ],
)
def test_what_is_not_wired_twice(second):
    hooks = {"SessionStart": [group("/h/hooks/session-check.py"), group(second)]}
    assert hook_command.wired_twice(hooks, "/h/hooks", KIT_HOOKS) == []


@pytest.mark.parametrize(
    "matchers, times",
    [
        (["Bash", "Edit"], 0),  # no call matches both
        (["Edit|Write", "Bash|MultiEdit"], 0),
        (["Bash", "Bash"], 2),
        (["Edit|Write", " Write "], 2),
        (["*", "Bash"], 2),
        (["", "Edit", "Bash"], 2),
        ([None, ".*"], 2),  # no matcher: every call
        (["Bash", "Bash|Edit", "*", "Edit"], 3),
    ],
)
def test_a_kit_hook_runs_twice_only_where_the_matchers_meet(matchers, times):
    groups = []
    for m in matchers:
        g = {"hooks": [{"command": "/h/hooks/bash-guard.py"}]}
        if m is not None:
            g["matcher"] = m
        groups.append(g)
    found = hook_command.wired_twice({"PreToolUse": groups}, "/h/hooks", KIT_HOOKS)
    assert found == ([("PreToolUse", "bash-guard.py", times)] if times else [])


@pytest.mark.parametrize(
    "hooks", [None, [], {"SessionStart": "x"}, {"SessionStart": [{"hooks": 7}, 5]}]
)
def test_a_hooks_block_of_the_wrong_shape_has_nothing_wired_twice(hooks):
    assert hook_command.wired_twice(hooks, "/h/hooks", KIT_HOOKS) == []
