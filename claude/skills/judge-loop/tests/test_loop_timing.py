import pytest
from loop_fixtures import result
from test_loop_project import configure, record


def test_timing(sb):
    out = configure("--timing", "per-deploy")
    assert "per-deploy" in out and "per-step" in out
    sb.start_build()
    configure("--timing", "per-step")
    assert sb.judge({"general": 10}).code == 0
    assert record(sb)["final_status"] == "waiting"
    assert record(sb)["timing"] == "per-deploy"


@pytest.mark.parametrize(
    "risk,critical", [("L", "app.py"), ("M", "other"), ("H", "other")]
)
def test_immediate(sb, risk, critical):
    configure("--timing", "per-deploy", "--critical", critical)
    sb.start_build()
    assert sb.judge({"general": result(risk=risk)}).code == 1
    assert "strongest" in sb.state()["panel"]
    assert sb.judge({"general": 10, "strongest": 10}).code == 0
    assert record(sb)["final_status"] == "reviewed"


def test_explicit_step(sb):
    configure("--timing", "per-deploy")
    configure("--timing", "per-step")
    sb.start_build()
    assert sb.judge({"general": 10}).code == 1


def test_per_plan(sb):
    assert "live" in configure("--timing", "per-plan", code=2)
    configure("--timing", "per-plan", "--no-live-deploys")
    sb.start_build("--plan-id", "one")
    assert sb.judge({"general": 10}).code == 0
    assert record(sb)["plan"] == "one"


def test_display_distinguishes_conditional_final_from_every_step(sb):
    shown = configure("--preset", "claude")
    assert "conditional" in shown.splitlines()[0]
    assert "conditional" not in shown.splitlines()[1]
    sb.start_build()
    assert sb.judge({"general": 10}).code == 0
    assert "conditional" not in configure("--timing", "per-step")
