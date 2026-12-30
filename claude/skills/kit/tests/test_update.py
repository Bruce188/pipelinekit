"""update.py: lists what origin has, and updates only to what it listed."""

import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1]
REPO = KIT.parents[2]

sys.path.insert(0, str(KIT))
_spec = importlib.util.spec_from_file_location("kit_update", KIT / "update.py")
update_py = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update_py)

SKIP = shutil.ignore_patterns(
    ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules", "docs"
)


def run_git(env, cwd, *args):
    p = subprocess.run(
        [
            "git",
            "-C",
            str(cwd),
            "-c",
            "user.name=Test User",
            "-c",
            "user.email=test@example.com",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """A kit checkout with a local origin and an install made from it."""
    root = tmp_path_factory.mktemp("update")
    live = root / "live"
    user, work, origin = live / "home", live / "work", live / "origin.git"
    user.mkdir(parents=True)
    shutil.copytree(REPO, work, ignore=SKIP)
    # A gitleaks on PATH, so the installer has no warning of its own here.
    tools = root / "bin"
    tools.mkdir()
    (tools / "gitleaks").write_text("#!/bin/sh\necho 8.0.0\n")
    (tools / "gitleaks").chmod(0o755)
    env = dict(
        os.environ,
        PATH=f"{tools}{os.pathsep}{os.environ['PATH']}",
        HOME=str(user),
        CLAUDE_HOME=str(user / ".claude"),
        USER_NAME="Test User",
        USER_EMAIL="test@example.com",
        GIT_CONFIG_GLOBAL=str(user / ".gitconfig"),
        GIT_CONFIG_NOSYSTEM="1",
        XDG_CONFIG_HOME=str(user / ".config"),
    )
    for k in (
        "ALLOW_MAIN_PUSH",
        "PIPELINEKIT_ALLOW_SECRET",
        "PIPELINEKIT_GIT_HOOKS",
        "PIPELINEKIT_STATE_DIR",
        "PIPELINEKIT_LOG",
        "PIPELINEKIT_SESSION_CHECK",
        "PIPELINEKIT_UPDATE_CHECK",
        "CLAUDE_INSTALL_SKIP_SERENA",
        "XDG_STATE_HOME",
        "GH_CONFIG_DIR",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "GH_HOST",
    ):
        env.pop(k, None)
    run_git(env, live, "init", "-q", "--bare", "-b", "main", str(origin))
    run_git(env, work, "init", "-q", "-b", "main")
    run_git(env, work, "add", "-A")
    run_git(env, work, "commit", "-qm", "feat: the kit")
    run_git(env, work, "remote", "add", "origin", str(origin))
    run_git(env, work, "push", "-q", "origin", "main")
    p = subprocess.run(
        ["bash", str(work / "scripts" / "install.sh"), "--no-serena", "--git-hooks"],
        capture_output=True,
        text=True,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    shutil.copytree(live, root / "template", symlinks=True)
    return {"root": root, "live": live, "env": env}


class Kit:
    def __init__(self, template):
        self.env = template["env"]
        self.live = template["live"]
        self.work = self.live / "work"
        self.origin = self.live / "origin.git"
        self.home = self.live / "home" / ".claude"
        self.script = self.home / "skills" / "kit" / "update.py"

    def git(self, cwd, *args):
        return run_git(self.env, cwd, *args)

    def head(self):
        return self.git(self.work, "rev-parse", "HEAD")

    def manifest(self):
        return json.loads((self.home / "pipelinekit" / "manifest.json").read_text())

    def edit_manifest(self, **change):
        path = self.home / "pipelinekit" / "manifest.json"
        data = json.loads(path.read_text())
        data.update(change)
        path.write_text(json.dumps(data, indent=2))

    def update(self, *args, env=None):
        p = subprocess.run(
            [sys.executable, str(self.script), *args],
            capture_output=True,
            text=True,
            env=dict(self.env, **(env or {})),
            cwd=self.live,
        )
        out = p.stdout + p.stderr
        # The result line is the last line of stdout; the installer's warnings
        # (no gitleaks on this machine, say) arrive on stderr after it.
        said = p.stdout.strip().splitlines() or p.stderr.strip().splitlines()
        return p.returncode, out, (said or [""])[-1]

    def push(self, subject="feat: more", change=None):
        """Somebody else pushes a commit; `change(clone)` edits the kit."""
        other = self.live / "other"
        if not other.exists():
            self.git(self.live, "clone", "-q", str(self.origin), str(other))
        if change:
            change(other)
        else:
            n = len(list(other.iterdir()))
            (other / f"note{n}.txt").write_text("x\n")
        self.git(other, "add", "-A")
        self.git(other, "commit", "-qm", subject)
        self.git(other, "push", "-q", "origin", "main")
        return self.git(other, "rev-parse", "HEAD")

    def installed(self):
        return {
            str(p.relative_to(self.home)): p.read_bytes()
            for p in sorted(self.home.rglob("*"))
            if p.is_file()
        }


@pytest.fixture
def kit(template):
    shutil.rmtree(template["live"])
    shutil.copytree(template["root"] / "template", template["live"], symlinks=True)
    return Kit(template)


BY_HAND = "By hand: bash {work}/scripts/install.sh --git-hooks --no-serena"


def partly(old, new, installer, self_check):
    """The last line of an update whose checkout moved but whose install did
    not finish; `self_check` is a regular expression."""
    return (
        re.escape(
            f"Partly updated {old[:7]} -> {new[:7]}: the checkout is at {new[:7]} "
            "but the install did not finish; run the command on the By hand "
            f"line. Installer: {installer}. Self-check: "
        )
        + self_check
        + r"\."
    )


def bump_version(clone):
    (clone / "VERSION").write_text("9.9.9\n")


def test_plan_when_up_to_date(kit):
    rc, out, last = kit.update("plan")
    assert rc == 0, out
    assert last == f"Up to date: this install is at origin/main ({kit.head()[:7]})."


def test_plan_lists_the_new_commits_and_changes_nothing(kit):
    before, head = kit.installed(), kit.head()
    kit.push("feat: first new thing")
    new = kit.push("fix: second new thing")
    rc, out, last = kit.update("plan")
    assert rc == 0, out
    assert f"Installed: {head[:7]} (main)" in out
    assert f"Remote:    {new[:7]} (origin/main)" in out
    assert "feat: first new thing" in out and "fix: second new thing" in out
    assert last == (
        f"Update available: 2 commits. Apply with: python3 {kit.script} "
        f"apply --to {new}"
    )
    assert kit.head() == head and kit.installed() == before


def test_apply_updates_checkout_and_install(kit):
    old = kit.head()
    with (kit.work / ".git/info/exclude").open("a") as rules:
        rules.write("\n/local.log\n")
    local = kit.work / "local.log"
    local.write_text("mine")
    new = kit.push("feat: version nine", bump_version)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 0, out
    assert last == f"Updated {old[:7]} -> {new[:7]}. Self-check: healthy."
    assert kit.head() == new and local.read_text() == "mine"
    m = kit.manifest()
    assert m["commit"] == new and m["version"] == "9.9.9"
    # What was chosen at install time stays: git hooks on, no serena.
    assert m["hooks_path"] == f"{kit.home}/git-hooks" and m["serena"] is False
    assert "serena: skipped" in out
    assert not (kit.live / "home" / ".claude.json").exists()
    rc, out, last = kit.update("plan")
    assert rc == 0 and last.startswith("Up to date: "), out


def test_apply_before_cloud_session_start_is_healthy(kit):
    new = kit.push("feat: version nine", bump_version)
    rc, out, last = kit.update(
        "apply",
        "--to",
        new,
        env={"CLAUDE_CODE_REMOTE": "true", "CLAUDE_CODE_SESSION_ID": "new-session"},
    )
    assert rc == 0, out
    assert last.endswith("Self-check: healthy."), out


def test_apply_names_the_installer_warning_on_its_last_line(kit):
    # A line of the user's own in the user-level CLAUDE.md: the installer keeps
    # it under "## Local" and warns that it moved it there.
    claude_md = kit.home / "CLAUDE.md"
    text = claude_md.read_text().replace(
        "## GitHub (when the repo has a GitHub remote)\n",
        "## GitHub (when the repo has a GitHub remote)\n\nMerges: ask first\n",
    )
    claude_md.write_text(text)
    old = kit.head()
    new = kit.push("feat: version nine", bump_version)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 0, out
    assert re.fullmatch(
        re.escape(
            f"Updated {old[:7]} -> {new[:7]}. Self-check: healthy. Installer "
            "warning: CLAUDE.md: kept 1 line of yours that the kit's template does "
            "not have; it is now under '## Local' at the end of the file (the "
            f"old file is in {kit.home}/CLAUDE.md.bak-"
        )
        + r"\d{8}-\d{6}\): 'Merges: ask first'\.",
        last,
    ), last
    assert claude_md.read_text().endswith("\n## Local\n\nMerges: ask first\n")
    # The installer's own lines are shown above it.
    assert "[install] backed up CLAUDE.md -> CLAUDE.md.bak-" in out


def test_a_partly_updated_line_names_the_installer_warning(kit):
    def warn_and_fail(clone):
        scripts = clone / "scripts"
        (scripts / "install.sh").write_text(
            "#!/bin/bash\necho '[install][warn] serena: not registered.'\nexit 3\n"
        )

    old = kit.head()
    new = kit.push("feat: an installer that warns and fails", warn_and_fail)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1, out
    assert last.endswith(" Installer warning: serena: not registered."), last
    assert re.match(partly(old, new, "failed (exit 3)", r"[^.]+"), last), last


def test_the_installer_output_is_kept_when_it_does_not_finish(monkeypatch, capsys):
    monkeypatch.setattr(update_py, "INSTALL_TIMEOUT", 1)
    rc, said = update_py.run_installer(
        ["sh", "-c", "echo '[install][warn] slow.'; printf 'no newline'; sleep 30"],
        "/nonexistent-home",
    )
    assert rc is None
    assert said == "[install][warn] slow.\nno newline\n"
    assert capsys.readouterr().out == said
    assert update_py.installer_warnings(said) == " Installer warning: slow."
    assert update_py.run_installer(["/nonexistent/install.sh"], "/h") == (None, "")


def test_an_interrupted_update_ends_the_installer(monkeypatch):
    started = []

    class Interrupted(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

        def wait(self, timeout=None):
            if timeout == update_py.INSTALL_TIMEOUT:
                raise KeyboardInterrupt  # Ctrl-C while the installer runs
            return super().wait(timeout)

    monkeypatch.setattr(update_py.subprocess, "Popen", Interrupted)
    with pytest.raises(KeyboardInterrupt):
        update_py.run_installer(["sleep", "30"], "/nonexistent-home")
    assert started[0].wait(timeout=5) == -signal.SIGKILL


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_a_timeout_ends_all_the_installer_started(monkeypatch, tmp_path):
    note = tmp_path / "child.pid"
    monkeypatch.setattr(update_py, "INSTALL_TIMEOUT", 1)
    rc, _ = update_py.run_installer(
        ["sh", "-c", f"sleep 60 & echo $! > {note}; sleep 60"], "/nonexistent-home"
    )
    assert rc is None
    pid = int(note.read_text())
    for _ in range(50):
        if gone(pid):
            break
        time.sleep(0.1)
    assert gone(pid), "a child of the installer outlived the timeout"


def test_nothing_a_left_child_says_comes_after_the_result(monkeypatch, capsys):
    started = time.monotonic()
    rc, said = update_py.run_installer(
        ["sh", "-c", "echo done; (sleep 8; echo late) &"], "/nonexistent-home"
    )
    assert rc == 0 and said == "done\n"
    time.sleep(max(0.0, 9 - (time.monotonic() - started)))
    assert capsys.readouterr().out == "done\n"


def test_the_installer_runs_in_the_checkout(tmp_path, capsys):
    rc, said = update_py.run_installer(["pwd"], "/nonexistent-home", str(tmp_path))
    assert (rc, said) == (0, f"{tmp_path}\n")


def test_installer_warnings_are_named_on_one_line():
    said = "".join(
        f"[install][warn] warning {n}.\n[install] fine\n" for n in range(1, 8)
    )
    assert update_py.installer_warnings("[install] all fine\n") == ""
    assert update_py.installer_warnings(said) == (
        " Installer warnings (7): warning 1; warning 2; warning 3; warning 4; "
        "warning 5; warning 6; warning 7."
    )


def test_apply_after_a_pull_by_hand(kit):
    old = kit.head()
    new = kit.push("feat: version nine", bump_version)
    kit.git(kit.work, "pull", "-q", "--ff-only", "origin", "main")
    rc, out, last = kit.update("plan")
    assert rc == 0 and f"Checkout:  {new[:7]}" in out, out
    assert last.startswith("Update available: 1 commit. Apply with: ")
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 0, out
    assert last == f"Updated {old[:7]} -> {new[:7]}. Self-check: healthy."
    assert kit.manifest()["version"] == "9.9.9"


def test_apply_refuses_when_origin_moved_on(kit):
    before, head = kit.installed(), kit.head()
    shown = kit.push("feat: shown in the plan")
    later = kit.push("feat: pushed after the plan")
    rc, out, last = kit.update("apply", "--to", shown)
    assert rc == 1, out
    assert last == (
        f"Not updated: origin/main is at {later[:7]} now, not at {shown[:7]}; "
        "run the plan again."
    )
    assert kit.head() == head and kit.installed() == before


def refused(kit, reason):
    """Plan and apply both refuse with `reason` and leave everything as it was."""
    before, head = kit.installed(), kit.head()
    new = kit.push()
    rc, out, last = kit.update("plan")
    assert rc == 1 and last == f"Cannot update: {reason}.", out
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1 and last == f"Not updated: {reason}.", out
    assert kit.head() == head and kit.installed() == before


def test_refuses_uncommitted_changes(kit):
    with open(kit.work / "VERSION", "a") as f:
        f.write("mine\n")
    refused(kit, "the checkout has uncommitted changes")
    assert (kit.work / "VERSION").read_text().endswith("mine\n")


def test_refuses_another_branch(kit):
    kit.git(kit.work, "switch", "-q", "-c", "mine")
    refused(kit, "the checkout is on mine, this install was made from main")


def test_refuses_own_commits(kit):
    (kit.work / "mine.txt").write_text("x\n")
    kit.git(kit.work, "add", "mine.txt")
    kit.git(kit.work, "commit", "-qm", "feat: my own")
    refused(kit, "the checkout has commits that origin/main does not have")


def test_refuses_an_install_from_elsewhere(kit):
    kit.edit_manifest(commit="1" * 40)
    before = kit.installed()
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    assert last == (
        "Cannot update: this install was made from 1111111, which is not part "
        "of origin/main."
    )
    assert kit.installed() == before


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"checkout": "/no/such"}, "the checkout this install was made from is not"),
        ({"commit": ""}, "the install manifest names no commit"),
        ({"branch": ""}, "a checkout that was on no branch"),
        ({"branch": "-x"}, "the branch in the install manifest is not a name the"),
        # Names git does not allow are not sent to origin either.
        ({"branch": "feat..x"}, "the branch in the install manifest is not a name"),
        ({"branch": "a//b"}, "the branch in the install manifest is not a name"),
        ({"branch": ".x"}, "the branch in the install manifest is not a name"),
        ({"branch": "a/.x"}, "the branch in the install manifest is not a name"),
        ({"branch": "x.lock"}, "the branch in the install manifest is not a name"),
        ({"branch": "a.lock/b"}, "the branch in the install manifest is not a name"),
        ({"branch": "/x"}, "the branch in the install manifest is not a name"),
        ({"branch": "x/"}, "the branch in the install manifest is not a name"),
        ({"branch": "x."}, "the branch in the install manifest is not a name"),
    ],
)
def test_refuses_a_manifest_it_cannot_use(kit, change, reason):
    kit.edit_manifest(**change)
    rc, out, last = kit.update("plan")
    assert rc == 1 and last.startswith("Cannot update: ") and reason in last, out


def test_refuses_a_checkout_it_cannot_install_from(kit, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    kit.edit_manifest(checkout=str(plain))
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    assert last == (
        "Cannot update: the folder this install was made from is not a git checkout."
    )
    (plain / ".git").mkdir()
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    assert last == (
        "Cannot update: the checkout this install was made from has no "
        "scripts/install.sh; run the By hand line: git pull --ff-only in the "
        "checkout, then the installer."
    )
    assert f"By hand: git -C {plain} pull --ff-only origin main && " in out, out


@pytest.mark.parametrize("name", ["main", "feat/399-a.b", "v1.2+x", "_x", "a.locks"])
def test_branch_names_git_allows_are_taken(name):
    assert not update_py.check.branch_problem(name)


def test_an_update_that_deleted_the_installer_says_how_to_recover(kit):
    def drop_installer(clone):
        (clone / "scripts" / "install.sh").unlink()

    def restore_installer(clone):
        shutil.copy2(kit.live / "keep.sh", clone / "scripts" / "install.sh")

    shutil.copy2(kit.work / "scripts" / "install.sh", kit.live / "keep.sh")
    old = kit.head()
    dropped = kit.push("chore: drop the installer", drop_installer)
    rc, out, last = kit.update("apply", "--to", dropped)
    assert rc == 1 and last.startswith(f"Partly updated {old[:7]} -> "), out
    restored = kit.push("fix: bring the installer back", restore_installer)
    by_hand = (
        f"By hand: git -C {kit.work} pull --ff-only origin main && "
        f"bash {kit.work}/scripts/install.sh --git-hooks --no-serena"
    )
    for args, word in (
        (("plan",), "Cannot update"),
        (("apply", "--to", restored), "Not updated"),
    ):
        rc, out, last = kit.update(*args)
        assert rc == 1, out
        assert last == (
            f"{word}: the checkout this install was made from has no "
            "scripts/install.sh; run the By hand line: git pull --ff-only in the "
            "checkout, then the installer."
        ), last
        assert by_hand in out.splitlines(), out
        assert kit.head() == dropped
    # The line does what it says.
    p = subprocess.run(
        ["bash", "-c", by_hand.removeprefix("By hand: ")],
        capture_output=True,
        text=True,
        env=kit.env,
        stdin=subprocess.DEVNULL,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    rc, out, last = kit.update("plan")
    assert rc == 0 and last.startswith("Up to date: "), out


def test_a_signal_is_named_not_shown_as_a_negative_exit(monkeypatch, tmp_path):
    killed = "killed by signal 9 (SIGKILL)"
    assert update_py.installer_trouble(-signal.SIGKILL, str(tmp_path), "") == killed
    assert update_py.installer_trouble(3, str(tmp_path), "") == "failed (exit 3)"
    monkeypatch.setattr(update_py.check, "run", lambda *a, **k: (-9, "", ""))
    assert update_py.self_check(str(tmp_path)) == (f"did not run, {killed}", None)
    monkeypatch.setattr(update_py.check, "run", lambda *a, **k: (3, "", ""))
    assert update_py.self_check(str(tmp_path)) == ("did not run (exit 3)", None)


def test_refuses_without_a_manifest(kit):
    (kit.home / "pipelinekit" / "manifest.json").unlink()
    rc, out, last = kit.update("plan")
    assert rc == 1 and last.startswith("Cannot update: the install manifest is"), out


def test_origin_out_of_reach(kit):
    kit.git(kit.work, "remote", "set-url", "origin", str(kit.live / "gone.git"))
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    # A branch origin lacks has a reason of its own; this one is not it.
    assert (
        last == "Cannot update: origin could not be reached (offline or no access)."
    ), out


def test_subjects_are_single_cleaned_lines_and_capped(kit):
    for i in range(34):
        kit.push(f"feat: number {i}")
    kit.push("feat: colour \x1b[31mred\x1b[0m " + "long " * 60)
    rc, out, last = kit.update("plan")
    assert rc == 0 and "\x1b" not in out, out
    listed = [x for x in out.splitlines() if x.startswith("  ")]
    assert len(listed) == 31 and listed[-1] == "  and 5 more"
    assert all(len(x) <= 122 for x in listed)
    assert last.startswith("Update available: 35 commits. ")


SPLITS = "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"
STAYS = "\x9b", "\u202e", "\u200b", "\u2066", "\ufeff"


def test_no_character_in_a_subject_starts_a_new_line_or_hides(kit):
    for i, ch in enumerate(SPLITS + STAYS):
        kit.push(f"fix: number {i} before{ch}Up to date: after {i}")
    kit.push(b"fix: caf\xe9 in another encoding")
    rc, out, last = kit.update("plan")
    assert rc == 0, out
    listed = [x for x in out.splitlines() if x.startswith("  ")]
    assert len(listed) == len(SPLITS + STAYS) + 1, out
    assert sum("Up to date: after" in x for x in listed) == len(SPLITS + STAYS)
    assert any("fix: caf" in x for x in listed)
    assert not [ch for ch in out if not ch.isprintable() and ch != "\n"]
    assert last.startswith("Update available: 15 commits. ")


@pytest.mark.parametrize("checkout", ["", None, ".", "work"])
def test_a_checkout_that_is_no_full_path_is_never_the_current_directory(kit, checkout):
    kit.edit_manifest(checkout=checkout)
    new = kit.push()
    before = kit.installed()
    for args in (("plan",), ("apply", "--to", new)):
        p = subprocess.run(
            [sys.executable, str(kit.script), *args],
            capture_output=True,
            text=True,
            env=kit.env,
            cwd=kit.work if checkout != "work" else kit.live,
        )
        assert p.returncode == 1, p.stdout + p.stderr
        assert "the checkout this install was made from is not there" in p.stdout
    assert kit.git(kit.work, "rev-parse", "HEAD") != new
    assert not (kit.work / ".git" / "FETCH_HEAD").exists()
    assert kit.installed() == before


def test_an_install_that_went_in_but_fails_its_check_is_not_called_not_updated(kit):
    def open_guard(clone):
        guard = clone / "claude" / "hooks" / "bash-guard.py"
        guard.write_text("#!/usr/bin/env python3\nimport sys\n\nsys.exit(0)\n")

    old = kit.head()
    new = kit.push("feat: a guard that allows everything", open_guard)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1, out
    assert kit.manifest()["commit"] == new
    assert re.fullmatch(
        partly(old, new, "failed (exit 1)", r"\d+ problems?, run /kit"), last
    ), last
    assert BY_HAND.format(work=kit.work) in out.splitlines()


def test_an_installer_that_fails_after_its_work_is_not_called_a_clean_update(kit):
    def fail_late(clone):
        scripts = clone / "scripts"
        (scripts / "install.sh").rename(scripts / "install-real.sh")
        (scripts / "install.sh").write_text(
            '#!/bin/bash\nbash "$(dirname "$0")/install-real.sh" "$@"\nexit 7\n'
        )

    old = kit.head()
    new = kit.push("feat: an installer that fails at its end", fail_late)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1, out
    assert kit.manifest()["commit"] == new
    assert re.fullmatch(partly(old, new, "failed (exit 7)", "healthy"), last), last
    assert BY_HAND.format(work=kit.work) in out.splitlines()


def test_a_warning_in_the_new_install_is_not_called_healthy(kit, tmp_path):
    # The warning: the Bash sandbox is on while the kit denies the gh login
    # file. The self-check gives it only when gh is on PATH, so the test puts
    # one there instead of counting on the machine's (a sandboxed session may
    # not have it on PATH).
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text("#!/bin/sh\necho 'gh version 2.0.0 (test)'\n")
    (bin_dir / "gh").chmod(0o755)
    path = kit.home / "settings.json"
    settings = json.loads(path.read_text())
    settings["sandbox"] = {"enabled": True}
    path.write_text(json.dumps(settings, indent=2))
    old = kit.head()
    new = kit.push("feat: version nine", bump_version)
    rc, out, last = kit.update(
        "apply",
        "--to",
        new,
        env={"PATH": f"{bin_dir}{os.pathsep}{kit.env['PATH']}"},
    )
    assert rc == 0, out
    assert last == (
        f"Updated {old[:7]} -> {new[:7]}. Self-check: working, 1 warning, run /kit."
    )


def test_failed_installer_is_reported(kit):
    def break_installer(clone):
        (clone / "scripts" / "install.sh").write_text("#!/bin/sh\nexit 7\n")

    old = kit.head()
    new = kit.push("feat: broken installer", break_installer)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1, out
    assert kit.head() == new
    assert re.fullmatch(partly(old, new, "failed (exit 7)", ".+"), last), last
    # The command keeps what was chosen at install time and pastes as it is.
    assert BY_HAND.format(work=kit.work) in out.splitlines()


def test_an_installer_that_does_nothing_is_not_called_an_update(kit):
    def idle_installer(clone):
        (clone / "scripts" / "install.sh").write_text("#!/bin/sh\nexit 0\n")

    old = kit.head()
    new = kit.push("feat: an installer that does nothing", idle_installer)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1, out
    installer = f"exit 0, but the install manifest is not at {new[:7]}"
    assert re.fullmatch(partly(old, new, installer, ".+"), last), last
    assert BY_HAND.format(work=kit.work) in out.splitlines()


def test_a_self_check_that_does_not_run_is_not_called_an_update(kit):
    def check_without_json(clone):
        path = clone / "claude" / "skills" / "kit" / "check.py"
        text = path.read_text().replace(
            "from __future__ import annotations\n",
            "from __future__ import annotations\n\nimport sys as _sys\n\n"
            'if _sys.argv[1:] == ["--json", "--no-remote"]:\n'
            "    raise SystemExit(3)\n",
            1,
        )
        path.write_text(text)

    old = kit.head()
    new = kit.push("feat: a check that cannot report", check_without_json)
    rc, out, last = kit.update("apply", "--to", new)
    assert rc == 1, out
    assert kit.manifest()["commit"] == new
    assert last == (
        f"Partly updated {old[:7]} -> {new[:7]}: the installer finished but the "
        "self-check did not run (exit 3); run /kit, or the command on the By hand "
        "line if /kit cannot start."
    ), last
    assert BY_HAND.format(work=kit.work) in out.splitlines()


def test_a_check_py_that_does_not_load_says_how_to_recover(kit):
    def break_check(clone):
        path = clone / "claude" / "skills" / "kit" / "check.py"
        path.write_text(path.read_text() + "\ndef broken(:\n")

    def mend_check(clone):
        path = clone / "claude" / "skills" / "kit" / "check.py"
        path.write_text(path.read_text().replace("\ndef broken(:\n", ""))

    old = kit.head()
    broken = kit.push("feat: a check.py with a typo", break_check)
    rc, out, last = kit.update("apply", "--to", broken)
    assert rc == 1, out
    # The installer stops at the manifest, which it writes with check.py.
    did_not_run = re.escape("did not run (exit 1)")
    assert re.fullmatch(partly(old, broken, "failed (exit 1)", did_not_run), last), last
    by_hand = (
        f"By hand: git -C {kit.work} pull --ff-only origin main && "
        f"bash {kit.work}/scripts/install.sh --git-hooks --no-serena"
    )
    fixed = kit.push("fix: the typo", mend_check)
    for args, word in (
        (("plan",), "Cannot update"),
        (("apply", "--to", fixed), "Not updated"),
    ):
        rc, out, last = kit.update(*args)
        assert rc == 1, out
        assert re.fullmatch(
            rf"{word}: this install's check\.py could not be loaded "
            r"\(SyntaxError: .+\); run the By hand line: git pull --ff-only in "
            r"the checkout, then the installer\.",
            last,
        ), last
        assert by_hand in out.splitlines(), out
        assert kit.head() == broken
    # The line does what it says.
    p = subprocess.run(
        ["bash", "-c", by_hand.removeprefix("By hand: ")],
        capture_output=True,
        text=True,
        env=kit.env,
        stdin=subprocess.DEVNULL,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    rc, out, last = kit.update("plan")
    assert rc == 0 and last.startswith("Up to date: "), out
    assert kit.head() == fixed


@pytest.mark.parametrize(
    "move, where",
    [
        (("switch", "-q", "-c", "side"), "side"),
        (("switch", "-q", "--detach"), "no branch"),
    ],
)
def test_a_checkout_off_its_branch_is_switched_back_by_hand(kit, move, where):
    (kit.home / "skills" / "kit" / "check.py").write_text("raise SystemExit(2)\n")
    kit.git(kit.work, *move)
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    by_hand = (
        f"By hand: git -C {kit.work} switch main && "
        f"git -C {kit.work} pull --ff-only origin main && "
        f"bash {kit.work}/scripts/install.sh --git-hooks --no-serena"
    )
    assert by_hand in out.splitlines(), out
    assert last == (
        "Cannot update: this install's check.py could not be loaded (SystemExit: 2); "
        f"the checkout is on {where}, not main; run the By hand line: git switch "
        "main, git pull --ff-only in the checkout, then the installer."
    )
    if where != "side":
        return
    # The line does what it says.
    p = subprocess.run(
        ["bash", "-c", by_hand.removeprefix("By hand: ")],
        capture_output=True,
        text=True,
        env=kit.env,
        stdin=subprocess.DEVNULL,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    rc, out, last = kit.update("plan")
    assert rc == 0 and last.startswith("Up to date: "), out


def test_without_installer_options_the_last_line_names_the_choices(kit):
    (kit.home / "skills" / "kit" / "installer_options.py").unlink()
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    install = f"bash {kit.work}/scripts/install.sh"
    assert f"By hand: git -C {kit.work} pull --ff-only origin main && {install}" in (
        out.splitlines()
    ), out
    assert last.startswith(
        "Cannot update: this install's installer_options.py could not be loaded "
    ), last
    assert last.endswith(
        "; run the By hand line: git pull --ff-only in the checkout, then the "
        "installer, with --git-hooks or --no-git-hooks and, if serena was left "
        "out, --no-serena, as at install time."
    ), last


def test_a_check_py_that_does_not_load_without_a_manifest(kit):
    path = kit.home / "skills" / "kit" / "check.py"
    path.write_text("raise SystemExit(2)\n")
    (kit.home / "pipelinekit" / "manifest.json").unlink()
    rc, out, last = kit.update("plan")
    assert rc == 1, out
    assert last == (
        "Cannot update: this install's check.py could not be loaded (SystemExit: 2); "
        "run git pull --ff-only in the checkout this install was made from, then "
        "its scripts/install.sh."
    )
    assert "By hand:" not in out


@pytest.mark.parametrize(
    "to", ["", "abc", "main", "g" * 40, "--help-me", "a" * 39, "a" * 41, "a" * 63]
)
def test_apply_wants_a_full_commit_id(kit, to):
    rc, out, _ = kit.update("apply", f"--to={to}")
    assert rc == 2, out
    assert out.strip() == (
        "Not updated: --to takes the full commit id the plan printed: 40 "
        "characters 0-9 and a-f (64 in a SHA-256 checkout)."
    ), out


def test_apply_wants_an_id_as_long_as_the_checkout_uses(kit):
    new = kit.push()
    before = kit.installed()
    rc, out, _ = kit.update("apply", "--to", new + "0" * 24)
    assert rc == 2, out
    assert out.strip() == (
        "Not updated: --to takes the full commit id the plan printed: 40 "
        "characters 0-9 and a-f."
    ), out
    assert kit.head() != new and kit.installed() == before
    assert not (kit.work / ".git" / "FETCH_HEAD").exists()


def test_a_refusal_names_ids_that_differ(kit):
    new = kit.push()
    other = new[:7] + ("0" if new[7] != "0" else "1") + new[8:]
    rc, out, last = kit.update("apply", "--to", other)
    assert rc == 1, out
    assert last == (
        f"Not updated: origin/main is at {new} now, not at {other}; run the plan again."
    )


def test_plan_gives_up_on_a_remote_that_does_not_answer(kit, monkeypatch, capsys):
    kit.git(kit.work, "config", "remote.origin.uploadpack", "sleep 30; git-upload-pack")
    for key in set(os.environ) - set(kit.env):
        monkeypatch.delenv(key)
    for key, value in kit.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(update_py, "ANSWER_TIMEOUT", 1)
    started = time.monotonic()
    assert update_py.main(["plan"]) == 1
    assert time.monotonic() - started < 10
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last == (
        "Cannot update: origin did not answer within 1 second; try again later."
    )


def test_plan_gives_up_on_a_fetch_that_does_not_finish(
    kit, monkeypatch, capsys, tmp_path
):
    # origin answers ls-remote at once; only the fetch hangs.
    real = shutil.which("git")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do [ "$a" = fetch ] && exec sleep 30; done\n'
        f'exec {real} "$@"\n'
    )
    (bin_dir / "git").chmod(0o755)
    for key in set(os.environ) - set(kit.env):
        monkeypatch.delenv(key)
    for key, value in kit.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{kit.env['PATH']}")
    monkeypatch.setattr(update_py, "FETCH_TIMEOUT", 1)
    kit.push()
    started = time.monotonic()
    assert update_py.main(["plan"]) == 1
    assert time.monotonic() - started < 10
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last == (
        "Cannot update: the fetch from origin did not finish within 1 second; "
        "try again later."
    )


def test_usage_errors(kit):
    assert kit.update()[0] == 2
    assert kit.update("apply")[0] == 2
    assert kit.update("sideways")[0] == 2


def test_installer_options_keep_the_install_as_it_was(monkeypatch):
    args = update_py.installer_args
    monkeypatch.setattr(update_py.check, "git_value", lambda *a: "/h/git-hooks")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    kit = {"serena": True, "hooks_path": "/h/git-hooks"}
    assert args(kit, "/h") == ["--git-hooks"]
    assert args(dict(kit, serena=False), "/h") == ["--git-hooks", "--no-serena"]
    # A manifest from before the option was recorded: go by what is installed.
    assert args(dict(kit, serena=None), "/h") == ["--git-hooks", "--no-serena"]
    monkeypatch.setattr(shutil, "which", lambda name: "/bin/serena")
    assert args(dict(kit, serena=None), "/h") == ["--git-hooks"]
    # The choice the manifest records counts, not what git says now ...
    assert args(dict(kit, hooks_path=""), "/h") == ["--no-git-hooks"]
    assert args(dict(kit, hooks_path="/other/hooks"), "/h") == ["--no-git-hooks"]
    home = os.path.expanduser("~/h")
    assert args(dict(kit, hooks_path="~/h/git-hooks"), home) == ["--git-hooks"]
    monkeypatch.setattr(update_py.check, "git_value", lambda *a: "")
    assert args(kit, "/h") == ["--git-hooks"]
    # ... and git only when the manifest has no record of it.
    assert args(dict(kit, hooks_path=None), "/h") == ["--no-git-hooks"]
    monkeypatch.setattr(update_py.check, "git_value", lambda *a: "/h/git-hooks")
    assert args(dict(kit, hooks_path=None), "/h") == ["--git-hooks"]


@pytest.mark.parametrize(
    "local,incoming",
    [
        ("Mine.log", "mine.log"),
        ("Link.log", "link.log/new"),
        ("Docs/mine.log", "docs"),
        ("mine.log", "mine.log"),
        ("docs/mine.log", "docs/mine.log"),
        ("mine.log", "mine.log/new"),
        ("docs/mine.log", "docs"),
    ],
)
def test_refuses_ignored_collision(kit, local, incoming):
    def add(clone):
        path = clone / incoming
        path.parent.mkdir(exist_ok=True)
        path.write_text("new")
        kit.git(clone, "add", "-f", incoming)

    if local != local.lower():
        kit.git(kit.work, "config", "core.ignorecase", "true")
    with (kit.work / ".git/info/exclude").open("a") as rules:
        rules.write("\n/mine.log\n/link.log\n/docs/\n")
    mine = kit.work / local
    mine.parent.mkdir(exist_ok=True)
    if local == "Link.log":
        mine.symlink_to("missing")
    else:
        mine.write_text("mine")
    before, head = kit.installed(), kit.head()
    new = kit.push(change=add)
    for args in (("plan",), ("apply", "--to", new)):
        rc, out, last = kit.update(*args)
        assert rc == 1 and local in last, out
    if local == "Link.log":
        assert os.readlink(mine) == "missing"
    else:
        assert mine.read_text() == "mine"
    assert kit.head() == head and kit.installed() == before
