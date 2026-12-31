import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[2]


def batch(sb, *args, code=0):
    p = subprocess.run(
        [sys.executable, str(HERE / "judge-loop/loop_batch.py"), *args],
        cwd=sb.work,
        text=True,
        capture_output=True,
    )
    assert p.returncode == code, p.stderr + p.stdout
    return p.stdout


def prepare(sb, **options):
    sb.change("app.py", "old\n", "new\n")
    config = {"ordinary": {"timing": "per-deploy", "preset": "claude"}, **options}
    sb.git("config", "--local", "pipelinekit.roles", json.dumps(config))
    sb.passed()
    sb.judged(
        project={
            "timing": "per-deploy",
            "group": "ordinary",
            "roles": {"final": "fable"},
            "plan": "one",
        },
        base_sha=sb.git("rev-parse", "main"),
    )


def answer(sb, blocking=False):
    data = {
        "overall": 9 if blocking else 10,
        "dimensions": {},
        "blocking": [],
        "improvements": [],
        "win": "H",
        "risk": "L",
        "read": "full",
        "answers": dict(win="yes", risk="none", complexity="fine"),
        "verdict": "CHANGES" if blocking else "APPROVE",
    }
    if blocking:
        data["blocking"] = [
            dict(
                id="A",
                label="blocker",
                problem="bug",
                fix="fix",
                check="test",
                evidence="app.py:1",
            )
        ]
    path = sb.work / "answer.json"
    path.write_text(json.dumps(data))
    return str(path)


@pytest.mark.parametrize("limits", [{}, {"steps": 1}, {"lines": 1}])
def test_merge_and_deploy(sb, limits):
    prepare(sb, **limits)
    done = sb.ship("merge")
    assert done.returncode == 0, done.stdout
    assert "waiting" in done.stdout
    assert ("Final pass required" in done.stdout) == bool(limits)
    out = batch(sb, "deploy", code=1)
    assert "#7" in out and "fable" in out
    token = out.split("Batch: ")[1].splitlines()[0]
    batch(sb, "save", "a" * 64, answer(sb), code=2)
    batch(sb, "save", token, answer(sb))
    batch(sb, "deploy")


def test_blocker(sb):
    prepare(sb)
    assert sb.ship("merge").returncode == 0
    token = batch(sb, "deploy", code=1).split("Batch: ")[1].splitlines()[0]
    batch(sb, "save", token, answer(sb, True), code=3)
    assert "#7" in batch(sb, "deploy", code=3)


def test_critical(sb):
    prepare(sb, critical=["*"])
    done = sb.ship("merge")
    assert done.returncode != 0 and not sb.calls("pr merge")


def test_skill_gate():
    for skill in ("ship", "deploy"):
        assert "loop_batch.py" in (HERE / skill / "SKILL.md").read_text()


def test_failed_merge_leaves_no_waiting_step(sb):
    prepare(sb)
    sb.state(merge_error="Pull request is not mergeable")
    assert sb.ship("merge").returncode == 1
    batch(sb, "deploy")


def test_plan_boundary_and_new_critical_rule(sb):
    prepare(sb)
    assert sb.ship("merge").returncode == 0
    batch(sb, "plan", "other")
    sb.git(
        "config", "--local", "pipelinekit.roles", json.dumps({"critical": ["app.py"]})
    )
    out = batch(sb, "plan", "one", code=1)
    assert "Critical changes waiting: #7" in out and "+new" in out
