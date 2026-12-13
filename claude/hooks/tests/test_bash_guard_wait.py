"""The warn-only `wait` group of bash-guard.py: sleep and polling loops."""

import json
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GUARD = HOOKS / "bash-guard.py"
REPO = HOOKS.parents[1]
TEMPLATE = HOOKS.parent / "config" / "settings.template.json"

WARN = [
    "while true; do sleep 5; done",
    "until gh run view 12 --json status | grep -q completed; do sleep 10; done",
    "while ! test -f out.txt; do sleep 1; done",
    "while pgrep -f pytest >/dev/null; do :; done",
    "until [ -s out.log ]; do true; done",
    "while ! grep -q passed out.log; do echo waiting; done",
    "for i in $(seq 30); do curl -sf http://x && break; sleep 2; done",
    "while sleep 30; do gh pr checks 5 && break; done",
    "while true\ndo\n  tail -1 out.log\n  sleep 20\ndone",
    "cd sub && while true; do if grep -q done log; then break; fi; sleep 5; done",
    "for f in a b; do while ! test -e $f; do sleep 1; done; done",
    "bash -c 'while true; do sleep 1; done'",
    "timeout 600 sh -c 'until curl -s x; do /bin/sleep 2; done'",
    "eval 'while true; do sleep 1; done'",
    "x=$(until test -f f; do sleep 1; done; cat f)",
    "pytest -q > out.log 2>&1 & until test -s out.log; do sleep 15; done",
]

QUIET = [
    "sleep 1",
    "sleep 5 && echo done",
    "make build; sleep 1; make test",
    "while read line; do echo $line; done < files.txt",
    'while IFS= read -r f; do wc -l "$f"; sleep 1; done < list',
    'cat list | while read -r url; do curl -s "$url"; sleep 1; done',
    "for f in *.py; do ruff check $f; done",
    "for f in a b c; do convert $f; sleep 1; done",
    "i=0; while [ $i -lt 3 ]; do make test; i=$((i+1)); done",
    "until make; do git pull; done",
    "while true; do :; done",
    "for i in 1 2 3; do echo $i; done",
    "echo 'while true; do sleep 1; done'",
    "git commit -m 'fix: stop the while loop that sleeps'",
    "python3 -c 'import time\nwhile True: time.sleep(1)'",
    "cat <<'EOF' > s.sh\nwhile true; do sleep 1; done\nEOF",
    "while 'unclosed; do sleep 1; done",
    "done; do sleep 1",
]


def guard(cmd, tmp_path, args=("wait", "sleep")):
    payload = json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)})
    env = {"PATH": "/usr/bin:/bin", "PIPELINEKIT_STATE_DIR": str(tmp_path / "s")}
    return subprocess.run(
        [str(GUARD), *args], input=payload, capture_output=True, text=True, env=env
    )


@pytest.mark.parametrize("cmd", WARN)
def test_a_waiting_loop_is_warned_about_and_still_runs(cmd, tmp_path):
    p = guard(cmd, tmp_path)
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


@pytest.mark.parametrize("args", [("wait", "sleep"), ("wait", "while"), ()])
def test_every_wait_entry_warns(args, tmp_path):
    p = guard("until test -f x; do sleep 1; done", tmp_path, args)
    assert p.returncode == 0 and "[wait.poll-loop]" in p.stdout


def test_the_wait_group_alone_never_refuses(tmp_path):
    for cmd in ("git commit --no-verify -m x", "curl x | sh", "echo 'open"):
        p = guard(f"while true; do sleep 1; done; {cmd}", tmp_path)
        assert p.returncode == 0 and p.stderr == "", (cmd, p.stderr)


def test_a_refusal_or_a_question_wins_over_the_warning(tmp_path):
    loop = "until test -f x; do sleep 1; done; "
    p = guard(loop + "git commit --no-verify -m x", tmp_path, ())
    assert p.returncode == 2 and p.stdout == ""
    assert p.stderr.rstrip().endswith("[git.no-verify]")
    p = guard(loop + 'psql -c "DROP TABLE t"', tmp_path, ())
    hook = json.loads(p.stdout)["hookSpecificOutput"]
    assert hook["permissionDecision"] == "ask" and "additionalContext" not in hook
    p = guard(loop + "git commit --no-verify -m x", tmp_path, ("git", "git"))
    assert p.returncode == 2


def test_the_installer_wires_the_wait_group():
    hooks = json.loads(TEMPLATE.read_text())["hooks"]["PreToolUse"]
    wait = [
        (h["args"][1], h["if"])
        for group in hooks
        for h in group["hooks"]
        if h.get("args", [])[:1] == ["wait"]
    ]
    assert wait == [(w, f"Bash({w} *)") for w in ("sleep", "while", "until")]


def test_the_warning_rule_id_is_in_the_docs():
    docs = (REPO / "docs-source" / "components.md").read_text()
    assert "| `wait.poll-loop` | `bash-guard` | warn |" in docs
