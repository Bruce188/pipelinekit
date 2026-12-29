"""Parts of the self-check that hold it to its whole scope: the oldest Claude
Code the kit works with, a probe that makes the format hook act, and the rule
in CLAUDE.md.template on asking the user.
"""

import ast
import json
import os
import re

import pytest
from check_fixtures import REPO, check, check_py, replace_script

TEMPLATE = REPO / "claude" / "config" / "settings.template.json"
OLDEST = ".".join(str(n) for n in check_py.CLAUDE_OLDEST)


def with_claude(tmp_path, prints):
    """An environment whose `claude --version` prints this."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = bin_dir / "claude"
    claude.write_text(f"#!/bin/sh\ncat <<'END'\n{prints}\nEND\n")
    claude.chmod(0o755)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


# ------------------------------------------------ the oldest Claude Code


@pytest.mark.parametrize("version", ["2.1.294", "2.0.999", "1.9.400", "2.1.9"])
def test_a_claude_code_that_is_too_old_is_a_warning(kit, tmp_path, version):
    env = with_claude(tmp_path, f"{version} (Claude Code)")
    rc, out = check(kit, "--verbose", env=env)
    assert rc == 0, out
    lines = out.splitlines()
    at = next(i for i, x in enumerate(lines) if "[warn] claude CLI" in x)
    assert f"claude CLI: {version} is older than {OLDEST}" in lines[at], out
    assert "lets the command through" in lines[at], out
    assert lines[at + 1].strip() == "fix: claude update", out
    assert "[pass] claude CLI" not in out, out
    assert "Result: working, 1 warning" in out, out


@pytest.mark.parametrize("version", [OLDEST, "2.1.1000", "2.2.0", "3.0.0"])
def test_a_claude_code_that_is_new_enough_passes(kit, tmp_path, version):
    env = with_claude(tmp_path, f"{version} (Claude Code)")
    rc, out = check(kit, "--verbose", env=env)
    assert rc == 0, out
    assert f"[pass] claude CLI: {version} (Claude Code)" in out, out
    assert "Result: healthy" in out and "is older than" not in out, out


def test_a_version_that_cannot_be_read_is_not_compared(kit, tmp_path):
    rc, out = check(kit, env=with_claude(tmp_path, "nightly"))
    assert rc == 0 and "Result: healthy" in out, out
    said = f"not compared with {OLDEST}, the oldest Claude Code the kit works with"
    assert f"[info] claude CLI: its version cannot be read, so it is {said}" in out, out


def test_the_oldest_version_knows_every_field_the_kit_wires():
    """Each field of a kit hook entry, with the version that brought it. A new
    field needs a line here, and CLAUDE_OLDEST the newest of them."""
    since = {
        "type": (1, 0, 38),
        "command": (1, 0, 38),
        "timeout": (1, 0, 41),
        "if": (2, 1, 85),
        "args": (2, 1, 139),
        "onFailure": (2, 1, 295),
    }
    hooks = json.loads(TEMPLATE.read_text())["hooks"]
    used = {k for gs in hooks.values() for g in gs for h in g["hooks"] for k in h}
    assert used <= set(since), used - set(since)
    assert max(since[k] for k in used) == check_py.CLAUDE_OLDEST


@pytest.mark.parametrize("page", ["README.md", "docs-source/installation.md"])
def test_the_requirements_name_the_oldest_version(page):
    assert f"Claude Code {OLDEST}" in (REPO / page).read_text()


# ------------------------------------------------ the format hook acts


def test_the_format_hook_is_made_to_format_and_to_leave_alone(kit):
    rc, out = check(kit, "--verbose")
    assert rc == 0, out
    assert "[pass] post-edit-format.py: 3 probes as expected" in out, out


def test_a_format_hook_that_does_nothing_is_reported(kit):
    replace_script(kit, "hooks/post-edit-format.py", "#!/bin/sh\nexit 0\n")
    rc, out = check(kit)
    assert rc == 1, out
    assert (
        "[fail] post-edit-format.py: a file in a project with its own prettier gave "
        "'left alone', expected 'formatted'"
    ) in out, out


def test_a_format_hook_that_formats_everything_is_reported(kit):
    path = kit["home"] / "hooks" / "post-edit-format.py"
    text = path.read_text().replace(
        'SKIPPED = {b"node_modules", b".git", b"dist", b"build"}', "SKIPPED = set()"
    )
    replace_script(kit, "hooks/post-edit-format.py", text)
    rc, out = check(kit)
    assert rc == 1, out
    assert (
        "[fail] post-edit-format.py: a file under node_modules gave 'formatted', "
        "expected 'left alone'"
    ) in out, out


def test_the_folders_the_format_probe_avoids_are_the_hooks():
    text = (REPO / "claude" / "hooks" / "post-edit-format.py").read_text()
    skipped = re.search(r"^SKIPPED = (\{.*\})$", text, re.M).group(1)
    assert {
        part.decode() for part in ast.literal_eval(skipped)
    } == check_py.FORMAT_SKIPS


def test_a_temp_folder_the_format_hook_skips_is_no_problem(kit, tmp_path):
    (tmp_path / "build").mkdir()
    rc, out = check(kit, "--verbose", env={"TMPDIR": str(tmp_path / "build")})
    assert rc == 0, out
    assert "[pass] post-edit-format.py: 1 probe as expected" in out, out


# ------------------------------------------------ the template rule


def test_the_template_has_the_rule_on_asking_the_user():
    text = (REPO / "claude" / "CLAUDE.md.template").read_text()
    rules = [x for x in text.splitlines() if x.startswith("- Decisions that are the")]
    assert len(rules) == 1, rules
    for part in (
        "interactive question tool",
        "Two to four options",
        "its upside and its downside",
        "Put the option you recommend first",
        '"(Recommended)"',
    ):
        assert part in rules[0], part


def test_the_installed_rules_ask_the_same_way(kit):
    text = (kit["home"] / "CLAUDE.md").read_text()
    assert re.search(r"^- Decisions that are the user's to make: ask with", text, re.M)
