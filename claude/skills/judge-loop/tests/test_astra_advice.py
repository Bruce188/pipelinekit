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


def live_hook(box):
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "scripts")
    (wt / "scripts").mkdir()
    hook = wt / "scripts/pre-push"
    hook.write_text("#!/bin/sh\n")
    hook.chmod(0o755)
    git(wt, "add", "scripts")
    git(wt, "commit", "-qm", "chore: install hook")


def test_reading_a_helper_does_not_clear_it(box):  # noqa: F811
    live_hook(box)
    helper = box["wt"] / "scripts/a0"
    code, out = build(box, FAKE_SCRIPT='write("scripts/a0", "work")')
    assert code == 5 and helper.read_text() == "work"
    again, message = run(box, "status")
    assert again == 5 and "move each" in out and "move each" in message, out
    helper.rename(box["tmp"] / "kept")
    assert run(box, "status")[0] == 0


def test_patch_inventory(box):  # noqa: F811
    script = nested.format(".githooks/mod") + 'write(".githooks/a", "held")'
    code, out = build(box, FAKE_SCRIPT=script)
    patch = next(line for line in out.splitlines() if "held back for review in" in line)
    assert ".githooks/a" in patch and ".githooks/mod" not in patch, out
    assert "left on disk, in no patch: .githooks/mod/" in out


def test_readable_helper_with_pipe(box):  # noqa: F811
    live_hook(box)
    script = 'write("scripts/a0", "work")\nos.mkfifo("scripts/update")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "access" not in out and "move each" in out, out
