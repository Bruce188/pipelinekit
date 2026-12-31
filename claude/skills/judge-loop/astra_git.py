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
import errno
import fnmatch
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from enum import Enum

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
# The flags of every diff the runner reads: no textconv or external diff.
PATCH_FLAGS = ("--no-color", "--no-textconv", "--no-ext-diff")
SPEC = ("--pathspec-from-file=-", "--pathspec-file-nul")
OWNER = "made-by-pipelinekit"  # in .astra/: the runner made the folder


def git(cwd: str, *args: str, pin: dict | None = None, **kw):
    """git in cwd; with pin, the way git runs once Codex has run (pinned())."""
    env, flags = (pin["env"], pin["flags"]) if pin else (None, [])
    if pin and args[0] in ("status", "ls-files"):
        # listed() recognizes Git's directory diagnostics in the C locale.
        env = dict(env, LC_ALL="C")
    # Text mode translates carriage returns even inside NUL-delimited names.
    if "-z" in args and "text" not in kw:
        result = git(cwd, *args, pin=pin, text=False, **kw)
        result.stdout = os.fsdecode(result.stdout)
        result.stderr = os.fsdecode(result.stderr)
        return result
    if kw.setdefault("text", True):
        kw.setdefault("encoding", "utf-8")
        kw.setdefault("errors", "surrogateescape")
    return subprocess.run(
        ["git", *flags, *args], cwd=cwd, capture_output=True, env=env, **kw
    )


def git_out(cwd: str, *args: str, pin: dict | None = None) -> str:
    if args[0] == "rev-parse":
        p = git(cwd, *args, pin=pin, text=False)
        return os.fsdecode(p.stdout.removesuffix(b"\n")) if not p.returncode else ""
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
    [include] of ../.gitconfig), also one an include names that does not
    exist yet: Codex could put a filter in it that the runner's git would
    run. Such a repo stays on Opus."""
    out = git_out(wt, "config", "--list", "--show-origin", "--name-only", "-z")
    files = [o[5:] for o in out.split("\0")[0::2] if o.startswith("file:")]
    inc = git_out(
        wt, "config", "--show-origin", "-z", "--get-regexp", r"^include(if\..*)?\.path$"
    ).split("\0")
    for origin, entry in zip(inc[0::2], inc[1::2], strict=False):
        value = os.path.expanduser(entry.partition("\n")[2])
        if origin.startswith("file:") and value:  # relative to the including file
            files.append(os.path.join(os.path.dirname(origin[5:]), value))
    dirs = [
        os.path.realpath(git_out(wt, "rev-parse", "--path-format=absolute", f))
        for f in ("--git-dir", "--git-common-dir")
    ]
    top = os.path.realpath(wt)
    for name in files:
        path = os.path.realpath(os.path.join(wt, name))
        inside = (path + "/").startswith(top + "/")
        if inside and not any((path + "/").startswith(d + "/") for d in dirs):
            return True
    return False


def ours(wt: str) -> bool:
    """.astra/ is missing, a link, or the runner's (OWNER inside, nothing in
    it tracked): fresh_astra() may empty it."""
    top = os.path.join(wt, ".astra")
    if os.path.islink(top) or not os.path.lexists(top):
        return True
    if git_out(wt, "ls-files", "--", ".astra"):
        return False
    return os.path.isfile(os.path.join(top, OWNER)) and not os.path.islink(
        os.path.join(top, OWNER)
    )


def ineligible(wt: str) -> str:
    """Why this project stays on Opus, '' when Codex can work in it. status,
    run and /kit all ask this."""
    if has_submodules(wt):  # git would run code from a submodule's git dir
        return "the repository has submodules"
    if config_in_tree(wt):  # Codex could add a filter the runner's git runs
        return "the git config includes a file in the worktree"
    top = os.path.join(wt, ".astra")
    if (
        not os.path.islink(top)
        and os.path.isdir(top)
        and not os.access(top, os.R_OK | os.W_OK | os.X_OK)
    ):
        return "cannot access .astra/; check its permissions"
    if not ours(wt):
        return "the worktree has a .astra/ folder the runner did not make"
    return ""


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


HOOK_NAMES = (
    "applypatch-msg",
    "pre-applypatch",
    "post-applypatch",
    "pre-commit",
    "pre-merge-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "pre-rebase",
    "post-checkout",
    "post-merge",
    "pre-push",
    "pre-receive",
    "update",
    "proc-receive",
    "post-receive",
    "post-update",
    "push-to-checkout",
    "pre-auto-gc",
    "post-rewrite",
    "sendemail-validate",
    "fsmonitor-watchman",
    "p4-changelist",
    "p4-prepare-changelist",
    "p4-post-changelist",
    "p4-pre-submit",
    "post-index-change",
    "reference-transaction",
)


def snapshot(roots: list[str]) -> dict:
    """Every entry under the roots: a file's mode and hash, a link's text,
    where it leads and what is there. A folder behind a link is walked too,
    under the link's path and a slash, when Codex can write in it. A walk
    without recursion: Codex chooses how deep the folders go."""
    if not roots:
        return {}
    # hook_roots always starts with this checkout's .git entry.
    wt = os.path.dirname(roots[0])
    real_wt = os.path.realpath(wt)
    tmp = os.path.join(wt, ".astra", "tmp")
    scratch = (tmp, os.path.realpath(tmp))
    seen: dict = {}
    # The kit also delegates to .githooks, even with a different hooksPath.
    named = [*roots[1:], os.path.join(wt, ".githooks")]
    hook_dirs = dict.fromkeys(r.rstrip("/") or "/" for r in named)
    # (path, its folder without links, its root), the last one first
    todo: list[tuple[str, str, str]] = []
    followed = set()

    def names(folder: str, real: str, root: str) -> None:
        todo.extend((os.path.join(folder, n), real, root) for n in HOOK_NAMES)

    def walk(folder: str, real: str, root: str) -> None:
        """What is in a folder; one behind a link ends in a slash."""
        # A configured hooksPath may point at scratch or one of its parents.
        where = (os.path.abspath(folder), real)
        if any(under(w, t) for w in where for t in scratch):
            seen[folder] = ("unreadable",)
            return
        seen[folder] = ("dir",)
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            seen[folder] = ("unreadable",)
            # Search permission leaves hooks executable without a listing.
            if folder.rstrip("/") in hook_dirs and os.access(folder, os.X_OK):
                names(folder, real, root)
            return
        todo.extend((os.path.join(folder, n), real, root) for n in entries)

    def link(path: str, root: str) -> None:
        text, real = os.readlink(path), os.path.realpath(path)
        inside = under(real, real_wt)  # Codex can write nowhere else
        if any(under(real, t) for t in scratch):
            seen[path] = ("link", text, real, "unreadable")
            return
        try:
            st = os.stat(path)
        except OSError as e:
            gone = e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)
            seen[path] = ("link", text, real, "gone" if gone else "unreadable")
            return
        if stat.S_ISDIR(st.st_mode):
            seen[path] = ("link", text, real, "dir")
            if not inside or (root, real) in followed:
                return
            followed.add((root, real))
            if under(os.path.realpath(os.path.dirname(path)), real):
                if path in hook_dirs:  # the link is in its own target
                    names(path + "/", real, root)
            else:
                walk(path + "/", real, root)
        elif not inside or not stat.S_ISREG(st.st_mode):
            seen[path] = ("link", text, real, "outside" if not inside else "other")
        else:
            try:
                seen[path] = ("link", text, real, st.st_mode, file_hash(path))
            except OSError:
                seen[path] = ("link", text, real, "unreadable")

    def note(path: str, parent: str, root: str) -> None:
        if path in seen:
            return
        if any(under(os.path.abspath(path), t) for t in scratch):
            seen[path] = ("unreadable",)  # there or not: Codex's to write
            return
        try:
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                link(path, root)
            elif stat.S_ISREG(st.st_mode):
                seen[path] = (st.st_mode, file_hash(path))
            elif stat.S_ISDIR(st.st_mode):
                if path == roots[0]:  # a checkout's own .git dir
                    seen[path] = ("dir",)
                else:
                    walk(path, os.path.join(parent, os.path.basename(path)), root)
            else:
                seen[path] = ("other", st.st_mode)
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError:
            seen[path] = ("unreadable",)

    note(roots[0], real_wt, "")
    for root in hook_dirs:
        # A link on the way to the root moves the whole folder.
        parent = os.path.dirname(root)
        while under(parent, wt) and parent != wt:
            if os.path.islink(parent):
                real = os.path.realpath(parent)
                seen[parent] = ("link", os.readlink(parent), real, "dir")
            parent = os.path.dirname(parent)
        todo.append((root, os.path.realpath(os.path.dirname(root)), root))
        while todo:
            note(*todo.pop())
    return seen


def under(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def file_hash(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def unsure(state: tuple) -> bool:
    return state[0] == "unreadable" or (state[0] == "link" and state[3] == "unreadable")


def unchecked(hooks: dict) -> str:
    paths = [p for p, state in hooks.items() if unsure(state)]
    if paths:
        return (
            "cannot check git hooks; held back for review: "
            + show_paths(paths)
            + "; restore access (chmod u+rwx for a folder, chmod u+rw for a file)"
            " and run status"
        )
    return ""


def moved(old: tuple | None, new: tuple | None) -> bool:
    """A link that was not there before, or says something else now."""
    return bool(new) and new[0] == "link" and (not old or old[:2] != new[:2])


def rerouted(old: tuple | None, new: tuple | None) -> bool:
    """Your own link, which leads elsewhere through one that changed. It is
    not removed, nor is what it leads to disarmed: both may be yours."""
    if not (old and new and old[0] == new[0] == "link") or len(old) == 2:
        return False
    return old[1] == new[1] and old[2] != new[2]


def hooks_differ(before: dict, after: dict) -> list[str]:
    # A marker of an older version did not look behind a link.
    old_links = [p for p, v in before.items() if v[0] == "link" and len(v) == 2]

    def same(path: str) -> bool:
        old, new = before.get(path), after.get(path)
        if old == new or any(path.startswith(q + "/") for q in old_links):
            return True
        if not (old and new and old[0] == new[0] == "link") or moved(old, new):
            return False
        return len(old) == 2

    return sorted(p for p in {*before, *after} if not same(p))


def can_run(state: tuple) -> bool:
    mode = state[3] if state[0] == "link" else state[0]
    return isinstance(mode, int) and bool(mode & 0o111)


def disarm(
    before: dict,
    roots: list[str],
    dotgit: bytes | None,
    skip: str = "",
    links: dict | None = None,
) -> tuple[list[str], list[str], dict]:
    """Make the hooks Codex added or changed harmless: links go, files lose
    their execute bits, and a .git file gets its old content back, also when
    Codex made it a folder. Not under skip. (what changed, what was disarmed,
    why a step failed); only active_hooks() says whether it worked."""
    from astra_recovery import preserve

    acted: list[str] = []
    why: dict = {}

    def differ() -> tuple[dict, list[str]]:
        after = snapshot(roots)
        paths = hooks_differ(before, after)
        return after, [p for p in paths if not (skip and under(p, skip))]

    def step(path: str, do) -> None:
        try:
            do()
            acted.append(path)
        except (OSError, RecursionError) as e:
            why[path] = getattr(e, "strerror", None) or str(e)

    def restore() -> None:
        if os.path.isdir(roots[0]) and not os.path.islink(roots[0]):
            preserve(roots[0], roots)
        elif os.path.lexists(roots[0]):
            os.unlink(roots[0])
        with open(roots[0], "wb") as f:
            f.write(dotgit)

    after, changed = differ()
    if dotgit is not None and roots and roots[0] in changed:
        step(roots[0], restore)
    # Links first: what is behind one Codex laid is not Codex's to change.
    laid: list[str] = []
    for path in changed:
        if path == roots[0] or any(under(path, q) for q in laid):
            continue
        old, new = before.get(path), after.get(path)
        if rerouted(old, new):
            laid.append(path)
        elif moved(old, new):
            laid.append(path)
            step(path, lambda path=path: os.unlink(path))
            if links is not None and path not in why:
                links[path] = new[1]

    def disable(path: str, state: tuple) -> None:
        if path not in before and os.lstat(path).st_nlink > 1:
            # A hard link: the mode is also that of a file of yours.
            preserve(path, roots)
            if links is not None:
                links[path] = None
        else:
            mode = stat.S_IMODE(state[3] if state[0] == "link" else state[0])
            os.chmod(path, mode & ~0o111)

    after, now = differ()
    for path in now:
        state = after.get(path)
        if path == roots[0] or not state or not can_run(state):
            continue
        if any(under(path, q) for q in laid):
            continue
        step(path, lambda path=path, state=state: disable(path, state))
    return changed, acted, why


class Action(Enum):
    ACCESS = "restore access to each {} and run status to check again"
    RETRY = (
        "fix the patch error for each {} and run status to retry "
        "without deleting anything"
    )
    REMOVE = "remove each {} and run status"
    MOVE = (
        "move each {} outside the worktree and its hook folders, run status, "
        "then put back what you want to keep"
    )


def saved(path: str, blob: str, mode: int) -> bool:
    """Compare Git's blob id with the actual bytes, without clean filters."""
    if not blob or len(blob) not in (40, 64):
        return False
    if stat.S_ISLNK(mode):
        data = os.fsencode(os.readlink(path))
    elif stat.S_ISREG(mode):
        with open(path, "rb") as stream:
            data = stream.read()
    else:
        return False
    digest = hashlib.sha1 if len(blob) == 40 else hashlib.sha256
    return digest(f"blob {len(data)}\0".encode() + data).hexdigest() == blob


def action(
    path: str,
    reason: str,
    kept: dict | None,
    rel: str,
    kind: str = "",
    patch_access: str = "",
) -> tuple[Action, str]:
    """First matching recovery step and its label. Only a verified copy or
    an entry without data makes removal safe."""
    try:
        mode = os.lstat(path.rstrip("/")).st_mode
        if stat.S_ISDIR(mode) and not os.access(path, os.R_OK | os.X_OK):
            return Action.ACCESS, "unreadable folder (chmod u+rwx)"
        if stat.S_ISREG(mode) and not os.access(path, os.R_OK):
            return Action.ACCESS, "unreadable file (chmod u+rw)"
        parent = os.path.dirname(path.rstrip("/"))
        if reason in (
            os.strerror(errno.EACCES),
            os.strerror(errno.EPERM),
        ) or not os.access(parent, os.W_OK | os.X_OK):
            return Action.ACCESS, "blocked entry (grant write access to the parent)"
        if reason == "unsafe replacement":
            return Action.MOVE, kind or "unsaved path"
        if patch_access:
            return Action.ACCESS, patch_access
        if kept is None:
            return Action.RETRY, "unsaved entry"
        if stat.S_ISDIR(mode):
            if kind == "empty folder" or (not kind and not os.listdir(path)):
                return Action.REMOVE, "empty folder"
        elif any(
            test(mode)
            for test in (stat.S_ISFIFO, stat.S_ISSOCK, stat.S_ISBLK, stat.S_ISCHR)
        ):
            return Action.REMOVE, kind or "special file"
        elif saved(path, kept.get(rel, ""), mode):
            return Action.REMOVE, "file or link saved in the patch"
    except PermissionError:
        return Action.ACCESS, "blocked entry (restore parent access)"
    except OSError:
        if kept is None:
            return Action.RETRY, "unsaved entry"
    return Action.MOVE, kind or "unsaved path"


def instructions(entries: dict) -> tuple[dict, str]:
    """Name the removable entries first and explain only the visible labels."""
    order = sorted(
        entries,
        key=lambda p: (entries[p][0] != Action.REMOVE, entries[p][1] == "unsaved path"),
    )
    shown = {p: entries[p][1] for p in order}
    groups = {}
    for p in order[:5]:
        step, label = entries[p]
        groups.setdefault(step, {})[label] = None
    return shown, "; ".join(
        step.value.format(" and ".join(labels)) for step, labels in groups.items()
    )


def advise(
    left: dict, after: dict, wt: str, kept: dict | None, patch_access: str
) -> tuple[dict, str]:
    """Use the hook snapshot to distinguish empty trees from folders with data."""
    full: set[str] = set()
    for path, state in after.items():
        while state[0] != "dir" and (path := os.path.dirname(path)) not in full:
            full.add(path)
            if path == os.path.dirname(path):
                break

    dotgit = os.path.join(wt, ".git")
    entries = {}
    for p, why in left.items():
        if p == dotgit:
            continue
        state = after.get(p, ("",))
        kind = ""
        if state[0] == "dir":
            kind = "folder with content" if p.rstrip("/") in full else "empty folder"
        elif state[0] == "other":
            if stat.S_ISFIFO(state[1]):
                kind = "named pipe"
            elif stat.S_ISSOCK(state[1]):
                kind = "socket"
        entries[p] = action(p, why, kept, os.path.relpath(p, wt), kind, patch_access)

    shown, advice = instructions(entries)
    if dotgit in left:
        shown = {dotgit: left[dotgit], **shown}
        first = "restore the checkout's original .git entry and run status"
        advice = first + ("; " + advice if advice else "")
    return shown, advice


def active_hooks(before: dict, after: dict, roots: list[str], why: dict) -> dict:
    """The one check that no hook Codex left can run, now or once its folder
    is opened: each path that is still active or cannot be checked, and why.
    Harmless: a path that is gone, a listed folder used only as a container,
    a file without execute bits that no hook of yours
    beside it could read in, and a link from before that leads to one of
    these."""
    folders = [
        *roots[1:],
        *([os.path.join(os.path.dirname(roots[0]), ".githooks")] if roots else []),
    ]
    live = [
        r
        for r in folders
        if any(can_run(after.get(os.path.join(r, n), ("",))) for n in HOOK_NAMES)
    ]
    left: dict = {}
    laid: list[str] = []
    for path in hooks_differ(before, after):
        old, new = before.get(path), after.get(path)
        if path == roots[0]:
            active = not old or not new or old[1:] != new[1:]
        else:
            active = bool(new) and (
                moved(old, new)
                or rerouted(old, new)
                or can_run(new)
                # Git and hook delegates may try to read these even without
                # execute bits. Use the snapshot only, never open a FIFO.
                or new[0] == "other"
                or (new[0] == "dir" and os.path.basename(path) in HOOK_NAMES)
            )
            helper = bool(new) and (new[0] == "link" or isinstance(new[0], int))
            if helper and not active and os.path.basename(path) not in HOOK_NAMES:
                active = any(under(path, r) for r in live)
                if active:
                    why = {**why, path: "a hook beside it can run it"}
        behind = any(under(path, q) for q in laid)
        if active and not behind:
            left[path] = why.get(path, "")
            if moved(old, new) or rerouted(old, new):
                laid.append(path)
    for path, state in after.items():
        if unsure(state):
            left[path] = why.get(path) or "cannot be checked"
    return left


def baseline(before: dict, now: dict, left) -> dict:
    """What a later check compares with: now, but before for what is left and
    all under it, so a change made since to another path is not undone."""

    def open_(path: str) -> bool:
        return any(under(path, q.rstrip("/")) for q in left)

    kept = {p: v for p, v in now.items() if not open_(p)}
    return {**kept, **{p: v for p, v in before.items() if open_(p)}}


def on_disk(path: str, pin: dict):
    """What is at path now: a link's target, a file's hash, None if nothing."""
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return ["link", os.readlink(path)]
        if not stat.S_ISREG(st.st_mode):
            return ["other", st.st_mode]
        with open(path, "rb") as f:
            return [st.st_mode, hashlib.sha256(f.read()).hexdigest()]
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as e:
        pin.setdefault("read_errors", {})[path] = e.strerror
        return ["unreadable"]


STEERING = frozenset((".githooks", ".husky", ".claude", ".codex", ".agents"))


def steering(path: str) -> bool:
    """A git hook, or a file Claude Code or Codex reads as settings or
    instructions."""
    parts = path.rstrip("/").split("/")
    return (
        not STEERING.isdisjoint(parts)
        or parts[-1] in (".mcp.json", "AGENTS.md", "AGENTS.override.md")
        or fnmatch.fnmatchcase(parts[-1], "CLAUDE*.md")
    )


SKIP_TMP = ":(exclude,top).astra/tmp"


def display(text: str) -> str:
    """Keep printable Unicode, escape invalid bytes and terminal controls."""

    def escaped(c: str) -> str:
        if "\udc80" <= c <= "\udcff":
            return f"\\x{ord(c) - 0xDC00:02x}"
        return repr(c)[1:-1]

    shown = "".join(c if c.isprintable() else escaped(c) for c in text)
    # An explicit ASCII terminal still needs printable Unicode escaped.
    if os.environ.get("PYTHONIOENCODING", "").partition(":")[0].lower() == "ascii":
        return "".join(c if c.isascii() else ascii(c)[1:-1] for c in shown)
    return shown


def show_paths(paths: Iterable[str], separator: str = ", ", limit: int = 720) -> str:
    """Shorten diagnostics only. Count every remaining entry."""
    entries = iter(paths)
    shown = []
    remaining = 0
    for entry in entries:
        limit -= len(display(entry).encode()) + len(separator)
        if shown and (limit < 0 or len(shown) == 5):
            remaining = 1 + sum(1 for _ in entries)
            break
        shown.append(entry)
    if remaining:
        shown.append(f"... and {remaining} more")
    return separator.join(shown)


def emit(message: str, *, file=None) -> None:
    """One physical line per diagnostic, including untrusted Git and Codex text."""
    print(display(message), file=file)


def scan_notes(pin: dict) -> None:
    """Report each kind of warning once across repeated Git scans."""
    errors = pin.get("read_errors", {})
    notes = (
        (f"astra: cannot read {p!r}: {why}" for p, why in errors.items()),
        pin.get("git_notes", ()),
        (
            f"astra: invalid UTF-8 in file name: {p}"
            for p in pin.get("invalid_names", ())
        ),
    )
    for group in notes:
        if message := show_paths(map(display, group), "\n"):
            print(message, file=sys.stderr)


def listed(result, pin: dict, prefix: int = 0) -> list[str]:
    """Git can warn about the same directory on every scan of a run."""
    warned = pin.setdefault("warnings", set())
    for line in re.split(
        r"\n(?=warning: |error: |fatal: )", result.stderr.rstrip("\n")
    ):
        if line and line not in warned:
            warned.add(line)
            if result.returncode or "could not open directory" in line:
                pin.setdefault("incomplete", set()).add(line)
            else:
                pin.setdefault("git_notes", []).append(f"astra: {line}")
    paths = [p[prefix:] for p in result.stdout.split("\0") if p]
    noted = pin.setdefault("invalid_names", {})
    for path in paths:
        if path in noted or path.isascii():
            continue
        if re.search(r"[\udc80-\udcff]", path):
            noted[path] = None
    return paths


def all_ignored(wt: str, pin: dict) -> list[str]:
    """Positive literal pathspecs prune traversal. An exclude alone still
    lets ls-files --ignored open every directory under .astra/tmp."""
    names = [n for n in os.listdir(wt) if n not in (".git", ".astra")]
    top = os.path.join(wt, ".astra")
    if not os.path.islink(top) and os.path.isdir(top):
        try:
            names.extend(f".astra/{n}" for n in os.listdir(top) if n != "tmp")
        except OSError as e:
            pin.setdefault("incomplete", set()).add(
                f"cannot read .astra/: {e.strerror}"
            )
    args = ("ls-files", "-z", "-o", "-i", "--exclude-standard")
    paths = []
    for i in range(0, len(names), 512):
        specs = [f":(literal){n}" for n in names[i : i + 512]]
        paths.extend(listed(git(wt, *args, "--", *specs, pin=pin), pin))
    return paths


def ignored(wt: str, pin: dict) -> list[str]:
    """The git-ignored files that steer an agent: git status never shows them."""
    links = linked_settings(wt, pin)
    return [p for p in all_ignored(wt, pin) if steering(p) or is_behind(p, links)]


def ignored_state(wt: str, pin: dict) -> dict:
    """Each ignored file outside .astra/ with its size, ctime and mode: what
    Codex changed there (node_modules, .venv, build output) no commit or
    diff shows, and the session's checks run it."""
    seen = {}
    for p in all_ignored(wt, pin):
        if not p.startswith(".astra/"):
            with contextlib.suppress(OSError):
                st = os.lstat(os.path.join(wt, p))
                seen[p] = (st.st_size, st.st_ctime_ns, st.st_mode)
    return seen


KNOWN = {
    ".claude": ("settings.json", "settings.local.json"),
    ".codex": ("config.toml",),
    ".githooks": HOOK_NAMES,
}


def unlisted(pin: dict, known=()) -> list[str]:
    """The folders git could not list, but for the warnings in known."""
    found = (
        re.search(r"could not open directory '(.+?)/?': [^:]*$", line, re.S)
        for line in sorted(pin.get("incomplete", set()).difference(known))
    )
    return [m[1] for m in found if m]


def linked_settings(wt: str, pin: dict) -> set[str]:
    """Where in the worktree a settings path leads through a link: with
    .claude a link to conf/, what is read is in conf/."""
    real = os.path.realpath(wt)
    listed_ = git(wt, "ls-files", "-s", "-z", pin=pin).stdout.split("\0")
    links = [e.partition("\t")[2] for e in listed_ if e.startswith("120000 ")]
    found = set()
    for path in [*links, *os.listdir(wt)]:
        full = os.path.join(wt, path)
        if steering(path) and os.path.islink(full):
            leads = os.path.realpath(full)
            if under(leads, real) and leads != real:
                found.add(os.path.relpath(leads, real))
    return found


def is_behind(path: str, links: set[str]) -> bool:
    return any(under(path.rstrip("/"), t) for t in links)


def dirty(wt: str, pin: dict) -> dict:
    """Every path git status shows, untracked ones too, and the ignored files
    that steer an agent, with what is on disk: taken before Codex runs, so
    that the commit holds only what it changed."""
    p = git(
        wt,
        *("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"),
        "--ignore-submodules=all",
        "--",
        SKIP_TMP,
        pin=pin,
    )
    paths = listed(p, pin, prefix=3) + ignored(wt, pin)
    # Git omits untracked files under searchable but unlistable directories.
    # Check known settings directly, without following a directory link.
    for folder in dict.fromkeys((*KNOWN, *unlisted(pin))):
        names = KNOWN.get(os.path.basename(folder), ())
        root = os.path.join(wt, folder)
        if os.path.islink(root) or not os.path.isdir(root) or os.access(root, os.R_OK):
            continue
        for name in names:
            rel = f"{folder}/{name}"
            if (
                rel not in paths
                and os.path.lexists(os.path.join(wt, rel))
                and not git_out(wt, "ls-files", "--", rel, pin=pin)
            ):
                paths.append(rel)
            if rel in paths:
                pin.setdefault("direct", set()).add(rel)
    # git status says nothing of a file marked skip-worktree (S) or
    # assume-unchanged (a small letter).
    marked = git(wt, "ls-files", "-v", "-z", pin=pin).stdout.split("\0")
    paths += [
        e[2:] for e in marked if (e[:1] == "S" or e[:1].islower()) and steering(e[2:])
    ]
    return {p: on_disk(os.path.join(wt, p), pin) for p in dict.fromkeys(paths)}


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
            return f.read(65536).decode("utf-8", "surrogateescape")
    except OSError:
        return ""


def changed_since(wt: str, pin: dict, before: dict) -> list[str]:
    """The paths whose state on disk differs from before (dirty())."""
    return sorted(p for p, v in dirty(wt, pin).items() if before.get(p, "") != v)


# Dot files that only list names or set an editor's whitespace: they run
# nothing and steer no agent, so the commit holds them.
PLAIN_DOTS = (".gitignore", ".dockerignore", ".prettierignore", ".eslintignore")
PLAIN_DOTS += (".editorconfig",)


def held(path: str) -> bool:
    """A path something other than the build reads or runs: a component that
    starts with a dot (but a PLAIN_DOTS file outside dot folders), a
    CLAUDE*.md or AGENTS.md, or a nested repository (ends in /)."""
    parts = path.rstrip("/").split("/")
    if parts[-1] in PLAIN_DOTS and not path.endswith("/"):
        parts = parts[:-1]
    return path.endswith("/") or steering(path) or any(p.startswith(".") for p in parts)


def literal(paths: list[str]) -> str:
    """Paths for --pathspec-from-file, never read as pathspec magic."""
    return "".join(f":(literal){p}\0" for p in paths)


def clean_scratch(path: str) -> None:
    """Under the run lock, remove only our own entries, relative to open
    directories. Never open a file or follow a link, even during descent."""
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY

    failures = []

    def empty(fd: int, relative: str) -> bool:
        parent = os.fstat(fd)
        if parent.st_uid != os.geteuid():
            raise PermissionError("not owned by this user")
        removed = True
        for name in os.listdir(fd):
            label = os.path.join(relative, name)
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if st.st_uid != parent.st_uid or st.st_dev != parent.st_dev:
                    raise PermissionError("different owner or filesystem")
                if stat.S_ISDIR(st.st_mode):
                    child = os.open(name, flags, dir_fd=fd)
                    try:
                        if not empty(child, label):
                            removed = False
                            continue
                    finally:
                        os.close(child)
                    os.rmdir(name, dir_fd=fd)
                else:
                    os.unlink(name, dir_fd=fd)
            except (OSError, RecursionError) as e:
                removed = False
                reason = getattr(e, "strerror", None) or e
                failures.append(f"{label}: {reason}")
        return removed

    if not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError("cannot write TMPDIR (.astra/tmp)")
    try:
        fd = os.open(path, flags)
        try:
            empty(fd, "")
            if failures:
                emit(
                    f"astra: cannot remove old scratch {show_paths(failures)}",
                    file=sys.stderr,
                )
        finally:
            os.close(fd)
    except OSError as e:
        emit(f"astra: cannot clean old scratch: {e.strerror or e}", file=sys.stderr)


def fresh_astra(wt: str) -> None:
    """.astra/ as a real folder with scratch space and the held patches of earlier runs:
    Replace links and stale commit messages. Only
    for a folder the runner made (ours(); ineligible() checked it)."""
    top = os.path.join(wt, ".astra")
    if not ours(wt):
        raise OSError(f"{top} is not the runner's")
    if os.path.islink(top):
        os.unlink(top)
    os.makedirs(top, exist_ok=True)
    for name in os.listdir(top):
        path = os.path.join(top, name)
        patch = name.startswith("held-") and name.endswith(".patch")
        if (
            (patch or name == OWNER or fnmatch.fnmatchcase(name, "hook-links-*.txt"))
            and os.path.isfile(path)
            and not os.path.islink(path)
        ):
            continue
        if not os.path.islink(path) and os.path.isdir(path):
            if name == "tmp":
                clean_scratch(path)
            else:
                try:
                    shutil.rmtree(path)
                except RecursionError as e:  # Python before 3.13
                    raise OSError(f"{path} is nested too deeply") from e
        else:
            os.unlink(path)
    if not os.path.isfile(os.path.join(top, OWNER)):
        write_astra(wt, OWNER, b"")


def write_astra(wt: str, name: str, data: bytes) -> str:
    """Write .astra/<name> as a new file, never through a link Codex laid."""
    top = os.path.join(wt, ".astra")
    if os.path.islink(top) or (os.path.lexists(top) and not os.path.isdir(top)):
        os.unlink(top)
    if not os.path.isdir(top):  # made here: the runner's (ours())
        os.makedirs(top)
        if name != OWNER:
            write_astra(wt, OWNER, b"")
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


@contextlib.contextmanager
def side_index(pin: dict):
    """The pin with an index of its own, in the git dir: Codex cannot write
    there, and TMPDIR may be gone by now. OSError when there is no room."""
    tmp = tempfile.mkdtemp(prefix="astra-", dir=pin["env"]["GIT_DIR"])
    try:
        yield {**pin, "env": dict(pin["env"], GIT_INDEX_FILE=f"{tmp}/index")}
    finally:
        try:
            shutil.rmtree(tmp)
        except OSError as e:
            emit(f"astra: cannot remove {tmp}: {e.strerror}", file=sys.stderr)


def keep_patch(wt: str, data: bytes) -> str:
    """Write the held patch; one with the same content is not written twice
    (status tries a hold that failed again and again)."""
    top = os.path.join(wt, ".astra")
    if not os.path.islink(top) and os.path.isdir(top):
        for name in sorted(os.listdir(top)):
            path = os.path.join(top, name)
            if not fnmatch.fnmatchcase(name, "held-*.patch") or os.path.islink(path):
                continue
            if os.path.isfile(path) and os.path.getsize(path) == len(data):
                with open(path, "rb") as f:
                    if f.read() == data:
                        return path
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    return write_astra(wt, f"held-{stamp}.patch", data)


def hold_back(
    wt: str, pin: dict, paths: list[str], before: dict
) -> tuple[str, dict | None]:
    """Keep what Codex changed at these paths in .astra/held-<time>.patch
    (against HEAD) and take it off the disk: (the line that names them, each
    file held with the blob Codex wrote, for the run record). Only once the
    patch is written and reverses cleanly; else every file stays
    as it is and the files are None: the caller refuses the run. A path that held edits
    before the run (in before) is put back as it was: removed if it was
    gone, else left (Codex could not change it: outer_args binds it
    read-only). A nested repository is only named: it stays, untracked, out
    of the commit."""
    files = [p for p in paths if not p.endswith("/")]
    from astra_hold import candidates, isolate, restore_filtered, verify

    try:
        files, head = candidates(wt, pin, files)
    except OSError as e:
        pin["hold_paths"] = files
        return f"astra: cannot prepare patch ({e})", None
    pin["hold_paths"] = files
    pin["unpatched"] = [p for p in paths if p.endswith("/")]
    if not files:
        return "", {}
    shown = show_paths(files)
    failed = f"astra: could not hold back {shown}; left on disk, not committed"
    # Renames as a delete and an add: each --raw record then names one path.
    flat = ("--no-renames", *PATCH_FLAGS)
    try:
        with side_index(pin) as side:
            isolate(wt, side)
            base = "--empty" if pin.get("unborn") else "HEAD"
            steps = [git(wt, "read-tree", base, pin=side)]
            direct = pin.get("direct", set()).intersection(files)
            ordinary = [p for p in files if p not in direct]
            if ordinary:
                steps.append(
                    git(
                        wt,
                        "add",
                        "--sparse",
                        "-A",
                        "-f",
                        *SPEC,
                        pin=side,
                        input=literal(ordinary),
                    )
                )
            if direct:
                # git add enumerates the parent even for literal file names.
                steps.append(
                    git(
                        wt,
                        "update-index",
                        "--add",
                        "--remove",
                        "-z",
                        "--stdin",
                        pin=side,
                        text=False,
                        input=b"".join(os.fsencode(p) + b"\0" for p in direct),
                    )
                )
            diff = git(wt, "diff", "--cached", "--binary", *flat, pin=side, text=False)
            raw = git(
                wt, "diff", "--cached", "--raw", "-z", "--no-abbrev", *flat, pin=side
            )
            if not any(r.returncode for r in (*steps, diff, raw)):
                blobs = verify(wt, side, files, raw.stdout)
                if not blobs:
                    pin["blocked"].update(dict.fromkeys(files, ""))
                    return f"{failed} (patch would not preserve the files)", {}
    except OSError as e:
        if isinstance(e, PermissionError):
            pin["patch_access"] = (
                "blocked entry (grant write access to the Git directory)"
            )
        return f"{failed} (no index of its own: {e.strerror})", None
    for result in (*steps, diff, raw):
        if result.returncode:
            error = os.fsdecode(result.stderr).splitlines()
            why = error[0][:180] if error else "git could not prepare the patch"
            return f"{failed} ({why})", None
    try:
        patch = keep_patch(wt, diff.stdout)
    except OSError as e:
        if isinstance(e, PermissionError):
            pin["patch_access"] = "blocked entry (restore access to .astra/)"
        return f"{failed} (cannot write a patch in .astra/: {e.strerror})", None
    where = os.path.relpath(patch, wt)
    if git(wt, "apply", "--check", "-R", patch, pin=pin).returncode:
        return failed + f" (the patch {where} does not match)", None
    originals = pin.get("filtered", {})
    restored = set(files).intersection(originals)
    for name in restored:
        try:
            restore_filtered(wt, name, originals[name])
        except OSError as e:
            return f"{failed} (cannot restore {name}: {e.strerror})", None
    tracked = [p for p in files if p not in before and p in head and p not in restored]
    if tracked:
        restore = ("restore", "--source=HEAD", "--worktree", *SPEC)
        if git(wt, *restore, pin=pin, input=literal(tracked)).returncode:
            return f"{failed} (git restore failed)", None
        pin["restored"] = {p: head[p] for p in tracked}
    shown = show_paths(blobs)
    kept, stuck = [], []
    for p in files:
        if p in tracked or p in restored:
            continue
        if p in before and before[p] is not None:  # the user's own: left
            kept.append(p)
        elif os.path.lexists(os.path.join(wt, p)):
            try:
                os.unlink(os.path.join(wt, p))
            except OSError as e:  # active_settings() and active_hooks() refuse
                pin.setdefault("stuck", {})[p] = e.strerror
                stuck.append(p)
    pin["unpatched"].extend(p for p in kept + stuck if p not in blobs)
    kept = [p for p in kept if p in blobs]
    stuck = [p for p in stuck if p in blobs]
    left = f"; left on disk, they held edits from before: {show_paths(kept)}"
    still = f"; could not be taken off the disk: {show_paths(stuck)}"
    return (
        f"astra: held back for review in {where}, not committed: {shown} "
        "(configuration under a dot path, a CLAUDE*.md or AGENTS.md; apply it "
        f"by hand once read){left if kept else ''}{still if stuck else ''}",
        {p: blobs.get(p, "") for p in files},
    )
