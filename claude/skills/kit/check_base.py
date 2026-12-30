"""Constants, small helpers and the install manifest of check.py."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import time
import unicodedata

try:  # plain paths, the program of a hook command, the SessionStart entry
    import check_wiring
except ImportError:
    check_wiring = None

SCHEMA = 1
HOOKS = (
    "bash-guard.py",
    "block-bare-repo-markers.py",
    "post-edit-format.py",
    "session-check.py",
)
# Imported or called by the hooks; not wired into settings.json themselves.
# Each with what goes missing without it.
HELPERS = (
    "kitlog.py",
    "filesize.py",
    "mergecheck.py",
    "shellwords.py",
    "shellrun.py",
    "gitconfigguard.py",
    "waitloop.py",
    "openwork.py",
    "pr_merge_guard.py",
    "ghguard.py",
    "mergeguard.py",
)
# mergeguard.py imports ghguard.py, so both files stop the same commands.
NO_MERGE_CHECK = (
    "bash-guard.py cannot check for a merge, so it refuses every gh, curl and "
    "wget command, code fed to a shell or read from <(...), any line with "
    '"gh" or "merge" in it (git merge), and python3, perl, ruby and node in a '
    "line with a pipe, a variable or a wildcard"
)
HELPER_LOSS = {
    "kitlog.py": "the hooks still decide, but nothing is recorded",
    "openwork.py": (
        "a new session is not told about judge loops, owner questions or "
        "failed ship rounds that wait"
    ),
    "filesize.py": (
        "pre-commit and pre-merge-commit let commits and merges through "
        "without the file size limit"
    ),
    "mergecheck.py": (
        "a merge into a repository with gitleaks rules of its own is refused, and "
        "so is one that brings in a listed path the base branch has"
    ),
    "shellwords.py": (
        "bash-guard.py cannot start, so the commands it checks are refused, "
        "and commits and merges are not checked against the never-stage list"
    ),
    "shellrun.py": (
        "bash-guard.py cannot start, so the commands it checks are refused, "
        "and commits and merges are not checked against the never-stage list"
    ),
    "gitconfigguard.py": (
        "bash-guard.py cannot start, so the commands it checks are refused, "
        "and commits and merges are not checked against the never-stage list"
    ),
    "waitloop.py": "bash-guard.py gives no note about a waiting loop",
    "pr_merge_guard.py": (
        "pre-push lets pushes through without the open pull request check"
    ),
    "ghguard.py": NO_MERGE_CHECK,
    "mergeguard.py": NO_MERGE_CHECK,
}
GIT_HOOKS = ("commit-msg", "pre-commit", "pre-merge-commit", "pre-push")
# Used when there is no manifest; a test keeps it equal to claude/skills/.
KIT_SKILLS = (
    "deploy",
    "docs-writer",
    "dotnet-conventions",
    "exchange-api-keys",
    "frontend-design",
    "garden",
    "judge-loop",
    "kit",
    "mobile",
    "ship",
)
# A test keeps it equal to claude/agents/ and to the installer's list.
KIT_AGENTS = (
    "kit-planner.md",
    "kit-builder.md",
    "kit-judge.md",
    "kit-strong-judge.md",
    "kit-sweeper.md",
)
# The judges read and never write or run anything.
JUDGE_TOOLS = ("Read", "Grep", "Glob")
# The keys kit-judge.md may have; any other (hooks, mcpServers,
# permissionMode, ...) can give the judge more than its tools line says.
JUDGE_KEYS = ("name", "description", "model", "tools")
# The agents that may only read: JUDGE_KEYS, and the tools line JUDGE_TOOLS.
READ_ONLY_AGENTS = ("kit-judge.md", "kit-strong-judge.md", "kit-sweeper.md")
PLACEHOLDERS = ("${USER_NAME}", "${USER_EMAIL}", "${CLAUDE_HOME}")
SECTIONS = (
    ("install", "Install"),
    ("drift", "Changes since install"),
    ("probe", "Live probe"),
    ("environment", "Environment"),
    ("project", "Standard checks of this repository"),
    ("update", "Updates"),
    ("activity", "Activity"),
)
# Left out of an installed skill: caches, and the tests (they stay in the repo).
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", "tests"}
# Blank letters, symbols and variation selectors outside the categories
# already suppressed by clean(). U+180F is unassigned in older Unicode data.
BLANK = frozenset(
    ch
    for ch in (
        "\u115f\u1160\u3164\uffa0\u2800\u034f\u17b4\u17b5\u180b\u180c\u180d\u180f"
        + "".join(map(chr, range(0xFE00, 0xFE10)))
        + "".join(map(chr, range(0xE0100, 0xE01F0)))
    )
    if unicodedata.category(ch)[0] not in "CZ"
)
# What the report repeats from settings.json or the manifest has to read as a
# name. Anything else is counted, not quoted.
PLAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,39}")
PLAIN_EVENT = re.compile(r"[A-Za-z]{1,40}")
PLAIN_MATCHER = re.compile(r"[A-Za-z0-9_.*|-]{0,60}")
PLAIN_RULE = re.compile(r"[A-Za-z0-9_]{1,40}(\([!-~]([ -~]{0,78}[!-~])?\))?")
PLAIN_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}")
PLAIN_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+@-]{0,79}")
PLAIN_COMMIT = re.compile(r"[0-9a-f]{7,64}")
PLAIN_TIME = re.compile(r"[0-9TZ:.+-]{1,32}")
# The fix of a line that the installer repairs: the command is shown once.
REPAIR_FIX = "run the repair command at the end of the report"
# The last line of a report that found a problem.
NEXT_REPAIR = "run the Repair command above, then /kit again."
SAFE_REL = re.compile(r"[A-Za-z0-9._@+-]+(/[A-Za-z0-9._@+-]+)*")
WSL_NOTE = (
    "WSL: in Claude Code Desktop pick the WSL environment; "
    "a Local (Windows) session cannot run these hooks"
)
# The kit ships frontend-design; the same skill enabled as a plugin loads twice.
DESIGN_SKILL = "frontend-design"
DESIGN_PLUGIN_NOTE = (
    "frontend-design is also enabled as a plugin, so sessions that load plugins "
    "get two copies (harmless). To keep one, disable the plugin: /plugin in a "
    "terminal session, or its enabledPlugins entry in ~/.claude/settings.json."
)
# An enabledPlugins key for it: the name, "@" and a marketplace name.
DESIGN_PLUGIN_KEY = re.compile(re.escape(DESIGN_SKILL) + r"@[A-Za-z0-9._-]+")
# The hooks' event log. claude/hooks/kitlog.py writes it; a test keeps the
# kinds and the two patterns equal to the ones there.
EVENT_KINDS = {
    "block": "blocked",
    "ask": "asked",
    "override": "override used",
    "error": "failed",
    "warn": "warned",
}
EVENT_HOOK = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
EVENT_RULE = re.compile(r"^[a-z-]{1,30}\.[a-z0-9-]{1,40}$")
SESSION = re.compile(r"[A-Za-z0-9_-]{1,80}")
MAX_LOG_BYTES = 4_000_000  # read at most this much of a log file
ACTIVITY_LINES = 20
# The update check: how long an answer of the remote is reused, in seconds.
UPDATE_TTL = {"ok": 24 * 3600, "gone": 24 * 3600, "unreachable": 3600}
UPDATE_TIMEOUT = 5  # seconds the remote gets to answer
SESSION_WAIT = 6  # seconds the probe gives session-check.py; Claude Code gives 5
# A branch name the kit takes: these characters, as git allows them (no "..",
# "//", part that starts with "." or ends with ".lock", "/" or "." at an end).
BRANCH = re.compile(
    r"(?![-/.])(?!.*(?:\.\.|//|/\.|\.lock(?:/|\Z)|[/.]\Z))[A-Za-z0-9._/+-]{1,200}"
)
COMMIT = re.compile(r"[0-9a-f]{40,64}")
KIT_HOME = "~/.claude/"
PATH_TOOLS = ("Read", "Edit", "Write")
GLOB_CHAR = re.compile(r"[\\*?\[]")
# Every character str.split() takes for a gap; shlex alone knows the ASCII ones.
SPACES = "".join(ch for ch in map(chr, range(0x3001)) if ch.isspace())


def clean(text: object, limit: int = 300) -> str:
    """One line of characters that show. People and a model read the report.

    Controls, format and direction marks, private-use and unassigned code
    points, every kind of space and the blank letters become one plain space.
    Marks that stack on a letter are dropped once composing has used them.
    """
    out = []
    for ch in unicodedata.normalize("NFC", str(text)[: limit * 8]):
        kind = unicodedata.category(ch)
        if kind in ("Mn", "Me"):
            continue
        out.append(" " if kind[0] in "CZ" or ch in BLANK else ch)
    return " ".join("".join(out).split())[:limit]


def hook_program(hook: dict) -> str:
    """The program a settings.json hook entry starts, as written there.

    With "args" Claude Code spawns the command itself, spaces and all (exec
    form). Without, a shell reads it: the first word, its quotes undone.
    """
    cmd = hook.get("command")
    if not isinstance(cmd, str):
        return ""
    if "args" in hook:
        return cmd
    lex = shlex.shlex(cmd, posix=True)
    lex.whitespace, lex.whitespace_split = SPACES, True
    lex.commenters = ""  # a shell reads "#" in /a#b/c.py as part of the word
    try:
        return lex.get_token() or ""
    except ValueError:  # an unclosed quote: the first word as it stands
        return (cmd.split() or [""])[0]


def home_rule(rule: str, home: str) -> str:
    """A kit permission rule with its ~/.claude/ turned into this CLAUDE_HOME.

    A home below the user's home is named from ~/, any other from the
    filesystem root, which a path rule writes as // (a single / does not
    start there). A character a path rule reads as a glob is escaped. The
    default home stays ~/.claude/.
    """
    tool, paren, rest = rule.partition("(")
    if not paren or tool not in PATH_TOOLS or not rest.startswith(KIT_HOME):
        return rule
    home = os.path.abspath(os.path.expanduser(home))
    user = os.path.abspath(os.path.expanduser("~"))
    if user != "/" and os.path.commonpath([home, user]) == user:
        rel = os.path.relpath(home, user)
        at = "~" if rel == "." else "~/" + GLOB_CHAR.sub(r"\\\g<0>", rel)
    else:
        at = "/" + GLOB_CHAR.sub(r"\\\g<0>", home)
    return f"{tool}({at}/{rest[len(KIT_HOME) :]}"


def home_rules(rule: str, home: str) -> list[str]:
    """home_rule for home and, when home is a link, for the folder it resolves to.

    An edit can name either path, so a rule that names only one may not match.
    """
    rules = [home_rule(rule, home)]
    real = home_rule(rule, os.path.realpath(os.path.expanduser(home)))
    return rules if real in rules else rules + [real]


def runnable(path: str) -> bool:
    """True if path is a regular file with an executable bit set."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) and bool(mode & 0o111)


def executable(home: str, rels: list[str]) -> list[str]:
    """The paths of rels, relative to home, that are runnable, in their order."""
    return [rel for rel in rels if runnable(os.path.join(home, rel))]


def plain(value: object, pattern: re.Pattern) -> str:
    """The value when it reads as the name the pattern describes, else ""."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else ""


def names(items: list[str], limit: int = 5) -> str:
    more = len(items) - limit
    return ", ".join(str(i) for i in items[:limit]) + (
        f" and {more} more" if more > 0 else ""
    )


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def run(
    argv: list[str],
    *,
    stdin: str = "",
    env: dict | None = None,
    cwd: str | None = None,
    timeout: int = 10,
) -> tuple[int | None, str, str]:
    """(exit code, stdout, stderr). Exit code None: the program did not start."""
    try:
        p = subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            errors="replace",
            env=env,
            cwd=cwd,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "", str(exc)
    return p.returncode, p.stdout, p.stderr


def run_group(argv: list[str], env: dict, timeout: int) -> tuple[int | None, str]:
    """(exit code, stdout) of a program that may start others, as git does.

    It gets no terminal to ask on, and a timeout ends its children too.
    Exit code None: it did not start or did not finish in time.
    """
    try:
        p = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            env=env,
            start_new_session=True,
        )
    except OSError:
        return None, ""
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return None, ""
    return p.returncode, out


def run_hook(
    argv: list[str], stdin: str, env: dict, cwd: str, timeout: float
) -> tuple[int | None, str, bool]:
    """(exit code, stdout, timed out) of a hook; a timeout ends what it started too.

    Exit code None: it did not start or did not finish in time.
    """
    try:
        p = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    except OSError:
        return None, "", False
    try:
        out, _ = p.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.communicate(timeout=1)
        return None, "", True
    return p.returncode, out, False


def git_value(*args: str) -> str:
    rc, out, _ = run(["git", *args], timeout=5)
    return out.strip() if rc == 0 else ""


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: str) -> tuple[dict | None, str]:
    """(object, "") or (None, why)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None, "missing"
    except RecursionError:
        return None, "unreadable (nested too deep)"
    except (OSError, ValueError) as exc:
        return None, f"unreadable ({exc})"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    return data, ""


def manifest_problem(m: dict) -> str:
    """What in an install manifest has the wrong type, or ""."""

    def texts(value: object) -> bool:
        return isinstance(value, list) and all(isinstance(v, str) for v in value)

    keys = ("version", "commit", "branch", "origin", "checkout", "installed_at")
    for key in (*keys, "hooks_path"):
        if not isinstance(m.get(key, ""), str):
            return f"{key} is not text"
    if not texts(m.get("skills", [])):
        return "skills is not a list of names"
    if not texts(m.get("executable", [])):
        return "executable is not a list of names"
    files = m.get("files", {})
    if not isinstance(files, dict) or not texts(list(files.values())):
        return "files is not a table of names and hashes"
    settings = m.get("settings", {})
    if not isinstance(settings, dict):
        return "settings is not an object"
    for kind in ("deny", "ask"):
        if not texts(settings.get(kind, [])):
            return f"settings.{kind} is not a list of rules"
    hooks = settings.get("hooks", [])
    if not isinstance(hooks, list):
        return "settings.hooks is not a list"
    for e in hooks:
        if not (
            isinstance(e, dict)
            and all(isinstance(e.get(k, ""), str) for k in ("event", "matcher"))
            and isinstance(e.get("command", ""), str)
            and texts(e.get("args", []))
        ):
            return "settings.hooks has an entry that is not a hook"
    return ""


def wiring(event: object, matcher: object, command: object, args: object) -> str:
    """One hook entry as text that compares, whatever types a file holds."""
    return json.dumps([event, matcher, command, args], sort_keys=True, default=str)


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list:
    return value if isinstance(value, list) else []


# What a remote URL can carry as a secret, removed by the rules kitlog.py
# uses for the event log (a test holds that): user:password@, also with a
# slash in the password, a user in front of the host, a query string or a
# fragment, also written as %3F or %23, and path parameters after a ;.
def without_credentials(url: str) -> str:
    """The manifest holds one remote, so the last @ ends any credentials."""
    url = re.sub(r"%(?:25)*40", "@", url)
    before, at, host = url.rpartition("@")
    if before.endswith("/"):
        prefix = before.split("//", 1)[-1].rsplit("@", 1)[-1]
        if re.match(r"^[^/:]+(?::[0-9]+)?/", prefix):
            scope = "@" + host
            before, at, host = before.rpartition("@")
            host += scope
    if at:
        scheme = re.match(r"(?:[a-zA-Z][\w+.-]*://?|//)", before)
        if scheme:
            url = scheme[0] + host
        elif ":" in before:
            url = host
    return re.split(r"[?#&;]|%(?:25)*(?:3[BbFf]|23|26)", url, maxsplit=1)[0]


def shown_path(value: object) -> str:
    """The value when it reads as a plain path, else "" (also without the module)."""
    return check_wiring.shown_path(value) if check_wiring else ""


def same_path(a: str, b: str) -> bool:
    return bool(a) and os.path.expanduser(a).rstrip("/") == b.rstrip("/")


# ---------------------------------------------------------------- manifest


def skill_dirs(repo: str) -> list[str]:
    """The folders below claude/skills that hold a SKILL.md, sorted."""
    skills = os.path.join(repo, "claude", "skills")
    return sorted(
        d
        for d in os.listdir(skills)
        if os.path.isfile(os.path.join(skills, d, "SKILL.md"))
    )


def kit_files(repo: str) -> list[str]:
    """Every file the installer copies, as a path below CLAUDE_HOME."""
    src = os.path.join(repo, "claude")
    out = []
    for n in sorted(os.listdir(os.path.join(src, "hooks"))):
        if n.endswith((".py", ".sh")) and os.path.isfile(os.path.join(src, "hooks", n)):
            out.append(f"hooks/{n}")
    out += [
        f"git-hooks/{n}" for n in sorted(os.listdir(os.path.join(src, "git-hooks")))
    ]
    for skill in skill_dirs(repo):
        top = os.path.join(src, "skills", skill)
        for root, dirs, files in os.walk(top):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for n in sorted(files):
                if not n.endswith(".pyc"):
                    out.append(os.path.relpath(os.path.join(root, n), src))
    out += [f"agents/{n}" for n in KIT_AGENTS]
    out.append("config/never-stage.txt")
    return out


def kit_settings(repo: str, home: str) -> dict:
    """The settings.json entries the kit owns, as the installer renders them."""
    path = os.path.join(repo, "claude", "config", "settings.template.json")
    with open(path, encoding="utf-8") as f:
        tmpl = json.loads(f.read().replace("${CLAUDE_HOME}", home))
    hooks = [
        {
            "event": event,
            "matcher": g.get("matcher", ""),
            "command": h.get("command", ""),
            "args": h.get("args", []),
        }
        for event, groups in tmpl.get("hooks", {}).items()
        for g in groups
        for h in g.get("hooks", [])
    ]
    perms = tmpl.get("permissions", {})
    return {
        "hooks": hooks,
        **{
            k: [x for r in perms.get(k, []) for x in home_rules(r, home)]
            for k in ("deny", "ask")
        },
    }


def write_manifest(repo: str, home: str) -> str:
    repo = os.path.abspath(repo)

    def g(*args: str) -> str:
        return git_value("-C", repo, *args)

    try:
        with open(os.path.join(repo, "VERSION"), encoding="utf-8") as f:
            version = f.read().strip()
    except OSError:
        version = ""
    files = {}
    for rel in [*kit_files(repo), "CLAUDE.md"]:
        full = os.path.join(home, rel)
        files[rel] = sha256(full) if os.path.isfile(full) else ""
    manifest = {
        "schema": SCHEMA,
        "version": version,
        "commit": g("rev-parse", "HEAD"),
        "branch": g("branch", "--show-current"),
        "origin": without_credentials(g("remote", "get-url", "origin")),
        "checkout": repo,
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hooks_path": git_value("config", "--global", "--get", "core.hooksPath"),
        # False: installed with --no-serena; an update keeps it that way.
        "serena": os.environ.get("CLAUDE_INSTALL_SKIP_SERENA") != "1",
        "skills": skill_dirs(repo),
        "files": files,
        # The files installed executable; the check reports one that lost it.
        "executable": executable(home, list(files)),
        "settings": kit_settings(repo, home),
    }
    target = os.path.join(home, "pipelinekit", "manifest.json")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    os.replace(target + ".tmp", target)
    return target
