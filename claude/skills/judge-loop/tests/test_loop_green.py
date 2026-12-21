"""The last build round asks ship.py whether CI is green before it is done."""

from __future__ import annotations

import os
import subprocess
import sys

from loop_fixtures import loop, plan_stage, play, scored

RED = (
    "no CI run on abc1234 of main: run CI again with gh workflow run ci.yml --ref main"
)


def calls_to(sb, answer):
    seen = []

    def fake(base):
        seen.append(base)
        return answer

    sb.mp.setattr(loop.loop_green, "ci_green", fake)
    return seen


def test_a_red_last_round_is_refused_and_nothing_is_saved(sb):
    sb.start_build()
    seen = calls_to(sb, RED)
    assert sb.run("brief").code == 0
    assert sb.save("general", 10).code == 0
    before = (sb.loopdir() / "state.json").read_text()
    run = sb.run("round")
    assert run.code == 2, run
    assert run.last.startswith("Refused: CI is not green: no CI run on abc1234")
    assert run.last.endswith(
        "Next: gh workflow run ci.yml --ref main, then loop.py round."
    )
    assert seen == [sb.state()["base"]]
    assert (sb.loopdir() / "state.json").read_text() == before
    calls_to(sb, "")
    run = sb.run("round")
    assert run.code == 0, run
    assert sb.state()["outcome"] == "done"


def test_a_last_round_that_ends_on_the_budget_asks_too(sb):
    seen = calls_to(sb, RED)
    run = play(sb, "build", 1, [9])
    assert run.code == 2, run
    assert run.last.startswith("Refused: CI is not green: no CI run on abc1234")
    assert seen == [sb.state()["base"]]
    assert sb.state()["rounds"] == []
    calls_to(sb, "")
    run = sb.run("round")
    assert run.code == 0, run
    assert sb.state()["outcome"] == "budget"


def test_a_round_that_is_not_the_last_does_not_ask(sb):
    sb.start_build()
    seen = calls_to(sb, RED)
    assert sb.judge({"general": scored(9)}).code == 1
    assert seen == []


def test_a_plan_loop_does_not_ask(sb):
    seen = calls_to(sb, RED)
    assert plan_stage(sb).code == 0
    assert seen == []


def fake_ship(tmp_path, monkeypatch, code, out):
    skills = tmp_path / "skills"
    (skills / "judge-loop").mkdir(parents=True)
    monkeypatch.setattr(loop.loop_state, "skill_dir", lambda: skills / "judge-loop")
    if code is None:
        return
    (skills / "ship").mkdir()
    (skills / "ship" / "ship.py").write_text(
        f"import sys\nprint({out!r})\nprint(sys.argv[1:])\nsys.exit({code})\n"
    )


def test_ci_green_passes_on_exit_zero(tmp_path, monkeypatch):
    fake_ship(tmp_path, monkeypatch, 0, "green: ok: CI passed on main at abc1234")
    assert loop.loop_green.ci_green("main") == ""


def test_ci_green_gives_the_green_line_on_a_failure(tmp_path, monkeypatch):
    fake_ship(tmp_path, monkeypatch, 1, "green: FAIL: " + RED)
    reason = loop.loop_green.ci_green("main")
    assert reason == "FAIL: " + RED
    assert loop.loop_green.next_step(reason) == "gh workflow run ci.yml --ref main"


def test_ci_green_without_ship_py(tmp_path, monkeypatch):
    fake_ship(tmp_path, monkeypatch, None, "")
    assert loop.loop_green.ci_green("main") == (
        "ship.py is missing: install the kit again"
    )


def test_the_ship_py_beside_the_skill_runs(tmp_path):
    ship = loop.loop_green.ship_py()
    assert ship.is_file()
    env = {k: v for k, v in os.environ.items() if k != "PIPELINEKIT_LOG"}
    done = subprocess.run(
        [sys.executable, str(ship), "green", "--help"],
        capture_output=True, text=True, env=env, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
