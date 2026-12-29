#!/usr/bin/env python3
"""PreToolUse guard for the Bash tool. One process, one parse, four check groups.

Usage: bash-guard.py [git|docker|fetch|sql]   (no argument = all groups)

settings.json registers this script once per group, each with an `if` rule
(`Bash(git *)`, `Bash(docker *)`, ...), so it only spawns when that kind of
command is present. The group argument also keeps the handlers distinct.

Exit 0 = allow, exit 2 + stderr = block, exit 0 + JSON on stdout = ask.
Stdlib only. Never exits 1 on purpose, so `onFailure: "block"` is safe.

Every block and ask carries a rule id (`git.no-verify`, `fetch.pipe-to-shell`)
that is printed with the reason and written to the kit's event log through
kitlog.py; `/kit` reads that log. The command text is not logged.

Groups:
  git    --no-verify / commit -n, -c core.hooksPath, override env vars,
         git config writes (--global/--system, any core.hooksPath),
         git remote add/set-url, push to a non-origin remote, push to
         main/master, staging never-stage paths (git add/stage, commit -a,
         commit <paths>) and bulk staging outside .claude/worktrees/.
  docker docker/podman run/create bind-mounts of sensitive host paths
         (block) and --privileged (ask).
  fetch  curl/wget output piped or substituted into a shell or interpreter.
  sql    DROP/TRUNCATE sent to psql/mysql/mariadb/sqlite3 (ask).

Destructive-but-legitimate git (reset --hard, clean -f, push --force,
branch -D, checkout/restore .) is handled by native `permissions.ask` rules,
which are documented to prompt even in bypassPermissions mode.
"""

from __future__ import annotations

import fnmatch
import itertools
import json
import os
import re
import shlex
import subprocess
import sys

HOME = os.path.expanduser("~")
CLAUDE_HOME = os.environ.get("CLAUDE_HOME", os.path.join(HOME, ".claude"))
NEVER_STAGE = os.path.join(CLAUDE_HOME, "config", "never-stage.txt")
# Where Claude Code reads managed policy settings.
MANAGED = (
    "/Library/Application Support/ClaudeCode"
    if sys.platform == "darwin"
    else "/etc/claude-code"
)
# Claude Code options that bring permission rules on the command line.
RULE_FLAGS = ("--settings", "--disallowedTools", "--disallowed-tools")

SEPARATORS = {";", "&", "&&", "|", "||", "|&", "\n", "(", ")", ";;"}
WRAPPERS = {
    "sudo",
    "command",
    "builtin",
    "nohup",
    "time",
    "nice",
    "exec",
    "noglob",
    "stdbuf",
    "timeout",
    "env",
    "xargs",
    "ionice",
    "taskset",
    "chrt",
    "flock",
    "setsid",
    "strace",
}
# Wrapper options whose value is the next word, not the command.
WRAPPER_VALUES = {
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T", "-R"}
    | {"--user", "--group", "--close-from", "--chdir", "--host", "--prompt"}
    | {"--role", "--type", "--other-user", "--command-timeout", "--chroot"},
    "xargs": {"-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s"}
    | {"--max-args", "--max-procs", "--max-chars", "--arg-file", "--delimiter"},
    "ionice": {"-c", "-n", "--class", "--classdata"},
    "flock": {"-w", "-E", "--timeout", "--conflict-exit-code"},
    "strace": {"-o", "-e", "-s", "-p"},
}
# Only skip options with known arity when resolving a gated command.
WRAPPER_FLAGS = {
    "env": {"-", "-i", "--ignore-environment", "-0", "-v"},
    "timeout": {"--foreground", "--preserve-status", "-v", "--verbose"},
    "sudo": {"-E", "-H", "-n", "-S", "-k", "--non-interactive"},
    "xargs": {"-0", "-r", "-t", "-x", "--null", "--no-run-if-empty"},
    "ionice": {"-t", "--ignore"},
    "taskset": {"-c", "--cpu-list"},
    "chrt": {"-i", "-b", "-f", "-o", "-r", "-d"},
    "flock": {"-n", "-s", "-x", "-o", "-F", "--nonblock"},
    "setsid": {"-f", "-w", "--fork", "--wait"},
    "strace": {"-f", "-ff", "-q"},
    "time": {"-p"},
    "command": {"-p"},
    "exec": {"-c", "-l"},
}
SHELL_PREFIXES = {"if", "then", "else", "elif", "do", "while", "until", "!", "{"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
INTERPRETERS = {"python", "python3", "perl", "ruby", "node"}
DB_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3"}
PROTECTED_BRANCHES = {"main", "master"}
# The heavy-job gate runs what follows its `--`. Permission rules and the `if`
# of this hook match a command's first word, so through the gate these would
# skip them. The user's own deny and ask rules are applied to it here
# (check_user_rules).
GATE = "heavy_gate.py"
GATE_HIDDEN = {"git", "gh", "docker", "podman", "curl", "wget"} | DB_CLIENTS
# Other launchers have their own command syntax that unwrap cannot check.
LAUNCHERS = {"ltrace"}
LAUNCHERS |= {"unbuffer", "watch", "chronic", "nsenter", "unshare", "firejail"}
LAUNCHERS |= {"systemd-run", "xvfb-run", "parallel", "script", "doas", "runuser"}
LAUNCHERS |= {"su", "chroot", "prlimit", "numactl", "cpulimit", "ssh"}
PYTHON = re.compile(r"python(\d+(\.\d+)?)?$")
OVERRIDE_VARS = re.compile(r"(ALLOW_MAIN_PUSH|PIPELINEKIT_ALLOW_SECRET)=")
SUBST = re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)|`([^`]*)`")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2(?=\s|$)", re.S)


class Verdict(Exception):
    """A refusal or a question, with the id of the rule behind it."""

    def __init__(self, reason: str, rule: str) -> None:
        super().__init__(reason)
        self.rule = rule


class Block(Verdict):
    pass


class Ask(Verdict):
    pass


# ---------------------------------------------------------------- parsing


# Keep the original boundaries as well as shlex's decoded words. A quoted
# operator is an argument, and a redirect belongs to the source, not argv.
TOKEN = re.compile(
    r"[ \t\r]+|#[^\n]*|(?P<redirect>&>>?|[0-9]*(?:<<<|<<-?|<>|>>|>\||[<>]&?))|"
    r"&&|\|\||\|&|;;|[();|&\n]|"
    r"""(?:[^ \t\r\n();<>|&'"\\]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")+""",
    re.S,
)


class Segment(list):
    def __init__(self, source: str):
        super().__init__()
        self.source = source
        self.starts: list[int] = []
        self.end = 0

    def text(self, words: list[str]) -> str:
        """Original spelling of the last words, including any redirections."""
        return self.source[self.starts[-len(words)] : self.end]


def pipelines(cmd: str, behind_gate: bool = False) -> list[list[Segment]]:
    """Split a command line into pipelines of segments (argv lists).

    Command substitutions and `sh -c` strings are parsed recursively and
    returned as extra pipelines. Raises Block if the text can't be parsed.
    """
    cmd = HEREDOC.sub("<<EOF\n", cmd)
    out: list[list[Segment]] = []
    pipe: list[Segment] = []
    seg = Segment(cmd)
    skip_next = False
    pos = 0
    while pos < len(cmd):
        token = TOKEN.match(cmd, pos)
        if not token:
            raise Block("cannot parse shell quoting or escape", "parse.unparsable")
        raw, pos = token.group(), token.end()
        if raw[0] in " \t\r#":
            continue
        if raw in SEPARATORS:
            if seg:
                pipe.append(seg)
                seg = Segment(cmd)
            if raw not in ("|", "|&") and pipe:
                out.append(pipe)
                pipe = []
            skip_next = False
            continue
        seg.end = pos
        if token.lastgroup == "redirect":
            skip_next = True
        elif skip_next:
            skip_next = False
        else:
            seg.starts.append(token.start())
            seg.append(shlex.split(raw)[0])
    if seg:
        pipe.append(seg)
    if pipe:
        out.append(pipe)
    extra: list[list[Segment]] = []
    for p in out:
        for s in p:
            if behind_gate:
                s[:0] = [GATE, "--"]  # keep the inner source positions
            argv, gated = unwrap(s)
            for tok in s:
                for m in SUBST.finditer(tok):
                    extra += pipelines(m.group(1) or m.group(2) or "", gated)
            name = name_of(argv)
            if name == "eval":
                extra += pipelines(" ".join(argv[1:]), gated)
            elif name in SHELLS:
                # -c alone or in a cluster such as -lc or -ec
                for i, flag in enumerate(argv[1:-1], 1):
                    if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", flag):
                        extra += pipelines(argv[i + 1], gated)
                        break
                else:
                    if gated:
                        raise Block(
                            "cannot inspect a gated shell without -c", "gate.form"
                        )
    return out + extra


def unwrap(seg: list[str]) -> tuple[list[str], bool]:
    """Drop leading VAR=val assignments and wrapper commands (sudo, env, timeout,
    the heavy-job gate...). Also says whether the heavy-job gate was one of them."""
    i = 0
    gated = False
    while i < len(seg):
        t = seg[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            i += 1
            continue
        name = os.path.basename(t)
        if gated and t in SHELL_PREFIXES:
            i += 1
            continue
        if name in WRAPPERS:
            i += 1
            values = WRAPPER_VALUES.get(name, set())
            while i < len(seg) and seg[i].startswith("-"):
                flag = seg[i]
                i += 1
                if flag == "--":
                    break
                if (
                    gated
                    and name == "env"
                    and flag.startswith(("-S", "--split-string"))
                ):
                    raise Block("cannot inspect a split env command", "gate.form")
                if flag in values:
                    i += 1
                elif (
                    gated
                    and flag not in WRAPPER_FLAGS.get(name, ())
                    and not (
                        flag[:2] in values
                        or ("=" in flag and flag.partition("=")[0] in values)
                    )
                ):
                    raise Block(
                        "cannot identify the command after a wrapper option",
                        "gate.form",
                    )
            if name in {"timeout", "taskset", "chrt", "flock"}:
                i += 1  # duration, CPU mask, priority or lock file
            continue
        if name == GATE and seg[i + 1 : i + 2] == ["--"]:
            i, gated = i + 2, True
            continue
        if (
            PYTHON.match(name)
            and seg[i + 1 : i + 2]
            and os.path.basename(seg[i + 1]) == GATE
            and seg[i + 2 : i + 3] == ["--"]
        ):
            i, gated = i + 3, True
            continue
        # Any other launcher (python options, uv run, ...) would hide the command.
        if any(
            os.path.basename(a) == GATE and b == "--"
            # No strict=: the guard runs on Python 3.9 too.
            for a, b in zip(seg[i + 1 :], seg[i + 2 :])  # noqa: B905
        ):
            raise Block(
                f"start the heavy-job gate as `python3 PATH/{GATE} -- COMMAND`"
                " so the guard can check the command",
                "gate.form",
            )
        break
    return seg[i:], gated


def strip_wrappers(seg: list[str]) -> list[str]:
    return unwrap(seg)[0]


# ---------------------------------------------------------------- user rules


def add_rules(found: dict[str, list[str]], data: object) -> None:
    perms = data.get("permissions", {}) if isinstance(data, dict) else None
    if not isinstance(perms, dict):
        raise ValueError("invalid permissions")
    for kind, rules in found.items():
        entries = perms.get(kind, [])
        if not isinstance(entries, list) or not all(
            isinstance(r, str) for r in entries
        ):
            raise ValueError("invalid permission rules")
        rules.extend(entries)


def process(pid: int) -> tuple[int, list[str], bool, str]:
    """A process's parent, command line, whether its words are known apart
    (/proc) or only joined by spaces (ps), and working directory."""
    if not os.path.isdir("/proc/self"):
        out = subprocess.run(
            ["ps", "-o", "ppid=", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.split(None, 1)
        return int(out[0]), out[1].split(), False, ""
    with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
        ppid = int(f.read().rpartition(")")[2].split()[1])
    with open(f"/proc/{pid}/cmdline", "rb") as f:
        argv = os.fsdecode(f.read().rstrip(b"\0")).split("\0")
    return ppid, argv, True, os.readlink(f"/proc/{pid}/cwd")


def session_rules() -> dict[str, list[str]] | None:
    """The deny and ask rules the Claude Code process running this hook, the
    nearest `claude` above it, was started with (--settings, --disallowedTools).
    None when there is no such process or its rules cannot be read."""
    pid = os.getppid()
    try:
        for _ in range(64):
            ppid, argv, exact, cwd = process(pid)
            if any(
                os.path.basename(a) == "claude"
                or ("claude" in a and a.endswith("cli.js"))
                for a in argv[:2]
            ):
                break
            pid = ppid
        else:
            return None
    except (OSError, ValueError, LookupError, subprocess.SubprocessError):
        return None
    found: dict[str, list[str]] = {"deny": [], "ask": []}
    for i, word in enumerate(argv):
        flag, eq, value = word.partition("=")
        if flag not in RULE_FLAGS:
            continue
        if not exact:  # a rule or path with a space cannot be told apart
            return None
        values = (
            [value]
            if eq
            else list(
                itertools.takewhile(lambda v: not v.startswith("-"), argv[i + 1 :])
            )
        )
        if flag != "--settings":
            for v in values:
                found["deny"] += re.findall(r"[^\s,()]+(?:\([^)]*\))?", v)
            continue
        value = values[0] if values else ""
        try:
            if value.lstrip().startswith("{"):
                add_rules(found, json.loads(value))
            else:
                with open(os.path.join(cwd, value), encoding="utf-8") as f:
                    add_rules(found, json.load(f))
        except (OSError, ValueError, RecursionError):
            return None  # Claude Code would not have started without it
    return found


def user_rules(cwd: str) -> dict[str, list[str]] | None:
    """The Bash deny and ask rules of the session's command line and of the
    managed, user, project and local settings. Refuse unreadable sources."""
    found = session_rules()
    if found is None:
        return None
    project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    paths = [os.path.join(MANAGED, "managed-settings.json")]
    directory = os.path.join(MANAGED, "managed-settings.d")
    try:
        paths.extend(
            os.path.join(directory, n)
            for n in os.listdir(directory)
            if n.endswith(".json")
        )
    except FileNotFoundError:
        pass
    except OSError:
        return None
    paths.append(os.path.join(CLAUDE_HOME, "settings.json"))
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        paths.append(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "settings.json"))
    paths.append(os.path.join(project, ".claude", "settings.json"))
    paths.append(os.path.join(project, ".claude", "settings.local.json"))
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                add_rules(found, json.load(f))
        except FileNotFoundError:
            if os.path.islink(path):
                return None
        except (OSError, ValueError, RecursionError):
            return None
    return found


def rule_matches(rule: str, command: str) -> bool:
    """Claude Code's Bash rule syntax: `Bash` or `Bash(*)` for any command,
    `*` for any text, a trailing ` *` or legacy `:*` also for no arguments,
    else the exact command."""
    found = re.fullmatch(r"Bash(?:\((.*)\))?", rule.strip(), re.S)
    if not found:
        return False
    pattern = (found.group(1) or "*").strip()
    if pattern.endswith(":*"):
        pattern = pattern[:-2] + " *"
    if pattern.endswith(" *") and command == pattern[:-2]:
        return True
    regex = ".*".join(map(re.escape, pattern.split("*")))
    return re.fullmatch(regex, command, re.S) is not None


def check_user_rules(seg: Segment, argv: list[str], cwd: str, ctx: dict) -> None:
    """A command behind the gate meets the user's deny and ask rules as it
    would run bare: from the word after the gate's `--`, and without the
    wrappers Claude Code skips too."""
    if "rules" not in ctx:
        ctx["rules"] = user_rules(cwd)
    if ctx["rules"] is None:
        raise Block(
            "bash-guard cannot read the permission rules this session was started"
            " with, so it cannot check the command behind the heavy-job gate; run"
            " it without the gate",
            "gate.unknown-rules",
        )
    after = next(
        seg[i + 2 :]
        for i, t in enumerate(seg)
        if os.path.basename(t) == GATE and seg[i + 1 : i + 2] == ["--"]
    )
    texts = {" ".join(after), " ".join(argv), seg.text(after), seg.text(argv)}
    if any(rule_matches(r, t) for r in ctx["rules"]["deny"] for t in texts):
        raise Block(
            "a deny rule in your settings matches the command behind the heavy-job"
            " gate",
            "gate.deny-rule",
        )
    if any(rule_matches(r, t) for r in ctx["rules"]["ask"] for t in texts):
        raise Ask(
            "an ask rule in your settings matches the command behind the heavy-job"
            " gate",
            "gate.ask-rule",
        )


def name_of(argv: list[str]) -> str:
    return os.path.basename(argv[0]) if argv else ""


# ---------------------------------------------------------------- never-stage


def load_patterns(path: str = NEVER_STAGE) -> list[str]:
    try:
        with open(path, encoding="utf-8") as f:
            return [
                ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")
            ]
    except OSError:
        raise Block(
            f"never-stage list missing at {path}; default-deny",
            "git.never-stage-missing",
        ) from None


def _match_one(path: str, pat: str) -> bool:
    """gitignore-style match of a repo-relative path against one pattern."""
    dir_only = pat.endswith("/")
    pat = pat.rstrip("/")
    parts = path.split("/")
    if pat.startswith("**/"):
        pat, anchored = pat[3:], False
    else:
        anchored = "/" in pat
        pat = pat.lstrip("/")
    width = pat.count("/") + 1
    starts = [0] if anchored else range(len(parts))
    for i in starts:
        # The pattern may match the path or any parent directory of it.
        for k in range(i + width, len(parts) + 1):
            if dir_only and k == len(parts):
                break  # dir pattern: something must live under the match
            if fnmatch.fnmatchcase("/".join(parts[i:k]), pat):
                return True
            if not anchored:
                break  # unanchored: windows of exactly `width` components
    return False


def never_stage(path: str, patterns: list[str]) -> str | None:
    """Return the pattern that makes `path` protected, or None. `!pat` re-allows."""
    path = path.replace("\\", "/")
    path = path[2:] if path.startswith("./") else path
    hit = None
    for pat in patterns:
        if pat.startswith("!"):
            if hit and _match_one(path, pat[1:]):
                hit = None
        elif _match_one(path, pat):
            hit = pat
    return hit


# ---------------------------------------------------------------- git

GIT_GLOBAL_WITH_ARG = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
    "--exec-path",
    "--super-prefix",
    "--list-cmds",
}


def run_git(cwd: str, *args: str) -> tuple[int, str]:
    try:
        p = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10
        )
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def split_git(argv: list[str], cwd: str) -> tuple[str, list[str], str]:
    """Return (subcommand, args, effective cwd) after git's global options."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        opt = argv[i]
        key, eq, val = opt.partition("=")
        if key in GIT_GLOBAL_WITH_ARG and not eq:
            val = argv[i + 1] if i + 1 < len(argv) else ""
            i += 1
        if key in ("-c", "--config-env") and re.match(r"(?i)\s*core\.hookspath\b", val):
            raise Block(
                "git -c core.hooksPath=... bypasses the git hooks",
                "git.hookspath-option",
            )
        if key == "-C" and val:
            cwd = os.path.join(cwd, os.path.expanduser(val))
        i += 1
    sub = argv[i] if i < len(argv) else ""
    return sub, argv[i + 1 :], cwd


def check_git(argv: list[str], cwd: str, ctx: dict) -> None:
    sub, args, gcwd = split_git(argv, cwd)
    if "--no-verify" in args:
        raise Block(f"git {sub} --no-verify skips the git hooks", "git.no-verify")
    if sub == "config":
        check_git_config(args)
    elif sub == "remote" and args and args[0] in ("add", "set-url"):
        raise Block(
            f"git remote {args[0]} is not allowed; ask the user to change remotes",
            "git.remote-change",
        )
    elif sub == "push":
        check_push(args, gcwd)
    elif sub in ("add", "stage"):
        check_add(args, gcwd, ctx)
    elif sub == "commit":
        check_commit(args, gcwd, ctx)


def check_git_config(args: list[str]) -> None:
    read_flags = {
        "--get",
        "--get-all",
        "--get-regexp",
        "--get-urlmatch",
        "--list",
        "-l",
        "--get-color",
        "--get-colorbool",
    }
    write_flags = {
        "--unset",
        "--unset-all",
        "--add",
        "--replace-all",
        "--edit",
        "-e",
        "--rename-section",
        "--remove-section",
    }
    scoped = any(a in ("--global", "--system") for a in args)
    if args and args[0] in ("get", "list"):
        return
    positional = [a for a in args if not a.startswith("-")]
    if args and args[0] in ("set", "unset", "edit", "rename-section", "remove-section"):
        is_write, positional = True, positional[1:]
    elif any(a in read_flags for a in args):
        is_write = False
    else:
        is_write = any(a in write_flags for a in args) or len(positional) >= 2
    if not is_write:
        return
    if any(p.lower() == "core.hookspath" for p in positional):
        raise Block(
            "changing core.hooksPath bypasses the git hooks; ask the user",
            "git.config-hookspath",
        )
    if scoped:
        raise Block(
            "git config --global/--system writes are not allowed; ask the user",
            "git.config-global",
        )


REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def check_push(args: list[str], cwd: str) -> None:
    with_arg = {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}
    positional: list[str] = []
    remote = None
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--all", "--mirror", "--branches"):
            raise Block(
                f"git push {a} would push main/master too; push one branch",
                "git.push-all",
            )
        if a.startswith("--repo="):
            remote = a.split("=", 1)[1]
        elif a in with_arg:
            if a == "--repo" and i + 1 < len(args):
                remote = args[i + 1]
            i += 1
        elif a == "--":
            positional += args[i + 1 :]
            break
        elif not a.startswith("-"):
            positional.append(a)
        i += 1
    if remote is None and positional:
        remote = positional.pop(0)
    if remote is not None and remote != "origin":
        # A URL can carry a password: only the name of a remote is repeated.
        named = REMOTE_NAME.fullmatch(remote)
        where = f"remote '{remote}'" if named else "a URL or path"
        raise Block(f"push to {where} is not allowed; only origin", "git.push-remote")
    refspecs = positional
    if not refspecs:
        rc, out = run_git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
        refspecs = [out.strip()] if rc == 0 and out.strip() else []
    for spec in refspecs:
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        dst = dst.lstrip("+")
        if dst == "HEAD":
            rc, out = run_git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
            dst = out.strip()
        if dst.startswith(("refs/heads/", "heads/")):
            dst = dst.split("heads/", 1)[1]
        if dst in PROTECTED_BRANCHES and not spec.startswith(":"):
            raise Block(
                f"direct push to {dst} is not allowed; push a branch and open a PR",
                "git.push-protected",
            )


def in_worktree(cwd: str) -> bool:
    rc, top = run_git(cwd, "rev-parse", "--show-toplevel")
    return (
        "/.claude/worktrees/"
        in (top.strip() if rc == 0 else os.path.abspath(cwd)) + "/"
    )


def repo_rel(cwd: str, path: str) -> str:
    rc, top = run_git(cwd, "rev-parse", "--show-toplevel")
    absp = os.path.normpath(os.path.join(cwd, os.path.expanduser(path)))
    if rc == 0 and top.strip():
        rel = os.path.relpath(absp, top.strip())
        if not rel.startswith(".."):
            return rel
    return path


def check_paths(paths: list[str], ctx: dict, how: str) -> None:
    if "patterns" not in ctx:
        ctx["patterns"] = load_patterns()
    pats = ctx["patterns"]
    for p in paths:
        hit = never_stage(p, pats)
        if hit:
            raise Block(
                f"{how} '{p}' matches never-stage pattern '{hit}' "
                f"({NEVER_STAGE}); it must not be committed",
                "git.never-stage",
            )


BULK_PATHSPECS = {
    ".",
    "./",
    ":/",
    ":",
    "*",
    "-A",
    "--all",
    "-u",
    "--update",
    "--no-ignore-removal",
}


def check_add(args: list[str], cwd: str, ctx: dict) -> None:
    flags = [a for a in args if a.startswith("-") and a != "--"]
    after_dd = args[args.index("--") + 1 :] if "--" in args else []
    specs = after_dd + [
        a for a in args[: len(args) - len(after_dd)] if not a.startswith("-")
    ]
    for s in specs:
        if "$" in s or "`" in s:
            raise Block(
                f"git add path '{s}' uses shell expansion; name the files literally",
                "git.add-expansion",
            )
    if any(f.startswith("--pathspec-from-file") for f in flags):
        raise Block(
            "git add --pathspec-from-file can't be checked; name the files",
            "git.pathspec-file",
        )
    bulk = [
        a
        for a in flags + specs
        if a in BULK_PATHSPECS
        or a.startswith(":(")
        or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & {"A", "u"})
    ]
    if bulk and not in_worktree(cwd):
        raise Block(
            f"bulk staging ({bulk[0]}) may stage protected files; "
            "git add specific paths instead",
            "git.bulk-staging",
        )
    check_paths(
        [repo_rel(cwd, s) for s in specs if not s.startswith(":")], ctx, "staging"
    )
    # Ask git what the command would actually stage (covers dirs, globs, -A, -u).
    safe_flags = [
        f
        for f in flags
        if f
        in (
            "-A",
            "--all",
            "-u",
            "--update",
            "-f",
            "--force",
            "--no-ignore-removal",
            "--sparse",
        )
        or (f.startswith("-") and not f.startswith("--") and set(f[1:]) <= set("Auf"))
    ]
    rc, out = run_git(
        cwd,
        "-c",
        "core.quotepath=off",
        "add",
        "--dry-run",
        "--ignore-missing",
        *safe_flags,
        "--",
        *specs,
    )
    staged = [m.group(1) for m in re.finditer(r"^add '(.*)'$", out, re.M)]
    check_paths(staged, ctx, "staging")


COMMIT_WITH_ARG = set("mFcCt")
COMMIT_LONG_WITH_ARG = {
    "--message",
    "--file",
    "--reuse-message",
    "--reedit-message",
    "--template",
    "--author",
    "--date",
    "--fixup",
    "--squash",
    "--trailer",
    "--cleanup",
    "--pathspec-from-file",
}


def check_commit(args: list[str], cwd: str, ctx: dict) -> None:
    all_flag = False
    specs: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            specs += args[i + 1 :]
            break
        if a.startswith("--"):
            key = a.split("=", 1)[0]
            if key == "--all":
                all_flag = True
            if key == "--pathspec-from-file":
                raise Block(
                    "git commit --pathspec-from-file can't be checked; name the files",
                    "git.pathspec-file",
                )
            if key in COMMIT_LONG_WITH_ARG and "=" not in a:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:]):
                if ch == "n":
                    raise Block(
                        "git commit -n (--no-verify) skips the git hooks",
                        "git.no-verify",
                    )
                if ch == "a":
                    all_flag = True
                if ch in COMMIT_WITH_ARG:
                    if j == len(a) - 2:  # argument is the next token
                        i += 1
                    break
        else:
            specs.append(a)
        i += 1
    if all_flag:
        if not in_worktree(cwd):
            raise Block(
                "git commit -a may commit protected files; "
                "git add specific paths first",
                "git.bulk-staging",
            )
        rc, out = run_git(cwd, "-c", "core.quotepath=off", "diff", "--name-only")
        check_paths(out.split("\n") if out else [], ctx, "committing")
    if specs:
        if any(
            s in BULK_PATHSPECS or s.startswith(":") for s in specs
        ) and not in_worktree(cwd):
            raise Block(
                "git commit with a bulk pathspec may commit protected files",
                "git.bulk-staging",
            )
        check_paths(
            [repo_rel(cwd, s) for s in specs if not s.startswith(":")],
            ctx,
            "committing",
        )


# ---------------------------------------------------------------- docker

SENSITIVE_EXACT = {
    "/",
    "/home",
    "/etc",
    "/root",
    "/var",
    "/usr",
    "/boot",
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/var/run/docker.sock",
    "/run/docker.sock",
    HOME,
}
SENSITIVE_TREES = ["/etc", "/root", "/proc", "/sys", "/dev", "/boot"] + [
    os.path.join(HOME, d)
    for d in (
        ".ssh",
        ".aws",
        ".azure",
        ".gnupg",
        ".kube",
        ".config",
        ".docker",
        ".claude",
        ".git-credentials",
        ".npmrc",
    )
]
# Mount sources are compared after symlink resolution, so the lists also need
# the resolved spellings: on macOS /etc and /var are links into /private.
SENSITIVE_EXACT |= {os.path.realpath(p) for p in SENSITIVE_EXACT}
SENSITIVE_TREES += [os.path.realpath(p) for p in SENSITIVE_TREES]


def host_path(src: str, cwd: str) -> str | None:
    """Resolve a bind-mount source; None means it is a named volume."""
    if not src or not (src[0] in "/.~$" or src.startswith("${")):
        return None
    src = re.sub(r"^\$\{?HOME\}?", HOME, src)
    src = re.sub(r"^\$\{?PWD\}?|^\$\(pwd\)", cwd, src)
    if "$" in src or "`" in src:
        raise Block(
            f"docker mount source '{src}' has an unresolved variable; spell it out",
            "docker.mount-variable",
        )
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(src)))


def check_docker(argv: list[str], cwd: str) -> None:
    args = argv[1:]
    if args[:1] == ["container"]:
        args = args[1:]
    if not args or args[0] not in ("run", "create"):
        return
    sources: list[str] = []
    privileged = False
    # ponytail: scans every token instead of modelling docker's option table, so a
    # `-v src:dst` after the image name is also checked (harmless over-match).
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--privileged" or a.startswith("--privileged="):
            privileged = a in ("--privileged", "--privileged=true")
        elif a in ("-v", "--volume", "--mount"):
            val = args[i + 1] if i + 1 < len(args) else ""
            i += 1
            sources.append(mount_source(a, val))
        elif a.startswith(("--volume=", "--mount=")):
            key, val = a.split("=", 1)
            sources.append(mount_source(key, val))
        elif a.startswith("-v") and len(a) > 2:
            sources.append(mount_source("-v", a[2:]))
        i += 1
    for src in sources:
        hp = host_path(src, cwd)
        if hp is None:
            continue
        if hp in SENSITIVE_EXACT or any(
            hp == t or hp.startswith(t + "/") for t in SENSITIVE_TREES
        ):
            raise Block(
                f"docker mount of sensitive host path '{hp}' is not allowed",
                "docker.mount-sensitive",
            )
    if privileged:
        raise Ask(
            "docker --privileged gives the container full host access",
            "docker.privileged",
        )


def mount_source(flag: str, val: str) -> str:
    if flag == "--mount":
        for kv in val.split(","):
            k, _, v = kv.partition("=")
            if k in ("source", "src"):
                return v if v.startswith(("/", ".", "~", "$")) else ""
        return ""
    return val.split(":", 1)[0] if ":" in val else ""


# ---------------------------------------------------------------- fetch / sql


def reads_stdin_code(argv: list[str]) -> bool:
    name = name_of(argv)
    if name in SHELLS:
        for a in argv[1:]:
            if a == "-c":
                return False
            if a in ("-s", "--"):
                return True
            if not a.startswith("-"):
                return False
        return True
    if re.match(r"^(python3?(\.\d+)?|perl|ruby|node)$", name):
        for a in argv[1:]:
            if a in ("-c", "-e", "-m", "-E", "--eval", "-p"):
                return False
            if a == "-":
                return True
            if not a.startswith("-"):
                return False
        return True
    return name == "source" or name == "."


FETCH_SUBST = re.compile(r"(\$\(|`)\s*(\S*/)?(curl|wget)\b")
PROC_SUBST = re.compile(
    r"(^|[;&|(\s])(source|\.|eval|(ba|z|da|k)?sh|python3?|perl|ruby|node)"
    r"\s+(-\S+\s+)*<\(\s*(\S*/)?(curl|wget)\b"
)


def check_fetch(pipeline: list[Segment], raw: str) -> None:
    seen_fetch = False
    for seg in pipeline:
        argv = strip_wrappers(seg)
        if name_of(argv) in ("curl", "wget"):
            seen_fetch = True
        elif seen_fetch and argv and reads_stdin_code(argv):
            raise Block(
                "piping a download into a shell or interpreter; download, inspect, run",
                "fetch.pipe-to-shell",
            )
        # bash -c "$(curl ...)", eval "$(curl ...)", python3 -c "$(curl ...)"
        if (
            argv
            and (name_of(argv) in SHELLS | INTERPRETERS | {"eval", "source", "."})
            and any(FETCH_SUBST.search(t) for t in argv[1:])
        ):
            raise Block(
                "running downloaded code via substitution; download, inspect, then run",
                "fetch.substitution",
            )
    # bash <(curl ...), source <(wget ...): the tokenizer splits `<(`; match text.
    if PROC_SUBST.search(raw):
        raise Block(
            "running downloaded code via process substitution; download, inspect, run",
            "fetch.process-substitution",
        )


SQL_DESTRUCTIVE = re.compile(
    r"(?i)\b(drop\s+(table|database|schema|index|view)|truncate(\s+table)?\s+\w)"
)


def check_sql(pipes: list[list[Segment]], raw: str) -> None:
    if any(
        name_of(strip_wrappers(s)) in DB_CLIENTS for p in pipes for s in p
    ) and SQL_DESTRUCTIVE.search(raw):
        raise Ask(
            "destructive SQL (DROP/TRUNCATE) sent to a database client",
            "sql.destructive",
        )


# ---------------------------------------------------------------- main


def check_env(seg: list[str], argv: list[str]) -> None:
    """Assignments in front of a command (or exported) that disable the git hooks."""
    assigned = seg[: len(seg) - len(argv)]
    if name_of(argv) in ("export", "declare", "typeset"):
        assigned += argv[1:]
    for t in assigned:
        if OVERRIDE_VARS.match(t):
            raise Block(
                f"{t.split('=')[0]} is a human-only override", "git.override-variable"
            )
        if re.match(r"(?i)GIT_CONFIG_\w*=.*hookspath", t):
            raise Block(
                "setting core.hooksPath through GIT_CONFIG_* bypasses the git hooks",
                "git.config-hookspath",
            )


def guard(cmd: str, cwd: str, groups: set[str]) -> None:
    pipes = pipelines(cmd)
    ctx: dict = {}
    run_cwd = cwd
    for pipe in pipes:
        if "fetch" in groups:
            check_fetch(pipe, cmd)
        for seg in pipe:
            argv, gated = unwrap(seg)
            name = name_of(argv)
            if gated and name in GATE_HIDDEN:
                raise Block(
                    f"run {name} without the heavy-job gate; the permission rules"
                    " cannot see it there",
                    "gate.wrapped-command",
                )
            if gated and (
                not name
                or name.startswith("-")
                or name in LAUNCHERS
                or re.search(r"[$`*?\[]", name)
            ):
                raise Block("cannot identify the gated command", "gate.form")
            if gated:
                try:
                    check_user_rules(seg, argv, cwd, ctx)
                except Ask as exc:
                    ctx.setdefault("ask", exc)  # once no other segment is refused
            if "git" in groups:
                check_env(seg, argv)
            if name == "cd" and len(argv) > 1:
                run_cwd = os.path.join(run_cwd, os.path.expanduser(argv[1]))
            elif name == "git" and "git" in groups:
                check_git(argv, run_cwd, ctx)
            elif name in ("docker", "podman") and "docker" in groups:
                check_docker(argv, run_cwd)
    if "sql" in groups:
        check_sql(pipes, cmd)
    if "ask" in ctx:
        raise ctx["ask"]


ALL_GROUPS = {"git", "docker", "fetch", "sql"}


def record(kind: str, rule: str, reason: str, data: object = None) -> None:
    """One line in the kit's event log. A missing or failing log changes nothing."""
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import kitlog

        kitlog.log("bash-guard", kind, rule, reason, data, "/".join(sys.argv[1:3]))
    except Exception:
        pass


def main() -> int:
    groups = set(sys.argv[1:]) & ALL_GROUPS or ALL_GROUPS
    try:
        data = json.load(sys.stdin)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        record("error", "input.invalid", "invalid hook input")
        print(
            "BLOCKED: bash-guard got invalid hook input [input.invalid]",
            file=sys.stderr,
        )
        return 2
    try:
        tool_input = data.get("tool_input")
        cmd = tool_input.get("command") if isinstance(tool_input, dict) else ""
        guard(str(cmd or ""), str(data.get("cwd") or os.getcwd()), groups)
    except Block as exc:
        record("block", exc.rule, str(exc), data)
        print(f"BLOCKED: {exc} [{exc.rule}]", file=sys.stderr)
        return 2
    except Ask as exc:
        record("ask", exc.rule, str(exc), data)
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": f"{exc} [{exc.rule}]",
                    }
                }
            )
        )
    except Exception as exc:
        # A bug in the guard refuses the command; it does not crash.
        name = type(exc).__name__
        record("error", "internal.crash", f"bash-guard failed ({name})", data)
        print(
            f"BLOCKED: bash-guard failed ({name}); the command was not checked"
            " [internal.crash]",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
