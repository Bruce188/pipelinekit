"""Project choices through the installed command and real loop."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]


def configure(*args, code=0):
    p = subprocess.run(
        [sys.executable, str(HERE / "loop_project.py"), *args],
        capture_output=True,
        text=True,
    )
    assert p.returncode == code, p.stderr
    return p.stdout + p.stderr


def record(sb):
    return json.loads((sb.loopdir() / "rounds.jsonl").read_text().splitlines()[-1])


def test_lock(sb):
    assert "#440" in configure("--preset", "astra-full", code=2)
    assert "#440" in configure("--important", "--final", "astra", code=2)


def test_roles(sb):
    sb.fake_codex()
    configure("--preset", "astra")
    configure("--fixer", "astra")
    sb.start_build()
    assert sb.judge({"general": 10, "codex": 10}).code == 0
    assert "gpt-6.3-astra" in sb.briefs[0]
    assert "max" in sb.briefs[0]
    r = record(sb)
    assert r["roles"] == dict(
        planner="astra",
        builder="astra",
        fixer="astra",
        judges=["astra", "opus"],
        final="fable",
    )
    assert r["models"]["general"]["model"] == "opus"
    assert json.loads(sb.stored("codex", ext="meta").read_text())["model"] == "astra"


def test_fallback(sb):
    configure("--preset", "astra", "--fixer", "astra")
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    r = record(sb)
    assert r["preset"] == "claude" and "Codex" in r["fallback"]
    assert r["roles"]["fixer"] == "opus"


@pytest.mark.parametrize(
    "rule,value", [("paths", "app.*"), ("labels", "money"), ("types", "bug")]
)
def test_important(sb, rule, value):
    sb.fake_codex()
    configure("--important", "--preset", "claude", "--" + rule, value)
    sb.fake_gh(
        json.dumps(
            {
                "labels": [{"name": "money"}],
                "closingIssuesReferences": [{"number": 7}],
                "type": {"name": "Bug"},
            }
        )
    )
    sb.start_build("--base", "main")
    assert sb.judge({"general": 10}).code == 1
    assert record(sb)["preset"] == "claude"
    assert rule in record(sb)["reason"]
    assert sb.judge({"general": 10, "strongest": 10}).code == 0


def test_kit(sb):
    configure("--preset", "claude", "--paths", "cash/")
    p = subprocess.run(
        [sys.executable, str(HERE.parent / "kit/check.py"), "--quick", "--exit-zero"],
        capture_output=True,
        text=True,
    )
    assert "ordinary: claude" in p.stdout and "important:" in p.stdout
    assert "cash/" in p.stdout and "fixer=opus" in p.stdout


def test_limit_during_run(sb):
    sb.fake_codex()
    configure("--preset", "astra")
    sb.start_build()
    sb.run("brief")
    run = sb.run("brief", "--codex-limited")
    assert run.code == 0 and "Start: codex" not in run.out
    assert sb.save("codex", 10).code == 0
    assert sb.save("general", 10).code == 0
    assert sb.run("round").code == 0
    assert record(sb)["models"]["codex"]["model"] == "opus"
    assert "limit" in record(sb)["fallback"]


def test_before_build(sb):
    sb.fake_codex()
    configure("--preset", "astra", "--paths", "cash/")
    configure("--important", "--preset", "claude")
    assert "builder=opus" in configure("--select", "cash/order.py").splitlines()[0]
    assert "builder=astra" in configure("--select", "app.py").splitlines()[0]
    assert "references/project.md" in (HERE / "SKILL.md").read_text()


def test_recorded_limit(sb):
    sb.fake_codex()
    configure("--preset", "astra")
    home = sb.claude_home
    (home / "state").mkdir(parents=True, exist_ok=True)
    (home / "state/astra-limit.json").write_text('{"until": 9999999999}')
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    assert "limit" in record(sb)["fallback"]


def test_new_important_path_needs_new_selection(sb):
    configure("--preset", "claude", "--paths", "cash/")
    sb.start_build()
    sb.change("cash/order.py")
    run = sb.run("brief")
    assert run.code == 2 and "important" in run.out


def test_default_with_codex(sb):
    sb.fake_codex()
    assert "ordinary: astra" in configure()
    sb.start_build()
    assert sb.judge({"general": 10, "codex": 10}).code == 0
    assert record(sb)["preset"] == "astra"


def test_planned_important_paths(sb):
    sb.fake_codex()
    configure("--preset", "astra", "--paths", "cash/")
    configure("--important", "--preset", "claude")
    sb.start_plan("p1", "--select", "cash/order.py")
    assert sb.state("plan", "p1")["project"]["group"] == "important"
    assert "codex" not in sb.state("plan", "p1")["panel"]
