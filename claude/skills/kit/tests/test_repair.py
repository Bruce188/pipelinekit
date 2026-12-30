"""The repair command at the end of the report, from an install that lost a module.

The install comes from conftest.py.
"""

import shutil
import subprocess
import sys

import pytest
from check_fixtures import KIT, REPO, check, check_py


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


@pytest.mark.parametrize(
    "name", ["shellwords.py", "guardcore.py", "shellrun.py", "gitconfigguard.py"]
)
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
