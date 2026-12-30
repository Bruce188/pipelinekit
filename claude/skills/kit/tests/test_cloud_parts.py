"""What /kit says in a cloud session: which parts of the kit are active there,
which are not, and what holds the rules instead."""

import json
import subprocess
import sys

import pytest
from check_fixtures import KIT, check, git_config, state

TITLE = "Parts of the kit in this cloud session"
CLOUD = {"CLAUDE_CODE_REMOTE": "true", "CLAUDE_CODE_SESSION_ID": "s-1"}


def start_session(kit, session="s-1", cloud=True, source="startup"):
    env = dict(kit["env"], **(CLOUD if cloud else {}))
    p = subprocess.run(
        [sys.executable, str(kit["home"] / "hooks" / "session-check.py")],
        input=json.dumps({"session_id": session, "source": source}),
        capture_output=True,
        text=True,
        env=env,
        cwd=kit["root"],
    )
    assert p.returncode == 0, p.stderr


def part(out):
    """The lines of the section, without the ones of the sections after it."""
    assert TITLE in out, out
    lines = out.split(TITLE, 1)[1].splitlines()[1:]
    end = next((i for i, ln in enumerate(lines) if not ln.startswith(" ")), len(lines))
    return "\n".join(lines[:end])


@pytest.fixture
def repo(kit, tmp_path):
    """A checkout with a remote whose default branch is main."""
    env = dict(kit["env"], GIT_CONFIG_GLOBAL="/dev/null")
    for key in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{key}_NAME"], env[f"GIT_{key}_EMAIL"] = "t", "t@example.com"

    def git(*args, cwd):
        subprocess.run(["git", *args], cwd=cwd, check=True, env=env)

    git("init", "-q", "-b", "main", "origin", cwd=tmp_path)
    git("commit", "-q", "--allow-empty", "-m", "chore: x", cwd=tmp_path / "origin")
    git("clone", "-q", str(tmp_path / "origin"), "work", cwd=tmp_path)
    return tmp_path / "work"


def gh(tmp_path, answer, code=0):
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "gh").write_text(
        '#!/bin/sh\n[ "$2" = "repos/{owner}/{repo}/branches/main" ] || exit 9\n'
        f"printf '%s' '{answer}'\nexit {code}\n"
    )
    (folder / "gh").chmod(0o755)
    return {"PATH": f"{folder}:/usr/local/bin:/usr/bin:/bin"}


def test_only_a_cloud_session_gets_the_part(kit):
    assert TITLE not in check(kit, "--quick")[1]
    assert TITLE in check(kit, "--quick", env=CLOUD)[1]


def test_a_project_that_stays_local_gets_no_advice_to_move(kit, repo):
    (repo / "CLAUDE.md").write_text("# Project\n\nCloud: off\n")
    code, out = check(kit, "--no-remote", cwd=repo)
    assert code == 0, out
    assert TITLE not in out
    for advice in ("claude project", "cloud session", "setup script", "move "):
        assert advice not in out.lower(), out


def test_hooks_that_ran_in_this_session_are_active(kit):
    start_session(kit)
    text = part(check(kit, "--quick", env=CLOUD)[1])
    assert "[pass] settings hooks: active" in text


@pytest.mark.parametrize("source", ["resume", "clear", "compact"])
def test_every_start_of_a_session_counts(kit, source):
    start_session(kit, source=source)
    text = part(check(kit, "--quick", env=CLOUD)[1])
    assert "[pass] settings hooks: active" in text


def test_hooks_that_did_not_run_are_not_active_and_the_git_hooks_hold(kit):
    start_session(kit, "another-session")
    code, out = check(kit, "--quick", env=CLOUD)
    text = part(out)
    assert "[warn] settings hooks: not active" in text
    assert "[pass] git hooks: active" in text
    assert "Instead: the git hooks" in text
    assert code == 0  # a warning: nothing is broken


def test_without_a_session_id_nothing_is_claimed(kit):
    text = part(check(kit, "--quick", env=dict(CLOUD, CLAUDE_CODE_SESSION_ID=""))[1])
    assert "[info] settings hooks: not known" in text


def test_a_switched_off_session_check_proves_nothing(kit):
    env = dict(CLOUD, PIPELINEKIT_SESSION_CHECK="0")
    text = part(check(kit, "--quick", env=env)[1])
    assert "[info] settings hooks: not known" in text


def test_git_hooks_that_are_off_leave_ci_and_branch_protection(kit, repo):
    git_config(kit, "--global", "--unset", "core.hooksPath")
    text = part(check(kit, "--quick", env=CLOUD, cwd=repo)[1])
    assert "[warn] git hooks: not active" in text
    assert "Instead: only CI and branch protection" in text


def test_a_repository_with_its_own_hooks_path_has_no_kit_git_hooks(kit, repo):
    subprocess.run(["git", "config", "core.hooksPath", ".husky"], cwd=repo, check=True)
    text = part(check(kit, "--quick", env=CLOUD, cwd=repo)[1])
    assert "[warn] git hooks: not active" in text


def test_a_report_the_skill_started_proves_that_skills_load(kit):
    skill = part(check(kit, "--quick", "--from-skill", env=CLOUD)[1])
    assert "[pass] skills: active" in skill
    shell = part(check(kit, "--quick", env=CLOUD)[1])
    assert "[info] skills: not known" in shell


def test_agents_and_rules_are_left_to_the_session_that_sees_them(kit):
    text = part(check(kit, "--quick", env=CLOUD)[1])
    assert "[info] agents: not known from here" in text
    assert "kit-judge" in text
    assert "--agents fallback" in text
    assert "[info] CLAUDE.md: not known from here" in text


@pytest.mark.parametrize(
    ("answer", "code", "line"),
    [
        ('{"protected": true}', 0, "[pass] branch protection: GitHub protects main"),
        ('{"protected": false}', 0, "[warn] branch protection: main has none"),
        ("{}", 0, "[info] branch protection: not known"),
        ("", 1, "[info] branch protection: not known"),
    ],
)
def test_branch_protection_is_read_from_github(kit, repo, tmp_path, answer, code, line):
    env = dict(CLOUD, **gh(tmp_path, answer, code))
    out = check(kit, "--no-remote", env=env, cwd=repo)[1]
    assert line in part(out)


def test_ci_is_a_workflow_file_in_the_checkout(kit, repo):
    assert "[warn] CI: no workflow" in part(
        check(kit, "--quick", env=CLOUD, cwd=repo)[1]
    )
    flows = repo / ".github" / "workflows"
    flows.mkdir(parents=True)
    (flows / "ci.yml").write_text("name: CI\n")
    assert "[pass] CI: 1 workflow file" in part(
        check(kit, "--quick", env=CLOUD, cwd=repo)[1]
    )


def test_the_sign_of_a_session_is_kept_only_in_the_cloud(kit):
    start_session(kit, cloud=False)
    assert not (state(kit) / "cloud-sessions").exists()
    start_session(kit, "../../evil")
    assert not (state(kit) / "cloud-sessions").exists()
    start_session(kit)
    assert [p.name for p in (state(kit) / "cloud-sessions").iterdir()] == ["s-1"]


def test_the_skill_says_who_started_the_report_and_how_to_answer(kit):
    text = (KIT / "SKILL.md").read_text(encoding="utf-8")
    assert '!`python3 "${CLAUDE_SKILL_DIR}/check.py" --exit-zero --from-skill`' in text
    assert TITLE in text
    assert "your own list of agents" in text


@pytest.mark.parametrize(
    "name", sorted(p.name for p in (KIT.parents[1] / "git-hooks").iterdir())
)
@pytest.mark.parametrize("problem", ["missing", "not executable", "other path"])
def test_git_needs_every_installed_hook(kit, repo, name, problem):
    hook = kit["home"] / "git-hooks" / name
    if problem == "missing":
        hook.unlink()
    elif problem == "not executable":
        hook.chmod(0o644)
    else:
        git_config(kit, "core.hooksPath", ".other", cwd=repo)
    text = part(check(kit, "--quick", env=CLOUD, cwd=repo)[1])
    line = next(line for line in text.splitlines() if "git hooks:" in line)
    assert "[warn] git hooks: not active" in line
    assert ("core.hooksPath" if problem == "other path" else name) in line
    assert "Instead: the git hooks" not in text


def test_a_marker_link_is_neither_written_nor_counted(kit, tmp_path):
    folder = state(kit) / "cloud-sessions"
    folder.mkdir(parents=True)
    notes = tmp_path / "notes"
    notes.write_text("mine")
    (folder / "s-1").symlink_to(notes)
    start_session(kit)
    assert notes.read_text() == "mine"
    assert "session-start hook ran" not in part(check(kit, "--quick", env=CLOUD)[1])


def test_session_start_does_not_prove_permission_enforcement(kit):
    start_session(kit)
    assert "permission rules: not known" in part(check(kit, "--quick", env=CLOUD)[1])
    settings = kit["home"] / "settings.json"
    data = json.loads(settings.read_text())
    del data["permissions"]
    settings.write_text(json.dumps(data))
    text = part(check(kit, "--quick", env=CLOUD)[1])
    assert "permission rules: active" not in text
    assert "permission rules: not active" in text
