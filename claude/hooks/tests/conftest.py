"""Keep the hook tests away from the real event log."""

import atexit
import os
import shutil
import tempfile

import pytest

_STATE = tempfile.mkdtemp(prefix="pkit-state-")
atexit.register(shutil.rmtree, _STATE, ignore_errors=True)
os.environ["PIPELINEKIT_STATE_DIR"] = _STATE
os.environ.pop("PIPELINEKIT_LOG", None)


@pytest.fixture
def gitleaks():
    """For a test that needs the real gitleaks. CI installs it: there, a test
    that cannot show a secret is found fails instead of being skipped."""
    if not shutil.which("gitleaks"):
        (pytest.fail if os.environ.get("CI") else pytest.skip)("needs gitleaks 8")
