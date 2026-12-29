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
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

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
        kw.setdefault("errors", "surrogateescape")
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
    """Every entry under the roots: a link's target, a file's mode and hash."""
    if not roots:
        return {}
    # hook_roots always starts with this checkout's .git entry.
    wt = os.path.dirname(roots[0])
    scratch = os.path.join(wt, ".astra", "tmp")
    seen: dict = {}

    def note(path: str) -> None:
        # A configured hooksPath may point at scratch or one of its parents.
        if os.path.commonpath((os.path.abspath(path), scratch)) == scratch:
            seen[path] = ("unreadable",)
            return
        try:
            inspect(path)
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError:
            directory = seen.get(path) == ("dir",)
            seen[path] = ("unreadable",)
            if directory and path in hook_dirs and os.access(path, os.X_OK):
                # Search permission can leave hooks executable without a listing.
                for name in HOOK_NAMES:
                    note(os.path.join(path, name))

    def inspect(path: str) -> None:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            seen[path] = ("link", os.readlink(path))
        elif stat.S_ISREG(st.st_mode):
            with open(path, "rb") as f:
                seen[path] = (st.st_mode, hashlib.sha256(f.read()).hexdigest())
        elif stat.S_ISDIR(st.st_mode):
            seen[path] = ("dir",)
            if path != roots[0]:  # a checkout's own .git dir
                for name in os.listdir(path):
                    note(os.path.join(path, name))
        else:
            seen[path] = ("other", st.st_mode)

    # The kit also delegates to .githooks, even with a different hooksPath.
    hook_dirs = dict.fromkeys([*roots[1:], os.path.join(wt, ".githooks")])
    note(roots[0])
    for root in hook_dirs:
        note(root)
    return seen


def unchecked(hooks: dict) -> str:
    paths = [p for p, state in hooks.items() if state[0] == "unreadable"]
    if paths:
        return "cannot check git hooks; held back for review: " + ", ".join(paths)
    return ""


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
        warned = pin.setdefault("unreadable", set())
        if path not in warned:
            warned.add(path)
            emit(f"astra: cannot read {path!r}: {e.strerror}", file=sys.stderr)
        return ["unreadable"]


def steering(path: str) -> bool:
    """A file Claude Code or Codex reads as settings or instructions."""
    parts = path.rstrip("/").split("/")
    return (
        ".githooks" in parts
        or ".claude" in parts
        or ".codex" in parts
        or parts[-1] in (".mcp.json", "AGENTS.md")
        or fnmatch.fnmatchcase(parts[-1], "CLAUDE*.md")
    )


SKIP_TMP = ":(exclude,top).astra/tmp"


def display(text: str) -> str:
    """Keep printable Unicode, escape invalid bytes and terminal controls."""

    def escaped(c: str) -> str:
        if "\udc80" <= c <= "\udcff":
            return f"\\x{ord(c) - 0xDC00:02x}"
        return repr(c)[1:-1]

    return "".join(c if c.isprintable() else escaped(c) for c in text)


def emit(message: str, *, file=None) -> None:
    """One physical line per diagnostic, including untrusted Git and Codex text."""
    print(display(message), file=file)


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
                emit(f"astra: {line}", file=sys.stderr)
    paths = [p[prefix:] for p in result.stdout.split("\0") if p]
    for path in paths:
        if not path.isascii() and re.search(r"[\udc80-\udcff]", path):
            emit(f"astra: invalid UTF-8 in file name: {path}", file=sys.stderr)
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
    return [p for p in all_ignored(wt, pin) if steering(p)]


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
    for folder, names in (
        (".claude", ("settings.json", "settings.local.json")),
        (".codex", ("config.toml",)),
        (".githooks", HOOK_NAMES),
    ):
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
            return f.read(65536).decode("utf-8", "replace")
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
                emit(
                    f"astra: cannot remove old scratch {label}: {reason}",
                    file=sys.stderr,
                )
        return removed

    if not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError("cannot write TMPDIR (.astra/tmp)")
    try:
        fd = os.open(path, flags)
        try:
            empty(fd, "")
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
            (patch or name == OWNER)
            and os.path.isfile(path)
            and not os.path.islink(path)
        ):
            continue
        if not os.path.islink(path) and os.path.isdir(path):
            if name == "tmp":
                clean_scratch(path)
            else:
                shutil.rmtree(path)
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


def hold_back(
    wt: str, pin: dict, paths: list[str], before: dict
) -> tuple[str, dict | None]:
    """Keep what Codex changed at these paths in .astra/held-<time>.patch
    (against HEAD) and take it off the disk: (the line that names them, each
    file held with the blob Codex wrote, which built_by() matches). Only
    once the patch is written and reverses cleanly; else every file stays
    as it is and the files are None: the caller refuses the run. A path that held edits
    before the run (in before) is put back as it was: removed if it was
    gone, else left (Codex could not change it: outer_args binds it
    read-only). A nested repository is only named: it stays, untracked, out
    of the commit."""
    files = [p for p in paths if not p.endswith("/")]
    shown = ", ".join(paths)
    if not files:
        return f"astra: held back for review, not committed: {shown}", {}
    failed = f"astra: could not hold back {shown}; left on disk, not committed"
    # Renames as a delete and an add: each --raw record then names one path.
    flat = ("--no-renames", *PATCH_FLAGS)
    with tempfile.TemporaryDirectory(prefix="astra-") as tmp:
        side = {**pin, "env": dict(pin["env"], GIT_INDEX_FILE=f"{tmp}/index")}
        steps = [git(wt, "read-tree", "HEAD", pin=side)]
        direct = pin.get("direct", set()).intersection(files)
        ordinary = [p for p in files if p not in direct]
        if ordinary:
            steps.append(
                git(wt, "add", "-A", "-f", *SPEC, pin=side, input=literal(ordinary))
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
        raw = git(wt, "diff", "--cached", "--raw", "-z", "--no-abbrev", *flat, pin=side)
    if any(p.returncode for p in (*steps, diff, raw)) or not diff.stdout:
        return failed, None
    cells = raw.stdout.split("\0")
    blobs = {
        p: m.split()[3] for m, p in zip(cells[0::2], cells[1::2], strict=False) if m
    }
    name = f"held-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.patch"
    try:
        patch = write_astra(wt, name, diff.stdout)
    except OSError as e:
        return f"{failed} (cannot write .astra/{name}: {e.strerror})", None
    where = os.path.relpath(patch, wt)
    if git(wt, "apply", "--check", "-R", patch, pin=pin).returncode:
        return failed + f" (the patch {where} does not match)", None
    tracked = [
        p
        for p in files
        if p not in before
        and git(wt, "cat-file", "-e", f"HEAD:{p}", pin=pin).returncode == 0
    ]
    if tracked:
        restore = ("restore", "--source=HEAD", "--worktree", *SPEC)
        if git(wt, *restore, pin=pin, input=literal(tracked)).returncode:
            return failed, None
    kept = []
    for p in files:
        if p in tracked:
            continue
        if p in before and before[p] is not None:  # the user's own: left
            kept.append(p)
        elif os.path.lexists(os.path.join(wt, p)):
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(wt, p))
    left = f"; left on disk, they held edits from before: {', '.join(kept)}"
    return (
        f"astra: held back for review in {where}, not committed: {shown} "
        "(configuration under a dot path, a CLAUDE*.md or AGENTS.md; apply it "
        f"by hand once read){left if kept else ''}",
        {p: blobs.get(p, "") for p in files},
    )
