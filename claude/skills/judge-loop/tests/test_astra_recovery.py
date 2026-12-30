"""Regression cases for post-run scans and recovery."""

import os

import pytest
from os_limits import need_non_utf8_names
from test_astra import astra, box, build, git  # noqa: F401


@pytest.mark.skipif(os.geteuid() == 0, reason="requires ordinary permissions")
def test_scratch_errors_together(box):  # noqa: F811
    wt = box["wt"]
    need_non_utf8_names(wt)
    script = r"""
write(".astra/tmp/CLAUDE.md", "x", 0)
write(os.fsdecode(b".astra/tmp/bad-\xff"), "x")
os.mkdir(wt + "/.astra/tmp/closed", 0)
"""
    try:
        code, out = build(box, FAKE_SCRIPT=script)
        assert code == 0 and ".astra/tmp" not in out, out
        assert git(wt, "show", "HEAD:hello.txt") == "hello"
        assert not list((wt / ".astra").glob("held-*.patch"))
    finally:
        (wt / ".astra/tmp/closed").chmod(0o700)


def test_hook_snapshot_does_not_read_scratch_through_link(tmp_path, monkeypatch):
    import astra_git

    hooks = tmp_path / ".githooks"
    hooks.mkdir()
    target = tmp_path / ".astra/tmp/item"
    target.parent.mkdir(parents=True)
    target.write_text("test data")
    hook = hooks / "pre-commit"
    hook.symlink_to(target)
    monkeypatch.setattr(astra_git, "file_hash", lambda name: pytest.fail(name))
    state = astra.snapshot([str(tmp_path / ".git")])
    assert astra_git.unsure(state[str(hook)])


def test_hook_removed_between_snapshot_and_disarm(tmp_path, monkeypatch):
    import astra_git

    hooks = tmp_path / "hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.touch(mode=0o755)
    roots = [str(tmp_path / ".git"), str(hooks)]
    snapshot = astra_git.snapshot
    calls = 0

    def disappearing(roots):
        nonlocal calls
        state = snapshot(roots)
        calls += 1
        if calls == 2:
            hook.unlink()
        return state

    monkeypatch.setattr(astra_git, "snapshot", disappearing)
    changed, acted, _ = astra_git.disarm({}, roots, None)
    assert str(hook) in changed and not acted


def test_removed_hook_links_keep_a_complete_record(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.hooksPath", "custom")
    script = """
write("tool", "payload", 0o755)
os.mkdir("custom")
os.link("tool", "custom/pre-commit")
for i in range(4):
    os.symlink("target" * 36, f"custom/link{i}")
"""
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and not list((wt / "custom").iterdir()), out
    assert os.access(wt / "tool", os.X_OK)
    (record,) = (wt / ".astra").glob("hook-links-*.txt")
    assert record.name in out and "and 2 more" in out
    entries = record.read_text().splitlines()
    assert len(entries) == 5
    assert "custom/pre-commit (hard link removed)" in entries


def test_restored_crlf_checkout_is_not_still_active(box):  # noqa: F811
    wt = box["wt"]
    git(wt, "config", "core.autocrlf", "true")
    code, out = build(box, FAKE_SCRIPT='write("CLAUDE.md", "changed\\n")')
    assert code == 0 and "held back" in out, out
    assert (wt / "CLAUDE.md").read_bytes() == b"# Project rules\r\n"
    assert git(wt, "show", "HEAD:hello.txt") == "hello"
    (patch,) = (wt / ".astra").glob("held-*.patch")
    assert b"+changed\n" in patch.read_bytes()


def test_skill_preserves_unsaved_replacements(box):  # noqa: F811
    from test_astra import ASTRA_PY

    script = 'os.unlink("CLAUDE.md")\nwrite("CLAUDE.md/work", "payload")'
    code, out = build(box, FAKE_SCRIPT=script)
    assert code == 5 and "move each unsaved path" in out, out
    skill = ASTRA_PY.with_name("SKILL.md").read_text()
    assert "[astra.hold-back]` (remove it" not in skill
