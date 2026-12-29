"""A missing gitconfigguard.py must not let an unchecked command through."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "command",
    [
        "git config --get user.name",
        "git -c color.ui=auto status",
        "git --config-env color.ui=COLOR status",
        "git -C . status",
        "git my-alias",
    ],
)
def test_missing_helper_refuses_commands_that_need_it(tmp_path, command):
    for name in ("bash-guard.py", "guardcore.py", "shellrun.py", "shellwords.py"):
        shutil.copy(HOOKS / name, tmp_path)
    result = subprocess.run(
        [str(tmp_path / "bash-guard.py"), "git"],
        input=json.dumps({"tool_input": {"command": command}}),
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH="", PIPELINEKIT_LOG="0"),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 2
    assert not result.stdout
    assert "[internal.crash]" in result.stderr
    assert "Next: run /kit" in result.stderr
