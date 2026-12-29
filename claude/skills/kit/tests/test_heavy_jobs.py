"""The installed skills and global instructions use the same heavy-job gate."""

import os
import shlex
import subprocess

from check_fixtures import check


def test_installed_status_and_self_check(kit):
    home = kit["home"]
    gate = home / "hooks/heavy_gate.py"
    assert os.access(gate, os.X_OK)
    skill = (home / "skills/kit/SKILL.md").read_text()
    assert "/kit status" in skill
    assert 'python3 "${CLAUDE_SKILL_DIR}/../../hooks/heavy_gate.py" status' in skill
    assert 'Bash(python3 *hooks/heavy_gate.py" status)' in skill.split("---")[1]
    env = dict(kit["env"], PIPELINEKIT_GHELPER_CONFIG="/dev/null")
    env.pop("PIPELINEKIT_HEAVY_SLOTS", None)
    result = subprocess.run(
        [str(gate), "status"],
        cwd=kit["root"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "tier" in result.stdout and "slots in use 0/1" in result.stdout
    assert "queue 0" in result.stdout
    env["PIPELINEKIT_HEAVY_SLOTS"] = "2"
    assert "slots in use 0/2" in subprocess.check_output(
        [str(gate), "status"], cwd=kit["root"], env=env, text=True
    )
    gate.unlink()
    rc, out = check(kit, "--quick")
    assert rc == 1 and "hook helper missing: heavy_gate.py" in out


def test_headless_commands_run_through_installed_gate(kit, tmp_path):
    home = kit["home"]
    template = (home / "CLAUDE.md").read_text()
    gate = home / "hooks/heavy_gate.py"
    # A builder's own test run waits in the background and stops on a hold.
    assert "`run_in_background`" in template
    # Nested gating only where the gated form is allowed.
    assert "`PIPELINEKIT_HEAVY_ACTIVE`" in template and "bypass mode" in template
    for why in ("quiet window", "light only", "memory"):
        assert f"`waiting ({why})`" in template
    for cmd in ("claude -p", "codex exec"):
        assert f'{gate}" -- {cmd}' in template
        stub = tmp_path / cmd.split()[0]
        # An agent holds an agent slot, not a heavy one: a test suite it runs
        # through the gate must queue for a heavy slot, not inherit one.
        stub.write_text(
            '#!/bin/sh\ncase "$PIPELINEKIT_HEAVY_ACTIVE" in agent-active-*) ;;'
            ' *) exit 5 ;; esac\necho "$@"\ncat\n'
        )
        stub.chmod(0o755)
    (tmp_path / "sitecustomize.py").write_text(
        "import os\nos.getloadavg=lambda:(0,0,0)"
    )
    env = dict(
        kit["env"],
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        PYTHONPATH=str(tmp_path),
        PIPELINEKIT_GHELPER_CONFIG="/dev/null",
        # The host's free memory cannot hold the agents back either.
        PIPELINEKIT_AGENT_MEMORY_GB="0",
    )
    env.pop("PIPELINEKIT_HEAVY_ACTIVE", None)
    for name, args in (
        ("judge-loop", "claude -p --agent kit-builder"),
        ("judge-loop", "claude -p --agent kit-judge"),
        # --agents fallback: no kit agent name, the prompt names the agent file
        ("judge-loop", "claude -p --model opus"),
        ("judge-loop", "claude -p --model fable"),
        ("ship", "claude -p"),
        ("ship", "codex exec -"),
    ):
        skill = home / "skills" / name
        # Each skill names the gate the way it names its own helpers.
        gate_call = {
            "judge-loop": "python3 ~/.claude/hooks/heavy_gate.py",
            "ship": 'python3 "${CLAUDE_SKILL_DIR}/../../hooks/heavy_gate.py"',
        }[name]
        command = f"{gate_call} -- {args}"
        text = (skill / "SKILL.md").read_text()
        assert f"`{command}`" in text
        # A Bash timeout would stop a job the gate holds back.
        assert "`run_in_background`" in text
        assert "`memory`" in text or "`waiting (memory)`" in text
        expanded = command.replace("${CLAUDE_SKILL_DIR}", str(skill))
        expanded = expanded.replace("~/.claude", str(home))
        result = subprocess.run(
            shlex.split(expanded),
            input="brief\n",
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=6,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == args.split(" ", 1)[1] + "\nbrief\n"
    log = kit["user"] / ".local/state/pipelinekit/events.jsonl"
    assert "gate.tier" in log.read_text()
