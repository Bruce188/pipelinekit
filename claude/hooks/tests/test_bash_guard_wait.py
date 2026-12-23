"""The warn-only `wait` group of bash-guard.py: sleep and polling loops."""

import ast
import json
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GUARD = HOOKS / "bash-guard.py"
REPO = HOOKS.parents[1]
TEMPLATE = HOOKS.parent / "config" / "settings.template.json"
# The keyword of each `if` entry of the wait group, in the template's order.
ENTRIES = ("sleep", "while", "until", "for")
DEFINITION = (
    "a `while`/`until` loop that sleeps, spins idle on a command or breaks out "
    "of `while true`/`until false`, or a `for` loop that sleeps and breaks"
)

# (command, the entry that owns its waiting loop)
WARN = [
    ("while true; do sleep 5; done", "while"),
    ("while true; do x; sleep 5; done", "while"),
    (
        "until gh run view 12 --json status | grep -q completed; do sleep 10; done",
        "until",
    ),
    ("while ! test -f out.txt; do sleep 1; done", "while"),
    ("while pgrep -f pytest >/dev/null; do :; done", "while"),
    ("until [ -s out.log ]; do true; done", "until"),
    ("while ! grep -q passed out.log; do echo waiting; done", "while"),
    ("for i in $(seq 30); do curl -sf http://x && break; sleep 2; done", "for"),
    ("while sleep 30; do gh pr checks 5 && break; done", "while"),
    ("while true\ndo\n  tail -1 out.log\n  sleep 20\ndone", "while"),
    (
        "cd sub && while true; do if grep -q done log; then break; fi; sleep 5; done",
        "while",
    ),
    ("for f in a b; do while ! test -e $f; do sleep 1; done; done", "for"),
    (
        "while true; do gh run view 1 --json status | grep -q completed && break; done",
        "while",
    ),
    ("while :; do test -s out.log && break; done", "while"),
    ("until false; do curl -sf http://x && break; done", "until"),
    ("if true; then while true; do sleep 1; done; fi", "sleep"),
    ("bash -c 'while true; do sleep 1; done'", "sleep"),
    ("timeout 600 sh -c 'until curl -s x; do /bin/sleep 2; done'", "sleep"),
    ("eval 'while true; do sleep 1; done'", "sleep"),
    ('echo "$(while true; do sleep 1; done)"', "sleep"),
    ("bash -c 'x=\"$(until test -f f; do sleep 1; done)\"'", "sleep"),
    ("x=$(until test -f f; do sleep 1; done; cat f)", "until"),
    ("pytest -q > out.log 2>&1 & until test -s out.log; do sleep 15; done", "until"),
    ("while true; do bash -c 'until test -f x; do sleep 1; done'; done", "while"),
    ("bash <<'EOF'\nwhile true; do sleep 1; done\nEOF", "sleep"),
    ("sh -s <<EOF | tee log\nuntil test -f x; do sleep 1; done\nEOF", "sleep"),
    ("bash <<< 'while true; do sleep 1; done'", "sleep"),
]

QUIET = [
    "sleep 1",
    "sleep 5 && echo done",
    "make build; sleep 1; make test",
    "while read line; do echo $line; done < files.txt",
    'while IFS= read -r f; do wc -l "$f"; sleep 1; done < list',
    'cat list | while read -r url; do curl -s "$url"; sleep 1; done',
    "while true; do read -r l || break; echo $l; done",
    "for f in *.py; do ruff check $f; done",
    "for f in a b c; do convert $f; sleep 1; done",
    "i=0; while [ $i -lt 3 ]; do make test; i=$((i+1)); done",
    "until make; do git pull; done",
    "until false; do make test; done",
    "while true; do :; done",
    "for i in 1 2 3; do echo $i; done",
    "echo 'while true; do sleep 1; done'",
    "echo '$(while true; do sleep 1; done)'",
    "git commit -m 'fix: stop the while loop that sleeps'",
    "git commit -m 'fix: drop the $(until test -f x; do sleep 1; done) wait'",
    "python3 -c 'import time\nwhile True: time.sleep(1)'",
    "cat <<'EOF' > s.sh\nwhile true; do sleep 1; done\nEOF",
    "bash run.sh <<EOF\nwhile true; do sleep 1; done\nEOF",
    "python3 <<EOF\nwhile true; do sleep 1; done\nEOF",
    "while 'unclosed; do sleep 1; done",
    "done; do sleep 1",
]


def guard(cmd, tmp_path, args=("wait",)):
    payload = json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)})
    env = {"PATH": "/usr/bin:/bin", "PIPELINEKIT_STATE_DIR": str(tmp_path / "s")}
    return subprocess.run(
        [str(GUARD), *args], input=payload, capture_output=True, text=True, env=env
    )


@pytest.mark.parametrize("cmd, owner", WARN)
def test_a_waiting_loop_gets_one_note_and_still_runs(cmd, owner, tmp_path):
    for entry in ENTRIES:
        if entry != owner:
            p = guard(cmd, tmp_path, ("wait", entry))
            assert (p.returncode, p.stdout, p.stderr) == (0, "", ""), entry
    p = guard(cmd, tmp_path, ("wait", owner))
    assert p.returncode == 0 and p.stderr == "", p.stderr
    out = json.loads(p.stdout)
    hook = out["hookSpecificOutput"]
    assert hook["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in hook
    note = hook["additionalContext"]
    assert note == out["systemMessage"]
    assert note.endswith("[wait.poll-loop]")
    assert "in the foreground with a timeout of at most 10 minutes" in note
    assert not (tmp_path / "s").exists()  # a warning is not logged


@pytest.mark.parametrize("cmd", QUIET)
def test_other_commands_get_no_warning(cmd, tmp_path):
    p = guard(cmd, tmp_path)
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "")


@pytest.mark.parametrize("args", [("wait",), ()])
def test_a_run_without_an_entry_keyword_warns_about_any_loop(args, tmp_path):
    p = guard("if true; then until test -f x; do sleep 1; done; fi", tmp_path, args)
    assert p.returncode == 0 and "[wait.poll-loop]" in p.stdout


def test_the_wait_group_alone_never_refuses(tmp_path):
    for cmd in ("git commit --no-verify -m x", "curl x | sh", "echo 'open"):
        p = guard(f"while true; do sleep 1; done; {cmd}", tmp_path)
        assert p.returncode == 0 and p.stderr == "", (cmd, p.stderr)


def test_within_one_run_a_refusal_or_a_question_wins_over_the_warning(tmp_path):
    loop = "until test -f x; do sleep 1; done; "
    p = guard(loop + "git commit --no-verify -m x", tmp_path, ())
    assert p.returncode == 2 and p.stdout == ""
    assert p.stderr.rstrip().endswith("[git.no-verify]")
    p = guard(loop + 'psql -c "DROP TABLE t"', tmp_path, ())
    hook = json.loads(p.stdout)["hookSpecificOutput"]
    assert hook["permissionDecision"] == "ask" and "additionalContext" not in hook


def test_the_installer_wires_the_wait_group():
    hooks = json.loads(TEMPLATE.read_text())["hooks"]["PreToolUse"]
    wait = [
        (h["args"][1], h["if"])
        for group in hooks
        for h in group["hooks"]
        if h.get("args", [])[:1] == ["wait"]
    ]
    assert wait == [(w, f"Bash({w} *)") for w in ENTRIES]


def test_the_docs_and_the_hook_define_a_waiting_loop_alike():
    docs = (REPO / "docs-source" / "components.md").read_text()
    assert "| `wait.poll-loop` | `bash-guard` | warn |" in docs
    doc = ast.get_docstring(ast.parse(GUARD.read_text()))
    for text in (docs, doc):
        assert DEFINITION in " ".join(text.split())
