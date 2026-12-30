"""The repair command at the end of the report.

The install comes from conftest.py.
"""

import json
import shlex
import shutil
import subprocess
import sys

import pytest
from check_fixtures import KIT, REPO, check, check_py, git_config


def test_hooks_path_repair_restores_the_kit_hooks(kit):
    git_config(kit, "--global", "core.hooksPath", "/elsewhere")
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    repair = out.rstrip().splitlines()[-2]
    assert repair.startswith("Repair: ")
    command = repair.removeprefix("Repair: ")
    args = shlex.split(command)
    assert args == [
        "git",
        "config",
        "--global",
        "core.hooksPath",
        f"{kit['home']}/git-hooks",
    ]
    _, report = check(kit, "--quick", "--json")
    assert json.loads(report)["repair"] == command
    subprocess.run(args, check=True, env=kit["env"], cwd=kit["root"])
    rc, out = check(kit, "--quick", "--verbose")
    assert rc == 0 and "[pass] git: global core.hooksPath set" in out, out


def test_hooks_path_repair_keeps_the_installer_for_other_problems(kit):
    git_config(kit, "--global", "core.hooksPath", "/elsewhere")
    (kit["home"] / "hooks" / "bash-guard.py").unlink()
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    hooks = shlex.quote(str(kit["home"] / "git-hooks"))
    script = shlex.quote(str(REPO / "scripts/install.sh"))
    assert out.rstrip().splitlines()[-2] == (
        f"Repair: git config --global core.hooksPath {hooks}"
        f" && bash {script} --git-hooks --no-serena"
    )


@pytest.mark.parametrize("enabled", [True, False])
def test_install_leaves_another_hooks_folder_and_remembers_the_choice(kit, enabled):
    manifest = kit["home"] / "pipelinekit" / "manifest.json"
    if not enabled:
        manifest.unlink()  # No previous install here recorded the kit's hooks.
    git_config(kit, "--global", "core.hooksPath", "/elsewhere")
    p = subprocess.run(
        ["bash", str(REPO / "scripts/install.sh"), "--git-hooks", "--no-serena"],
        capture_output=True,
        text=True,
        env=kit["env"],
        cwd=kit["root"],
    )
    rc, out = check(kit, "--quick")
    if enabled:
        assert rc == 1 and "[fail] git:" in out and "is now /elsewhere" in out, out
        assert (
            json.loads(manifest.read_text())["hooks_path"] == f"{kit['home']}/git-hooks"
        )
        assert p.returncode == 1, p.stdout + p.stderr
    else:
        assert rc == 0 and "[info] global core.hooksPath is /elsewhere" in out, out
        assert p.returncode == 0, p.stdout + p.stderr


def test_without_installer_options_the_repair_command_names_the_choices(kit, tmp_path):
    # An install that lost installer_options.py cannot read the choices, so
    # the repair command says which to give instead of leaving them out.
    alone = tmp_path / "kit"
    ignore = shutil.ignore_patterns("installer_options.py", "tests", "__pycache__")
    shutil.copytree(KIT, alone, ignore=ignore)
    (kit["home"] / "hooks" / "bash-guard.py").unlink()
    p = subprocess.run(
        [sys.executable, str(alone / "check.py"), "--quick"],
        capture_output=True,
        text=True,
        env=kit["env"],
        cwd=kit["root"],
    )
    assert p.stdout.rstrip().endswith(
        f"Repair: bash {REPO}/scripts/install.sh, with --git-hooks or "
        "--no-git-hooks and, if serena was left out, --no-serena, as at install time"
        f"\nNext: {check_py.NEXT_REPAIR}"
    ), p.stdout


@pytest.mark.parametrize("name", ["shellwords.py", "shellrun.py", "gitconfigguard.py"])
def test_missing_hook_helper_points_to_repair(kit, name):
    (kit["home"] / "hooks" / name).unlink()
    rc, out = check(kit, "--quick")
    assert rc != 0
    lines = out.splitlines()
    i = next(
        i for i, line in enumerate(lines) if f"hook helper missing: {name}" in line
    )
    assert (
        lines[i + 1].strip() == "fix: run the repair command at the end of the report"
    )
