"""check_runs.py: does an edited settings.json entry still run the kit's hook?

The unit tests start nothing; the ones with `kit` run check.py on an install
from conftest.py.
"""

import importlib.util
import json
import os
import shutil
import subprocess

import pytest
from check_fixtures import KIT, check, edit_json

_spec = importlib.util.spec_from_file_location("check_runs", KIT / "check_runs.py")
runs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runs)

LOST = "[fail] settings.json: kit hook no longer wired:"
EDITED = "[info] settings.json: a kit hook entry was edited and still runs the kit's"
AROUND = "[warn] settings.json: a kit hook entry was edited: it runs the kit's"
SESSION = "SessionStart startup|resume -> session-check.py"


@pytest.fixture
def hook(tmp_path, monkeypatch):
    """A home folder with one kit script in it that writes down how it ran."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KIT_TEST_DIR", str(tmp_path / ".claude"))
    script = tmp_path / ".claude" / "hooks" / "x.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "#!/usr/bin/env python3\nimport os, sys\n"
        "with open(os.path.join(os.path.dirname(__file__), 'ran'), 'w') as f:\n"
        "    f.write(' '.join(sys.argv[1:]))\n"
    )
    script.chmod(0o755)
    return script


def ran(entry, script):
    """What the script was given when the entry is started as Claude Code does."""
    mark = script.with_name("ran")
    mark.unlink(missing_ok=True)
    if "args" in entry:
        argv = [entry["command"], *entry["args"]]
    else:
        argv = ["sh", "-c", entry["command"]]
    try:
        subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except OSError:
        return None
    return mark.read_text().split() if mark.exists() else None


def shell(command):
    return {"type": "command", "command": command}


def spawned(command, *args):
    return {"type": "command", "command": command, "args": list(args)}


# ------------------------------------------------- entries that run the script


@pytest.mark.parametrize(
    "entry",
    [
        shell("python3 $HOME/.claude/hooks/x.py git git"),
        shell("python3 ${HOME}/.claude/hooks/x.py git git"),
        shell('python3 "$HOME/.claude/hooks/x.py" git git'),
        shell("python3 ~/.claude/hooks/x.py git git"),
        shell("~/.claude/hooks/x.py git git"),
        shell("$KIT_TEST_DIR/hooks/x.py git 'git'"),
        shell("/usr/bin/env python3 @ git git"),
        shell('/usr/bin/env python3 "@" git git'),
        shell("python3 -- @ git git"),
        shell("env -- python3 @ git git"),
        shell("env -u FOO A=1 python3 -u -W ignore @ git git"),
        shell("env -S 'python3 -u @' git git"),
        shell("PYTHONUTF8=1 python3 @ git git"),
        shell("exec python3 @ git git"),
        shell("bash -c 'python3 $HOME/.claude/hooks/x.py git git'"),
        shell("cd ~/.claude/hooks && ./x.py git git"),
        shell("cd ~/.claude; python3 hooks/x.py git git;"),
        shell("python3 \\\n  @ git git  # the kit's guard\n"),
        spawned("@", "git", "git"),
        spawned("python3", "@", "git", "git"),
        spawned("/usr/bin/env", "python3", "@", "git", "git"),
        spawned("sh", "-c", "~/.claude/hooks/x.py git git"),
    ],
    ids=lambda e: " ".join([e["command"], *e.get("args", [])]),
)
def test_an_entry_that_runs_the_script(hook, entry):
    entry = json.loads(json.dumps(entry).replace("@", str(hook)))
    assert runs.runs(entry, str(hook), ["git", "git"]) == "runs"
    assert ran(entry, hook) == ["git", "git"]  # the shell agrees


@pytest.mark.parametrize(
    "command",
    [
        "python3 @ || true",
        "python3 @; echo done",
        "python3 @ | cat",
        "python3 @ &",
        "python3 @ </dev/null",
        "python3 @ 2>/dev/null",
        "python3 @ >&2 && true",
        "bash -c 'python3 @ || true'",
        "bash -c 'python3 @' || true",
    ],
)
def test_an_entry_with_more_around_the_script(hook, command):
    entry = shell(command.replace("@", str(hook)))
    assert runs.runs(entry, str(hook), []) == "around"


# ----------------------------------------------- entries that do not run it


@pytest.mark.parametrize(
    "entry",
    [
        shell("python3 @ &&"),
        shell("python3 @ >"),
        shell("python3 @)"),
        shell("cd ~/.claude/missing; python3 ../hooks/x.py"),
        shell("echo @"),
        shell("echo python3 @"),
        shell("echo 'python3 @'"),
        shell("printf %s @ | cat"),
        shell("cat @"),
        shell(": python3 @"),
        shell("true || python3 @"),
        shell("false && python3 @"),
        shell("echo hi; # python3 @"),
        shell("# python3 @"),
        shell("bash -c 'echo @'"),
        shell("bash -n @"),
        shell("bash @"),  # a Python file is no shell script
        shell("python3 -c 'print(1)' @"),
        shell("python3 -m py_compile @"),
        shell("python3 -V @"),
        shell("python3 -I - @"),
        shell("python3 other.py @"),
        shell("python3 @.bak"),
        shell("python3 '$HOME/.claude/hooks/x.py'"),  # quotes keep it as it is
        shell('python3 "~/.claude/hooks/x.py"'),
        shell("python3 \\$HOME/.claude/hooks/x.py"),
        shell("no-such-dir/python3 @"),
        shell("cd ~/.claude/hooks && x.py"),  # looked up on PATH, not here
        shell("cd ~/.claude/hooks || ./x.py"),
        shell("exit 0; python3 @"),
        shell('python3 "@'),  # an open quote
        shell("HOME=/nonexistent sh -c '~/.claude/hooks/x.py'"),
        shell("env PATH=/nonexistent python3 @"),
        shell("x() { python3 @; }"),
        shell(""),
        spawned("echo", "@"),
        # without a shell nothing fills in ~ and $HOME or splits at spaces
        spawned("python3 @"),
        spawned("~/.claude/hooks/x.py"),
        spawned("python3", "$HOME/.claude/hooks/x.py"),
        spawned("exec", "@"),
    ],
    ids=lambda e: " ".join([e["command"], *e.get("args", [])]),
)
def test_an_entry_that_does_not_run_the_script(hook, entry):
    entry = json.loads(
        json.dumps(entry).replace("@", str(hook)),
    )
    assert runs.runs(entry, str(hook), []) == ""
    assert ran(entry, hook) is None  # the shell agrees


@pytest.mark.parametrize(
    "entry",
    [
        shell("python3 @"),  # the kit gives it two words
        shell("python3 @ git"),
        shell("python3 @ docker git"),
        shell("python3 @ git git more"),
        shell("python3 @ git $(echo git)"),
        shell("python3 @ git gi*"),
        dict(shell("python3 @ git git"), type="prompt"),
        {"command": "python3 @ git git"},
        dict(shell("python3 @ git git"), shell="powershell"),
        dict(shell("x"), command=["python3", "@", "git", "git"]),
        spawned("@", "git"),
        dict(spawned("@"), args="git git"),
        dict(spawned("@"), args=[1, 2]),
        "python3 @ git git",
        None,
    ],
)
def test_an_entry_that_runs_something_else(hook, entry):
    entry = json.loads(json.dumps(entry).replace("@", str(hook)))
    assert runs.runs(entry, str(hook), ["git", "git"]) == ""


def test_a_home_with_a_space_needs_quotes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "a b"))
    script = str(tmp_path / "a b" / ".claude" / "hooks" / "x.py")
    quoted, bare = '"$HOME/.claude/hooks/x.py"', "$HOME/.claude/hooks/x.py"
    assert runs.runs(shell(f"python3 {quoted}"), script, []) == "runs"
    assert runs.runs(shell("python3 ~/.claude/hooks/x.py"), script, []) == "runs"
    assert runs.runs(shell(f"python3 {bare}"), script, []) == ""


def test_a_link_to_the_kit_home_is_the_kit_home(hook, tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / ".claude")
    entry = shell("python3 ~/link/hooks/x.py")
    assert runs.runs(entry, str(hook), []) == "runs"


def test_a_very_long_or_deep_command_is_answered(hook):
    deep = str(hook)
    for _ in range(6):
        deep = "bash -c " + json.dumps(deep)
    assert runs.runs(shell(deep), str(hook), []) in ("", "runs")
    for many in (shell("env " * 50_000 + str(hook)), spawned(*["nohup"] * 9_000)):
        assert runs.runs(many, str(hook), []) == ""


@pytest.mark.parametrize(
    "one, other, same",
    [
        ("Edit|Write", "Edit|Write", True),
        ("Edit|Write", "Write|Edit", True),
        ("Edit|Write", "Edit", False),
        ("Bash", "Bash|Edit", False),
        ("Bash", "", False),
        ("Bash", None, False),
        ("Bash", ["Bash"], False),
    ],
)
def test_the_same_matcher(one, other, same):
    assert runs.same_matcher(one, other) is same


# ------------------------------------------------------------- the report


def edit_entry(kit, name, change):
    """Run change(group, entry) on every kit entry of the script."""

    def edit(data):
        for groups in data["hooks"].values():
            for g in groups:
                for h in list(g["hooks"]):
                    if h["command"].endswith("/" + name):
                        change(g, h)

    edit_json(kit, "settings.json", edit)


def as_shell(command):
    def change(_, h):
        h["command"] = " ".join([command, *h.pop("args")])

    return change


@pytest.mark.parametrize(
    "command",
    [
        "python3 $HOME/.claude/hooks/session-check.py",
        "python3 ~/.claude/hooks/session-check.py",
        '/usr/bin/env python3 "{home}/hooks/session-check.py"',
    ],
)
def test_a_rewritten_entry_that_works_is_no_problem(kit, command):
    edit_entry(
        kit, "session-check.py", as_shell(command.replace("{home}", str(kit["home"])))
    )
    for mode in ("--quick", "--verbose"):
        rc, out = check(kit, mode)
        assert rc == 0, out
        assert "[fail]" not in out and "Result: healthy" in out, out
        assert f"{EDITED} script: {SESSION}" in out, out
        assert out.count("was edited") == 1, out


def test_the_session_start_check_is_silent_about_an_edited_entry(kit):
    edit_entry(
        kit, "session-check.py", as_shell("python3 ~/.claude/hooks/session-check.py")
    )
    p = subprocess.run(
        [str(kit["home"] / "hooks" / "session-check.py")],
        input='{"source": "startup"}',
        capture_output=True,
        text=True,
        env=dict(kit["env"], PIPELINEKIT_OPEN_WORK="0", PIPELINEKIT_GARDEN="0"),
        cwd=kit["root"],
    )
    assert (p.returncode, p.stdout) == (0, ""), p.stdout + p.stderr


def test_many_edited_entries_of_one_script_give_one_line(kit):
    # Older installs recorded several calls to the same guard. Keep testing
    # their grouped report now that new installs have one call.
    calls = [["git", "git"], ["merge"]]

    def split_manifest(data):
        hooks = data["settings"]["hooks"]
        guard = next(h for h in hooks if h["command"].endswith("/bash-guard.py"))
        hooks.remove(guard)
        hooks.extend(dict(guard, args=args) for args in calls)

    def split_group(group, h):
        group["hooks"] = [dict(h, args=args) for args in calls]

    edit_json(kit, "pipelinekit/manifest.json", split_manifest)
    edit_entry(kit, "bash-guard.py", split_group)
    edit_entry(kit, "bash-guard.py", as_shell("python3 ~/.claude/hooks/bash-guard.py"))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert out.count("edited") == 1, out
    assert (
        "[info] settings.json: 2 kit hook entries were edited and still run the "
        "kit's script: PreToolUse Bash -> bash-guard.py"
    ) in out, out


def test_a_matcher_in_another_order_is_the_same_matcher(kit):
    edit_entry(kit, "post-edit-format.py", lambda g, _: g.update(matcher="Write|Edit"))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert f"{EDITED} script: PostToolUse Edit|Write -> post-edit-format.py" in out


def test_an_entry_whose_answer_can_get_lost_is_a_warning(kit):
    def change(_, h):
        h["command"] += " || true"
        del h["args"]

    edit_entry(kit, "bash-guard.py", change)
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert f"{AROUND} script with more around it" in out, out
    assert "PreToolUse Bash -> bash-guard.py\n" in out, out
    assert "Result: working, 1 warning" in out, out
    assert "Repair: bash " in out, out


@pytest.mark.parametrize(
    "change",
    [
        lambda g, h: g["hooks"].remove(h),
        as_shell("echo python3 ~/.claude/hooks/session-check.py"),
        as_shell("python3 ~/.claude/hooks/openwork.py"),
        as_shell("python3 ~/.claude/hooks/session-check.py --other"),
        lambda g, _: g.update(matcher="startup"),
    ],
    ids=["gone", "echo", "another script", "another argument", "another matcher"],
)
def test_an_entry_that_is_gone_or_runs_something_else_is_a_problem(kit, change):
    edit_entry(kit, "session-check.py", change)
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    assert f"{LOST} {SESSION}" in out, out
    assert "edited" not in out, out


def test_the_entry_under_another_event_is_a_problem(kit):
    def move(data):
        data["hooks"]["Stop"] = data["hooks"].pop("SessionStart")

    edit_json(kit, "settings.json", move)
    rc, out = check(kit, "--quick")
    assert rc == 1 and f"{LOST} {SESSION}" in out, out


def test_an_entry_that_kept_its_args_is_told_why_it_does_not_run(kit):
    command = "python3 $HOME/.claude/hooks/session-check.py"
    edit_entry(kit, "session-check.py", lambda _, h: h.update(command=command))
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    lines = out.splitlines()
    at = next(i for i, x in enumerate(lines) if f"{LOST} {SESSION}" in x)
    assert 'fix: an entry with "args" is started without a shell' in lines[at + 1], out


def test_without_the_module_entries_are_compared_as_text(kit):
    edit_entry(
        kit, "session-check.py", as_shell("python3 ~/.claude/hooks/session-check.py")
    )
    copy = kit["root"] / "copy"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(KIT.parent, copy)
    os.unlink(copy / "kit" / "check_runs.py")
    p = subprocess.run(
        ["python3", str(copy / "kit" / "check.py"), "--quick"],
        capture_output=True,
        text=True,
        env=kit["env"],
        cwd=kit["root"],
    )
    assert p.returncode == 1 and f"{LOST} {SESSION}" in p.stdout, p.stdout + p.stderr
