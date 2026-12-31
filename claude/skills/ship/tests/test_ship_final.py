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


def test_unconfigured_deploy_leaves_no_files(sb):
    batch(sb, "deploy")
    assert not (sb.work / ".git/pipelinekit-final.sqlite").exists()


def test_limit_starts_batch_and_holds_next_merge(sb):
    prepare(sb, steps=1)
    first = sb.ship("merge", "--stay")
    assert "Batch: " in first.stdout
    sb.change("another.py", "a", "b")
    sb.passed()
    sb.judged(
        project={
            "timing": "per-deploy",
            "group": "ordinary",
            "roles": {"final": "fable"},
        }
    )
    assert sb.ship("merge").returncode != 0
    assert len(sb.calls("pr merge")) == 1


def test_blocked_fix_needs_two_rounds(sb):
    prepare(sb)
    assert sb.ship("merge", "--stay").returncode == 0
    token = batch(sb, "deploy", code=1).split("Batch: ")[1].splitlines()[0]
    batch(sb, "save", token, answer(sb, True), code=3)
    (sb.work / "answer.json").unlink()
    sb.change("fix.py", "a", "b")
    sb.passed()
    project = {
        "timing": "per-deploy",
        "group": "ordinary",
        "roles": {"final": "fable"},
        "fix_batch": token,
    }
    final = {"n": 1, "scores": {"strongest": 10}, "commit": sb.head()}
    sb.judged(project=project, rounds=[final])
    assert sb.ship("merge").returncode != 0
    batch(sb, "deploy", code=3)
    first = {"n": 1, "scores": {"general": 10}, "commit": sb.head()}
    sb.judged(project=project, rounds=[first, dict(final, n=2)])
    assert sb.ship("merge").returncode == 0
    batch(sb, "deploy")


def test_deploy_verdict_must_match_whole_batch(sb):
    prepare(sb)
    assert sb.ship("merge", "--stay").returncode == 0
    sb.change("another.py", "a", "b")
    sb.state(pr=sb.pr(number=8))
    sb.passed()
    sb.judged(
        project={
            "timing": "per-deploy",
            "group": "ordinary",
            "roles": {"final": "fable"},
            "plan": "two",
        }
    )
    assert sb.ship("merge").returncode == 0
    out = batch(sb, "deploy", code=1)
    assert "#7, #8" in out and "app.py" in out and "another.py" in out
    token = out.split("Batch: ")[1].splitlines()[0]
    batch(sb, "plan", "one", code=1)
    batch(sb, "save", token, answer(sb), code=2)
    again = batch(sb, "deploy", code=1)
    assert "#7, #8" in again
    batch(sb, "save", token, answer(sb))
    batch(sb, "deploy")


def test_new_important_rule_before_merge(sb):
    prepare(sb)
    sb.git("config", "--local", "pipelinekit.roles", json.dumps({"paths": ["app.py"]}))
    done = sb.ship("merge")
    assert done.returncode != 0 and not sb.calls("pr merge")


def test_failed_final_cannot_merge_on_retry(sb):
    prepare(sb, critical=["app.py"])
    sb.judged(
        outcome="budget",
        project={
            "timing": "per-deploy",
            "group": "ordinary",
            "roles": {"final": "fable"},
        },
        rounds=[
            {"n": 1, "commit": sb.head(), "scores": {"general": 10}},
            {"n": 2, "commit": sb.head(), "scores": {"general": 10, "strongest": 9}},
        ],
    )
    for _ in range(2):
        assert sb.ship("merge", "--stay").returncode != 0
    assert not sb.calls("pr merge")


def test_merge_error_after_server_success(sb):
    prepare(sb)
    sb.state(
        merge_error="connection closed",
        after_ready_sequence=[{}, {}, {"state": "MERGED"}],
    )
    done = sb.ship("merge", "--stay", "--settle", "0")
    assert done.returncode == 0 and sb.calls("pr merge")
    assert "#7" in batch(sb, "deploy", code=1)


def test_inflight_step_counts_toward_limit(sb):
    import sqlite3

    prepare(sb, steps=1)
    assert sb.ship("merge", "--stay").returncode == 0
    with sqlite3.connect(sb.work / ".git/pipelinekit-final.sqlite") as db:
        db.execute("UPDATE steps SET status='merging', batch=NULL")
    sb.change("another.py", "a", "b")
    sb.state(pr=sb.pr(number=8))
    sb.passed()
    sb.judged(
        project={
            "timing": "per-deploy",
            "group": "ordinary",
            "roles": {"final": "fable"},
        }
    )
    assert sb.ship("merge", "--stay").returncode != 0
    assert len(sb.calls("pr merge")) == 1


@pytest.mark.parametrize("command", [("status",), ("merge", "--dry-run")])
def test_preflight_holds_critical_change_without_reserving(sb, command):
    prepare(sb, critical=["app.py"])
    done = sb.ship(*command)
    assert done.returncode != 0 and "final pass required" in done.stdout
    assert not sb.calls("pr merge")
    assert not (sb.work / ".git/pipelinekit-final.sqlite").exists()


def test_preflight_does_not_create_pending_step(sb):
    prepare(sb)
    assert sb.ship("merge", "--dry-run").returncode == 0
    assert not (sb.work / ".git/pipelinekit-final.sqlite").exists()


def test_moved_local_base_cannot_hide_critical_path(sb):
    prepare(sb, critical=["app.py"])
    sb.judged(
        base_ref="refs/heads/main",
        project={
            "timing": "per-deploy",
            "group": "ordinary",
            "roles": {"final": "fable"},
        },
    )
    sb.git("branch", "-f", "main", "HEAD")
    done = sb.ship("merge", "--stay")
    assert done.returncode != 0 and not sb.calls("pr merge")


def test_configured_project_cannot_follow_skip_advice(sb):
    prepare(sb)
    sb.judged(outcome="skip")
    done = sb.ship("merge", "--stay")
    assert done.returncode != 0 and "build loop" in done.stdout
    assert (
        "pipelinekit.roles`, run a build loop on the exact head"
        in (HERE / "ship/SKILL.md").read_text()
    )
