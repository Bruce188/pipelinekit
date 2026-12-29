#!/usr/bin/env python3
"""PreToolUse guard for the Bash tool. One process, one parse, seven check groups.

Usage: bash-guard.py [git|docker|fetch|sql|gh|merge|wait]   (no argument = all groups)
       bash-guard.py pre-commit        (run by the global pre-commit git hook)
       bash-guard.py pre-merge-commit  (run by the global pre-merge-commit hook)

settings.json registers this script once per group, each with an `if` rule
(`Bash(git *)`, `Bash(docker *)`, ...), so it only spawns when that kind of
command is present. The group argument also keeps the handlers distinct.

Exit 0 = allow, exit 2 + stderr = block, exit 0 + JSON on stdout = ask, or
allow with a warning (`additionalContext`, no `permissionDecision`).
Stdlib only. Never exits 1 on purpose, so `onFailure: "block"` is safe.

Every block and ask carries a rule id (`git.no-verify`, `fetch.pipe-to-shell`)
that is printed with the reason and written to the kit's event log through
kitlog.py; `/kit` reads that log. The command text is not logged. A block ends
with a `Next:` line that names the step to take (NEXT_STEP).

The command is read as the shell reads it: quotes, escapes, comments and
substitutions (`$(...)`, backticks, `<(...)`) are taken apart, and what runs
inside a substitution, `bash -c`, `eval`, `su -c`, a git alias or a git config
value that holds a command is checked too. shellwords.py, next to this
file, does that reading; waitloop.py has the wait group.

Groups:
  git    --no-verify / commit -n (and any prefix git takes of a long option),
         -c core.hooksPath, the human-only override variables set any way,
         HOME / XDG_CONFIG_HOME / GIT_CONFIG_* changed (or env -i, sudo, su)
         in a command that runs git, aliases, includes and config values that
         hide one of these, git config writes (--global/--system, any
         core.hooksPath, --edit), git remote add/set-url, push to a
         non-origin remote, push to main/master, pushes without the pre-push
         hook (send-pack, http-push), commits made without git commit
         (commit-tree, fast-import), staging never-stage paths (git
         add/stage, update-index, commit -a, commit <paths>; in any case where
         core.ignorecase is set) and bulk staging outside .claude/worktrees/.
         Asks before a force push to any branch (git.force-push).
  docker docker/podman run/create bind-mounts of sensitive host paths
         (block) and --privileged (ask), checked by dockerguard.py.
  fetch  curl/wget output piped or substituted into a shell or interpreter.
  sql    DROP/TRUNCATE sent to psql/mysql/mariadb/sqlite3 (ask).
  gh     gh api writes to refs, rulesets or branch protection (ghguard.py).
         Attribution in pull request and issue text (prattribution.py).
         A pull request merged other than through ship.py merge (mergeguard.py).
  wait   waitloop.py warns once per waiting loop command. Its polls() picks
         which keyword entry prints the note. A refusal or question takes
         priority. The wait group alone refuses only unreadable hook input.

`bash-guard.py pre-commit` holds the never-stage list for commits made any
other way (a terminal, `git add -f`, a path staged earlier), and
`bash-guard.py pre-merge-commit` for merges git makes without conflicts: see
pre_commit().

Destructive-but-legitimate git (reset --hard, clean -f, branch -D,
checkout/restore .) is handled by native `permissions.ask` rules, which prompt
even in bypassPermissions mode. They match text only, so a force push is asked
about here too (`-uf`, `git -C .`). An ask waits for the whole command: a
refusal later in it wins.
"""

from __future__ import annotations

import contextlib
import json
import re
import sys

sys.dont_write_bytecode = True
if __name__ == "__main__" and sys.argv[1:] == ["merge"]:
    # Group merge runs for every Bash command: most need no parse at all.
    import io

    # Inline, not in mergeguard: hooks run without bytecode caches, and
    # compiling that module would cost every command its time.
    _input = sys.stdin.buffer.read()
    with contextlib.suppress(ValueError, TypeError, KeyError, RecursionError):
        _cmd = json.loads(_input.decode("utf-8"))["tool_input"]["command"]
        if not (
            not isinstance(_cmd, str)
            or re.search(r"[$`\\*?\[{|<]", _cmd)
            or re.search(
                r"(?i)gh|merge|graphql|enqueue|curl|wget|heavy_gate",
                re.sub(r"['\"]", "", _cmd),
            )
        ):
            sys.exit(0)
    sys.stdin = io.TextIOWrapper(io.BytesIO(_input), encoding="utf-8")
import fnmatch  # noqa: E402
import os  # noqa: E402
import shlex  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from shellwords import (  # noqa: E402
    ADD_LONG,
    ADD_SAFE,
    ASSIGN,
    COMMIT_LONG,
    COMMIT_VALUE,
    COMMIT_WITH_ARG,
    GIT_COMMON,
    INTERP,
    PUSH_LONG,
    PUSH_VALUE,
    RUNTIME_VALUES,
    SETTERS,
    SHELLS,
    SU,
    UI_LONG,
    UI_MARK,
    Command,
    Glob,
    ParseError,
    Segment,
    expand,
    fed_code,
    inner_command,
    name_of,
    names_set,
    pick,
    pipelines,
    reads_stdin_code,
    rebase_execs,
    runs,
    runtime,
    runtime_arg,
    skips_hooks,
    strip_wrappers,
    var_name,
    via_xargs,
)

HOME = os.path.expanduser("~")
CLAUDE_HOME = os.environ.get("CLAUDE_HOME", os.path.join(HOME, ".claude"))
NEVER_STAGE = os.path.join(CLAUDE_HOME, "config", "never-stage.txt")

INTERPRETERS = {"python", "python3", "perl", "ruby", "node"}
DB_CLIENTS = {"psql", "mysql", "mariadb", "sqlite3"}
PROTECTED_BRANCHES = {"main", "master"}
OVERRIDE_NAME = re.compile(
    r"ALLOW_MAIN_PUSH|ALLOW_PR_MERGE_PUSH|PIPELINEKIT_ALLOW_SECRET"
)
# The variables that decide which global and system git config git reads.
CONFIG_NAME = re.compile(r"HOME|XDG_CONFIG_HOME|GIT_CONFIG\w*")


class Verdict(Exception):
    """A refusal or a question, with the id of the rule behind it."""

    def __init__(self, reason: str, rule: str) -> None:
        super().__init__(reason)
        self.rule = rule


class Block(Verdict):
    """A refusal. `step` is what to do instead; it defaults to NEXT_STEP[rule]."""

    def __init__(self, reason: str, rule: str, step: str = "") -> None:
        super().__init__(reason, rule)
        self.step = step or NEXT_STEP[rule]


class Ask(Verdict):
    pass


FETCH_STEP = "download to a file (curl -fsSLo file <url>), read it, then run it."
PUSH_STEP = "git switch -c <branch>, git push -u origin <branch>, then open a PR."
COMMIT_NAMED = "then git commit without -a or a bulk pathspec."
# The `Next:` line of each block: the step to take instead.
NEXT_STEP = {
    "gate.wrapped-command": "run the command outside the heavy-job gate.",
    "gate.unknown-rules": "check the settings or run without the gate.",
    "gate.deny-rule": "leave the denied command out.",
    "parse.unparsable": "simplify the quoting and run the command again.",
    "git.no-verify": "run the command without --no-verify or -n, and fix what "
    "the hook reports.",
    "git.hookspath-option": "run the git command without the core.hooksPath setting.",
    "git.config-hookspath": "leave core.hooksPath as it is; if it has to change, "
    "ask the user to change it.",
    "git.config-global": "ask the user to make the change to the global or "
    "system git config.",
    "git.config-environment": "run git without changing HOME, XDG_CONFIG_HOME "
    "or GIT_CONFIG_*, and without env -i, sudo or su.",
    "git.config-indirect": "run the git command itself instead of an alias or "
    "include; if one is needed, ask the user to add it.",
    "git.override-variable": "run the command without that variable; only the "
    "user sets it.",
    "git.remote-change": "ask the user to change the remotes.",
    "git.push-remote": "push to origin: git push origin <branch>.",
    "git.push-protected": PUSH_STEP,
    "git.push-all": "push one branch: git push origin <branch>.",
    "git.hookless-push": "use git push origin <branch> so the pre-push hook runs.",
    "git.hookless-commit": "make the commit with git commit, so the hooks run.",
    "git.never-stage": "leave that path out and git add the other files by name.",
    "git.never-stage-missing": "run /kit; it names the installer command that "
    "puts the list back.",
    "git.bulk-staging": "git add the files by name; git status lists them.",
    "git.add-expansion": "name the files literally, without $ or backticks.",
    "git.pathspec-file": "name the files on the command line.",
    "docker.mount-sensitive": "mount the project or a directory under it "
    "instead, for example -v .:/app.",
    "docker.mount-variable": "write the mount source as a literal path.",
    "fetch.pipe-to-shell": FETCH_STEP,
    "fetch.substitution": FETCH_STEP,
    "fetch.process-substitution": FETCH_STEP,
}
CHECK_STEP = "run /kit to see what is broken, then run the command again."
OWN_STEP = "run git in a command of its own; only the user sets that variable."
LITERAL_STEP = "name the variable literally, without $, backticks or braces."


# ---------------------------------------------------------------- never-stage


DENY = "; default-deny"


def load_patterns(path: str = NEVER_STAGE) -> list[str]:
    """The patterns of the never-stage list. Only a regular file is read: the
    open does not wait, so a named pipe at the path cannot hang the hook."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with open(fd, encoding="utf-8") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Block(
                    f"never-stage list at {path} is not a regular file{DENY}",
                    "git.never-stage-missing",
                )
            return [
                ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")
            ]
    except OSError:
        raise Block(
            f"never-stage list missing at {path}{DENY}",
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


def never_stage(path: str, patterns: list[str], fold: bool = False) -> str | None:
    """Return the pattern that makes `path` protected, or None. `!pat` re-allows.
    With `fold`, case is ignored, as git ignores it with core.ignorecase set."""
    path = path.replace("\\", "/")
    path = path[2:] if path.startswith("./") else path
    key = path.lower() if fold else path
    hit = None
    for pat in patterns:
        test = pat.lower() if fold else pat
        if test.startswith("!"):
            if hit and _match_one(key, test[1:]):
                hit = None
        elif _match_one(key, test):
            hit = pat
    return hit


# ---------------------------------------------------------------- pre-commit

# The list installed beside the git hooks: <kit>/hooks/../config/never-stage.txt
HOOK_LIST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
    "config",
    "never-stage.txt",
)
REFUSED = 3
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def shown(path: str) -> str:
    """A path on one printable line."""
    return CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", path)


def staged_paths() -> list[str]:
    """Paths the commit adds or changes; deletions are left out. git hands the
    hook the index the commit is made from (GIT_INDEX_FILE), so `commit -a`
    and `commit <paths>` are covered."""
    p = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z", "--no-renames"]
        + ["--diff-filter=d"],
        capture_output=True,
        timeout=60,
        check=True,
    )
    return [os.fsdecode(n) for n in p.stdout.split(b"\0") if n]


def pre_commit(hook: str = "pre-commit") -> int:
    """`bash-guard.py pre-commit`: refuse a commit that adds or changes a path
    on the never-stage list, however it was staged. `bash-guard.py
    pre-merge-commit` does the same for a merge git made without conflicts,
    which skips pre-commit; the index then holds the merge. Exit 0 = nothing
    listed is staged, 3 = refused; anything else means the paths were not
    checked, and the hook lets the commit or merge through with a warning."""
    sys.stderr.reconfigure(errors="backslashreplace")
    merge = hook == "pre-merge-commit"
    try:
        patterns = load_patterns(HOOK_LIST)
        fold = ignores_case(os.getcwd())
        hits = [
            (p, pat) for p in staged_paths() if (pat := never_stage(p, patterns, fold))
        ]
    except Block as exc:
        print(f"{hook}: {str(exc).removesuffix(DENY)}", file=sys.stderr)
        return 2
    except Exception as exc:
        name = type(exc).__name__
        print(f"{hook}: never-stage check failed ({name})", file=sys.stderr)
        return 2
    if not hits:
        return 0
    done = "merge not recorded, it brings in" if merge else "commit refused, staged"
    print(
        f"{hook}: {done} path(s) on the never-stage list ({HOOK_LIST}):",
        file=sys.stderr,
    )
    for path, pat in hits:
        print(f"  {shown(path)} (pattern '{pat}')", file=sys.stderr)
    paths = [path for path, _ in hits]
    what = (
        " ".join(shlex.quote(shown(p)) for p in paths)
        if len(paths) <= 3
        else "<path>..."
    )
    left = "the merge is left unfinished" if merge else "the files stay on disk"
    print(
        f"These must not be committed; {left}. [pre-commit.never-stage]",
        file=sys.stderr,
    )
    step = (
        f"git merge --abort, take {what} out of the branch you merge, then merge again."
        if merge
        else f"git restore --staged -- {what}, then commit without -a or "
        f"{'that path' if len(paths) == 1 else 'those paths'}."
    )
    print(f"Next: {step}", file=sys.stderr)
    how = "merged" if merge else "staged"
    reason = f"{how} '{paths[0]}' matches never-stage pattern '{hits[0][1]}'"
    if len(hits) > 1:
        reason += f"; {len(hits) - 1} more path(s)"
    record("block", "pre-commit.never-stage", reason, hook=hook)
    return REFUSED


# ---------------------------------------------------------------- git


def run_git(cwd: str, *args: str) -> tuple[int, str]:
    try:
        p = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10
        )
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def ignores_case(cwd: str) -> bool:
    """Whether git in `cwd` takes paths that differ only in case as one."""
    return run_git(cwd, "config", "--bool", "core.ignorecase")[1].strip() == "true"


@contextlib.contextmanager
def deeper(ctx: dict, alias: bool = True) -> Iterator[None]:
    """One level further into a git alias, a config value or a nested shell.
    Past four levels the command is refused: an alias that calls itself
    never ends."""
    if ctx["depth"] >= 4:
        if alias:
            raise Block(
                "a git alias or config value calls itself too deeply to be checked",
                "git.config-indirect",
            )
        raise Block(
            "the command nests shells too deeply to be checked", "parse.unparsable"
        )
    ctx["depth"] += 1
    try:
        yield
    finally:
        ctx["depth"] -= 1


def check_setting(
    how: str, setting: str, cwd: str, ctx: dict, defs: dict[str, str]
) -> None:
    import gitconfigguard

    if re.match(r"(?i)\s*core\.hookspath\b", setting):
        raise Block(
            "git -c core.hooksPath=... bypasses the git hooks", "git.hookspath-option"
        )
    key, value = gitconfigguard.read_setting(
        how, setting, ctx["vars"], PROTECTED_BRANCHES, Block
    )
    if key.startswith("alias."):
        defs[key[6:]] = value
    check_config_value(key, value, cwd, ctx)


def check_config_value(key: str, value: str, cwd: str, ctx: dict) -> None:
    import gitconfigguard

    if key.startswith("alias."):
        gitconfigguard.check_alias_def(
            value, cwd, ctx, deeper, check_setting, read_commit, Block
        )
    else:
        gitconfigguard.check_value(value, cwd, ctx, deeper, walk)


def check_git(
    argv: list[str], cwd: str, ctx: dict, defs: dict[str, str] | None = None
) -> None:
    defs = {} if defs is None else defs
    sub, args, gcwd = (argv[1] if len(argv) > 1 else ""), argv[2:], cwd
    if sub.startswith("-"):
        import gitconfigguard

        sub, args, gcwd = gitconfigguard.split_git(argv, cwd, ctx, defs, check_setting)
    if skips_hooks(args):
        raise Block(f"git {sub} --no-verify skips the git hooks", "git.no-verify")
    if "$" in sub or "`" in sub or isinstance(sub, Glob):
        raise Block(
            "a git subcommand built at run time cannot be checked",
            "parse.unparsable",
            step="name the git subcommand literally.",
        )
    if any(isinstance(a, Glob) and (sub == "push" or a[:1] == "-") for a in args):
        raise Block(
            "a git option or refspec with *, ? or [ cannot be checked",
            "parse.unparsable",
            step="write it without *, ? or [, or quote it.",
        )
    if sub in RUNTIME_VALUES and runtime_arg(sub, args) is not None:
        raise Block(
            f"a git {sub} argument known only at run time cannot be checked",
            "parse.unparsable",
            step="write the argument out literally; only an option's value, "
            "such as that of -m, may be built at run time.",
        )
    if sub == "config":
        import gitconfigguard

        global_write, setting = gitconfigguard.read_config(
            args, PROTECTED_BRANCHES, Block
        )
        if global_write:
            raise Block(
                "git config --global/--system writes are not allowed",
                "git.config-global",
            )
        if setting:
            check_config_value(*setting, gcwd, ctx)
    elif sub == "remote" and args and args[0] in ("add", "set-url"):
        raise Block(f"git remote {args[0]} is not allowed", "git.remote-change")
    elif sub == "push":
        check_push(args, gcwd)
    elif sub in ("send-pack", "http-push"):
        raise Block(f"git {sub} skips the pre-push hook", "git.hookless-push")
    elif sub in ("add", "stage"):
        check_add(args, gcwd, ctx)
    elif sub == "commit":
        check_commit(args, gcwd, ctx)
    elif sub == "update-index":
        check_update_index(args, gcwd, ctx)
    elif sub == "rebase":
        for text in rebase_execs(args):
            with deeper(ctx, alias=False):
                walk(pipelines(text), gcwd, ctx, text)
    elif sub in ("commit-tree", "fast-import"):
        raise Block(
            f"git {sub} makes commits without running the git hooks",
            "git.hookless-commit",
        )
    elif sub and sub not in GIT_COMMON:
        import gitconfigguard

        gitconfigguard.check_alias(
            sub, args, gcwd, ctx, defs, run_git, deeper, walk, check_git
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


def check_paths(paths: list[str], ctx: dict, how: str, cwd: str) -> None:
    if not paths:
        return
    if "patterns" not in ctx:
        ctx["patterns"] = load_patterns()
    folds = ctx.setdefault("fold", {})
    if cwd not in folds:
        folds[cwd] = ignores_case(cwd)
    for p in paths:
        hit = never_stage(p, ctx["patterns"], folds[cwd])
        if hit:
            raise Block(
                f"{how} '{p}' matches never-stage pattern '{hit}' "
                f"({NEVER_STAGE}); it must not be committed",
                "git.never-stage",
                step=f"leave '{p}' out and git add the other files by name; "
                "the file stays on disk."
                if how == "staging"
                else f"leave '{p}' out: git add the other files by name, "
                "then git commit without -a or that path.",
            )


BULK_PATHSPECS = set(
    [".", "./", ":/", ":", "*", "-A", "--all", "-u", "--update", "--no-ignore-removal"]
)


def bulk_spec(spec: str) -> bool:
    """A pathspec that names many files: `.`, `*`, `:/`, or a wildcard the
    shell turned into file names."""
    return spec in BULK_PATHSPECS or getattr(spec, "pattern", "") in BULK_PATHSPECS


def check_add(args: list[str], cwd: str, ctx: dict) -> None:
    flags: list[str] = []
    specs: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            specs += args[i + 1 :]
            break
        if a.startswith("--"):
            key, eq, _ = a.partition("=")
            name = pick(key, ADD_LONG) or key[2:]
            if name in ("chmod", "pathspec-from-file") and not eq:
                i += 1
            flags.append(f"--{name}")
        elif a.startswith("-") and len(a) > 1:
            flags.append(a)
        else:
            specs.append(a)
        i += 1
    for s in specs:
        if "$" in s or "`" in s:
            raise Block(
                f"git add path '{s}' uses shell expansion",
                "git.add-expansion",
            )
    if "--pathspec-from-file" in flags:
        raise Block(
            "git add --pathspec-from-file can't be checked",
            "git.pathspec-file",
        )
    bulk = [
        getattr(a, "pattern", a)
        for a in flags + specs
        if bulk_spec(a)
        or a.startswith(":(")
        or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & {"A", "u"})
    ]
    if bulk and not in_worktree(cwd):
        raise Block(
            f"bulk staging ({bulk[0]}) may stage protected files",
            "git.bulk-staging",
        )
    check_paths(
        [repo_rel(cwd, s) for s in specs if not s.startswith(":")],
        ctx,
        "staging",
        cwd,
    )
    # Ask git what the command would actually stage (covers dirs, globs, -A, -u).
    safe_flags = [
        f
        for f in flags
        if f in ADD_SAFE or (f[1:2] != "-" and set(f[1:]) <= set("Auf"))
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
    check_paths(staged, ctx, "staging", cwd)


def read_commit(args: list[str]) -> tuple[bool, list[str]]:
    """(whether git commit -a is given, the pathspecs) of git commit's
    arguments; refuses -n and --pathspec-from-file."""
    all_flag = False
    specs: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            specs += args[i + 1 :]
            break
        if a.startswith("--"):
            key, eq, _ = a.partition("=")
            name = pick(key, COMMIT_LONG)
            if name == "all":
                all_flag = True
            if name == "pathspec-from-file":
                raise Block(
                    "git commit --pathspec-from-file can't be checked",
                    "git.pathspec-file",
                )
            if name in COMMIT_VALUE and not eq:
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
                if ch in "Su":  # the rest of the word is the optional value
                    break
                if ch in COMMIT_WITH_ARG:
                    if j == len(a) - 2:  # argument is the next token
                        i += 1
                    break
        else:
            specs.append(a)
        i += 1
    return all_flag, specs


def check_commit(args: list[str], cwd: str, ctx: dict) -> None:
    all_flag, specs = read_commit(args)
    if all_flag:
        if not in_worktree(cwd):
            raise Block(
                "git commit -a may commit protected files",
                "git.bulk-staging",
                step=f"git add the files by name, {COMMIT_NAMED}",
            )
        rc, out = run_git(cwd, "-c", "core.quotepath=off", "diff", "--name-only")
        check_paths(out.split("\n") if out else [], ctx, "committing", cwd)
    if specs:
        if any(bulk_spec(s) or s.startswith(":") for s in specs) and not in_worktree(
            cwd
        ):
            raise Block(
                "git commit with a bulk pathspec may commit protected files",
                "git.bulk-staging",
                step=f"git add the files by name, {COMMIT_NAMED}",
            )
        check_paths(
            [repo_rel(cwd, s) for s in specs if not s.startswith(":")],
            ctx,
            "committing",
            cwd,
        )


def check_update_index(args: list[str], cwd: str, ctx: dict) -> None:
    """git update-index stages each path it is given, and --cacheinfo puts
    any object in the index under a path: both get the never-stage check."""
    paths: list[str] = []
    named: list[str] = []  # --cacheinfo paths, which are from the top
    marked = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            paths += [] if marked else args[i + 1 :]
            break
        if a.startswith("--"):
            key, eq, val = a.partition("=")
            name = pick(key, UI_LONG)
            if name in ("stdin", "index-info"):
                raise Block(
                    f"git update-index --{name} reads the paths from stdin, "
                    "so they can't be checked",
                    "git.pathspec-file",
                )
            if name == "cacheinfo":
                if not eq:
                    val = args[i + 1] if i + 1 < len(args) else ""
                    i += 1
                if "," in val:
                    named.append(val.split(",", 2)[-1])
                else:
                    named.append(args[i + 2] if i + 2 < len(args) else "")
                    i += 2
            elif name in ("chmod", "index-version") and not eq:
                i += 1
            elif name in UI_MARK:
                marked = True
        elif a.startswith("-") and len(a) > 1:
            pass
        elif not marked:
            paths.append(a)
        i += 1
    check_paths(
        [repo_rel(cwd, p) for p in paths] + [p for p in named if p],
        ctx,
        "staging",
        cwd,
    )


REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def check_push(args: list[str], cwd: str) -> None:
    positional: list[str] = []
    remote = None
    force = ""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positional += args[i + 1 :]
            break
        if a.startswith("--"):
            key, eq, val = a.partition("=")
            name = pick(key, PUSH_LONG)
            if name in ("all", "branches", "mirror"):
                raise Block(
                    f"git push --{name} would push main/master too",
                    "git.push-all",
                )
            if name.startswith("force"):  # also -with-lease and -if-includes
                force = f"--{name}"
            if name in PUSH_VALUE and not eq:
                val = args[i + 1] if i + 1 < len(args) else ""
                i += 1
            if name == "repo":
                remote = val
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:]):
                force = "-f" if ch == "f" else force
                if ch == "o":  # the rest of the word, or the next one, is its value
                    i += j == len(a) - 2
                    break
        else:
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
        if "*" in dst or spec.lstrip("+") == ":":
            raise Block(
                "git push with a wildcard or : refspec may push main/master too",
                "git.push-all",
            )
        if dst in ("HEAD", "@"):
            rc, out = run_git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
            dst = out.strip()
        if dst.startswith(("refs/heads/", "heads/")):
            dst = dst.split("heads/", 1)[1]
        if dst in PROTECTED_BRANCHES and not spec.startswith(":"):
            raise Block(
                f"direct push to {dst} is not allowed",
                "git.push-protected",
            )
        force = force or ("a + refspec" if spec.startswith("+") else "")
    if force:
        raise Ask(
            f"git push with {force} can overwrite commits on the remote branch",
            "git.force-push",
        )


# ---------------------------------------------------------------- fetch / sql


MERGE_TEXT = re.compile(r"(?i)gh|merge|graphql|enqueue")


def name_checked(groups: set[str], argv: list[str]) -> bool:
    """Is a command name known only at run time refused? Under group merge
    alone, only when mergeguard.py finds the arguments could make up a merge."""
    if groups != {"merge"}:
        return True
    import mergeguard

    return mergeguard.name_checked(argv)


FETCH_SUBST = re.compile(r"(\$\(|`)\s*(\S*/)?(curl|wget)\b")
PROC_SUBST = re.compile(
    r"(^|[;&|(\s])(source|\.|eval|(ba|z|da|k)?sh|python3?|perl|ruby|node)"
    r"\s+(-\S+\s+)*<\(\s*(\S*/)?(curl|wget)\b"
)


def check_fetch(pipeline: list[list[str]], raw: str) -> None:
    seen_fetch = False
    for seg in pipeline:
        argv = strip_wrappers(seg)
        if name_of(argv) in ("curl", "wget"):
            seen_fetch = True
        elif seen_fetch and argv and reads_stdin_code(argv):
            raise Block(
                "piping a download into a shell or interpreter",
                "fetch.pipe-to-shell",
            )
        # bash -c "$(curl ...)", eval "$(curl ...)", python3 -c "$(curl ...)"
        if (
            argv
            and (name_of(argv) in SHELLS | INTERPRETERS | {"eval", "source", "."})
            and any(FETCH_SUBST.search(t) for t in argv[1:])
        ):
            raise Block(
                "running downloaded code via substitution",
                "fetch.substitution",
            )
    # bash <(curl ...), source <(wget ...): the tokenizer splits `<(`; match text.
    if PROC_SUBST.search(raw):
        raise Block(
            "running downloaded code via process substitution",
            "fetch.process-substitution",
        )


SQL_DESTRUCTIVE = re.compile(
    r"(?i)\b(drop\s+(table|database|schema|index|view)|truncate(\s+table)?\s+\w)"
)


def check_sql(pipes: list[list[list[str]]], raw: str) -> None:
    if any(
        name_of(strip_wrappers(s)) in DB_CLIENTS for p in pipes for s in p
    ) and SQL_DESTRUCTIVE.search(raw):
        raise Ask(
            "destructive SQL (DROP/TRUNCATE) sent to a database client",
            "sql.destructive",
        )


# ---------------------------------------------------------------- main


_CONFIG = r"(?:HOME|XDG_CONFIG_HOME|GIT_CONFIG\w*)"
# An arithmetic assignment to one of those, as in (( HOME = 1 )) or let.
ARITH = re.compile(
    rf"(?<![\w$]){_CONFIG}\s*(?:[-+*/%&|^]|<<|>>|\*\*)?=(?!=)"
    rf"|(?:\+\+|--)\s*{_CONFIG}\b|(?<![\w$]){_CONFIG}\s*(?:\+\+|--)"
)
# ${HOME:=...} and ${HOME=...} set the variable when it is empty or unset.
DEFAULT_SET = re.compile(rf"\$\{{{_CONFIG}:?=")


def check_shell_env(
    words: list[str], cmd: Command, cwd: str, ctx: dict, gitrun: bool, keyword: bool
) -> bool:
    """Variables a segment sets: the human-only overrides, and those that
    change which git config git reads (`gitrun`: the command runs git). Returns
    whether `set -k` is on after it, which makes NAME=value words anywhere in a
    command assignments."""
    argv = cmd.argv
    name = name_of(argv)
    extra = [w for w in argv[1:] if ASSIGN.match(w)] if keyword else []
    assigned = cmd.prefix + extra
    if name in SETTERS:
        assigned += [w for w in argv[1:] if "=" in w and w[:1] not in "-+"]
    for w in assigned:
        ctx["vars"][var_name(w)] = w.partition("=")[2]
    named = [var_name(w) for w in cmd.prefix + extra]
    setters = names_set(argv)
    isgit = not argv or runs(argv, {"git"}, cwd)
    if argv and isgit:
        hit = next((n for n in named if OVERRIDE_NAME.fullmatch(n)), "")
    elif gitrun:
        hit = next((m.group() for w in words if (m := OVERRIDE_NAME.search(w))), "")
        if hit:
            raise Block(
                f"{hit} is a human-only override",
                "git.override-variable",
                step=OWN_STEP,
            )
    else:
        hit = next((n for n in named + setters if OVERRIDE_NAME.fullmatch(n)), "")
    if hit:
        raise Block(f"{hit} is a human-only override", "git.override-variable")
    built = argv[:1] and "=" in argv[0] and re.search(r"[$`]", var_name(argv[0]))
    if built or (gitrun and any(re.search(r"[$`{]", n) for n in setters)):
        raise Block(
            "a variable name built at run time cannot be checked",
            "git.override-variable",
            step=LITERAL_STEP,
        )
    if any(re.match(r"(?i)GIT_CONFIG_\w*=.*hookspath", w) for w in assigned):
        raise Block(
            "setting core.hooksPath through GIT_CONFIG_* bypasses the git hooks",
            "git.config-hookspath",
        )
    if name == "set":
        for k, a in enumerate(argv[1:], 2):
            if (
                len(a) > 1
                and a[0] in "-+"
                and ("k" in a or ("o" in a and argv[k : k + 1] == ["keyword"]))
            ):
                keyword = a[0] == "-"
    if not gitrun:
        return keyword
    why = ""
    config = [n for n in named if CONFIG_NAME.fullmatch(n)]
    if isgit and config:
        why = f"{config[0]} is set for git"
    elif isgit and (cmd.cleared or any(CONFIG_NAME.fullmatch(n) for n in cmd.unset)):
        why = "env clears or unsets HOME for git"
    elif isgit and (set(cmd.wrappers) & {"sudo", "doas", "pkexec"} or name in SU):
        why = "git runs as another user"
    elif any(CONFIG_NAME.fullmatch(n) for n in setters):
        why = f"{name} changes HOME or GIT_CONFIG_* in a command that runs git"
    elif name in ("((", "let", "[[") and ARITH.search(" ".join(argv[1:])):
        why = "HOME or GIT_CONFIG_* is changed in a command that runs git"
    elif any(DEFAULT_SET.search(w) for w in words):
        why = "HOME or GIT_CONFIG_* is set in a command that runs git"
    if why:
        raise Block(
            f"{why}: git then reads another config, without the git hooks",
            "git.config-environment",
        )
    return keyword


def check_shell_alias(argv: list[str], cwd: str, ctx: dict) -> None:
    """alias name='text': the text is checked as the command it stands for."""
    for a in argv[1:]:
        _, eq, text = a.partition("=")
        if eq and not a.startswith("-"):
            with deeper(ctx, alias=False):
                walk(pipelines(text), cwd, ctx, text, gitrun=True)


GATE_HIDDEN = DB_CLIENTS | {"git", "gh", "gh.exe", "docker", "podman", "curl", "wget"}
GATE_OPAQUE = {
    "chronic",
    "nsenter",
    "unshare",
    "firejail",
    "systemd-run",
    "xvfb-run",
    "prlimit",
    "numactl",
    "cpulimit",
    "ssh",
}


def check_user_rules(
    seg: Segment, after: list[str], argv: list[str], ctx: dict
) -> None:
    import gaterules

    if "rules" not in ctx:
        ctx["rules"] = gaterules.user_rules(ctx["project"])
    rules = ctx["rules"]
    if rules is None:
        raise Block("cannot read the session's permission rules", "gate.unknown-rules")
    texts = set()
    for words in (after, argv):
        if words:
            texts.add(" ".join(words))
            if seg[-len(words) :] != words:
                raise Block(
                    "cannot compare the wrapper's command with permission rules",
                    "parse.unparsable",
                    step="write the command without the wrapper.",
                )
            texts.add(seg.tail(-len(words)))
    if any(gaterules.rule_matches(r, t) for r in rules["deny"] for t in texts):
        raise Block("a deny rule matches the gated command", "gate.deny-rule")
    if any(gaterules.rule_matches(r, t) for r in rules["ask"] for t in texts):
        raise Ask("an ask rule matches the gated command", "gate.ask-rule")


def gate_command(
    seg: Segment, cmd: Command, cwd: str, ctx: dict, gated: bool
) -> tuple[Command, bool]:
    """Unwrap only command positions. Shell bodies inherit the gate in walk."""
    after = seg
    while True:
        argv = cmd.argv
        offset = 1 if re.fullmatch(r"python(?:[0-9.]+)?", name_of(argv)) else 0
        if name_of(argv[offset:]) != "heavy_gate.py" or argv[
            offset + 1 : offset + 2
        ] != ["--"]:
            if any(
                os.path.basename(w) == "heavy_gate.py" and argv[i + 1 : i + 2] == ["--"]
                for i, w in enumerate(argv)
            ):
                raise Block("cannot identify the gate launcher", "parse.unparsable")
            break
        original = Command(after).argv
        if (
            original[: offset + 2] != argv[: offset + 2]
            or after[-len(original) :] != original
        ):
            raise Block(
                "cannot locate the gated command in the input", "parse.unparsable"
            )
        gated = True
        after = original[offset + 2 :]
        if not after:
            raise Block("missing gated command", "parse.unparsable")
        inner = Command(expand(after, cwd))
        inner.prefix = cmd.prefix + inner.prefix
        cmd = inner
    if gated:
        tool = name_of(argv)
        if tool in GATE_HIDDEN:
            raise Block(
                f"run {tool} without the heavy-job gate", "gate.wrapped-command"
            )
        if tool in GATE_OPAQUE or any(runtime(w) >= 0 for w in after) or cmd.ambiguous:
            raise Block("cannot determine what the gate runs", "parse.unparsable")
        later(ctx, check_user_rules, seg, after, Command(after).argv, ctx)
    return cmd, gated


def walk(
    pipes: list[list[list[str]]],
    cwd: str,
    ctx: dict,
    raw: str,
    gitrun: bool = False,
    gated: bool = False,
) -> None:
    """Check each command of `pipes`, and the commands inside them that a
    shell, eval or su runs. `gitrun`: an outer command runs git."""
    groups = ctx["groups"]
    gitrun = gitrun or any(
        runs(Command(expand(s, cwd)).argv, {"git"}, cwd) for p in pipes for s in p
    )
    keyword = False
    run_cwd = cwd
    for pipe in pipes:
        if "fetch" in groups:
            check_fetch(pipe, raw)
        if groups & MERGES:
            argvs = [strip_wrappers(s) for s in pipe]
            fed = [
                i
                for i, a in enumerate(argvs)
                if fed_code(a) and not via_xargs(pipe[i], a)
            ]
            if (
                fed
                or "<(" in raw
                or any(INTERP.match(name_of(a)) for a in argvs)
                or MERGE_TEXT.search(re.sub(r"['\"\\]", "", raw))
            ):
                import mergeguard  # beside this file, as ghguard.py

                mergeguard.check_fed(raw, argvs, fed[0] if fed else -1, Block)
                mergeguard.check_text(raw, argvs, Block)
        for seg in pipe:
            words = expand(seg, run_cwd)
            cmd = Command(words)
            argv = cmd.argv
            inside = gated
            if gated or any(os.path.basename(w) == "heavy_gate.py" for w in argv):
                cmd, inside = gate_command(seg, cmd, run_cwd, ctx, gated)
                argv = cmd.argv
            if (
                argv
                and isinstance(argv[0], Glob)
                and (inside or name_checked(groups, argv))
            ):
                raise Block(
                    "a command name with *, ? or [ cannot be checked",
                    "parse.unparsable",
                    step="write the command name out in full.",
                )
            name = name_of(argv)
            if "git" in groups:
                keyword = check_shell_env(words, cmd, run_cwd, ctx, gitrun, keyword)
                if name == "alias":
                    check_shell_alias(argv, run_cwd, ctx)
            if (
                argv
                and runtime(argv[0]) >= 0
                and (inside or name_checked(groups, argv))
            ):
                raise Block(
                    "a command name known only at run time cannot be checked",
                    "parse.unparsable",
                    step="write the command name out in full.",
                )
            if name == "cd" and len(argv) > 1:
                run_cwd = os.path.join(run_cwd, os.path.expanduser(argv[1]))
            elif name == "git" and "git" in groups:
                where = os.path.join(run_cwd, cmd.chdir) if cmd.chdir else run_cwd
                later(ctx, check_git, argv, where, ctx)
            elif name in ("docker", "podman") and "docker" in groups:
                import dockerguard

                later(ctx, dockerguard.check, argv, run_cwd, Block, Ask)
            elif name in ("gh", "gh.exe") and groups & MERGES:
                import ghguard  # beside this file; only a gh command loads it
                import mergeguard

                mergeguard.check("gh", argv, Block, cmd.wrappers)
                if "gh" in groups:
                    import prattribution

                    ghguard.check(argv, Block, cmd.wrappers)
                    where = os.path.join(run_cwd, cmd.chdir) if cmd.chdir else run_cwd
                    prattribution.check(argv[1:], where, Block)
            elif name in ("curl", "wget") and groups & MERGES:
                import mergeguard

                mergeguard.check(name, argv, Block, cmd.wrappers)
            inner = inner_command(argv)
            if inner is not None:
                with deeper(ctx, alias=False):
                    walk(pipelines(inner), run_cwd, ctx, inner, gitrun, inside)
    if "sql" in groups:
        later(ctx, check_sql, pipes, raw)


def later(ctx: dict, check: Callable[..., None], *args: object) -> None:
    """Run a check; a question it raises waits until the whole command is
    checked, so a refusal further on still wins."""
    try:
        check(*args)
    except Ask as exc:
        ctx.setdefault("ask", exc)


def guard(cmd: str, cwd: str, groups: set[str]) -> None:
    # The parser reads past a NUL, but a shell may not: refuse what can't be
    # checked as it would run.
    if "\0" in cmd:
        raise Block(
            "the command holds a NUL character, so it cannot be checked",
            "parse.unparsable",
            step="take the NUL character out and run the command again.",
        )
    ctx: dict = {"groups": groups, "vars": {}, "depth": 0, "project": cwd}
    try:
        walk(pipelines(cmd), cwd, ctx, cmd)
    except ParseError as exc:
        raise Block(str(exc), "parse.unparsable", step=exc.step) from None
    if "ask" in ctx:
        raise ctx["ask"]


ALL_GROUPS = {"git", "docker", "fetch", "sql", "gh", "merge", "wait"}
MERGES = {"gh", "fetch", "merge"}  # the groups that run mergeguard.py


def record(
    kind: str, rule: str, reason: str, data: object = None, hook: str = "bash-guard"
) -> None:
    """One line in the kit's event log. A missing or failing log changes nothing."""
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import kitlog

        kitlog.log(hook, kind, rule, reason, data, "/".join(sys.argv[1:3]))
    except Exception:
        pass


def polls(cmd: str) -> str:
    """waitloop.polls(): the entry owning a waiting loop; "" without waitloop.py."""
    try:
        import waitloop

        return waitloop.polls(cmd)
    except Exception:
        return ""


def utf8_io() -> None:
    """Claude Code sends and reads UTF-8, whatever the locale or
    PYTHONIOENCODING would make of these streams."""
    for stream, errors in (
        (sys.stdin, "strict"),
        (sys.stdout, "strict"),
        (sys.stderr, "backslashreplace"),
    ):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8", errors=errors)  # None: no stream


def main() -> int:
    if sys.argv[1:] in (["pre-commit"], ["pre-merge-commit"]):
        return pre_commit(sys.argv[1])
    utf8_io()
    groups = set(sys.argv[1:]) & ALL_GROUPS or ALL_GROUPS
    cmd = ""
    try:
        data = json.load(sys.stdin)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        record("error", "input.invalid", "invalid hook input")
        print(
            "BLOCKED: bash-guard got invalid hook input [input.invalid]\n"
            f"Next: {CHECK_STEP}",
            file=sys.stderr,
        )
        return 2
    try:
        tool_input = data.get("tool_input")
        cmd = tool_input.get("command") if isinstance(tool_input, dict) else ""
        cmd = str(cmd or "")
        if groups - {"wait"}:
            guard(cmd, str(data.get("cwd") or os.getcwd()), groups - {"wait"})
    except Block as exc:
        record("block", exc.rule, str(exc), data)
        print(f"BLOCKED: {exc} [{exc.rule}]\nNext: {exc.step}", file=sys.stderr)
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
        return 0
    except Exception as exc:
        # A bug in the guard refuses the command; it does not crash.
        name = type(exc).__name__
        record("error", "internal.crash", f"bash-guard failed ({name})", data)
        print(
            f"BLOCKED: bash-guard failed ({name}); the command was not checked"
            f" [internal.crash]\nNext: {CHECK_STEP}",
            file=sys.stderr,
        )
        return 2
    owner = polls(cmd) if "wait" in groups else ""
    entry = sys.argv[2:3] if sys.argv[1:2] == ["wait"] else []
    if owner and entry in ([], [owner]):
        note = sys.modules["waitloop"].WAIT_NOTE
        record("warn", "wait.poll-loop", "a waiting loop", data)
        hook = {"hookEventName": "PreToolUse", "additionalContext": note}
        print(json.dumps({"systemMessage": note, "hookSpecificOutput": hook}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
