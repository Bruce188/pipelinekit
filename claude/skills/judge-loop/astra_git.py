"""How astra.py runs git once Codex has run. Stdlib only.

Codex can write anything in the worktree, so after a run the runner executes
nothing the repository controls: no repo hook, filter or diff driver, no
fsmonitor, no submodule, no git dir that a rewritten .git file points to, and
no file read or written through a link it laid. What Codex changed under a
dot path (.claude/, .mcp.json, .githooks/, .husky/, .gitleaks.toml, .github/)
or in a CLAUDE*.md or AGENTS.md is configuration something else runs or
reads: it is left out of the commit, kept in a patch under .astra/ and taken
off the disk, also when git ignores it (.claude/settings.local.json).
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
# The flags of every diff the runner reads: no textconv or external diff.
PATCH_FLAGS = ("--no-color", "--no-textconv", "--no-ext-diff")
SPEC = ("--pathspec-from-file=-", "--pathspec-file-nul")


def git(cwd: str, *args: str, pin: dict | None = None, **kw):
    """git in cwd; with pin, the way git runs once Codex has run (pinned())."""
    env, flags = (pin["env"], pin["flags"]) if pin else (None, [])
    kw.setdefault("text", True)
    return subprocess.run(
        ["git", *flags, *args], cwd=cwd, capture_output=True, env=env, **kw
    )


def git_out(cwd: str, *args: str, pin: dict | None = None) -> str:
    p = git(cwd, *args, pin=pin)
    return p.stdout.strip() if p.returncode == 0 else ""


def pinned(wt: str) -> dict:
    """How git runs once Codex has run, read before the run: from the git dir
    of now (Codex could rewrite a .git file), through the kit's own hooks with
    no repo hook after them, and with no fsmonitor, filter or diff driver.
    Codex could have written any of those, or what they run."""
    hooks = os.path.join(KIT, "git-hooks")
    cfg = [
        f"core.hooksPath={hooks if os.path.isdir(hooks) else os.devnull}",
        "core.fsmonitor=false",
        "submodule.recurse=false",
        "diff.ignoreSubmodules=all",
        "status.submoduleSummary=false",
    ]
    drivers = git_out(
        wt,
        "config",
        "--name-only",
        "--get-regexp",
        r"^(filter|diff)\..+\.(clean|smudge|process|textconv|command)$",
    ).split()
    cfg += [f"{k}=" for k in drivers]
    filters = {k[7 : k.rindex(".")] for k in drivers if k.startswith("filter.")}
    cfg += [f"filter.{f}.required=false" for f in sorted(filters)]
    env = dict(
        os.environ,
        GIT_DIR=git_out(wt, "rev-parse", "--absolute-git-dir"),
        GIT_WORK_TREE=wt,
        PIPELINEKIT_NO_REPO_HOOKS="1",
    )
    return {
        "env": env,
        "flags": [x for c in cfg for x in ("-c", c)],
        "filters": filters,
    }


def config_in_tree(wt: str) -> bool:
    """A git config file inside the worktree but outside the git dir (an
    [include] of ../.gitconfig): Codex could add a filter to it that the
    runner's git would run. Such a repo stays on Opus."""
    out = git_out(wt, "config", "--list", "--show-origin", "--name-only", "-z")
    dirs = [
        os.path.realpath(git_out(wt, "rev-parse", "--path-format=absolute", f))
        for f in ("--git-dir", "--git-common-dir")
    ]
    top = os.path.realpath(wt)
    for origin in out.split("\0")[0::2]:
        if not origin.startswith("file:"):
            continue
        path = os.path.realpath(os.path.join(wt, origin[5:]))
        inside = (path + "/").startswith(top + "/")
        if inside and not any((path + "/").startswith(d + "/") for d in dirs):
            return True
    return False


def repo_hooks(wt: str, pin: dict) -> list[str]:
    """The repository's own pre-commit and commit-msg hooks, which the
    runner's commit does not run (PIPELINEKIT_NO_REPO_HOOKS)."""
    common = git_out(
        wt, "rev-parse", "--path-format=absolute", "--git-common-dir", pin=pin
    )
    dirs = [os.path.join(common, "hooks"), os.path.join(wt, ".githooks")]
    if local := git_out(wt, "config", "--local", "core.hooksPath", pin=pin):
        dirs.append(os.path.join(wt, os.path.expanduser(local)))
    found = [os.path.join(d, n) for d in dirs for n in ("pre-commit", "commit-msg")]
    return [p for p in found if os.path.isfile(p) and os.access(p, os.X_OK)]


def has_submodules(wt: str) -> bool:
    """git would run code from a submodule's own git dir: such a repo stays
    on Opus."""
    if os.path.lexists(os.path.join(wt, ".gitmodules")):
        return True
    stage = git_out(wt, "ls-files", "--stage")
    return any(line.startswith("160000 ") for line in stage.splitlines())


def hook_roots(wt: str) -> list[str]:
    """Where the hooks a later commit or push runs come from, outside the dot
    paths that held() keeps out: the .git file, the git dir's hooks and a
    configured core.hooksPath."""
    common = git_out(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
    roots = [os.path.join(wt, ".git"), os.path.join(common, "hooks")]
    configured = git_out(wt, "config", "core.hooksPath")
    if configured:  # relative to the worktree; join keeps an absolute one
        roots.append(os.path.join(wt, os.path.expanduser(configured)))
    return roots


def snapshot(roots: list[str]) -> dict:
    """Every entry under the roots: a link's target, a file's mode and hash."""
    seen: dict = {}

    def note(path: str) -> None:
        try:
            st = os.lstat(path)
        except OSError:
            return
        if stat.S_ISLNK(st.st_mode):
            seen[path] = ("link", os.readlink(path))
        elif stat.S_ISREG(st.st_mode):
            with open(path, "rb") as f:
                seen[path] = (st.st_mode, hashlib.sha256(f.read()).hexdigest())
        elif stat.S_ISDIR(st.st_mode):
            seen[path] = ("dir",)
            if os.path.basename(path) != ".git":  # a checkout's own .git dir
                for name in os.listdir(path):
                    note(os.path.join(path, name))
        else:
            seen[path] = ("other", st.st_mode)

    for root in roots:
        note(root)
    return seen


def disarm(changed: list[str], wt: str, dotgit: bytes | None) -> None:
    """Make the hooks Codex added or changed harmless: links go, files lose
    their execute bits, and a .git file gets its old content back, also when
    Codex made it a folder."""
    for path in changed:
        try:
            if path == os.path.join(wt, ".git") and dotgit is not None:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                elif os.path.lexists(path):
                    os.unlink(path)
                with open(path, "wb") as f:
                    f.write(dotgit)
            elif os.path.islink(path):
                os.unlink(path)
            elif os.path.isfile(path):
                os.chmod(path, os.lstat(path).st_mode & ~0o111)
        except OSError:
            pass


def on_disk(path: str):
    """What is at path now: a link's target, a file's hash, None if nothing."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return ["link", os.readlink(path)]
    if not stat.S_ISREG(st.st_mode):
        return ["other", st.st_mode]
    with open(path, "rb") as f:
        return [st.st_mode, hashlib.sha256(f.read()).hexdigest()]


def steering(path: str) -> bool:
    """A file Claude Code or Codex reads as settings or instructions."""
    parts = path.rstrip("/").split("/")
    return (
        ".claude" in parts
        or ".codex" in parts
        or parts[-1] in (".mcp.json", "AGENTS.md")
        or fnmatch.fnmatchcase(parts[-1], "CLAUDE*.md")
    )


def ignored(wt: str, pin: dict) -> list[str]:
    """The git-ignored files that steer an agent: git status never shows
    them. ponytail: lists every ignored file (node_modules too) to filter
    it; fine at a few hundred thousand names."""
    out = git(wt, "ls-files", "-z", "-o", "-i", "--exclude-standard", pin=pin)
    return [p for p in out.stdout.split("\0") if p and steering(p)]


def dirty(wt: str, pin: dict) -> dict:
    """Every path git status shows, untracked ones too, and the ignored files
    that steer an agent, with what is on disk: taken before Codex runs, so
    that the commit holds only what it changed."""
    p = git(
        wt,
        *("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"),
        "--ignore-submodules=all",
        pin=pin,
    )
    paths = [e[3:] for e in p.stdout.split("\0") if e] + ignored(wt, pin)
    return {p: on_disk(os.path.join(wt, p)) for p in paths}


def read_msg(wt: str) -> str:
    """.astra/commit-msg; '' when it or .astra is a link or not a regular file,
    so the runner never reads through a link Codex laid."""
    try:
        d = os.open(
            os.path.join(wt, ".astra"), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            fd = os.open(
                "commit-msg", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d
            )
        finally:
            os.close(d)
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return ""
            return f.read(65536).decode("utf-8", "replace")
    except OSError:
        return ""


def changed_since(wt: str, pin: dict, before: dict) -> list[str]:
    """The paths whose state on disk differs from before (dirty())."""
    return sorted(p for p, v in dirty(wt, pin).items() if before.get(p, "") != v)


def held(path: str) -> bool:
    """A path something other than the build reads or runs: a component that
    starts with a dot, a CLAUDE*.md or AGENTS.md, or a nested repository
    (ends in /)."""
    parts = path.rstrip("/").split("/")
    return path.endswith("/") or steering(path) or any(p.startswith(".") for p in parts)


def literal(paths: list[str]) -> str:
    """Paths for --pathspec-from-file, never read as pathspec magic."""
    return "".join(f":(literal){p}\0" for p in paths)


def fresh_astra(wt: str) -> None:
    """.astra/ as a real folder with only the held patches of earlier runs:
    nothing Codex left there (a link, a commit message) outlives a run."""
    top = os.path.join(wt, ".astra")
    if os.path.islink(top) or (os.path.lexists(top) and not os.path.isdir(top)):
        os.unlink(top)
    os.makedirs(top, exist_ok=True)
    for name in os.listdir(top):
        path = os.path.join(top, name)
        patch = name.startswith("held-") and name.endswith(".patch")
        if patch and os.path.isfile(path) and not os.path.islink(path):
            continue
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)


def write_astra(wt: str, name: str, data: bytes) -> str:
    """Write .astra/<name> as a new file, never through a link Codex laid."""
    top = os.path.join(wt, ".astra")
    if os.path.islink(top) or (os.path.lexists(top) and not os.path.isdir(top)):
        os.unlink(top)
    os.makedirs(top, exist_ok=True)
    d = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=d)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(name, flags, 0o600, dir_fd=d)
    finally:
        os.close(d)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return os.path.join(top, name)


def hold_back(wt: str, pin: dict, paths: list[str]) -> str:
    """Keep what Codex changed at these paths in .astra/held-<time>.patch
    (against HEAD) and take it off the disk; the line that names them. A
    nested repository is only named: it stays, untracked, out of the commit."""
    files = [p for p in paths if not p.endswith("/")]
    where = ""
    if files:
        with tempfile.TemporaryDirectory(prefix="astra-") as tmp:
            side = {**pin, "env": dict(pin["env"], GIT_INDEX_FILE=f"{tmp}/index")}
            git(wt, "read-tree", "HEAD", pin=side)
            git(wt, "add", "-A", "-f", *SPEC, pin=side, input=literal(files))
            diff = git(
                wt, "diff", "--cached", "--binary", *PATCH_FLAGS, pin=side, text=False
            ).stdout
        name = f"held-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.patch"
        where = " in " + os.path.relpath(write_astra(wt, name, diff), wt)
        tracked = [
            p
            for p in files
            if git(wt, "cat-file", "-e", f"HEAD:{p}", pin=pin).returncode == 0
        ]
        if tracked:
            restore = ("restore", "--source=HEAD", "--worktree", *SPEC)
            git(wt, *restore, pin=pin, input=literal(tracked))
        for p in files:
            if p not in tracked and os.path.lexists(os.path.join(wt, p)):
                with contextlib.suppress(OSError):
                    os.unlink(os.path.join(wt, p))
    shown = ", ".join(paths[:8]) + (", ..." if len(paths) > 8 else "")
    return (
        f"astra: held back for review{where}, not committed: {shown} "
        "(configuration under a dot path, a CLAUDE*.md or AGENTS.md; apply it "
        "by hand once read)"
    )


def built_by(cwd: str, base: str, rows: list[dict]) -> str:
    """The Built by line of a pull request: the branch's commits in
    base..HEAD against the runs that committed on this branch, by SHA or by
    the patch id a rebase keeps."""
    branch = git_out(cwd, "branch", "--show-current")
    rows = [
        r
        for r in rows
        if r.get("exit") == 0
        and r.get("role") != "planner"
        and r.get("head_after") != r.get("head_before")  # it committed
        and r.get("branch") == branch
    ]
    commits = git_out(cwd, "log", "--no-merges", "--format=%H", f"{base}..HEAD").split()
    log = git(cwd, "log", "-p", "--no-merges", *PATCH_FLAGS, f"{base}..HEAD").stdout
    ids = {}
    for line in git(cwd, "patch-id", "--stable", input=log).stdout.splitlines():
        pid, _, sha = line.partition(" ")
        ids[sha] = pid
    found = [
        next(
            (
                r
                for r in rows
                if r.get("head_after") == c
                or (r.get("patch_id") and r.get("patch_id") == ids.get(c))
            ),
            None,
        )
        for c in commits
    ]
    labels = dict.fromkeys(
        f"{r.get('model')} through Codex ({r.get('effort')} effort)" for r in found if r
    )
    if not labels:
        return "Built by: Claude Opus"
    opus = " and Claude Opus" if not all(found) else ""
    return f"Built by: {', '.join(labels)}{opus}"
