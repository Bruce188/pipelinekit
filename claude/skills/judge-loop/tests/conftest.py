"""The sb fixture of the loop.py tests."""

from __future__ import annotations

import pytest
from loop_fixtures import Sandbox, build_template


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    return build_template(tmp_path_factory.mktemp("template"))


@pytest.fixture
def sb(tmp_path, monkeypatch, capsys, template, request):
    """OLD_LOOP = True in a test file: its loops are of schema 1."""
    sandbox = Sandbox(tmp_path, monkeypatch, capsys, template)
    sandbox.old_loop = getattr(request.module, "OLD_LOOP", False)
    return sandbox


@pytest.fixture(params=[True, False], ids=["old", "new"])
def both(sb, request):
    """The test once in a loop of schema 1 and once in a new one, whose items are
    about correctness: a round that leaves only others would end it."""
    sb.old_loop = request.param
    sb.about = "correctness"
