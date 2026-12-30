"""Paths the report shows once and plainly, and the kit's SessionStart entry.

check_wiring.py; the install comes from conftest.py.
"""

import importlib.util
import json
import shlex
import subprocess
import sys

import pytest
from check_fixtures import (
    KIT,
    REPO,
    add_hook,
    check,
    edit_json,
    git_config,
    path_with,
    path_without,
)

sys.path.insert(0, str(KIT))
_spec = importlib.util.spec_from_file_location("check_wiring", KIT / "check_wiring.py")
wiring = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wiring)

TEMPLATE = REPO / "claude" / "config" / "settings.template.json"
SESSION = "[warn] settings.json: the kit's SessionStart entry for session-check.py"


# ---------------------------------------------------------------- the module


@pytest.mark.parametrize(
    "value",
    ["/home/u/.claude/git-hooks", ".husky", "/a b/c", "~/x", "/", "/x"],
)
def test_a_plain_path_is_shown(value):
    assert wiring.shown_path(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "/else'where",
        '"/x"',
        "/x;",
        "/x$(id)",
        "/x\n[pass] fine",
        "/a  b",
        "/x\u202e",
        "/" + "a" * 200,
        "",
        None,
        5,
    ],
)
def test_a_path_with_punctuation_is_not_shown(value):
    assert wiring.shown_path(value) == ""


def test_the_kit_values_are_the_template_entry():
    template = json.loads(TEMPLATE.read_text())
    entries = [
        h
        for g in template["hooks"][wiring.SESSION_EVENT]
        for h in g["hooks"]
        if h["command"].endswith("/" + wiring.SESSION_HOOK)
    ]
    assert len(entries) == 1
    assert entries[0]["type"] == wiring.SESSION_TYPE
    assert entries[0]["timeout"] == wiring.SESSION_TIMEOUT


@pytest.mark.parametrize(
    "entry, problems",
    [
        ({"type": "command", "timeout": 5}, []),
        ({"type": "command", "timeout": 5.0}, []),
        ({"type": "prompt", "timeout": 5}, ["has the type prompt"]),
        ({"type": "x;y", "timeout": 5}, ["has another type"]),
        ({"timeout": 5}, ["has no type"]),
        ({"type": "command", "timeout": 60}, []),
        ({"type": "command"}, ["has no timeout"]),
        ({"type": "command", "timeout": "5"}, ["a timeout that is not a number"]),
        ({"type": "command", "timeout": True}, ["a timeout that is not a number"]),
        ({"type": "agent"}, ["has the type agent", "has no timeout"]),
    ],
)
def test_entry_problems(entry, problems):
    found = wiring.entry_problems(entry)
    assert len(found) == len(problems), found
    for i, want in enumerate(problems):
        line = found[i]
        assert want in line, line


# ---------------------------------------------------------------- the entry


def change_session_entry(kit, change):
    def edit(data):
        for g in data["hooks"]["SessionStart"]:
            for h in g["hooks"]:
                if h["command"].endswith("/session-check.py"):
                    change(h)

    edit_json(kit, "settings.json", edit)


def test_session_entry_with_another_type_is_a_warning(kit):
    change_session_entry(kit, lambda h: h.update(type="prompt"))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert f"{SESSION} has type=prompt" in out
    assert "fix: run the repair command at the end of the report" in out
    assert "Result: working, 1 warning" in out
    assert out.rstrip().splitlines()[-1].startswith("Repair: bash "), out


@pytest.mark.parametrize(
    "change, said",
    [
        (lambda h: h.update(timeout=0.001), "timeout=0.001"),
        (lambda h: h.pop("timeout"), "no timeout"),
        (lambda h: h.update(timeout="5"), "timeout=5"),
    ],
)
def test_session_entry_with_another_timeout_is_a_warning(kit, change, said):
    change_session_entry(kit, change)
    rc, out = check(kit)
    assert rc == 0, out
    assert f"{SESSION} has {said}" in out
    assert "Result: working, 1 warning" in out


def test_disable_all_hooks_is_a_warning(kit):
    edit_json(kit, "settings.json", lambda d: d.update(disableAllHooks=True))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert "[warn] settings.json: disableAllHooks is set, so Claude Code runs" in out
    assert "fix: remove disableAllHooks from settings.json" in out
    assert "Result: working, 1 warning" in out
    edit_json(kit, "settings.json", lambda d: d.update(disableAllHooks=False))
    rc, out = check(kit, "--quick")
    assert rc == 0 and "Result: healthy" in out, out


def test_healthy_install_has_no_repair_line(kit):
    rc, out = check(kit, "--quick")
    assert rc == 0 and "Repair:" not in out, out


# ---------------------------------------------------------------- paths


@pytest.mark.parametrize(
    "command, shown",
    [
        ('"/nonexistent/x.py";', "/nonexistent/x.py"),
        ("/nonexistent/x.py&&true", "/nonexistent/x.py"),
        ("'/nonexistent/my hook.py' --x", "/nonexistent/my hook.py"),
        ("/nonexistent/$(id).py", "a path that cannot be shown"),
    ],
)
def test_a_missing_hook_path_is_shown_plainly(kit, command, shown):
    add_hook(kit, command)
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    line = next(x for x in out.splitlines() if "runs a file that is not there" in x)
    assert line.endswith(f"not there: {shown}"), line
    assert '"' not in line and "'" not in line, line


def test_a_changed_hooks_path_is_named_once(kit):
    git_config(kit, "--global", "core.hooksPath", "/elsewhere")
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    line = next(x for x in out.splitlines() if "[fail] git:" in x)
    assert "is now /elsewhere, so the kit's git hooks" in line, line
    assert line.count("elsewhere") == 1 and "'/" not in line, line


def test_a_hooks_path_with_a_quote_is_not_shown(kit):
    git_config(kit, "--global", "core.hooksPath", "/qq'zz")
    _, out = check(kit, "--quick")
    assert "is now set to a path that cannot be shown" in out, out
    assert "qq" not in out, out


def test_a_repository_hooks_path_with_a_quote_is_not_shown(kit, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=kit["env"])
    git_config(kit, "core.hooksPath", '.qq"zz', cwd=tmp_path)
    rc, out = check(kit, cwd=tmp_path)
    assert "[warn] this repository sets its own core.hooksPath: the kit" in out
    assert "qq" not in out, out


def test_the_checkout_is_named_once(kit):
    (kit["home"] / "hooks" / "bash-guard.py").unlink()
    add_hook(kit, f"python3 {kit['home'] / 'hooks' / 'session-check.py'}")
    change_session_entry(kit, lambda h: h.update(timeout=60))
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    assert out.count(str(REPO)) == 1, out
    rc, out = check(kit, "--quick", "--json")
    d = json.loads(out)
    assert "checkout" not in d["kit"]
    assert json.dumps(d).count(str(REPO)) == 1, out
    assert d["repair"].startswith(f"bash {REPO}/scripts/install.sh")


def test_installed_guard_fields_in_both_modes(kit):
    def edit(data):
        guard = data["hooks"]["PreToolUse"][0]["hooks"][0]
        guard.update(type="prompt", timeout=0.001)
        guard["if"] = "Never"
        guard["futureField"] = {"nested": [1]}

    edit_json(kit, "settings.json", edit)
    for mode in ("--quick", "--no-remote"):
        _, report = check(kit, mode)
        for text in ("type=prompt", "if=Never", "timeout=0.001", "futureField="):
            assert any("[warn]" in s and text in s for s in report.splitlines())


def test_more_time_keeps_the_session_hook_wired(kit):
    change_session_entry(kit, lambda h: h.update(timeout=60))
    rc, out = check(kit, "--quick")
    assert rc == 0 and "Result: healthy" in out, out


def guard_group(data):
    return next(
        g["hooks"]
        for g in data["hooks"]["PreToolUse"]
        if any(h["command"].endswith("/bash-guard.py") for h in g["hooks"])
    )


def wrapped(h, form):
    copy = h.copy()
    copy["command"] = form.format(shlex.join([h["command"], *copy.pop("args", [])]))
    return copy


@pytest.fixture
def timeout_program(kit, tmp_path, monkeypatch):
    """A `timeout` on the PATH of the check and the installer, on every system."""
    monkeypatch.setitem(kit["env"], "PATH", path_with(tmp_path / "bin", "timeout"))


@pytest.mark.usefixtures("timeout_program")
def test_timeout_still_runs(kit):
    def edit(data):
        for groups in data["hooks"].values():
            for group in groups:
                for h in group["hooks"]:
                    if h["command"].endswith("/bash-guard.py") or h["command"].endswith(
                        "session-check.py"
                    ):
                        h.update(wrapped(h, "timeout 5 {}"))
                        h.pop("args", None)

    edit_json(kit, "settings.json", edit)
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[fail]" not in out, out
    assert "edited" in out


def test_surrogate_in_command(kit):
    add_hook(kit, "/bad/\ud800")
    rc, out = check(kit, "--quick")
    assert rc != 2 and "invalid Unicode" in out and "Result:" in out, out
    assert "Traceback" not in out


def test_prompt_is_not_a_second_run(kit):
    def edit(data):
        hooks = guard_group(data)
        hooks.append(
            dict(
                next(h for h in hooks if h["command"].endswith("/bash-guard.py")),
                type="prompt",
            )
        )

    edit_json(kit, "settings.json", edit)
    assert "wired 2 times" not in check(kit, "--quick")[1]


@pytest.mark.parametrize("form", ["{}", "python3 {}", "true && {}"])
def test_equivalent_duplicate(kit, form):
    def edit(data):
        hooks = guard_group(data)
        hooks.append(
            wrapped(
                next(h for h in hooks if h["command"].endswith("/bash-guard.py")), form
            )
        )

    edit_json(kit, "settings.json", edit)
    assert "bash-guard.py is wired 2 times" in check(kit, "--quick")[1]


@pytest.mark.parametrize(
    "form", ["({})", "timeout 5 {}", "cd /nonexistent && {}", "env -C /nonexistent {}"]
)
@pytest.mark.usefixtures("timeout_program")
def test_repair_replaces_wrapper(kit, form):
    path = kit["home"] / "settings.json"
    original = json.loads(path.read_text())["hooks"]

    def edit(data):
        hooks = guard_group(data)
        h = next(h for h in hooks if h["command"].endswith("/bash-guard.py"))
        hooks[hooks.index(h)] = wrapped(h, form)

    edit_json(kit, "settings.json", edit)
    if "nonexistent" in form:
        assert "no longer wired" in check(kit, "--quick")[1]
    if form == "({})":
        rc, out = check(kit, "--quick")
        assert rc == 0 and "edited and still runs" in out, out
    reinstall(kit)
    assert json.loads(path.read_text())["hooks"] == original


@pytest.mark.parametrize("extra", [False, True])
@pytest.mark.parametrize(
    "missing, form",
    [
        ("timeout", "timeout 5 {}"),
        ("timeout", "env timeout -k 2 5 {}"),
        ("nice", "nice -n 2 {}"),
    ],
)
def test_repair_replaces_a_missing_wrapper(
    kit, tmp_path, monkeypatch, missing, form, extra
):
    monkeypatch.setitem(kit["env"], "PATH", path_without(tmp_path / "bin", missing))
    path = kit["home"] / "settings.json"
    data = json.loads(path.read_text())
    original = json.loads(path.read_text())["hooks"]
    hooks = guard_group(data)
    at = next(i for i, h in enumerate(hooks) if h["command"].endswith("/bash-guard.py"))
    # Beside the installed entry it is no second run; in its place, no run at all.
    hooks[at : at + (not extra)] = [wrapped(hooks[at], form)]
    script = kit["home"] / "hooks" / "bash-guard.py"
    own = [
        {"type": "command", "command": command}
        for command in (
            f"{missing} --bad 5 {script}",
            f"no-such-wrapper 5 {script}",
            f"{missing} 5 /bin/echo mine",
        )
    ]
    data["hooks"]["Custom"] = [{"hooks": own}]
    raw = [json.dumps(h, separators=(", ", " : ")) for h in own]
    text = json.dumps(data)
    for i, h in enumerate(own):
        text = text.replace(json.dumps(h), raw[i])
    path.write_text(text)

    rc, out = check(kit, "--quick")
    assert rc == (0 if extra else 1), out
    assert ("no longer wired" in out) is not extra, out
    assert "PreToolUse cannot start: a folder or program it needs is missing" in out
    assert "wired 2 times" not in out, out
    reinstall(kit)
    after = path.read_text()
    hooks = json.loads(after)["hooks"]
    assert hooks.pop("Custom") == [{"hooks": own}]
    assert hooks == original
    assert all(line in after for line in raw)
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[fail]" not in out and "cannot start" not in out, out


def reinstall(kit):
    subprocess.run(
        ["bash", str(REPO / "scripts/install.sh"), "--no-serena"],
        env=kit["env"],
        capture_output=True,
        check=True,
    )


@pytest.mark.usefixtures("timeout_program")
def test_seeded_repair(kit, tmp_path):
    import random

    (tmp_path / "bin" / "time").symlink_to("/usr/bin/env")

    rng = random.Random(484)
    forms = [
        "timeout --foreground -k 2 5 {}",
        "env {}",
        "nice -n 2 {}",
        "nohup {}",
        "exec {}",
        "command {}",
        "time {}",
        "bash -c '{}'",
        "sh -c '{}'",
        "python3 {}",
        "true && {}",
        "{{ {}; }}",
    ]
    path = kit["home"] / "settings.json"
    data = json.loads(path.read_text())
    original = json.loads(path.read_text())["hooks"]
    entries = [g["hooks"] for groups in data["hooks"].values() for g in groups]
    # Four installed entries no longer cover the whole wrapper table.
    guards = guard_group(data)
    guards.extend([guards[0]] * (len(forms) - sum(map(len, entries))))
    rng.shuffle(forms)
    for hooks in entries:
        for i, h in enumerate(hooks):
            hooks[i] = wrapped(
                h,
                forms.pop()
                if forms
                else rng.choice(["timeout 5 {}", "nice {}", "env python3 {}"]),
            )
    assert not forms, forms
    script = str(kit["home"] / "hooks/bash-guard.py")
    own = [
        {"type": "command", "command": prefix + script}
        for prefix in (
            "echo ",
            "python3 -m py_compile ",
            "timeout --bad 5 ",
            "python3 '",
        )
    ]
    data["hooks"]["Custom"] = [{"hooks": own}]
    raw = [json.dumps(h, separators=(", ", " : ")) for h in own]
    text = json.dumps(data)
    for i, h in enumerate(own):
        text = text.replace(json.dumps(h), raw[i])
    path.write_text(text)
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[fail]" not in out, out
    assert path.read_text() == text
    reinstall(kit)
    after = path.read_text()
    hooks = json.loads(after)["hooks"]
    assert hooks.pop("Custom") == [{"hooks": own}]
    assert hooks == original
    assert all(line in after for line in raw)
    assert "[warn]" in check(kit, "--quick")[1]


def test_blocked_leftover_is_reported(kit):
    def edit(data):
        hooks = guard_group(data)
        hooks.append(
            wrapped(
                next(h for h in hooks if h["command"].endswith("/bash-guard.py")),
                "cd /nonexistent && {}",
            )
        )

    edit_json(kit, "settings.json", edit)
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[warn]" in out and "wired 2 times" not in out, out


def test_missing_type_does_not_count_as_another_run(kit):
    def edit(data):
        hooks = guard_group(data)
        copy = next(h for h in hooks if h["command"].endswith("/bash-guard.py")).copy()
        del copy["type"]
        hooks.append(copy)

    edit_json(kit, "settings.json", edit)
    assert "wired 2 times" not in check(kit, "--quick")[1]


@pytest.mark.parametrize(
    "prefix,field,expected",
    [
        ("timeout .001", 15, "0.001"),
        ("timeout -s KILL .02s", 15, "0.02"),
        ("timeout 0 env timeout .001m", 15, "0.06"),
        ("timeout .00001h timeout 5", 15, "0.036"),
        ("timeout .000001d", 0.02, "0.02"),
        ("timeout .000001d", 15, "0.0864"),
        ("timeout .02 timeout .001", 0.01, "0.001"),
        ("timeout 0.02", 15, "0.02"),
        ("timeout 5", 15, None),
        ("timeout 0", 15, None),
        ("timeout -k .001 1m", 15, None),
    ],
)
@pytest.mark.usefixtures("timeout_program")
def test_wrapper_budget(kit, prefix, field, expected):
    def edit(data):
        hooks = guard_group(data)
        h = next(h for h in hooks if h["command"].endswith("/bash-guard.py"))
        hooks[hooks.index(h)] = dict(wrapped(h, prefix + " {}"), timeout=field)

    edit_json(kit, "settings.json", edit)
    path = kit["home"] / "settings.json"
    before = path.read_bytes()
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[fail]" not in out, out
    warnings = [s for s in out.splitlines() if "[warn]" in s and "timeout" in s]
    if expected:
        assert len(warnings) == 1 and f"timeout={expected}" in warnings[0], out
    else:
        assert not warnings and "Result: healthy" in out, out
    assert path.read_bytes() == before


@pytest.mark.usefixtures("timeout_program")
def test_session_wrapper_budget(kit):
    def change(h):
        h.update(wrapped(h, "timeout .001 {}"))
        h.pop("args", None)

    change_session_entry(kit, change)
    rc, out = check(kit, "--quick", "--json")
    assert rc == 0 and "Traceback" not in out, out
    assert "0.001" in str(json.loads(out)), out


@pytest.mark.parametrize("argv", [True, False])
def test_repair_surrogate_in_kit_argument(kit, argv):
    path = kit["home"] / "settings.json"
    original = json.loads(path.read_text())["hooks"]

    def edit(data):
        hooks = guard_group(data)
        h = next(h for h in hooks if h["command"].endswith("/bash-guard.py"))
        if argv:
            h["args"] = ["git", "git\ud800"]
        else:
            hooks[hooks.index(h)] = wrapped(h, "{} git git\ud800")

    edit_json(kit, "settings.json", edit)
    before = path.read_bytes()
    rc, out = check(kit, "--json", "--quick")
    assert rc == 1 and "invalid Unicode" in str(json.loads(out)), out
    assert path.read_bytes() == before
    subprocess.run(
        shlex.split(json.loads(out)["repair"]),
        env=kit["env"],
        capture_output=True,
        check=True,
    )
    assert json.loads(path.read_text())["hooks"] == original


@pytest.mark.parametrize("kind", ["command", "args", "prompt"])
def test_repair_stops_before_changing_user_surrogate(kit, kind):
    home = kit["home"]
    path = home / "settings.json"
    data = json.loads(path.read_text())
    own = {
        "type": "command",
        "command": f"echo {home}/hooks/bash-guard.py git git\ud800",
    }
    if kind == "args":
        own = {"type": "command", "command": "/bin/echo", "args": ["bad\ud800"]}
    if kind == "prompt":
        own = {"type": "prompt", "prompt": "bad\ud800"}
    data["hooks"]["Custom"] = [{"hooks": [own]}]
    path.write_text(json.dumps(data))
    before = {p: p.stat().st_mtime_ns for p in home.rglob("*")}
    result = subprocess.run(
        ["bash", str(REPO / "scripts/install.sh"), "--no-serena"],
        env=kit["env"],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0 and "Traceback" not in result.stderr
    for word in ("Custom", "entry 1", "invalid Unicode", "settings.json", "fix"):
        assert word in result.stderr, result.stderr
    assert before == {p: p.stat().st_mtime_ns for p in home.rglob("*")}


def test_symlinked_home_duplicate_and_repair(kit):
    home = kit["home"]
    target = home.rename(home.with_name("physical"))
    home.symlink_to(target, target_is_directory=True)
    path = home / "settings.json"
    original = json.loads(path.read_text())["hooks"]

    def edit(data):
        hooks = guard_group(data)
        h = next(h for h in hooks if h["command"].endswith("/bash-guard.py"))
        hooks.append(dict(h, command=str(target / "hooks/bash-guard.py")))

    edit_json(kit, "settings.json", edit)
    assert "bash-guard.py is wired 2 times" in check(kit, "--quick")[1]
    reinstall(kit)
    assert json.loads(path.read_text())["hooks"] == original


@pytest.mark.parametrize(
    "prefix", ["PYTHONHOME=/nope", "env PYTHONINSPECT=1", "nice --adjustment=5"]
)
def test_broken_guard_prefix(kit, tmp_path, prefix):
    def edit(data):
        hooks = guard_group(data)
        h = next(h for h in hooks if h["command"].endswith("/bash-guard.py"))
        hooks[hooks.index(h)] = wrapped(h, prefix + " {}")

    edit_json(kit, "settings.json", edit)
    rc, out = check(kit, "--quick", env={"PATH": path_with(tmp_path / "bin", "nice")})
    assert rc == 1 and "no longer wired" in out, out


def test_guard_repair_replaces_edited_single_entry(kit):
    path = kit["home"] / "settings.json"
    data = json.loads(path.read_text())
    hooks = guard_group(data)
    (guard,) = hooks
    assert guard["args"] == [] and "if" not in guard
    hooks[0] = wrapped(guard, "env -- python3 -- {}")
    path.write_text(json.dumps(data))
    rc, out = check(kit, "--quick")
    assert rc == 0 and "edited and still runs" in out, out
    reinstall(kit)
    groups = json.loads(path.read_text())["hooks"]["PreToolUse"]
    assert [h for g in groups for h in g["hooks"] if "bash-guard" in h["command"]] == [
        guard
    ]


def test_changed_command_does_not_repeat_its_arguments(kit):
    def edit(data):
        (guard,) = guard_group(data)
        guard["command"] = "echo PLANTED"

    edit_json(kit, "settings.json", edit)
    rc, out = check(kit, "--quick")
    assert rc == 1 and "no longer wired" in out and "PLANTED" not in out, out
