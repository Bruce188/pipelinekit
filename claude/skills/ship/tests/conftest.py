"""The fixtures of the ship.py tests."""

import pytest
from ship_fixtures import (
    Sandbox,
)


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    return Sandbox(tmp_path_factory.mktemp("template"))


@pytest.fixture
def sb(tmp_path, template):
    return Sandbox(tmp_path, template)


@pytest.fixture(autouse=True)
def nobodys_rules(monkeypatch):
    """No test reads the rules file of whoever runs the tests."""
    monkeypatch.setenv("CLAUDE_HOME", "/nonexistent/claude-home")
