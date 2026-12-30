"""Keep the hook tests away from the real event log."""

import atexit
import os
import runpy
import shutil
import tempfile
from pathlib import Path

import pytest

_STATE = tempfile.mkdtemp(prefix="pkit-state-")
atexit.register(shutil.rmtree, _STATE, ignore_errors=True)
os.environ["PIPELINEKIT_STATE_DIR"] = _STATE
os.environ.update(
    GIT_CONFIG_GLOBAL=os.devnull,
    GIT_CONFIG_NOSYSTEM="1",
    GH_CONFIG_DIR=os.path.join(_STATE, "gh"),
)
os.mkdir(os.environ["GH_CONFIG_DIR"])
os.environ.pop("PIPELINEKIT_LOG", None)


@pytest.fixture
def gitleaks():
    """For a test that needs the real gitleaks. CI installs it: there, a test
    that cannot show a secret is found fails instead of being skipped."""
    if not shutil.which("gitleaks"):
        (pytest.fail if os.environ.get("CI") else pytest.skip)("needs gitleaks 8")


@pytest.fixture(scope="session")
def guard_verdict():
    """Run large command tables without starting another Python per row."""
    guard = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bash-guard.py"))

    def verdict(cmd, cwd, groups=None):
        try:
            guard["guard"](cmd, str(cwd), groups or guard["ALL_GROUPS"] - {"wait"})
        except guard["Block"] as exc:
            assert exc.step
            return "block " + exc.rule
        return "allow"

    return verdict
