"""The never-stage check of the global pre-commit hook (bash-guard.py pre-commit).

Each case commits in a throwaway repository whose core.hooksPath is the kit's
claude/git-hooks, with gitleaks stubbed out, so only the kit's own checks
decide. The list is the repo's claude/config/never-stage.txt.
"""

from __future__ import annotations

import json
import os
import random
import runpy
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
KIT = HOOKS.parent
MARKER = "CONTENT-MARKER-91c2"  # file content that must never reach the log
RULE = "[pre-commit.never-stage]"


class Repo:
    def __init__(self, root: Path, env: dict, log: Path):
        self.root, self.env, self.log = root, env, log

    def git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def write(self, rel: str, content: str = f"{MARKER}\n") -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def add(self, *args: str) -> None:
        p = self.git("add", *args)
        assert p.returncode == 0, p.stderr

    def commit(self, *args: str) -> subprocess.CompletedProcess:
        return self.git("commit", "-q", "-m", "feat: change", *args)

    def unchecked(self, rel: str) -> None:
        """A listed path committed before the hook held the list."""
        self.write(rel)
        self.add("-f", "--", rel)
        p = self.git("commit", "-q", "--no-verify", "-m", "chore: setup")
        assert p.returncode == 0, p.stderr

    def committed(self, rel: str) -> bool:
        return self.git("cat-file", "-e", f"HEAD:{rel}").returncode == 0

    def events(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


def make_repo(tmp_path: Path, kit: Path = KIT) -> Repo:
    stub = tmp_path / "stub"
    stub.mkdir()
    gitleaks = stub / "gitleaks"
    gitleaks.write_text('#!/bin/sh\n[ "$1" = version ] && echo 8.24.2\nexit 0\n')
    gitleaks.chmod(0o755)
    env = dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@e",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@e",
        PIPELINEKIT_STATE_DIR=str(tmp_path / "state"),
        PATH=f"{stub}{os.pathsep}{os.environ['PATH']}",
    )
    for k in ("PIPELINEKIT_LOG", "PIPELINEKIT_ALLOW_SECRET", "GIT_DIR"):
        env.pop(k, None)
    env.pop("GIT_INDEX_FILE", None)
    root = tmp_path / "repo"
    root.mkdir()
    r = Repo(root, env, tmp_path / "state" / "events.jsonl")
    assert r.git("init", "-q", "-b", "feat").returncode == 0
    hooks = str(kit / "git-hooks")
    assert r.git("config", "core.hooksPath", hooks).returncode == 0
    return r


def copied_kit(tmp_path: Path) -> Path:
    """The git hooks and the hooks they run, without config/."""
    kit = tmp_path / "kit"
    shutil.copytree(KIT / "git-hooks", kit / "git-hooks")
    (kit / "hooks").mkdir()
    names = ("bash-guard.py", "kitlog.py", "filesize.py", "shellwords.py")
    for name in (*names, "shellrun.py", "gitconfigguard.py", "mergecheck.py"):
        shutil.copy(HOOKS / name, kit / "hooks" / name)
    return kit


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return make_repo(tmp_path)


def refused(
    repo: Repo, p: subprocess.CompletedProcess, *paths: str, tracked: bool = False
) -> None:
    assert p.returncode != 0
    assert RULE in p.stderr
    assert "\nNext: " in "\n" + p.stderr
    for rel in paths:
        assert f"  {rel} (pattern " in p.stderr
        if tracked:  # the change stays out of HEAD
            assert repo.git("diff", "--quiet", "HEAD", "--", rel).returncode == 1
        else:
            assert not repo.committed(rel)
    events = [e for e in repo.events() if e["rule"] == "pre-commit.never-stage"]
    assert len(events) == 1
    assert events[0]["hook"] == "pre-commit" and events[0]["kind"] == "block"
    assert MARKER not in repo.log.read_text()


# ---------------------------------------------------------------- refused


def test_a_listed_path_is_refused_on_the_first_commit(repo):
    repo.write(".env")
    repo.write("src/app.py")
    repo.add("--", ".env", "src/app.py")
    p = repo.commit()
    refused(repo, p, ".env")
    assert "src/app.py" not in p.stderr
    assert "Next: git reset -q -- .env" in p.stderr
    assert repo.git("rev-parse", "-q", "--verify", "HEAD").returncode != 0
    reason = repo.events()[0]["reason"]
    assert ".env" in reason and "'.env'" in reason


@pytest.mark.parametrize("first", [True, False])
def test_the_next_line_works_from_a_subfolder(repo, first):
    if not first:
        repo.write("README.md")
        repo.add("README.md")
        assert repo.commit().returncode == 0
    repo.write(".env")
    repo.write("src/app.py")
    repo.add("--", ".env", "src/app.py")
    sub = repo.root / "src"
    p = subprocess.run(
        ["git", "commit", "-q", "-m", "feat: change"],
        cwd=sub,
        env=repo.env,
        capture_output=True,
        text=True,
        check=False,
    )
    refused(repo, p, ".env")
    assert "Next: git reset -q -- :/.env, then commit" in p.stderr
    step = p.stderr.split("Next: ")[1].split(", then")[0]
    done = subprocess.run(shlex.split(step), cwd=sub, env=repo.env, check=False)
    assert done.returncode == 0
    assert repo.git("diff", "--cached", "--name-only").stdout == "src/app.py\n"
    assert repo.commit().returncode == 0


def test_a_listed_path_in_another_case_is_refused_where_git_ignores_case(repo):
    assert repo.git("config", "core.ignorecase", "true").returncode == 0
    repo.write(".ENV")
    repo.add("--", ".ENV")
    refused(repo, repo.commit(), ".ENV")


def test_case_counts_where_git_tells_the_cases_apart(repo):
    assert repo.git("config", "core.ignorecase", "false").returncode == 0
    repo.write(".ENV")
    repo.add("--", ".ENV")
    assert repo.commit().returncode == 0
    assert repo.committed(".ENV")


def test_a_forced_add_of_an_ignored_path_is_refused(repo):
    repo.write(".gitignore", "docs/loops/\n")
    repo.add(".gitignore")
    assert repo.commit().returncode == 0
    repo.write("docs/loops/x/state.json")
    assert repo.git("add", "docs/loops/x/state.json").returncode != 0  # ignored
    repo.add("-f", "docs/loops/x/state.json")
    p = repo.commit()
    refused(repo, p, "docs/loops/x/state.json")
    assert "pattern 'docs/loops/'" in p.stderr


def test_every_listed_path_is_named_and_the_log_counts_the_rest(repo):
    for rel in ("id_rsa", "deploy/site.pem", ".claude/settings.local.json"):
        repo.write(rel)
        repo.add("-f", "--", rel)
    p = repo.commit()
    refused(repo, p, "id_rsa", "deploy/site.pem", ".claude/settings.local.json")
    assert "2 more" in repo.events()[0]["reason"]


def test_commit_all_of_a_tracked_listed_path_is_refused(repo):
    repo.unchecked(".npmrc")
    repo.write(".npmrc", "changed\n")
    p = repo.commit("-a")
    refused(repo, p, ".npmrc", tracked=True)
    # Committing with -a again would stage the path again.
    assert (
        "Next: git reset -q -- .npmrc, then commit without -a or that path." in p.stderr
    )


def test_commit_with_a_listed_pathspec_is_refused(repo):
    repo.unchecked("credentials.json")
    repo.write("credentials.json", "changed\n")
    refused(
        repo, repo.commit("--", "credentials.json"), "credentials.json", tracked=True
    )


def test_a_path_with_a_space_gets_a_quoted_next_command(repo):
    repo.write("keys/my site.key")
    repo.add("--", "keys/my site.key")
    p = repo.commit()
    refused(repo, p, "keys/my site.key")
    assert "Next: git reset -q -- 'keys/my site.key'" in p.stderr


def test_the_next_line_unstages_a_path_with_control_characters(repo):
    repo.write("it's a\nb\\x\x1b1.pem")
    repo.add("-A")
    p = repo.commit()
    assert p.returncode != 0 and "\x1b" not in p.stderr
    step = p.stderr.split("Next: ")[1].split(", then commit")[0]
    assert "\n" not in step
    subprocess.run(["bash", "-c", step], cwd=repo.root, env=repo.env, check=True)
    assert repo.git("diff", "--cached", "--name-only").stdout == ""


def test_a_path_with_direction_marks_is_shown_escaped(repo):
    repo.write("a\u202eb\x9bc.pem")
    repo.add("-A")
    p = repo.commit()
    assert p.returncode != 0
    assert "\u202e" not in p.stderr and "\x9b" not in p.stderr
    name = r"a\xe2\x80\xaeb\xc2\x9bc.pem"
    assert f"  {name} (pattern " in p.stderr
    step = p.stderr.split("Next: ")[1].split(", then commit")[0]
    assert step.endswith(f"$'{name}'")
    subprocess.run(["bash", "-c", step], cwd=repo.root, env=repo.env, check=True)
    assert repo.git("diff", "--cached", "--name-only").stdout == ""


def test_the_guard_escapes_what_the_event_log_takes_out():
    sys.path.insert(0, str(HOOKS))
    import kitlog
    import shellrun

    assert shellrun.CONTROL.pattern + "+" == kitlog.CONTROL.pattern
    assert shellrun.shown("a\u202e\x9b\x1b\ud800b") == (
        r"a\xe2\x80\xae\xc2\x9b\x1b\xed\xa0\x80b"
    )


def test_a_refusal_leaves_no_bytecode_cache_beside_the_hooks(tmp_path):
    kit = copied_kit(tmp_path)
    shutil.copytree(KIT / "config", kit / "config")
    repo = make_repo(tmp_path, kit)
    repo.write(".env")
    repo.add(".env")
    refused(repo, repo.commit(), ".env")
    assert not (kit / "hooks" / "__pycache__").exists()


def branch_with(repo: Repo, rel: str) -> None:
    """Branch `other` that tracks `rel`, committed past the hooks, and one more
    commit on feat, so that `git merge other` is clean and runs
    pre-merge-commit."""
    repo.write("base.txt", "base\n")
    repo.add("base.txt")
    assert repo.commit().returncode == 0
    assert repo.git("checkout", "-q", "-b", "other").returncode == 0
    repo.unchecked(rel)
    assert repo.git("checkout", "-q", "feat").returncode == 0
    repo.write("ours.txt", "ours\n")
    repo.add("ours.txt")
    assert repo.commit().returncode == 0


def merge(repo: Repo, *args: str) -> subprocess.CompletedProcess:
    return repo.git("merge", "-q", "--no-edit", *args, "other")


def test_a_clean_merge_that_brings_in_a_listed_path_is_refused(repo):
    branch_with(repo, ".env")
    p = merge(repo)
    assert p.returncode != 0
    assert RULE in p.stderr
    assert "  .env (pattern '.env')" in p.stderr
    assert (
        "Next: git merge --abort, take .env out of the branch you merge, "
        "then merge again." in p.stderr
    )
    assert (repo.root / ".git" / "MERGE_HEAD").exists()  # left unfinished
    assert not repo.committed(".env")
    events = [e for e in repo.events() if e["rule"] == "pre-commit.never-stage"]
    assert [(e["hook"], e["kind"]) for e in events] == [("pre-merge-commit", "block")]
    assert "'.env'" in events[0]["reason"]
    assert MARKER not in repo.log.read_text()


def test_concluding_a_refused_merge_is_refused_too(repo):
    branch_with(repo, ".env")
    assert merge(repo).returncode != 0
    p = repo.git("commit", "-q", "--no-edit")
    assert p.returncode != 0 and RULE in p.stderr
    assert not repo.committed(".env")


# ---------------------------------------------------------------- allowed


def test_a_commit_without_listed_paths_is_not_changed(repo):
    for rel in ("src/app.py", ".env.example", "id_rsa.pub", "docs/guide.md"):
        repo.write(rel)
        repo.add("--", rel)
    p = repo.commit()
    assert p.returncode == 0, p.stderr
    assert p.stderr == ""
    assert repo.committed(".env.example") and repo.committed("id_rsa.pub")
    assert repo.events() == []


def test_removing_a_tracked_listed_path_is_allowed(repo):
    repo.unchecked(".env")
    repo.git("rm", "-q", "--cached", ".env")
    p = repo.commit()
    assert p.returncode == 0, p.stderr
    assert not repo.committed(".env")


def test_an_untouched_tracked_listed_path_does_not_block_other_commits(repo):
    repo.unchecked(".env")
    repo.write("src/app.py")
    repo.add("src/app.py")
    p = repo.commit()
    assert p.returncode == 0, p.stderr


def test_a_clean_merge_without_listed_paths_goes_through(repo):
    branch_with(repo, "src/app.py")
    p = merge(repo)
    assert p.returncode == 0, p.stderr
    assert repo.committed("src/app.py")
    assert repo.events() == []


def test_merge_no_verify_skips_the_list(repo):
    branch_with(repo, ".env")
    assert merge(repo, "--no-verify").returncode == 0
    assert repo.committed(".env")
    assert repo.events() == []


# ---------------------------------------------------------------- not checked


def test_pattern_can_span_several_folders(tmp_path):
    kit = copied_kit(tmp_path)
    (kit / "config").mkdir()
    (kit / "config/never-stage.txt").write_text("a*b/private\n")
    repo = make_repo(tmp_path, kit)
    repo.write("a/b/private")
    repo.add("a/b/private")
    refused(repo, repo.commit(), "a/b/private")


def test_a_missing_list_warns_and_lets_the_commit_through(tmp_path):
    repo = make_repo(tmp_path, copied_kit(tmp_path))
    repo.write(".env")
    repo.add(".env")
    p = repo.commit()
    assert p.returncode == 0, p.stderr
    assert "never-stage list missing" in p.stderr
    assert "[pre-commit.never-stage-failed]" in p.stderr
    rules = [(e["kind"], e["rule"]) for e in repo.events()]
    assert rules == [("error", "pre-commit.never-stage-failed")]


def test_a_named_pipe_as_list_warns_without_waiting(tmp_path):
    kit = copied_kit(tmp_path)
    (kit / "config").mkdir()
    os.mkfifo(kit / "config" / "never-stage.txt")
    repo = make_repo(tmp_path, kit)
    repo.write("f.txt")
    repo.add("f.txt")
    p = subprocess.run(
        ["git", "commit", "-q", "-m", "feat: change"],
        cwd=repo.root,
        env=repo.env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert p.returncode == 0, p.stderr
    assert "is not a regular file" in p.stderr
    assert "[pre-commit.never-stage-failed]" in p.stderr


@pytest.mark.parametrize("name", ["shellrun.py", "gitconfigguard.py"])
@pytest.mark.parametrize("hook", ["pre-commit", "pre-merge-commit"])
def test_a_missing_helper_warns_and_lets_the_commit_through(tmp_path, hook, name):
    kit = copied_kit(tmp_path)
    shutil.copytree(KIT / "config", kit / "config")
    repo = make_repo(tmp_path, kit)
    if hook == "pre-merge-commit":
        branch_with(repo, ".env")
        (kit / "hooks" / name).unlink()
        p = merge(repo)
    else:
        repo.write(".env")
        repo.add(".env")
        (kit / "hooks" / name).unlink()
        p = repo.commit()
    assert p.returncode == 0, p.stderr
    assert f"{hook}: bash-guard cannot load {name} [internal.crash]" in p.stderr
    assert "[pre-commit.never-stage-failed]" in p.stderr
    assert "Traceback" not in p.stderr
    events = [(e["hook"], e["rule"]) for e in repo.events()]
    assert events.count((hook, "internal.crash")) == 1


def test_a_missing_list_warns_and_lets_the_merge_through(tmp_path):
    repo = make_repo(tmp_path, copied_kit(tmp_path))
    branch_with(repo, ".env")
    p = merge(repo)
    assert p.returncode == 0, p.stderr
    assert "pre-merge-commit: never-stage list missing" in p.stderr
    assert "[pre-commit.never-stage-failed]" in p.stderr
    events = [(e["hook"], e["kind"], e["rule"]) for e in repo.events()]
    assert ("pre-merge-commit", "error", "pre-commit.never-stage-failed") in events


@pytest.mark.parametrize("name", ["pre-commit", "pre-merge-commit"])
@pytest.mark.parametrize(
    "case",
    [
        "clean",
        "changed",
        "untracked",
        "elsewhere",
        "outside",
        "retargeted",
        "nonexec",
        "untracked-link",
        "changed-link",
        "newline",
    ],
)
def test_repository_hook_link(repo, name, case):
    folder = repo.root / ".githooks"
    folder.mkdir()
    link = folder / name
    target = folder / ("pre-commit" if name == "pre-merge-commit" else "check")
    if case == "elsewhere":
        target = repo.root / "scripts" / "pm"
        target.parent.mkdir()
    if case == "outside":
        target = repo.root.parent / "check"
    target.write_text("#!/bin/sh\ntouch ran\nexit 1\n")
    target.chmod(0o755)
    if case in ("untracked-link", "changed-link"):
        via = folder / "via"
        link.symlink_to(via.name)
        via.symlink_to(target.name)
        if case == "changed-link":
            repo.add(str(via))
    elif case == "newline":
        link.symlink_to(target.name + "\n")
        other = folder / (target.name + "\n")
        other.write_text(target.read_text())
        other.chmod(0o755)
    else:
        link.symlink_to(os.path.relpath(target, folder))
    repo.add(".githooks/" + name)
    if case not in ("untracked", "outside"):
        repo.add(str(target))
    if case == "nonexec":
        repo.git("update-index", "--chmod=-x", str(target))
    assert repo.commit("--no-verify").returncode == 0
    if case == "changed":
        target.write_text(target.read_text() + "# changed\n")
    if case == "changed-link":
        via.unlink()
        via.symlink_to("./" + target.name)
    if case == "retargeted":
        link.unlink()
        link.symlink_to("./" + target.name)
    p = repo.git("hook", "run", name)
    # pre-commit runs the hook as it stands; a merge only the committed one.
    runs = case in ("clean", "elsewhere") or name == "pre-commit"
    assert (repo.root / "ran").exists() == runs
    assert (p.returncode != 0) == runs
    if not runs:
        assert (
            "is not run" in p.stderr and "--chmod=+x .githooks/" + name not in p.stderr
        )


@pytest.mark.parametrize("name", ["pre-commit", "pre-merge-commit"])
def test_own_hook_linked_from_the_git_folder(repo, name):
    script = repo.root / "scripts" / "check"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\ntouch ran\nexit 1\n")
    script.chmod(0o755)
    hooks = repo.root / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / name).symlink_to(os.path.relpath(script, hooks))
    assert repo.git("hook", "run", name).returncode != 0
    assert (repo.root / "ran").exists()


def test_uncommitted_pre_commit_runs(repo):
    hook = repo.root / ".githooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/bin/sh\ntouch ran\nexit 1\n")
    hook.chmod(0o755)
    assert repo.git("hook", "run", "pre-commit").returncode != 0
    assert (repo.root / "ran").exists()


@pytest.mark.parametrize("case", ["clean", "changed", "untracked", "retargeted"])
def test_merge_hook_directory_link(repo, case):
    folder = repo.root / "scripts"
    folder.mkdir()
    link = repo.root / ".githooks"
    link.symlink_to(folder.name)
    hook = folder / "pre-merge-commit"
    hook.write_text("#!/bin/sh\ntouch ran\n")
    hook.chmod(0o755)
    repo.add(".githooks")
    if case != "untracked":
        repo.add("scripts")
    assert repo.commit("--no-verify").returncode == 0
    if case == "changed":
        hook.write_text(hook.read_text() + "# changed\n")
    if case == "retargeted":
        link.unlink()
        link.symlink_to("./scripts")
    p = repo.git("hook", "run", hook.name)
    assert (repo.root / "ran").exists() == (case == "clean")
    assert ("is not run" in p.stderr) == (case != "clean")


@pytest.mark.parametrize("hook", ["pre-commit", "pre-merge-commit", "add"])
def test_gitlink_directory_pattern(tmp_path, hook):
    kit = copied_kit(tmp_path)
    (kit / "config").mkdir()
    (kit / "config" / "never-stage.txt").write_text("docs/loops/\n")
    repo = make_repo(tmp_path, kit)
    repo.unchecked("base")
    path = "docs/loops"
    if hook == "add":
        (repo.root / path).mkdir(parents=True)
        p = subprocess.run(
            ["python3", str(kit / "hooks" / "bash-guard.py"), "git"],
            cwd=repo.root,
            env=dict(repo.env, CLAUDE_HOME=str(kit)),
            input=json.dumps({"tool_input": {"command": f"git add {path}"}}),
            capture_output=True,
            text=True,
        )
        assert "[git.never-stage]" in p.stderr
    else:
        sha = repo.git("rev-parse", "HEAD").stdout.strip()
        repo.git("update-index", "--add", "--cacheinfo", f"160000,{sha},{path}")
        assert "160000" in repo.git("ls-files", "-s").stdout
        p = repo.git("hook", "run", hook)
        assert RULE in p.stderr
    assert p.returncode != 0 and "docs/loops/" in p.stderr


@pytest.mark.usefixtures("gitleaks")
@pytest.mark.parametrize("merging", [False, True])
@pytest.mark.parametrize(
    "setting",
    ["color.ui", "color.diff", "core.bigFileThreshold", "binary", "driver", "textconv"],
)
def test_plain_staged_diff(repo, merging, setting):
    import random

    if merging:
        repo.unchecked("base")
        assert repo.git("checkout", "-qb", "other").returncode == 0
    fake = "".join(
        random.Random(424).choices(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", k=36
        )
    )
    repo.write("sample.txt", "token = ghp_" + fake + "\n")
    repo.add("sample.txt")
    if setting in ("binary", "driver", "textconv"):
        if tuple(map(int, repo.git("--version").stdout.split()[2].split(".")[:2])) < (
            2,
            43,
        ):
            pytest.skip("needs GIT_ATTR_SOURCE")
        attr = "binary" if setting == "binary" else "diff=sample"
        repo.write(".gitattributes", "*.txt " + attr + "\n")
        repo.add(".gitattributes")
        key = "binary" if setting == "driver" else "textconv"
        assert repo.git("config", "diff.sample." + key, "true").returncode == 0
    if merging:
        assert repo.commit("--no-verify").returncode == 0
        assert repo.git("checkout", "-q", "feat").returncode == 0
        repo.unchecked("ours")
    repo.env.update(
        PATH=os.environ["PATH"],
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0="color.ui",
        GIT_CONFIG_VALUE_0="never",
    )
    if setting.startswith("color"):
        repo.env["GIT_CONFIG_PARAMETERS"] = f"'{setting}=always'"
    elif setting.startswith("core"):
        repo.git("config", setting, "1")
    p = merge(repo) if merging else repo.commit()
    assert p.returncode and "[pre-commit.secret]" in p.stderr, p.stderr


@pytest.mark.parametrize("hook", ["pre-commit", "pre-merge-commit"])
def test_scanner_keeps_inherited_settings(repo, hook):
    stub = Path(repo.env["PATH"].split(os.pathsep)[0]) / "gitleaks"
    stub.write_text("""#!/bin/sh
if [ "$1" = version ]; then echo 8.24.3; exit 0; fi
test "$(git config example.first)" = one &&
test "$(git config example.second)" = two &&
test "$(git config color.diff)" = never
""")
    repo.env.update(
        GIT_CONFIG_COUNT="2",
        GIT_CONFIG_KEY_0="example.first",
        GIT_CONFIG_VALUE_0="one",
        GIT_CONFIG_KEY_1="color.diff",
        GIT_CONFIG_VALUE_1="always",
        GIT_CONFIG_PARAMETERS="'example.second'='two' 'color.diff'='always'",
    )
    repo.write("sample.txt")
    repo.add("sample.txt")
    p = repo.git("hook", "run", hook)
    assert p.returncode == 0, p.stderr


def test_fast_path_keeps_every_never_stage_match():
    guard = runpy.run_path(str(HOOKS / "bash-guard.py"))
    rng = random.Random(567)
    paths = ["a/b", "A/", "b", "a/b/c"]
    for _ in range(60):
        paths.append("/".join(rng.choices("abAB", k=rng.randint(1, 4))))
    cases = [["**/"], ["/a/", "!a/b"], ["**/b", "!/A/b"]]
    for _ in range(80):
        patterns = []
        for _ in range(3):
            prefix = rng.choice(["", "/", "**/", "!", "!/"])
            parts = rng.choices(
                ["a", "B", "*", "?", "[ab]", "a*b"], k=rng.randint(1, 3)
            )
            patterns.append(prefix + "/".join(parts) + rng.choice(["", "/"]))
        cases.append(patterns)
    for fold in (False, True):
        for patterns in cases:
            candidate = guard["stage_candidate"](patterns, fold)
            for path in paths:
                expected = guard["never_stage"](path, patterns, fold)
                actual = (
                    guard["never_stage"](path, patterns, fold)
                    if candidate(path)
                    else None
                )
                assert actual == expected, (patterns, path, fold)
