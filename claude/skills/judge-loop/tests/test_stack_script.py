"""Stack commands in judge-loop messages."""

from loop_fixtures import STACK_SCRIPT, loop


def test_stack_script_without_home(monkeypatch):
    def unknown_user(uid):
        raise KeyError(uid)

    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setattr("pwd.getpwuid", unknown_user)
    assert loop.stack_script() == STACK_SCRIPT
