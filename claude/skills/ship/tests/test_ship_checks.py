"""The green base check of ship.py and the lines that switch a standard check off."""

import json
from pathlib import Path

import pytest
import ship_checks
from ship_fixtures import BRANCH, gates, last_line

CASES = json.loads((Path(__file__).parent / "switch_line_cases.json").read_text())


def run(conclusion="success", status="completed", sha="", rid=5):
    return {
        "databaseId": rid,
        "headSha": sha,
        "status": status,
        "conclusion": conclusion,
        "url": f"https://example.test/run/{rid}",
    }


def green(sb, *args):
    done = sb.ship("status", "--json", "--exit-zero", *args)
    return gates(done)["green"]


def main_tip(sb):
    return sb.git("rev-parse", "origin/main")


# ---------------------------------------------------------------- switch lines


@pytest.mark.parametrize(("line", "name"), CASES)
def test_switch_lines(line, name):
    assert ship_checks.switch_name(line) == name


def test_the_line_on_the_base_switches_the_green_base_off(sb):
    sb.workflow()
    sb.on_main("CLAUDE.md", "# Rules\n\n- Green base: off\n")
    sb.state(runs={"main": []})
    found = green(sb)
    assert found["state"] == "pass"
    assert found["detail"] == "off: CLAUDE.md:3 on main"


def test_the_line_in_the_project_folder_counts_too(sb):
    sb.workflow()
    sb.on_main(".claude/CLAUDE.md", "Green base: off\n")
    sb.state(runs={"main": []})
    assert green(sb)["detail"] == "off: .claude/CLAUDE.md:1 on main"


def test_the_line_only_in_the_checkout_or_on_the_branch_does_not_count(sb):
    sb.workflow()
    (sb.work / "CLAUDE.md").write_text("Green base: off\n")
    sb.state(runs={"main": []})
    assert green(sb)["state"] == "fail"
    sb.git("add", "CLAUDE.md")
    sb.git("commit", "-q", "-m", "docs: off")
    sb.git("push", "-q", "origin", BRANCH)
    sb.state(runs={"main": []})
    assert green(sb)["state"] == "fail"


def test_the_line_in_the_user_file_does_not_count(sb):
    sb.workflow()
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir(parents=True)
    (home / "CLAUDE.md").write_text("Green base: off\n")
    sb.state(runs={"main": []})
    assert green(sb)["state"] == "fail"


# ---------------------------------------------------------------- green base


def test_no_workflow_passes(sb):
    found = green(sb)
    assert found["state"] == "pass"
    assert found["detail"] == "no CI workflow"


def test_a_branch_that_deletes_its_workflow_still_needs_a_green_base(sb):
    sb.on_main(".github/workflows/ci.yml", "on: [push, pull_request]\n")
    sb.git("rm", "-q", ".github/workflows/ci.yml")
    sb.git("commit", "-q", "-m", "ci: drop the workflow")
    sb.git("push", "-q", "origin", BRANCH)
    sb.state(runs={"main": []})
    found = green(sb)
    assert found["state"] == "fail", found
    assert "gh workflow run ci.yml --ref main" in found["detail"]


def test_a_green_base_passes(sb):
    sb.workflow()
    found = green(sb)
    assert found["state"] == "pass", found
    assert main_tip(sb)[:7] in found["detail"]


def test_merge_refuses_a_base_tip_without_a_run(sb):
    sb.workflow()
    sb.passed()
    sb.state(runs={"main": []})
    done = sb.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode == 1, done.stdout + done.stderr
    assert last_line(done).startswith("Not merged: green: no CI run on")
    assert "gh workflow run ci.yml --ref main" in last_line(done)
    assert sb.calls("pr merge") == [] and sb.calls("pr ready") == []


def test_merge_refuses_a_failed_base_run_with_the_log_command(sb):
    sb.workflow()
    sb.passed()
    sb.state(runs={"main": [run("failure", sha=main_tip(sb), rid=31)]})
    done = sb.ship("merge", "--grace", "0", "--timeout", "1")
    assert done.returncode == 1
    assert last_line(done).startswith("Not merged: green: CI on main at")
    assert "failure" in last_line(done)
    assert "gh run view 31 --log-failed" in done.stdout
    assert "gh workflow run ci.yml --ref main" in last_line(done)


def test_a_running_base_is_pending(sb):
    sb.workflow()
    sb.passed()
    sb.state(runs={"main": [run(None, "in_progress", sha=main_tip(sb))]})
    found = green(sb)
    assert found["state"] == "pending"
    assert found["detail"] == "CI still running on main"
    done = sb.ship("merge", "--dry-run")
    assert done.returncode == 1
    assert last_line(done).startswith("Not merged: green: CI still running on main")


def test_a_run_on_an_older_base_commit_counts_as_none(sb):
    sb.workflow()
    old = main_tip(sb)
    sb.on_main("notes.txt", "x\n")
    sb.state(runs={"main": [run(sha=old)]})
    found = green(sb)
    assert found["state"] == "fail"
    assert found["detail"].startswith(f"no CI run on {main_tip(sb)[:7]} of main")


def test_merge_refuses_a_head_without_a_run_after_the_wait(sb):
    sb.workflow()
    sb.passed()
    sb.state(runs={BRANCH: []})
    done = sb.ship("merge", "--grace", "0", "--timeout", "5")
    assert done.returncode == 1, done.stdout + done.stderr
    assert last_line(done).startswith("Not merged: green: no CI run on")
    assert f"gh workflow run ci.yml --ref {BRANCH}" in last_line(done)
    assert sb.calls("pr merge") == []


def test_a_workflow_without_dispatch_says_to_add_it(sb):
    sb.workflow("on:\n  pull_request:\n")
    sb.state(runs={"main": []})
    found = green(sb)
    assert "add workflow_dispatch to ci.yml first" in found["detail"]
    sb.workflow("on:\n  pull_request:\n  workflow_dispatch:\n")
    assert "workflow_dispatch" not in green(sb)["detail"]


def test_another_workflow_file_is_used_without_ci_yml(sb):
    folder = sb.work / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "a-docs.yml").write_text("on: push\n")
    (folder / "tests.yaml").write_text("on: [pull_request, workflow_dispatch]\n")
    sb.state(runs={"main": []})
    assert "gh workflow run tests.yaml --ref main" in green(sb)["detail"]


def test_record_refuses_a_pass_while_the_base_is_red(sb):
    sb.workflow()
    sb.state(runs={"main": [run("failure", sha=main_tip(sb))]})
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 1
    assert "not recorded: CI on main at" in done.stderr
    assert not (sb.work / "docs" / "uat").exists()
    done = sb.ship("record", "--result", "fail", "--open", "F1")
    assert done.returncode == 0, done.stderr


def test_the_green_command(sb):
    sb.workflow()
    done = sb.ship("green")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.startswith("green: ok: ")
    sb.state(runs={"main": []})
    done = sb.ship("green", "--base", "main")
    assert done.returncode == 1
    assert done.stdout.startswith("green: FAIL: no CI run on")
    assert "gh workflow run ci.yml --ref main" in done.stdout
    sb.state(run_error="HTTP 502")
    done = sb.ship("green")
    assert done.returncode == 2
    assert "HTTP 502" in done.stdout


def test_the_green_command_checks_the_head_too(sb):
    sb.workflow()
    sb.state(runs={BRANCH: []})
    done = sb.ship("green")
    assert done.returncode == 1
    assert f"gh workflow run ci.yml --ref {BRANCH}" in done.stdout


def test_the_green_command_without_a_remote_passes_before_gh(sb):
    sb.workflow()
    sb.git("remote", "remove", "origin")
    done = sb.ship("green", "--base", "main", FAKE_GH=str(sb.tmp / "no-gh"))
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout == "green: ok: not checked: no remote origin, so no CI to ask\n"
    assert sb.all_calls() == []


def test_the_green_command_without_a_workflow_passes_before_gh(sb):
    broken = str(sb.tmp / "no-gh")
    for args in (("--base", "main"), ()):
        done = sb.ship("green", *args, FAKE_GH=broken)
        assert done.returncode == 0, done.stdout + done.stderr
        assert done.stdout == "green: ok: no CI workflow\n"
    sb.on_main(".github/workflows/ci.yml", "on: [push, pull_request]\n")
    done = sb.ship("green", "--base", "main", FAKE_GH=broken)
    assert done.returncode == 2, done.stdout + done.stderr
