"""check.py: a healthy install passes and each way it can break is reported."""

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from check_fixtures import (
    CHECK,
    REPO,
    check,
    check_py,
    edit_json,
    git_config,
    replace_script,
    snapshot,
)

KIT_HOOK_ENTRIES = 4

# ---------------------------------------------------------------- healthy


def test_healthy_install(kit):
    rc, out = check(kit)
    assert rc == 0, out
    assert out.startswith("pipelinekit ")
    assert "[fail]" not in out and "[warn]" not in out
    assert "Live probe" in out
    assert out.rstrip().endswith("Result: healthy")


def test_verbose_lists_every_probe(kit):
    rc, out = check(kit, "--verbose")
    assert rc == 0, out
    for line in (
        "[pass] bash-guard.py: 9 probes as expected",
        "[pass] block-bare-repo-markers.py: 2 probes as expected",
        "[pass] post-edit-format.py: 3 probes as expected",
        "[pass] session-check.py: 2 probes as expected",
        "[pass] commit-msg: 2 probes as expected",
        "[pass] pre-commit: 3 probes as expected",
        "[pass] pre-merge-commit: 3 probes as expected",
        "[pass] pre-push: 2 probes as expected",
        "[pass] event log: 8 refusals recorded",
        "[pass] hook helper: kitlog.py",
        "[pass] hook helper: filesize.py",
        "[pass] hook helper: shellwords.py",
        "[pass] hook helper: shellrun.py",
        "[pass] hook helper: waitloop.py",
        "[pass] hook helper: openwork.py",
        "[pass] hook helper: pr_merge_guard.py",
        "[pass] hook helper: ghguard.py",
        "[pass] hook helper: mergeguard.py",
        "[pass] hook helper: gitconfigguard.py",
        "[pass] kit files within the file size limit of 1,500 lines and 50,000 bytes",
        "[pass] git: global core.hooksPath set",
        f"[pass] settings.json: {KIT_HOOK_ENTRIES} kit hook entries wired",
    ):
        assert line in out, out


def test_quick_skips_the_probes(kit):
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert "(quick check)" in out and "Live probe" not in out


def test_check_changes_nothing(kit):
    before = snapshot(kit["user"])
    check(kit)
    check(kit, "--quick")
    assert snapshot(kit["user"]) == before


# ---------------------------------------------------------------- files


def test_missing_hook_is_reported_once(kit):
    (kit["home"] / "hooks" / "bash-guard.py").unlink()
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] hook missing: bash-guard.py" in out
    assert "settings.json: hook command not found" in out
    assert "missing: hooks/bash-guard.py" not in out
    assert "bash-guard.py does not start" not in out
    repair, step = out.rstrip().splitlines()[-2:]
    assert repair.startswith("Repair: bash "), out
    assert step == f"Next: {check_py.NEXT_REPAIR}", out


def test_hook_not_executable(kit):
    (kit["home"] / "hooks" / "block-bare-repo-markers.py").chmod(0o644)
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] hook not executable: block-bare-repo-markers.py" in out
    assert "lost the executable bit" not in out  # one line for one problem


def test_skill_script_that_lost_its_executable_bit_is_a_warning(kit):
    (kit["home"] / "skills" / "ship" / "ship.py").chmod(0o644)
    rc, out = check(kit)
    assert rc == 0, out
    assert "[warn] lost the executable bit since install: skills/ship/ship.py" in out, (
        out
    )
    ship = shlex.quote(str(kit["home"] / "skills" / "ship" / "ship.py"))
    assert f"fix: chmod +x {ship}" in out
    assert "Result: working, 1 warning" in out


def test_a_chmod_fix_too_long_to_show_names_the_installer(kit):
    scripts = [
        "kit/check.py",
        "kit/update.py",
        "ship/ship.py",
        "judge-loop/loop.py",
        "garden/garden.py",
    ]
    paths = [kit["home"] / "skills" / rel for rel in scripts]
    for path in paths:
        path.chmod(0o644)
    chmod = "chmod +x " + " ".join(shlex.quote(str(p)) for p in paths)
    assert len(chmod) > 300  # the report would cut it short
    rc, out = check(kit)
    assert rc == 0, out
    assert "lost the executable bit since install" in out, out
    script = shlex.quote(str(REPO / "scripts" / "install.sh"))
    assert f"fix: bash {script} --git-hooks --no-serena" in out, out
    assert "chmod +x" not in out


def test_quick_check_leaves_the_skill_scripts_alone(kit):
    (kit["home"] / "skills" / "kit" / "check.py").chmod(0o644)
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert "lost the executable bit" not in out


def test_manifest_without_modes_compares_none(kit):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.pop("executable"))
    (kit["home"] / "skills" / "ship" / "ship.py").chmod(0o644)
    rc, out = check(kit)
    assert rc == 0, out
    assert "lost the executable bit" not in out


@pytest.mark.parametrize("mode", [(), ("--quick",)])
def test_crlf_hook(kit, mode):
    guard = kit["home"] / "hooks" / "bash-guard.py"
    guard.write_bytes(guard.read_bytes().replace(b"\n", b"\r\n"))
    rc, out = check(kit, *mode)
    assert rc == 1
    assert "hook has CRLF line endings and cannot start: bash-guard.py" in out


def test_missing_git_hook(kit):
    (kit["home"] / "git-hooks" / "pre-push").unlink()
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] git hook missing: pre-push" in out


def test_removed_skill_is_one_line(kit):
    shutil.rmtree(kit["home"] / "skills" / "mobile")
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] skill missing: mobile" in out
    assert out.count("mobile") == 1, out


def test_removed_skill_file(kit):
    (kit["home"] / "skills" / "kit" / "check.py").unlink()
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] missing: skills/kit/check.py" in out


def test_edited_skill_file_is_only_a_warning(kit):
    with open(kit["home"] / "skills" / "deploy" / "SKILL.md", "a") as f:
        f.write("\nmy own note\n")
    rc, out = check(kit)
    assert rc == 0, out
    assert "[warn] changed since install: skills/deploy/SKILL.md" in out
    assert "Result: working, 1 warning" in out


def test_removed_frontend_design_skill_file(kit):
    (kit["home"] / "skills" / "frontend-design" / "SKILL.md").unlink()
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] skill missing: frontend-design" in out


def test_edited_frontend_design_is_only_a_warning(kit):
    with open(kit["home"] / "skills" / "frontend-design" / "SKILL.md", "a") as f:
        f.write("\nmy own note\n")
    rc, out = check(kit)
    assert rc == 0, out
    assert "[warn] changed since install: skills/frontend-design/SKILL.md" in out


# ---------------------------------------------------------------- file sizes

LIMIT = "file size limit of 1,500 lines and 50,000 bytes"


def oversize(path):
    path.write_text("x = 1\n" * 1501)


def test_kit_file_over_the_size_limit_warns(kit):
    oversize(kit["home"] / "skills" / "deploy" / "SKILL.md")
    rc, out = check(kit)
    assert rc == 0, out
    lines = out.splitlines()
    assert (
        f"[warn] 1 kit file over the {LIMIT}: "
        "skills/deploy/SKILL.md (1,501 lines, 9,006 bytes)"
    ) in out, out
    i = next(n for n, line in enumerate(lines) if f"over the {LIMIT}" in line)
    assert lines[i + 1] == "         fix: open an issue on the kit's repository"
    assert "Result: working, 2 warnings" in out


def test_a_skill_that_names_another_home_is_measured_as_shipped(kit, tmp_path):
    """The installer writes another home into the judge-loop skill in place of
    ~/.claude/; only a file over the limit as the kit ships it warns."""
    home = str(kit["home"])
    line = "~/.claude/a ~/.claude/b ~/.claude/c\n"
    skill = kit["home"] / "skills" / "judge-loop" / "SKILL.md"
    skill.write_text((line * 1000).replace("~/.claude/", home + "/"))
    oversize(kit["home"] / "skills" / "deploy" / "SKILL.md")
    rc, out = check(kit, env={"HOME": str(tmp_path)})
    assert (
        f"[warn] 1 kit file over the {LIMIT}: "
        "skills/deploy/SKILL.md (1,501 lines, 9,006 bytes)\n"
    ) in out, out


def test_a_named_pipe_among_the_kit_files_does_not_stop_the_report(kit):
    path = kit["home"] / "config" / "never-stage.txt"
    path.unlink()
    os.mkfifo(path)  # open() on it would wait for a writer for good
    rc, out = check(kit)
    assert "\nResult: " in out, out


NOT_CHECKED = "[warn] kit file sizes not checked: hooks/filesize.py "


def test_a_size_check_that_does_not_load_says_so(kit):
    (kit["home"] / "hooks" / "filesize.py").write_text("raise SystemExit(5)\n")
    rc, out = check(kit)
    assert f"{NOT_CHECKED}does not load (SystemExit: 5)" in out, out
    assert LIMIT not in out


def test_a_size_check_that_fails_says_so(kit):
    with open(kit["home"] / "hooks" / "filesize.py", "a") as f:
        f.write("\n\ndef measure(blob):\n    raise ValueError('cannot measure')\n")
    rc, out = check(kit)
    assert f"{NOT_CHECKED}failed (ValueError: cannot measure)" in out, out
    assert f"[pass] kit files within the {LIMIT}" not in out


def test_vendored_and_data_files_are_not_counted(kit):
    oversize(kit["home"] / "skills" / "frontend-design" / "SKILL.md")
    files = json.loads((kit["home"] / "pipelinekit" / "manifest.json").read_text())
    data = next(r for r in sorted(files["files"]) if r.endswith(".json"))
    (kit["home"] / data).write_text(json.dumps(list(range(3000)), indent=1))
    rc, out = check(kit, "--verbose")
    assert rc == 0, out
    assert "over the file size limit" not in out
    assert f"[pass] kit files within the {LIMIT}" in out


def test_quick_does_not_measure_kit_files(kit):
    oversize(kit["home"] / "skills" / "deploy" / "SKILL.md")
    rc, out = check(kit, "--quick", "--verbose")
    assert rc == 0, out
    assert LIMIT not in out


def test_missing_size_helper(kit):
    (kit["home"] / "hooks" / "filesize.py").unlink()
    rc, out = check(kit, "--verbose")
    assert rc == 1
    assert (
        "[fail] hook helper missing: filesize.py "
        "(pre-commit and pre-merge-commit let commits and merges through "
        "without the file size limit)"
    ) in out
    assert "[pass] pre-commit: 2 probes as expected" in out
    assert "[pass] pre-merge-commit: 2 probes as expected" in out
    assert "[pass] event log: 6 refusals recorded" in out
    assert LIMIT not in out


def test_size_helper_that_lets_everything_through(kit):
    replace_script(kit, "hooks/filesize.py", "import sys\nsys.exit(0)\n")
    rc, out = check(kit)
    assert rc == 1
    for n in ("pre-commit", "pre-merge-commit"):
        assert (
            f"[fail] {n}: a file over the size limit gave 'accept', expected 'reject'"
        ) in out, out
    assert LIMIT not in out and "Result:" in out


def test_a_size_refusal_without_its_rule_id_fails(kit):
    replace_script(
        kit,
        "hooks/filesize.py",
        "import subprocess, sys\n"
        "staged = subprocess.run(['git', 'diff', '--cached', '--quiet']).returncode\n"
        "sys.exit(3 if staged else 0)\n",
    )
    rc, out = check(kit)
    assert rc == 1, out
    for n in ("pre-commit", "pre-merge-commit"):
        assert (
            f"[fail] {n}: a file over the size limit gave "
            "'reject without [pre-commit.file-size]', expected 'reject'"
        ) in out, out


def guard_pre_commit(kit, body: str) -> None:
    """Swap the pre_commit() of the installed bash-guard.py for `body`; its
    other checks stay as they are."""
    path = kit["home"] / "hooks" / "bash-guard.py"
    main = '\nif __name__ == "__main__":'
    text = path.read_text()
    assert main in text
    path.write_text(text.replace(main, f"\n{body}\n{main}"))


def test_a_never_stage_check_that_does_not_run_fails(kit):
    """pre-commit and pre-merge-commit warn and let a listed path through when
    `bash-guard.py pre-commit` cannot check it; the probe says so."""
    guard_pre_commit(kit, 'def pre_commit(hook="pre-commit"):\n    return 2\n')
    rc, out = check(kit)
    assert rc == 1, out
    for n in ("pre-commit", "pre-merge-commit"):
        assert (
            f"[fail] {n}: a path on the never-stage list gave 'accept', "
            "expected 'reject'"
        ) in out, out


def test_a_never_stage_refusal_without_its_rule_id_fails(kit):
    guard_pre_commit(
        kit,
        'def pre_commit(hook="pre-commit"):\n'
        '    staged = subprocess.run(["git", "diff", "--cached", "--quiet"])\n'
        "    return 3 if staged.returncode else 0\n",
    )
    rc, out = check(kit)
    assert rc == 1, out
    for n in ("pre-commit", "pre-merge-commit"):
        assert (
            f"[fail] {n}: a path on the never-stage list gave "
            "'reject without [pre-commit.never-stage]', expected 'reject'"
        ) in out, out


def probe_in_process(kit, monkeypatch) -> list[str]:
    """Run the live probes of the installed kit in this process, so a test can
    patch check_core; the findings as `[level] message` lines."""
    for k in ("HOME", "CLAUDE_HOME", "GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(k, kit["env"][k])
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    c = check_core().Check(str(kit["home"]), quick=False)
    check_core().probe(c)
    out = []
    for i in c.items:
        out.append(f"[{i['level']}] {i['msg']}")
        if i.get("fix"):
            out.append(f"  fix: {i['fix']}")
    return out


def check_core():
    return sys.modules["check_core"]


def test_size_probes_do_not_wait_for_gitleaks(kit, tmp_path):
    # Record every call instead of making the test wait for a slow scan.
    gitleaks = tmp_path / "gitleaks"
    gitleaks.write_text(
        "#!/bin/sh\n"
        'echo "$1" >> "$0.calls"\n'
        '[ "$1" = version ] || exit 1\n'
        "echo 8.30.1\n"
    )
    gitleaks.chmod(0o755)
    path = f"{tmp_path}{os.pathsep}{kit['env']['PATH']}"
    rc, out = check(kit, "--verbose", env={"PATH": path})
    assert rc == 0, out
    for n in ("pre-commit", "pre-merge-commit"):
        assert f"[pass] {n}: 3 probes as expected" in out, out
    assert "[pass] event log: 8 refusals recorded" in out, out
    assert "[pass] gitleaks: 8.30.1" in out, out
    assert (tmp_path / "gitleaks.calls").read_text().splitlines() == ["version"]


def test_a_size_probe_that_hangs_is_told_apart(kit, monkeypatch):
    monkeypatch.setattr(check_core(), "SIZE_PROBE_TIMEOUT", 0)
    out = probe_in_process(kit, monkeypatch)
    for n in ("pre-commit", "pre-merge-commit"):
        assert (
            f"[fail] {n} timed out after 0 seconds "
            "with a file over the size limit staged"
        ) in out, out
    assert not any("gave 'timed out'" in line for line in out)


def test_a_size_probe_that_cannot_start_says_so(kit, monkeypatch):
    real = subprocess.run
    timeout = 7.5  # no other call of the probe uses it

    def run(argv, **kw):
        if kw.get("timeout") == timeout:
            raise OSError("exec format error")
        return real(argv, **kw)

    monkeypatch.setattr(check_core(), "SIZE_PROBE_TIMEOUT", timeout)
    monkeypatch.setattr(check_core().subprocess, "run", run)
    out = probe_in_process(kit, monkeypatch)
    for n in ("pre-commit", "pre-merge-commit"):
        line = f"[fail] {n} does not start (CRLF line endings, or no interpreter?)"
        assert line in out, out


def test_a_failed_git_add_skips_the_size_probe_with_a_warning(kit, monkeypatch):
    real = check_core().run

    def run(argv, **kw):
        if argv[:3] == ["git", "add", "-f"]:
            return 128, "", "fatal: index.lock exists\nmore\n"
        return real(argv, **kw)

    monkeypatch.setattr(check_core(), "run", run)
    out = probe_in_process(kit, monkeypatch)
    i = out.index(
        "[warn] file size limit not probed: git add failed in a temp dir "
        "(fatal: index.lock exists)"
    )
    assert out[i + 1] == (
        "  fix: run /kit again; if it stays, check that git can write to the "
        "temp directory"
    ), out
    assert "[pass] pre-commit: 1 probe as expected" in out, out
    assert "[pass] pre-merge-commit: 1 probe as expected" in out, out


def test_the_probe_never_stages_in_the_calling_repository(kit, tmp_path):
    caller = tmp_path / "caller"
    (tmp_path / "gitconfig").write_text("")
    isolated = dict(
        os.environ,
        HOME=str(tmp_path),
        GIT_CONFIG_GLOBAL=str(tmp_path / "gitconfig"),
        GIT_CONFIG_NOSYSTEM="1",
    )
    git_init = ["git", "init", "-q", "--template=", str(caller)]
    subprocess.run(git_init, check=True, env=isolated)
    index = caller / ".git" / "index"
    rc, out = check(
        kit,
        "--verbose",
        env={
            "GIT_DIR": str(caller / ".git"),
            "GIT_INDEX_FILE": str(index),
        },
    )
    assert not index.exists(), out
    assert "[pass] pre-commit: 3 probes as expected" in out, out
    assert "[pass] pre-merge-commit: 3 probes as expected" in out, out


@pytest.mark.parametrize(
    ("rule", "home", "want"),
    [
        (
            "Edit(~/.claude/settings.json)",
            "/u/.claude",
            "Edit(~/.claude/settings.json)",
        ),
        (
            "Edit(~/.claude/settings.json)",
            "/u/.claude/",
            "Edit(~/.claude/settings.json)",
        ),
        ("Edit(~/.claude/hooks/**)", "/u/kit home", "Edit(~/kit home/hooks/**)"),
        ("Edit(~/.claude/settings.json)", "/u", "Edit(~/settings.json)"),
        ("Edit(~/.claude/config/**)", "/opt/kit", "Edit(//opt/kit/config/**)"),
        ("Edit(~/.claude/config/**)", "/ux/kit", "Edit(//ux/kit/config/**)"),
        ("Edit(~/.claude/config/**)", "/u/../opt/kit", "Edit(//opt/kit/config/**)"),
        ("Edit(~/.claude/a)", "/opt/k*t[1]?", "Edit(//opt/k\\*t\\[1]\\?/a)"),
        ("Edit(~/.claude/a)", "/u/a\\b", "Edit(~/a\\\\b/a)"),
        ("Edit(~/.gitconfig)", "/opt/kit", "Edit(~/.gitconfig)"),
        ("Edit(~/.claudex/a)", "/opt/kit", "Edit(~/.claudex/a)"),
        ("Bash(git push *--force*)", "/opt/kit", "Bash(git push *--force*)"),
    ],
)
def test_a_path_rule_names_the_home(monkeypatch, rule, home, want):
    monkeypatch.setenv("HOME", "/u")
    assert check_py.home_rule(rule, home) == want


def test_a_path_rule_outside_a_home_that_is_the_root(monkeypatch):
    monkeypatch.setenv("HOME", "/")
    rule = "Edit(~/.claude/config/**)"
    assert check_py.home_rule(rule, "/opt/kit") == "Edit(//opt/kit/config/**)"


def test_a_linked_home_has_its_rules_for_both_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", "/u")
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    real = os.path.realpath(tmp_path / "real")
    assert check_py.home_rules("Edit(~/.claude/a)", str(tmp_path / "link")) == [
        f"Edit(/{tmp_path}/link/a)",
        f"Edit(/{real}/a)",
    ]
    assert check_py.home_rules("Edit(~/.claude/a)", real) == [f"Edit(/{real}/a)"]


def test_the_kit_rules_name_another_home(monkeypatch):
    monkeypatch.setenv("HOME", "/u")
    kit = check_py.kit_settings(str(REPO), "/opt/kit home")
    rules = kit["deny"] + kit["ask"]
    assert "Edit(//opt/kit home/settings.json)" in kit["ask"]
    assert "Edit(//opt/kit home/hooks/**)" in kit["ask"]
    assert not [r for r in rules if "~/.claude" in r]
    default = check_py.kit_settings(str(REPO), "/u/.claude")
    tmpl = json.loads((REPO / "claude/config/settings.template.json").read_text())
    assert default["ask"] == tmpl["permissions"]["ask"]
    assert default["deny"] == tmpl["permissions"]["deny"]


def test_a_missing_module_stops_the_check_with_one_line(tmp_path):
    shutil.copy(CHECK, tmp_path / "check.py")
    p = subprocess.run(
        [sys.executable, str(tmp_path / "check.py")], capture_output=True, text=True
    )
    assert p.returncode == 2, p.stderr
    assert p.stdout == "" and len(p.stderr.splitlines()) == 1, p.stderr
    assert p.stderr.startswith("check.py: cannot load its modules ("), p.stderr


# ---------------------------------------------------------------- agents


def test_installed_agents_pass(kit):
    rc, out = check(kit, "--verbose")
    assert rc == 0, out
    for name in check_py.KIT_AGENTS:
        assert f"[pass] agent: {name}" in out
    assert "[pass] kit-judge.md only reads" in out
    assert "[pass] kit-strong-judge.md only reads" in out
    assert "[pass] kit-sweeper.md only reads" in out


def test_a_sweeper_that_can_write_fails(kit):
    sweeper = kit["home"] / "agents" / "kit-sweeper.md"
    text = sweeper.read_text()
    assert text.count(JUDGE_TOOLS_LINE) == 1
    wide = "tools: Read, Grep, Glob, Write\n"
    sweeper.write_text(text.replace(JUDGE_TOOLS_LINE, wide))
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert NO_TOOLS_LINE.replace("kit-judge", "kit-sweeper") in out
    assert NO_TOOLS_LINE not in out


@pytest.mark.parametrize("mode", [(), ("--quick",)])
def test_removed_agent_is_one_line(kit, mode):
    (kit["home"] / "agents" / "kit-builder.md").unlink()
    rc, out = check(kit, *mode)
    assert rc == 1
    assert "[fail] agent missing: kit-builder.md: run the installer" in out
    assert out.count("kit-builder") == 1, out


def test_removed_judge_is_not_also_a_tools_problem(kit):
    (kit["home"] / "agents" / "kit-judge.md").unlink()
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] agent missing: kit-judge.md: run the installer" in out
    assert "kit-judge.md does not have" not in out
    assert "kit-judge.md has frontmatter keys" not in out


def test_edited_agent_is_a_change_since_install(kit):
    with open(kit["home"] / "agents" / "kit-planner.md", "a") as f:
        f.write("\nmy own note\n")
    rc, out = check(kit)
    assert rc == 0, out
    assert (
        "Changes since install\n  [warn] changed since install: agents/kit-planner.md"
    ) in out


def test_other_agents_of_the_user_are_not_reported(kit):
    (kit["home"] / "agents" / "mine.md").write_text("my own agent\n")
    rc, out = check(kit)
    assert rc == 0, out
    assert "mine.md" not in out


JUDGE_TOOLS_LINE = "tools: Read, Grep, Glob\n"
NO_TOOLS_LINE = (
    "[fail] kit-judge.md does not have the kit's tools line (Read, Grep, Glob): "
    "run the installer"
)
OTHER_KEYS = (
    "[fail] kit-judge.md has frontmatter keys other than name, description, "
    "model and tools: run the installer"
)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (JUDGE_TOOLS_LINE, "tools: Read, Grep, Glob, Write\n"),
        (JUDGE_TOOLS_LINE, "tools: Read, Grep, Glob, Bash\n"),
        # Narrower or reordered: not the kit's line either.
        (JUDGE_TOOLS_LINE, "tools: Read, Grep\n"),
        (JUDGE_TOOLS_LINE, "tools: Grep, Read, Glob\n"),
        (JUDGE_TOOLS_LINE, "tools: Read, Grep, Glob\ntools: Edit\n"),
        (JUDGE_TOOLS_LINE, "tools:\n  - Read\n"),
        (JUDGE_TOOLS_LINE, ""),  # no tools line: every tool
        # An indented tools line is not the key: the real one is missing.
        (JUDGE_TOOLS_LINE, "description: |\n  tools: Read, Grep, Glob\n"),
        (JUDGE_TOOLS_LINE, "x:\n  tools: Read, Grep, Glob\n"),
        (JUDGE_TOOLS_LINE, JUDGE_TOOLS_LINE + '"tools": Bash\n'),
        (JUDGE_TOOLS_LINE, JUDGE_TOOLS_LINE + "  tools: Bash\n"),
        # YAML joins an indented line to the value above it, empty lines or not.
        (JUDGE_TOOLS_LINE, JUDGE_TOOLS_LINE + "  , Bash\n"),
        (JUDGE_TOOLS_LINE, JUDGE_TOOLS_LINE + "\n  , Bash\n"),
        (JUDGE_TOOLS_LINE, JUDGE_TOOLS_LINE + "\t, Bash\n"),
        # A no-break space is not a YAML space: this key is not tools.
        (JUDGE_TOOLS_LINE, "tools\u00a0: Read, Grep, Glob\n"),
        # An indented --- closes no frontmatter either.
        ("tools: Read, Grep, Glob\n---\n", "tools: Read, Grep, Glob\n ---\n"),
        # An indented --- opens no frontmatter.
        ("---\nname: kit-judge\n", " ---\nname: kit-judge\n"),
    ],
)
def test_judge_without_the_kits_tools_line(kit, old, new):
    judge = kit["home"] / "agents" / "kit-judge.md"
    text = judge.read_text(encoding="utf-8")
    assert text.count(JUDGE_TOOLS_LINE) == 1
    assert text.count(old) == 1
    judge.write_text(text.replace(old, new), encoding="utf-8")
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert NO_TOOLS_LINE in out


@pytest.mark.parametrize(
    "extra",
    [
        "hooks: x\n",
        "mcpServers: x\n",
        "permissionMode: bypassPermissions\n",
        '"hooks": x\n',
        "hooks:\n  PreToolUse: x\n",
        "- x\n",
    ],
)
def test_judge_with_another_frontmatter_key(kit, extra):
    judge = kit["home"] / "agents" / "kit-judge.md"
    text = judge.read_text()
    judge.write_text(text.replace(JUDGE_TOOLS_LINE, JUDGE_TOOLS_LINE + extra))
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert OTHER_KEYS in out
    assert "does not have the kit's tools line" not in out


def test_judge_with_a_folded_description_still_only_reads(kit):
    judge = kit["home"] / "agents" / "kit-judge.md"
    lines = judge.read_text().split("\n")
    i = next(i for i, x in enumerate(lines) if x.startswith("description: "))
    words = lines[i].removeprefix("description: ").split(" ")
    lines[i : i + 1] = ["description: >", "  " + " ".join(words[:5])]
    lines.insert(i + 2, "\t" + " ".join(words[5:]))
    judge.write_text("\n".join(lines))
    rc, out = check(kit, "--quick", "--verbose")
    assert rc == 0, out
    assert "[pass] kit-judge.md only reads" in out


def test_strong_judge_that_may_do_more_than_read(kit):
    judge = kit["home"] / "agents" / "kit-strong-judge.md"
    text = judge.read_text()
    judge.write_text(text.replace(JUDGE_TOOLS_LINE, "tools: Read, Grep, Glob, Bash\n"))
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert (
        "[fail] kit-strong-judge.md does not have the kit's tools line "
        "(Read, Grep, Glob): run the installer"
    ) in out
    assert "[fail] kit-judge.md" not in out


def test_judge_tools_line_outside_the_frontmatter_does_not_count(kit):
    judge = kit["home"] / "agents" / "kit-judge.md"
    text = judge.read_text().replace("tools: Read, Grep, Glob\n", "")
    judge.write_text(text + "\ntools: Read, Grep, Glob\n")
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert NO_TOOLS_LINE in out


def test_judge_with_crlf_line_endings_still_only_reads(kit):
    judge = kit["home"] / "agents" / "kit-judge.md"
    judge.write_bytes(judge.read_bytes().replace(b"\n", b"\r\n"))
    rc, out = check(kit, "--quick", "--verbose")
    assert rc == 0, out
    assert "[pass] kit-judge.md only reads" in out


def test_missing_manifest(kit):
    (kit["home"] / "pipelinekit" / "manifest.json").unlink()
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] install manifest not found: run the installer once" in out


def test_damaged_manifest_does_not_crash_the_checker(kit):
    (kit["home"] / "pipelinekit" / "manifest.json").write_text(
        '{"files": [], "commit": 5, "hooks_path": 7, "skills": 3,'
        ' "settings": "x", "checkout": 1}'
    )
    rc, out = check(kit)
    assert rc == 1, out
    assert (
        "[fail] install manifest damaged (commit is not text): run the installer once"
        in out
    )
    assert "check failed" not in out


def test_manifest_with_modes_that_are_not_names(kit):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(executable=5))
    rc, out = check(kit)
    assert rc == 1, out
    assert "install manifest damaged (executable is not a list of names)" in out


# ---------------------------------------------------------------- probes


def test_guard_that_allows_everything(kit):
    replace_script(kit, "hooks/bash-guard.py", "#!/usr/bin/env python3\n")
    rc, out = check(kit)
    assert rc == 1
    assert "bash-guard.py: commit --no-verify gave 'allow', expected 'block'" in out
    assert "DROP TABLE through psql gave 'allow', expected 'ask'" in out
    assert "a sleep loop gave 'allow', expected 'warn'" in out
    assert "[warn] changed since install: hooks/bash-guard.py" in out
    # Without the probes the same install only shows a changed file.
    rc, out = check(kit, "--quick")
    assert rc == 0, out


def test_guard_that_blocks_everything(kit):
    replace_script(
        kit, "hooks/bash-guard.py", "#!/usr/bin/env python3\nraise SystemExit(2)\n"
    )
    rc, out = check(kit)
    assert rc == 1
    assert "a harmless git command gave 'block', expected 'allow'" in out


def test_guard_that_crashes(kit):
    replace_script(
        kit, "hooks/bash-guard.py", "#!/usr/bin/env python3\nraise RuntimeError\n"
    )
    rc, out = check(kit)
    assert rc == 1
    assert "a harmless git command gave 'exit 1', expected 'allow'" in out


def test_bare_repo_hook_that_allows_everything(kit):
    replace_script(kit, "hooks/block-bare-repo-markers.py", "#!/bin/sh\nexit 0\n")
    rc, out = check(kit)
    assert rc == 1
    assert "HEAD next to refs/ gave 'allow', expected 'block'" in out


def test_commit_msg_that_accepts_everything(kit):
    replace_script(kit, "git-hooks/commit-msg", "#!/bin/sh\nexit 0\n")
    rc, out = check(kit)
    assert rc == 1
    assert (
        "commit-msg: a non-conventional message gave 'accept', expected 'reject'" in out
    )


def test_pre_push_that_accepts_main(kit):
    replace_script(kit, "git-hooks/pre-push", "#!/bin/sh\nexit 0\n")
    rc, out = check(kit)
    assert rc == 1
    assert "pre-push: push to main gave 'accept', expected 'reject'" in out


# ---------------------------------------------------------------- settings


def test_hook_entry_removed_from_settings(kit):
    def drop(d):
        for g in d["hooks"]["PreToolUse"]:
            g["hooks"] = [
                h
                for h in g["hooks"]
                if not h["command"].endswith("block-bare-repo-markers.py")
                and not h["command"].endswith("bash-guard.py")
            ]

    edit_json(kit, "settings.json", drop)
    rc, out = check(kit, "--quick")
    assert rc == 1
    wired = "kit hook no longer wired: PreToolUse"
    assert f"{wired} Edit|Write -> block-bare-repo-markers.py" in out
    assert f"{wired} Bash -> bash-guard.py" in out


@pytest.mark.parametrize("rule", ["Read(.env.*)", "mcp__serena__serena_repl"])
def test_deny_rule_removed(kit, rule):
    edit_json(kit, "settings.json", lambda d: d["permissions"]["deny"].remove(rule))
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert f"[fail] settings.json: 1 kit deny rule missing: {rule}" in out


def test_ask_rule_removed_is_a_warning(kit):
    edit_json(kit, "settings.json", lambda d: d["permissions"]["ask"].pop())
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert "[warn] settings.json: 1 kit ask rule missing" in out


def test_attribution_switched_back_on(kit):
    edit_json(kit, "settings.json", lambda d: d.pop("attribution"))
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert "[fail] settings.json: attribution not disabled" in out


def test_invalid_settings_json(kit):
    (kit["home"] / "settings.json").write_text("{not json")
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] settings.json: unreadable" in out


def test_missing_settings_json(kit):
    (kit["home"] / "settings.json").unlink()
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert "[fail] settings.json: missing" in out


def test_serena_without_tools_warns_once_and_keeps_config_private(kit):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(serena=True))
    servers = {
        "serena": {"args": ["start-mcp-server", "PLANTED_ARG"]},
        "PLANTED_SERVER": {"args": ["--agent-interface", "tools"]},
    }
    config = kit["user"] / ".claude.json"
    config.write_text(json.dumps({"mcpServers": servers}))
    rc, out = check(kit)
    assert rc == 0 and out.count("[warn]") == 1, out
    assert "[warn] serena" in out and "--agent-interface tools" in out
    assert "fix: upgrade serena" in out and "run the installer again" in out
    assert "PLANTED" not in out

    servers["serena"]["args"] += ["--agent-interface", "repl", "tools"]
    config.write_text(json.dumps({"mcpServers": servers}))
    rc, out = check(kit, "--quick", "--json")
    assert rc == 0 and "PLANTED" not in out, out
    assert json.loads(out)["counts"]["warn"] == 1


@pytest.mark.parametrize(
    ("enabled", "args"),
    [
        (
            True,
            ["start-mcp-server", "--agent-interface", "tools", "--project-from-cwd"],
        ),
        (False, ["start-mcp-server"]),
        ("true", ["start-mcp-server"]),
    ],
)
def test_serena_with_tools_or_skipped_is_quiet(kit, enabled, args):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(serena=enabled))
    config = {"mcpServers": {"serena": {"args": args}}}
    (kit["user"] / ".claude.json").write_text(json.dumps(config))
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[warn]" not in out, out


@pytest.mark.parametrize(
    "data",
    [
        None,
        "directory",
        b"{PLANTED",
        b"\xff",
        b"{}",
        b'{"mcpServers":[]}',
        b'{"mcpServers":{"serena":{"args":"PLANTED"}}}',
        b'{"mcpServers":{"serena":{"args":[null]}}}',
    ],
)
def test_serena_without_readable_registration_is_quiet(kit, data):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: m.update(serena=True))
    path = kit["user"] / ".claude.json"
    if data == "directory":
        path.mkdir()
    elif data is not None:
        path.write_bytes(data)
    rc, out = check(kit, "--quick")
    assert rc == 0 and "[warn]" not in out and "PLANTED" not in out, out


# ---------------------------------------------------------------- git


def test_hooks_path_changed_since_install(kit):
    git_config(kit, "--global", "core.hooksPath", "/elsewhere")
    rc, out = check(kit, "--quick")
    assert rc == 1
    assert "was the kit's when it was installed and is now /elsewhere" in out
    assert f"fix: git config --global core.hooksPath {kit['home']}/git-hooks" in out


def test_hooks_path_never_enabled_is_not_a_problem(kit):
    git_config(kit, "--global", "--unset", "core.hooksPath")
    edit_json(kit, "pipelinekit/manifest.json", lambda d: d.update(hooks_path=""))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert "[info] global core.hooksPath is unset (kit git hooks inactive)" in out


def test_repository_with_its_own_hooks_path(kit, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=kit["env"])
    git_config(kit, "core.hooksPath", ".husky", cwd=tmp_path)
    rc, out = check(kit, cwd=tmp_path)
    assert rc == 0, out
    assert "[warn] this repository sets its own core.hooksPath (.husky)" in out


HIGH_RISK_INFO = (
    "[info] High risk: claude/hooks/, scripts/install.sh (CLAUDE.md:1; the judge "
    "loop reads it from the base branch)"
)


def repo_with(kit, tmp_path, text):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=kit["env"])
    (tmp_path / "CLAUDE.md").write_text(text)
    return tmp_path


@pytest.mark.parametrize("flags", [(), ("--quick",)])
def test_the_project_high_risk_line_is_shown(kit, tmp_path, flags):
    repo = repo_with(kit, tmp_path, "High risk: claude/hooks/, scripts/install.sh\n")
    rc, out = check(kit, *flags, cwd=repo)
    assert rc == 0, out
    assert HIGH_RISK_INFO in out


def test_the_project_second_family_line_is_shown(kit, tmp_path):
    repo = repo_with(kit, tmp_path, "# Project\n\nSecond family: Codex\n")
    rc, out = check(kit, "--quick", cwd=repo)
    assert rc == 0, out
    assert (
        "[info] Second family: codex (CLAUDE.md:3; the judge loop reads it from the "
        "base branch)"
    ) in out


@pytest.mark.parametrize(
    "text", ["```\nHigh risk: claude/hooks/\n```\n", "# Project\n", "High risk:\n"]
)
def test_no_project_line_shows_nothing(kit, tmp_path, text):
    repo = repo_with(kit, tmp_path, text)
    rc, out = check(kit, "--quick", cwd=repo)
    assert rc == 0, out
    assert "High risk" not in out
    _, plain = check(kit, "--quick", cwd=kit["root"])
    assert out.count("[warn]") == plain.count("[warn]")
    assert out.count("[fail]") == plain.count("[fail]")


def test_outside_a_repository_no_project_line_is_shown(kit, tmp_path):
    (tmp_path / "CLAUDE.md").write_text("High risk: a.py\n")
    rc, out = check(kit, "--quick", cwd=tmp_path)
    assert rc == 0, out
    assert "High risk" not in out


def test_the_kit_names_its_own_high_risk_paths():
    lines = [
        line
        for line in (REPO / "CLAUDE.md").read_text().splitlines()
        if line.startswith("High risk: ")
    ]
    assert len(lines) == 1
    for path in (
        "claude/hooks/bash-guard.py",
        "claude/config/never-stage.txt",
        "claude/git-hooks/",
        "claude/skills/ship/ship_gates.py",
        "claude/skills/ship/ship_judged.py",
        "claude/skills/ship/ship_base.py",
        "claude/agents/",
        "claude/skills/judge-loop/loop*.py",
    ):
        assert path in lines[0].removeprefix("High risk: ").split(", ")
    # Every file that decides whether T3 runs or which model it starts on.
    for name in ("tiers", "rounds", "start", "text", "state"):
        path = f"claude/skills/judge-loop/loop_{name}.py"
        assert (REPO / path).is_file()
        assert fnmatch.fnmatchcase(path, "claude/skills/judge-loop/loop*.py")


# ---------------------------------------------------------------- output


def test_json_report(kit):
    rc, out = check(kit, "--json")
    assert rc == 0, out
    d = json.loads(out)
    assert set(d) == {
        "schema",
        "home",
        "mode",
        "kit",
        "healthy",
        "counts",
        "repair",
        "results",
        "update",
        "activity",
    }
    assert d["update"] == {"state": "off", "reason": "switched-off"}
    assert d["healthy"] is True and d["mode"] == "full"
    assert d["counts"]["fail"] == 0 and d["counts"]["pass"] > 20
    assert "checkout" not in d["kit"], "the repair command names it"
    assert re.fullmatch(r"[0-9a-f]{40}", d["kit"]["commit"])
    assert all({"section", "level", "msg"} <= set(r) for r in d["results"])
    assert {r["section"] for r in d["results"]} == {
        "install",
        "drift",
        "probe",
        "environment",
        "project",
        "update",
        "activity",
    }


def test_json_report_of_a_broken_install(kit):
    (kit["home"] / "hooks" / "post-edit-format.py").unlink()
    rc, out = check(kit, "--json", "--quick")
    d = json.loads(out)
    assert rc == 1 and d["healthy"] is False and d["mode"] == "quick"
    assert d["counts"]["fail"] >= 1
    assert not any(r["section"] == "probe" for r in d["results"])


def test_exit_zero_still_reports_the_problem(kit):
    (kit["home"] / "hooks" / "bash-guard.py").unlink()
    rc, out = check(kit, "--exit-zero")
    assert rc == 0
    assert "[fail] hook missing: bash-guard.py" in out


def test_messages_are_one_printable_line():
    assert check_py.clean("a\x1b[31mb\nc\td") == "a [31mb c d"
    assert len(check_py.clean("x" * 999)) == 300


def test_remote_url_loses_its_credentials():
    strip = check_py.without_credentials
    assert (
        strip("https://user:token@example.com/o/r.git") == "https://example.com/o/r.git"
    )
    assert strip("https://example.com/o/r.git") == "https://example.com/o/r.git"
    assert strip("git@example.com:o/r.git") == "git@example.com:o/r.git"
    for url in (
        "https://user:pass/word@example.com/o/r.git",
        "https://token@example.com/o/r.git?x=1#y",
        "https://example.com/o/r.git;tok=1",
        "https://example.com/o/r.git%3Ftok=1",
        "https://example.com/o/r.git%23tok",
    ):
        assert strip(url) == "https://example.com/o/r.git", url


# ---------------------------------------------------------------- manifest


def test_manifest_describes_the_install(kit):
    m = json.loads((kit["home"] / "pipelinekit" / "manifest.json").read_text())
    assert m["schema"] == check_py.SCHEMA
    assert m["checkout"] == str(REPO)
    assert m["hooks_path"] == f"{kit['home']}/git-hooks"
    assert m["skills"] == sorted(check_py.KIT_SKILLS)
    files = m["files"]
    for rel in (
        "hooks/bash-guard.py",
        "git-hooks/pre-push",
        "git-hooks/pre-merge-commit",
        "skills/kit/check.py",
        "skills/kit/SKILL.md",
        "config/never-stage.txt",
        "CLAUDE.md",
        "agents/kit-planner.md",
        "agents/kit-builder.md",
        "agents/kit-judge.md",
        "agents/kit-strong-judge.md",
        "agents/kit-sweeper.md",
    ):
        assert rel in files
    assert all(files.values()), "a file was listed but not installed"
    assert not any("/tests/" in rel for rel in files), "a test file is listed"
    exe = m["executable"]
    for rel in (
        "hooks/bash-guard.py",
        "git-hooks/pre-push",
        "skills/kit/check.py",
        "skills/ship/ship.py",
        "skills/judge-loop/loop.py",
    ):
        assert rel in exe
    assert set(exe) <= set(files)
    assert not any(rel.endswith("/SKILL.md") for rel in exe)
    assert not any(
        "__pycache__" in rel or "/tests/" in rel
        for rel in files
        if rel.startswith("hooks/")
    )
    assert len(m["settings"]["hooks"]) == KIT_HOOK_ENTRIES
    assert "Read(.env)" in m["settings"]["deny"]


def test_skill_list_matches_the_repo_and_the_installer():
    in_repo = sorted(
        p.name
        for p in (REPO / "claude" / "skills").iterdir()
        if (p / "SKILL.md").is_file()
    )
    assert list(check_py.KIT_SKILLS) == in_repo
    text = (REPO / "scripts" / "install.sh").read_text()
    listed = re.search(r"^KIT_SKILLS=\(([^)]*)\)", text, re.M).group(1).split()
    assert sorted(listed) == in_repo


def test_only_a_folder_with_skill_md_counts_as_a_skill(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    src = tmp_path / "repo" / "claude"
    for d in ("hooks", "git-hooks", "config", "skills/kept", "skills/bare"):
        (src / d).mkdir(parents=True)
    (src / "config" / "settings.template.json").write_text("{}\n")
    (src / "skills" / "kept" / "SKILL.md").write_text("kept\n")
    (src / "skills" / "kept" / "tool.py").write_text("")
    (src / "skills" / "bare" / "tool.py").write_text("")
    repo = str(tmp_path / "repo")
    assert check_py.skill_dirs(repo) == ["kept"]
    skills = [f for f in check_py.kit_files(repo) if f.startswith("skills/")]
    assert skills == ["skills/kept/SKILL.md", "skills/kept/tool.py"]
    m = json.loads(
        Path(check_py.write_manifest(repo, str(tmp_path / "home"))).read_text()
    )
    assert m["skills"] == ["kept"]
    assert [f for f in m["files"] if f.startswith("skills/")] == skills


def test_the_tests_of_a_listed_skill_are_no_kit_files(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    src = tmp_path / "repo" / "claude"
    for d in ("hooks", "git-hooks", "config", "skills/judge-loop/tests/fixtures"):
        (src / d).mkdir(parents=True)
    for d in ("skills/docs-writer/tests", "skills/judge-loop/lib/tests"):
        (src / d).mkdir(parents=True)
    (src / "config" / "settings.template.json").write_text("{}\n")
    for rel in (
        "judge-loop/SKILL.md",
        "judge-loop/loop.py",
        "judge-loop/lib/tests/kept.py",
        "judge-loop/tests/conftest.py",
        "judge-loop/tests/test_loop.py",
        "judge-loop/tests/fixtures/case.json",
        "docs-writer/SKILL.md",
        "docs-writer/tests/test_render.sh",
    ):
        (src / "skills" / rel).write_text("")
    repo = str(tmp_path / "repo")
    skills = [f for f in check_py.kit_files(repo) if f.startswith("skills/")]
    # No tests/ folder is installed, at any depth, as the installer drops them.
    assert skills == [
        "skills/docs-writer/SKILL.md",
        "skills/judge-loop/SKILL.md",
        "skills/judge-loop/loop.py",
    ]


def test_agent_list_matches_the_repo_and_the_installer():
    in_repo = sorted(p.name for p in (REPO / "claude" / "agents").iterdir())
    assert sorted(check_py.KIT_AGENTS) == in_repo
    text = (REPO / "scripts" / "install.sh").read_text()
    listed = re.search(r"^KIT_AGENTS=\(([^)]*)\)", text, re.M).group(1).split()
    assert sorted(listed) == in_repo
    assert len(set(listed)) == len(listed)


def test_hook_lists_match_the_repo():
    hooks = sorted(
        p.name
        for p in (REPO / "claude" / "hooks").iterdir()
        if p.is_file() and p.suffix in (".py", ".sh")
    )
    assert sorted(check_py.HOOKS + check_py.HELPERS) == hooks
    git_hooks = sorted(p.name for p in (REPO / "claude" / "git-hooks").iterdir())
    assert sorted(check_py.GIT_HOOKS) == git_hooks


def test_environment_covers_what_the_ship_skill_needs(kit):
    rc, out = check(kit, "--verbose")
    assert rc == 0, out
    assert re.search(r"\[pass\] gh: \S|\[info\] gh not installed", out)
    if "[info] gh not installed" not in out:
        assert re.search(
            r"\[pass\] gh: logged in|\[info\] gh (is not logged in|auth status)", out
        )
    assert re.search(
        r"\[pass\] playwright: \S|\[info\] playwright (not installed|\S+ is installed)",
        out,
    )
    rc, out = check(kit, "--verbose", "--quick")
    # Only the report lines count: the header names the branch of the install.
    assert rc == 0 and not re.search(r"(?im)^ +\[\w+\] .*playwright", out)


def test_a_program_that_fails_on_its_version_does_not_pass(kit, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text("#!/bin/sh\necho 'panic: runtime error'\nexit 2\n")
    gh.chmod(0o755)
    path = f"{bin_dir}{os.pathsep}{kit['env']['PATH']}"
    rc, out = check(kit, "--verbose", env={"PATH": path})
    assert "[warn] gh --version failed (exit 2)" in out, out
    assert "[pass] gh:" not in out
    assert "panic" not in out


PLUGIN_LINE = "frontend-design is also enabled"


def plugin_lines(out):
    return [ln for ln in out.splitlines() if PLUGIN_LINE in ln]


def enable_plugins(kit, plugins):
    edit_json(kit, "settings.json", lambda d: d.update(enabledPlugins=plugins))


def test_duplicate_frontend_design_plugin_is_one_info_line(kit):
    key = "frontend-design@claude-plugins-official"
    enable_plugins(kit, {key: True})
    for args in ((), ("--quick",)):
        rc, out = check(kit, *args)
        assert rc == 0, out
        (line,) = plugin_lines(out)
        assert line.startswith("  [info] ") and "/plugin" in line
        assert line.endswith(f"Plugin: {key}")
    rc, out = check(kit, "--json")
    d = json.loads(out)
    assert rc == 0 and d["healthy"] is True
    (item,) = [r for r in d["results"] if PLUGIN_LINE in r["msg"]]
    assert item["level"] == "info" and item["section"] == "environment"
    assert len(item["msg"]) <= 300
    # The fixed text and the longest line it can make stay below clean()'s limit.
    note = check_py.DESIGN_PLUGIN_NOTE
    assert item["msg"] == f"{note} Plugin: {key}"
    assert len(note) == 221 and len(f"{note} Plugin: ") == 230
    assert len(f"{note} Plugin: {'x' * 40} and 9999 more") == 284

    enable_plugins(kit, {"frontend-design@y": True, "frontend-design@x": True})
    (line,) = plugin_lines(check(kit, "--quick")[1])
    assert line.endswith("Plugin: frontend-design@x and 1 more")

    # A key that is not exactly name@marketplace is not counted, nor repeated.
    odd = "frontend-design@x PLANTED words"
    enable_plugins(kit, {odd: True})
    for args in (("--quick",), ("--quick", "--json")):
        rc, out = check(kit, *args)
        assert rc == 0 and "PLANTED" not in out, out
        assert not plugin_lines(out)

    enable_plugins(kit, {odd: True, "frontend-design@x": True})
    rc, out = check(kit, "--quick")
    assert "PLANTED" not in out
    (line,) = plugin_lines(out)
    assert line.endswith("Plugin: frontend-design@x")

    # A valid key too long to repeat is counted.
    enable_plugins(kit, {"frontend-design@" + "a" * 25: True})
    (line,) = plugin_lines(check(kit, "--quick")[1])
    assert "/plugin" in line
    assert line.endswith("Plugin entries: 1") and "a" * 25 not in line

    longest = "frontend-design@" + "a" * 24
    assert len(longest) == 40
    enable_plugins(kit, {longest: True})
    (line,) = plugin_lines(check(kit, "--quick")[1])
    assert line.endswith(f"Plugin: {longest}")


@pytest.mark.parametrize(
    "plugins",
    [
        {"other@x": True},
        {"frontend-design@x": False},
        {"frontend-design@x": "true"},
        {"frontend-design@x": 1},
        ["frontend-design@x"],
        "frontend-design@x",
        {"frontend-design-system@x": True},
        {"my-frontend-design@x": True},
        {"frontend-design@claude-plugins-official ": True},
        {"frontend-design@": True},
        {"frontend-design": True},
        {"frontend-design@x\n": True},
        {"frontend-design@x/y": True},
    ],
    ids=[
        "absent",
        "false",
        "string",
        "one",
        "list",
        "text",
        "longer-name",
        "prefixed-name",
        "trailing-space",
        "no-marketplace",
        "bare-name",
        "trailing-newline",
        "slash",
    ],
)
def test_no_plugin_line_otherwise(kit, plugins):
    enable_plugins(kit, plugins)
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert not plugin_lines(out)


def test_no_plugin_line_without_the_kit_copy(kit):
    enable_plugins(kit, {"frontend-design@claude-plugins-official": True})
    (kit["home"] / "skills" / "frontend-design" / "SKILL.md").unlink()
    for args in ((), ("--quick",)):
        rc, out = check(kit, *args)
        assert rc == 1
        assert "[fail] skill missing: frontend-design" in out
        assert not plugin_lines(out)
        assert "two copies" not in out


def test_no_plugin_line_with_unreadable_settings(kit):
    (kit["home"] / "settings.json").write_text("{not json")
    rc, out = check(kit)
    assert rc == 1
    assert "[fail] settings.json: unreadable" in out
    assert not plugin_lines(out)
