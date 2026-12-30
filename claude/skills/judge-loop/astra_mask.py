"""What the outer bwrap of astra.py hides from Codex. Stdlib only.

The root is mounted read-only and /tmp is a private, empty tmpfs; only the
worktree and ~/.codex can be written, and the worktree's git dir stays
read-only. In the home directory the default is deny: its ordinary (not dot)
folders and files are hidden, except the ones on the way to the worktree, the
main checkout and the install prefix of a PATH entry (~/go for ~/go/bin), and
beside those folders every other entry is hidden as well. Home's dot files
are hidden (shell histories, ~/.claude.json, ~/.git-credentials, ~/.npmrc).
Dot folders stay (tools, their settings and caches), but for the secrets in
them and the folders of HOME_EXTRA (~/.claude with every transcript, gh and
gcloud logins). /mnt (Windows drives on WSL) is hidden the same way. The
secret part of the never-stage list is hidden in the worktree, in the main
checkout and at any depth in home's dot folders and the folders it keeps
(node_modules too). A git config with a token in a remote
URL or an http header is shown without it. The sockets under /run that can
start a process outside the sandbox (the session bus and systemd --user,
docker, WSL interop) are hidden. What Codex itself needs to reach the model
(NET_FILES, wherever their links point) stays readable.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import os
import re
import subprocess

from astra_git import write_astra

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
SKIP_DIRS = {".git"}  # never walked: git's own files
MNT = "/mnt"  # Windows drives on WSL, other disks elsewhere
ROOT = "/"
# The top-level folders of the system that stay readable; every other one
# (/srv, /data, a repo at /work/app, other users under /home) is hidden but
# the way to the worktree, the main checkout and home.
# ponytail: a list; a distribution with another top-level folder Codex needs
# adds it here.
SYSTEM = (
    *("bin", "boot", "dev", "etc", "init", "lib", "lib32", "lib64", "libx32"),
    *("mnt", "nix", "opt", "proc", "run", "sbin", "snap", "sys", "tmp", "usr"),
    "var",
)
WEB = "var/www"  # sites with their .env: hidden like a top-level folder
OPT_DEPTH = 3  # /opt/<app>/<dir>/.env; deeper, a tool cache is walked no more
# Secrets and transcripts that are not on the never-stage list.
# ponytail: a list of the usual places; a tool that keeps a token elsewhere in
# a dot folder stays readable. Add it here.
HOME_EXTRA = (
    *(".claude", ".config/gh", ".config/gcloud", ".docker", ".kube", ".azure"),
    *(".gnupg", ".password-store", ".local/share/keyrings", ".local/share/fish"),
    *(".cargo/credentials", ".cargo/credentials.toml", ".config/hub"),
)
# Sockets a process can use to start one outside both sandboxes.
RUN_DIRS = ("/run/user/{uid}", "/run/dbus", "/run/WSL")
RUN_SOCKETS = ("/run/docker.sock", "/var/run/docker.sock")
# Name resolution for the Codex process; on WSL resolv.conf links into /mnt/wsl.
NET_FILES = ("/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/gai.conf")
CRED = re.compile(r"(://)[^/@\s]+@")  # https://user:token@host
HEADER = re.compile(r"^\s*extraheader\s*=.*$", re.I | re.M)
# Never-stage patterns that are not secrets: workflow notes the loop's
# agents read, Claude's runtime state (held back, not refused) and caches.
# Every other pattern is a secret, whatever its comment says.
NOT_SECRET = re.compile(r"^!?(docs/|whats-next\.md$|\.claude/)")
CACHES = (
    *("__pycache__/", "*.pyc", ".agentmemory/", ".understand-anything/"),
    *(".codegraph/", ".graphify/", ".serena/"),
)


def _guard():
    """bash-guard.py itself, so both decide never-stage the same way."""
    spec = importlib.util.spec_from_file_location(
        "kit_bash_guard", os.path.join(KIT, "hooks", "bash-guard.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    never_stage = _guard().never_stage
except (Exception, SystemExit):  # a missing or broken guard: status says so
    never_stage = None


def claude_home() -> str:
    return os.environ.get("CLAUDE_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude"
    )


def list_path() -> str | None:
    for path in (
        os.path.join(claude_home(), "config", "never-stage.txt"),
        os.path.join(KIT, "config", "never-stage.txt"),
    ):
        if os.path.isfile(path):
            return path
    return None


def patterns(secret: bool = False) -> list[str]:
    """The never-stage list; with secret, all of it but NOT_SECRET and CACHES:
    a pattern added anywhere in the list is protected by default."""
    path = list_path()
    if not path:
        return []
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        rows = [ln.strip() for ln in f]
    rows = [ln for ln in rows if ln and not ln.startswith("#")]
    if not secret:
        return rows
    return [p for p in rows if not NOT_SECRET.match(p) and p.lstrip("!") not in CACHES]


def _mask(path: str, out: list[str]) -> None:
    """Hide one path: bwrap mounts on the link's target, which must exist."""
    real = os.path.realpath(path)
    if os.path.isdir(real):
        out += ["--tmpfs", real]
    elif os.path.isfile(real):
        out += ["--ro-bind", "/dev/null", real]


def _last(pats: list[str]):
    """A regex for the last part of every pattern: a name that matches none,
    under a folder that matched nothing, can match no pattern (a pattern
    without a slash matches one part, **/a/b the last ones). It keeps a
    full walk of home to a few seconds."""
    parts = [p.lstrip("!").rstrip("/").split("/")[-1] for p in pats]
    return re.compile("|".join(fnmatch.translate(p) for p in parts) or "(?!)")


def _walk(
    root: str, pats: list[str], out: list[str], skip: list[str], depth: int = 0
) -> None:
    """Mask every path under root that matches pats; the folders in skip
    are not walked (hidden, or walked as their own root), nor, with depth,
    the folders more than depth levels down."""
    last, hit_under = _last(pats), set()
    for cur, dirs, files in os.walk(root):
        rel = os.path.relpath(cur, root)
        rel = "" if rel == "." else rel
        if depth and rel.count("/") + bool(rel) >= depth:
            dirs[:] = []
        under = cur in hit_under
        descend = []
        for d in sorted(dirs):
            path, r = os.path.join(cur, d), f"{rel}/{d}" if rel else d
            if d in SKIP_DIRS or (path in skip and path != root):
                continue
            hit = (under or last.match(d)) and never_stage(r + "/", pats)
            holds_keep = any(k == path or k.startswith(path + "/") for k in skip)
            if hit and hit.endswith("/") and not holds_keep:
                _mask(path, out)
                continue
            if under or hit:
                hit_under.add(path)  # a part matched: check what is under it
            descend.append(d)
        dirs[:] = descend
        for name in sorted(files):
            path, r = os.path.join(cur, name), f"{rel}/{name}" if rel else name
            if (under or last.match(name)) and never_stage(r, pats):
                _mask(path, out)


def _under(child: str, parent: str) -> bool:
    return child == parent or child.startswith(parent + "/")


def hide_home(
    home: str, keep: list[str], tools: list[str], dots: bool = True
) -> list[str]:
    """Deny by default: the entries under home the task does not need. keep
    and the install prefix of each tool folder (its parent when it is a bin
    folder) are kept whole; on the way to them, what is beside is hidden.
    With dots, home's own dot folders stay; its dot files never do."""
    prefixes = [
        os.path.dirname(t)
        if os.path.basename(t) == "bin" and os.path.dirname(t) != home
        else t
        for t in tools
    ]
    keep = keep + prefixes
    out: list[str] = []
    stack = [home]
    while stack:
        cur = stack.pop()
        try:
            names = sorted(os.listdir(cur))
        except OSError:
            continue
        for name in names:
            real = os.path.realpath(os.path.join(cur, name))
            if any(_under(real, k) for k in keep if not _under(home, k)):
                continue  # kept whole already (/bin, a link to /usr/bin)
            if dots and cur == home and name.startswith(".") and os.path.isdir(real):
                continue  # dot folders: tools and settings; secrets masked apart
            if any(_under(k, real) for k in keep):
                if real not in keep:
                    stack.append(real)  # on the way: hide what is beside it
                continue
            # ponytail: a sibling the build reads by a relative path (../lib)
            # is hidden too; bind it back here if a project needs one.
            _mask(real, out)
    return out


def git_dirs(wt: str) -> list[str]:
    """The worktree's git dir and the common one, absolute."""
    p = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-dir"]
        + ["--git-common-dir"],
        cwd=wt,
        capture_output=True,
        encoding="utf-8",
        errors="surrogateescape",
    )
    return p.stdout.split("\n")[:2] if p.returncode == 0 else []


def main_checkout(wt: str) -> str | None:
    dirs = git_dirs(wt)
    common = dirs[1].strip() if len(dirs) == 2 else ""
    if common and os.path.basename(common) == ".git":
        return os.path.realpath(os.path.dirname(common))
    return None


def tool_dirs(codex: str | None) -> list[str]:
    """Absolute PATH entries and the folder of the codex binary, resolved."""
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(d)]
    if codex:
        dirs.append(os.path.dirname(os.path.realpath(codex)))
    return [os.path.realpath(d) for d in dirs]


def mask_args(wt: str, codex: str | None = None, codex_home: str = "") -> list[str]:
    """bwrap arguments that hide home's other entries and every secret.
    codex_home stays: outer_args binds it writable, and Codex reads its login
    there."""
    wt = os.path.realpath(wt)
    pats = patterns(secret=True)
    out: list[str] = []
    _walk(wt, pats, out, [wt, os.path.join(wt, ".astra", "tmp")])
    main = main_checkout(wt)
    if main and main != wt:
        _walk(main, pats, out, [wt, os.path.join(main, ".astra", "tmp")])
    home = os.path.realpath(os.path.expanduser("~"))
    keep = [os.path.realpath(k) for k in (wt, main, codex_home) if k]
    keep += [os.path.realpath(f) for f in NET_FILES if os.path.exists(f)]
    for extra in (*HOME_EXTRA, claude_home()):
        path = os.path.realpath(os.path.join(home, extra))
        if not any(_under(k, path) for k in keep):
            _mask(path, out)
    if home != wt:
        hidden = hide_home(home, keep, tool_dirs(codex))
        out += hidden
        gone = [out[i + 1] for i, a in enumerate(out) if a == "--tmpfs"]
        _walk(home, pats, out, [wt, *(k for k in (main,) if k), *gone])
    if os.path.isdir(MNT):
        out += hide_home(os.path.realpath(MNT), keep, [], dots=False)
    out += hide_root([*keep, home], pats, tool_dirs(codex))
    # Files first, then directories deepest first: a mount under a directory
    # that is already an empty tmpfs would find no target and stop bwrap.
    files = {out[i + 2] for i, a in enumerate(out) if a == "--ro-bind"}
    dirs = {out[i + 1] for i, a in enumerate(out) if a == "--tmpfs"}
    args: list[str] = []
    for f in sorted(files):
        args += ["--ro-bind", "/dev/null", f]
    for d in sorted(dirs, key=lambda d: (-d.count("/"), d)):
        args += ["--tmpfs", d]
    return args


def hide_root(keep: list[str], pats: list[str], tools: list[str]) -> list[str]:
    """Outside home: every top-level folder but SYSTEM and the way to keep is
    hidden, and so is WEB; /opt is searched for secrets OPT_DEPTH deep."""
    root = os.path.realpath(ROOT)
    system = [os.path.join(root, n) for n in SYSTEM]
    out = hide_home(root, keep + system, tools, dots=False)
    www = os.path.join(root, WEB)
    if os.path.isdir(www):
        out += hide_home(www, keep, [], dots=False)
    opt = os.path.join(root, "opt")
    if os.path.isdir(opt) and not os.path.islink(opt):
        _walk(opt, pats, out, keep, OPT_DEPTH)
    return out


def outer_args(
    wt: str, codex: str | None, codex_home: str, keep: tuple[str, ...] = ()
) -> list[str]:
    """The whole outer bwrap: read-only root, the worktree and ~/.codex
    writable, a private /tmp, then the masks. Codex itself, not only the
    commands it runs, can write nowhere else, and not in the git dir: the
    runner's git reads its config and hooks once Codex has run. keep: files
    in the worktree Codex may read but not change (git-ignored settings such
    as .claude/settings.local.json, which the runner could not put back)."""
    wt = os.path.realpath(wt)
    main = main_checkout(wt)
    # A pid namespace: no process Codex starts outlives the run. A new
    # session: no TIOCSTI into the terminal it was started from. A fresh /dev.
    args = ["--die-with-parent", "--unshare-pid", "--new-session"]
    args += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    args += ["--tmpfs", "/tmp"]
    if main and main != wt:
        args += ["--ro-bind", main, main]  # back after /tmp, for a checkout there
    args += ["--bind", wt, wt]
    if os.path.isfile(os.path.join(wt, ".git")):  # a linked worktree's pointer:
        dotgit = os.path.join(wt, ".git")  # Codex must not point it elsewhere
        args += ["--ro-bind", dotgit, dotgit]
    for d in dict.fromkeys(os.path.realpath(d) for d in git_dirs(wt) if d):
        args += ["--ro-bind", d, d]  # .git of a plain checkout is in wt
    for f in keep:  # not through a link: its target would be bound instead
        if os.path.isfile(f) and os.path.realpath(f) == os.path.abspath(f):
            args += ["--ro-bind", f, f]
    args += scrubbed_configs(wt)
    os.makedirs(codex_home, exist_ok=True)
    args += ["--bind", os.path.realpath(codex_home), os.path.realpath(codex_home)]
    return args + mask_args(wt, codex, codex_home) + run_args()


def run_args() -> list[str]:
    """Hide the sockets under /run that start a process outside the sandbox."""
    args: list[str] = []
    for d in RUN_DIRS:
        d = os.path.realpath(d.format(uid=os.getuid()))
        if os.path.isdir(d):
            args += ["--tmpfs", d]
    for sock in dict.fromkeys(os.path.realpath(s) for s in RUN_SOCKETS):
        if os.path.exists(sock) and not os.path.isdir(sock):
            args += ["--ro-bind", "/dev/null", sock]
    return args


def scrubbed_configs(wt: str) -> list[str]:
    """A git config with a token in a remote URL or an http header is shown
    to Codex as a copy without it (in .astra/, which git leaves out)."""
    args: list[str] = []
    for n, d in enumerate(
        dict.fromkeys(os.path.realpath(d) for d in git_dirs(wt) if d)
    ):
        for name in ("config", "config.worktree"):
            path = os.path.join(d, name)
            try:
                with open(path, encoding="utf-8", errors="surrogateescape") as f:
                    text = f.read()
            except OSError:
                continue
            clean = HEADER.sub("", CRED.sub(r"\1", text))
            if clean != text:
                copy = write_astra(
                    wt, f"git-{n}-{name}", clean.encode("utf-8", "surrogateescape")
                )
                args += ["--ro-bind", copy, path]
    return args
