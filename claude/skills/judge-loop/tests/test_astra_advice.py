"""Follow the recovery instructions printed after an Astra run."""

import os

import pytest
from test_astra import box, build, git, run  # noqa: F401

ordinary = pytest.mark.skipif(os.geteuid() == 0, reason="requires ordinary permissions")
nested = 'import subprocess\nsubprocess.run(["git", "init", "-q", "{}"], check=True)\n'


def test_nested_settings(box):  # noqa: F811
    script = nested.format(".claude/x") + 'write(".claude/x/work.py", "work")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "move" in out and "remove" not in out, out


@ordinary
@pytest.mark.parametrize("folder", [True, False])
def test_closed_settings(box, folder):  # noqa: F811
    path = ".claude/shut" if folder else ".claude/settings.json"
    script = f'write("{path + ("/work" if folder else "")}", "work")\n'
    try:
        code, out = build(box, FAKE_SCRIPT=script + f'os.chmod("{path}", 0)')
        assert code == 5 and "chmod" in out and "remove" not in out, out
    finally:
        (box["wt"] / path).chmod(0o700)
