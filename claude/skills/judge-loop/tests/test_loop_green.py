"""The last build round asks ship.py whether CI is green before it is done."""

from __future__ import annotations

import os
import subprocess
import sys

from loop_fixtures import loop, plan_stage, play, scored

# These loops go on by the rules of schema 1; test_loop_serious.py has the new ones.
OLD_LOOP = True

RED = (
    "no CI run on abc1234 of main: run CI again with gh workflow run ci.yml --ref main"
)


def calls_to(sb, answer):
    seen = []

    def fake(base):
        seen.append(base)
        return answer if isinstance(answer, tuple) else (1 if answer else 0, answer)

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
    assert loop.loop_green.ci_green("main") == (0, "")


def test_ci_green_gives_the_green_line_on_a_failure(tmp_path, monkeypatch):
    fake_ship(tmp_path, monkeypatch, 1, "green: FAIL: " + RED)
    code, reason = loop.loop_green.ci_green("main")
    assert (code, reason) == (1, RED)
    assert loop.loop_green.next_step(reason) == "gh workflow run ci.yml --ref main"


def test_ci_green_without_ship_py(tmp_path, monkeypatch):
    fake_ship(tmp_path, monkeypatch, None, "")
    assert loop.loop_green.ci_green("main") == (
        2,
        "ship.py is missing: install the kit again",
    )


def test_gh_that_cannot_answer_is_not_called_red(tmp_path, monkeypatch):
    fake_ship(tmp_path, monkeypatch, 2, "green: FAIL: gh run list: HTTP 502")
    refused = loop.loop_green.refusal("main")
    assert refused.startswith(
        "Refused: CI could not be checked: gh run list: HTTP 502."
    )
    assert "FAIL" not in refused and "keeps CI red" not in refused
    assert "gh auth status" in refused
    assert "commit `Green base: off` to CLAUDE.md on main" in refused


def test_a_round_refused_because_gh_cannot_answer(sb):
    sb.start_build()
    calls_to(sb, (2, "gh run list: HTTP 502"))
    assert sb.run("brief").code == 0
    assert sb.save("general", 10).code == 0
    run = sb.run("round")
    assert run.code == 2, run
    assert run.last.startswith("Refused: CI could not be checked: gh run list")
    assert "Green base: off" in run.last


def test_the_ship_py_beside_the_skill_runs(tmp_path):
    ship = loop.loop_green.ship_py()
    assert ship.is_file()
    env = {k: v for k, v in os.environ.items() if k != "PIPELINEKIT_LOG"}
    done = subprocess.run(
        [sys.executable, str(ship), "green", "--help"],
        capture_output=True, text=True, env=env, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr


def test_ship_py_green_passes_in_a_repository_without_a_remote(tmp_path, monkeypatch):
    work = tmp_path / "work"
    env = {
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": str(tmp_path / "bin") + os.pathsep + os.environ["PATH"],
    }  # fmt: skip
    (tmp_path / "bin").mkdir()
    gh = tmp_path / "bin" / "gh"
    gh.write_text("#!/bin/sh\necho 'gh: not logged in' >&2\nexit 4\n")
    gh.chmod(0o755)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PIPELINEKIT_LOG", raising=False)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / ".github" / "workflows").mkdir(parents=True)
    (work / ".github" / "workflows" / "ci.yml").write_text("on: [pull_request]\n")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-qm", "ci: x"], check=True)
    subprocess.run(["git", "-C", str(work), "checkout", "-qb", "feat/1-x"], check=True)
    monkeypatch.chdir(work)
    assert loop.loop_green.ci_green("main") == (0, "")
