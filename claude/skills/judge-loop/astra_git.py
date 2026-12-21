"""How astra.py runs git once Codex has run. Stdlib only.

Codex can write anything in the worktree, so after a run nothing it could
have written may run outside its sandbox: no repo hook (.githooks/, a
core.hooksPath in the tree, the pre-commit framework's .git/hooks), no filter
or diff driver, no fsmonitor, no git dir that a rewritten .git file points to,
and no file read through a link it laid.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
# The kit's pre-commit runs gitleaks from the top of the worktree, which reads
# these: Codex could allowlist a secret it adds.
SCAN_FILES = (".gitleaks.toml", ".gitleaksignore")


def git(cwd: str, *args: str, pin: dict | None = None, **kw):
    """git in cwd; with pin, the way git runs once Codex has run (pinned())."""
    env, flags = (pin["env"], pin["flags"]) if pin else (None, [])
    return subprocess.run(
        ["git", *flags, *args], cwd=cwd, capture_output=True, text=True, env=env, **kw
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


def hook_roots(wt: str) -> list[str]:
    """Where the hooks a later commit or push runs come from, and the
    settings of its secret scan."""
    common = git_out(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
    roots = [os.path.join(wt, ".git"), os.path.join(wt, ".githooks")]
    roots += [os.path.join(wt, name) for name in SCAN_FILES]
    roots.append(os.path.join(common, "hooks"))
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
    their execute bits, a scan setting is moved aside (<name>.astra-refused),
    and a .git file gets its old content back, also when Codex made it a
    folder."""
    scan = {os.path.join(wt, name) for name in SCAN_FILES}
    for path in changed:
        try:
            if path == os.path.join(wt, ".git") and dotgit is not None:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                elif os.path.lexists(path):
                    os.unlink(path)
                with open(path, "wb") as f:
                    f.write(dotgit)
            elif path in scan and os.path.lexists(path):
                os.replace(path, path + ".astra-refused")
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


def dirty(wt: str, pin: dict) -> dict:
    """Every path git status shows, untracked ones too, with what is on disk:
    taken before Codex runs, so that the commit holds only what it changed."""
    p = git(
        wt,
        *("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"),
        pin=pin,
    )
    return {e[3:]: on_disk(os.path.join(wt, e[3:])) for e in p.stdout.split("\0") if e}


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
