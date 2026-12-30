#!/usr/bin/env python3
"""PreToolUse guard for the Bash tool. One process, one parse, six check groups.

Usage: bash-guard.py [git|docker|fetch|sql|gh|wait]   (no argument = all groups)
       bash-guard.py pre-commit        (run by the global pre-commit git hook)
       bash-guard.py pre-merge-commit  (run by the global pre-merge-commit hook)

settings.json registers this script once, without a group and without an `if`
rule: such a rule does not see a command inside `bash -c`, `eval` or a pipe
into sh. A command with no word of any group passes before the parse.

Exit 0 = allow, exit 2 + stderr = block, exit 0 + JSON on stdout = ask, or
allow with a warning (`additionalContext`, no `permissionDecision`).
Stdlib only. Never exits 1 on purpose, so `onFailure: "block"` is safe.

Every block and ask carries a rule id (`git.no-verify`, `fetch.pipe-to-shell`)
that is printed with the reason and written to the kit's event log through
kitlog.py; `/kit` reads that log. The command text is not logged. A block ends
with a `Next:` line that names the step to take (NEXT_STEP).

shellwords.py and shellrun.py read shell syntax and nested commands,
gitconfigguard.py checks git settings and aliases, waitloop.py waiting loops.

The git group checks hook and configuration changes, protected pushes,
hookless commits and staging against the never-stage list, and asks before
a force push (git.force-push). The git hooks also call pre_commit() for
commits and clean merges made outside Claude.
The other groups check container mounts and privileges, downloads run as
code, destructive SQL and polling loops (warning only).
The gh group refuses gh api writes to refs, rulesets or branch protection
(ghguard.py) and a pull request merged other than through ship.py merge
(mergeguard.py).
A waiting loop is a `while`/`until` loop that sleeps, spins idle on a command
or breaks out of `while true`/`until false`, or a `for` loop that sleeps and
breaks. Leaving by `exit` or `return` counts as breaking.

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
if __name__ == "__main__" and not sys.argv[1:]:
    # This runs for every Bash command: most need no parse at all.
    import io

    # Inline, not in mergeguard: hooks run without bytecode caches, and
    # compiling that module would cost every command its time.
    _input = sys.stdin.buffer.read()
    with contextlib.suppress(ValueError, TypeError, KeyError, RecursionError):
        _cmd = json.loads(_input.decode("utf-8"))["tool_input"]["command"]
        if not (
            not isinstance(_cmd, str)
            or re.search(r"[$`\\*?\[{|<\0]", _cmd)
            or re.search(
                r"(?i)gh|merge|graphql|enqueue|curl|wget|git|docker|podman|sql|maria"
                r"|allow_|\b(while|until|for|select|alias)\b",
                re.sub(r"['\"]", "", _cmd),
            )
        ):
            sys.exit(0)
    sys.stdin = io.TextIOWrapper(io.BytesIO(_input), encoding="utf-8")
import fnmatch  # noqa: E402
import importlib  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
LOAD_ERROR = helper = ""  # the file that did not load
try:
    for helper in ("shellwords", "shellrun", "gitconfigguard"):
        importlib.import_module(helper)
    from gitconfigguard import (
        GIT_FALSE,
        PUSH_SETTING,
        check_alias,
        check_alias_def,
        check_push,
        check_value,
        read_config,
        read_setting,
        run_by_git,
        runtime_arg,
        split_git,
    )
    from shellrun import (
        CONFIG_COMMAND,
        GIT_RUNS,
        IndexPaths,
        add_words,
        aliases_set,
        as_word,
        command_context,
        config_call,
        directories,
        dynamic_setter,
        fed_code,
        functions,
        git_fields,
        inner_command,
        keyword_mode,
        names_changed,
        repository_settings,
        runs,
        shell_values,
        shown,
        via_xargs,
        with_args,
        written,
    )
    from shellwords import (
        ADD_SAFE,
        ASSIGN,
        COMMIT_LONG,
        COMMIT_VALUE,
        COMMIT_WITH_ARG,
        GIT_COMMON,
        INTERP,
        RUNTIME_VALUES,
        SETTERS,
        SHELLS,
        SU,
        Command,
        Expands,
        Filled,
        Glob,
        ParseError,
        bulk_spec,
        expand,
        globbed_option,
        name_of,
        pick,
        pipelines,
        reads_stdin_code,
        runtime,
        skips_hooks,
        strip_wrappers,
        var_name,
    )
except Exception as exc:
    # A half-written file loads, but lacks the names another one asks it for.
    named = exc.name if isinstance(exc, ImportError) else ""
    LOAD_ERROR = f"{named or helper}.py"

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
# The step of each ParseError that shellrun.py raises for something other than
# the quoting. Its texts are here because that file is close to its size limit.
PARSE_STEP = {
    "the command nests too deeply to be checked": "split it into separate commands.",
    "a git argument list known only at run time cannot be checked": "write the "
    'arguments out, or pass one quoted value such as "$1" to an option such as -m.',
    "a clone setting known only at run time cannot be checked": "write the "
    "setting out literally.",
    "too many loop values to check": "run the command once per value, written out.",
    "could not identify the here-document delimiter": "end the here-document "
    "with a plain word such as EOF.",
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
    parts = path.rstrip("/").split("/")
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
            if dir_only and k == len(parts) and not path.endswith("/"):
                break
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

# The installed list: <kit>/config/never-stage.txt
HOOK_LIST = os.path.join(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
    "config",
    "never-stage.txt",
)
REFUSED = 3


def staged_paths() -> list[str]:
    """Paths the commit adds or changes. GIT_INDEX_FILE names the index it is
    made from, also for `commit -a` and `commit <paths>`."""
    p = subprocess.run(
        ["git", "diff", "--cached", "--raw", "-z", "--no-renames"]
        + ["--diff-filter=d", "--ignore-submodules=none"],
        capture_output=True,
        timeout=60,
        check=True,
    )
    fields = iter(p.stdout.split(b"\0"))
    return [
        os.fsdecode(next(fields)) + ("/" if meta.split()[1] == b"160000" else "")
        for meta in fields
        if meta
    ]


def pre_commit(hook: str = "pre-commit") -> int:
    """Exit 3 refuses the commit or merge, 0 allows it, others only warn."""
    with contextlib.suppress(AttributeError):  # None: no stream
        sys.stderr.reconfigure(errors="backslashreplace")
    merge = hook == "pre-merge-commit"
    try:
        patterns = load_patterns(HOOK_LIST)
        fold = ignores_case(os.getcwd())
        hits = [
            (p.rstrip("/"), pat)
            for p in staged_paths()
            if (pat := never_stage(p, patterns, fold))
        ]
    except Block as exc:
        say(f"{hook}: {str(exc).removesuffix(DENY)}")
        return 2
    except Exception as exc:
        say(f"{hook}: never-stage check failed ({type(exc).__name__})")
        return 2
    if not hits:
        return 0
    failed = ""
    try:
        import mergecheck

        hits = mergecheck.beyond_base(hits, hook)
    except Exception as exc:
        failed = str(exc) or type(exc).__name__
        reason = f"never-stage: cannot compare with the base branches: {failed}"
        record("error", "pre-commit.never-stage-base-failed", reason, hook=hook)
    if not hits:
        return 0
    done = "merge not recorded, it brings in" if merge else "commit refused, staged"
    say(f"{hook}: {done} path(s) on the never-stage list ({HOOK_LIST}):")
    for path, pat in hits:
        say(f"  {shown(path)} (pattern '{pat}')")
    if failed:
        say(
            f"{hook}: cannot tell whether these paths come from a base branch "
            f"({shown(failed)}); run /kit"
        )
    paths = [path for path, _ in hits]
    top = ":/" if os.environ.get("GIT_PREFIX") and not merge else ""
    what = " ".join(as_word(top + p) for p in paths) if len(paths) <= 3 else "<path>..."
    left = "the merge is left unfinished" if merge else "the files stay on disk"
    say(
        f"These must not be committed; {left}. Tracked on purpose? "
        "Put !/<path> last in that list; it counts for every repository on this "
        "machine. [pre-commit.never-stage]"
    )
    step = (
        f"git merge --abort, take {what} out of the branch you merge, then merge again."
        if merge
        else f"git reset -q -- {what}, then commit without -a or "
        f"{'that path' if len(paths) == 1 else 'those paths'}."
    )
    say(f"Next: {step}")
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
        return -1, ""


def ignores_case(cwd: str) -> bool:
    """Whether git in `cwd` takes paths that differ only in case as one."""
    return run_git(cwd, "config", "--bool", "core.ignorecase")[1].strip() == "true"


@contextlib.contextmanager
def deeper(ctx: dict, alias: bool = True) -> Iterator[None]:
    """Limit recursion through aliases, config values and nested shells."""
    if ctx["depth"] >= 4:
        if alias:
            raise Block(
                "a git alias or config value calls itself too deeply to be checked",
                "git.config-indirect",
            )
        raise Block(
            "the command nests shells too deeply to be checked",
            "parse.unparsable",
            step="run the inner command directly.",
        )
    ctx["depth"] += 1
    try:
        yield
    finally:
        ctx["depth"] -= 1


def check_setting(
    how: str, setting: str, cwd: str, ctx: dict, defs: dict[str, str]
) -> None:
    if re.match(r"(?i)\s*core\.hookspath\b", setting):
        raise Block(
            "git -c core.hooksPath=... bypasses the git hooks", "git.hookspath-option"
        )
    key, value = read_setting(how, setting, ctx["vars"], Block)
    if key == "core.ignorecase":
        off = ("", *GIT_FALSE)
        ctx["ignorecase"] = "=" not in setting or value.lower() not in off
    if PUSH_SETTING.fullmatch(key):
        ctx.setdefault("push_settings", []).append((key, value))
        return
    if key.startswith("alias."):
        defs[key[6:]] = value
    check_config_value(key, value, cwd, ctx)


def check_config_value(key: str, value: str, cwd: str, ctx: dict) -> None:
    """Check a value that git runs: an alias, or a command such as core.editor."""
    if key.startswith("alias."):
        # A forced push asks on use. A protected push is refused even here.
        with contextlib.suppress(Ask):
            check_alias_def(
                value, cwd, ctx, deeper, check_setting, read_commit, check_git, Block
            )
    elif CONFIG_COMMAND.fullmatch(key):
        check_value(value, cwd, ctx, deeper, walk)


def check_git(
    argv: list[str], cwd: str, ctx: dict, defs: dict[str, str] | None = None
) -> None:
    ctx = dict(ctx, push_settings=list(ctx.get("push_settings", ())))
    defs = dict(ctx["defs"]) if defs is None else defs
    sub, args, gcwd = split_git(argv, cwd, ctx, defs, check_setting)
    calls = git_fields(args, ctx, cwd, sub)
    held = None  # a refusal of a later loop value wins over a question
    for fields in calls:
        try:
            check_args(argv, sub, fields, gcwd, ctx, defs)
        except Ask as exc:
            held = held or exc
    if held:
        raise held


def check_args(
    argv: list[str], sub: str, args: list[str], gcwd: str, ctx: dict, defs: dict
) -> None:
    if skips_hooks(args, sub):
        raise Block(f"git {sub} --no-verify skips the git hooks", "git.no-verify")
    if runtime(sub) >= 0 or "$" in sub or "`" in sub or isinstance(sub, Glob):
        raise Block(
            "a git subcommand built at run time cannot be checked",
            "parse.unparsable",
            step="name the git subcommand literally.",
        )
    if globbed_option(argv, sub, args):
        raise Block(
            "a git option or refspec with *, ? or [ cannot be checked",
            "parse.unparsable",
            step="write it without *, ? or [, or quote it.",
        )
    arg = runtime_arg(sub, args) if sub in RUNTIME_VALUES else None
    if arg is not None:
        if isinstance(arg, Filled):  # name what the written words break first
            known = [a for a in args if not isinstance(a, Filled)]
            with contextlib.suppress(Ask):  # the refusal below wins
                check_subcommand(sub, known, gcwd, ctx, defs)
        raise Block(
            f"a git {sub} argument known only at run time cannot be checked",
            "parse.unparsable",
            step="write the argument out literally.",
        )
    check_subcommand(sub, args, gcwd, ctx, defs)


def check_subcommand(
    sub: str, args: list[str], gcwd: str, ctx: dict, defs: dict[str, str]
) -> None:
    for text in run_by_git(sub, args):
        with deeper(ctx, alias=False):
            walk(pipelines(text), gcwd, ctx, text)
    if sub == "config":
        check_git_config(args, gcwd, ctx)
    elif sub in ("clone", "init", "init-db"):
        for setting in repository_settings(sub, args):
            if setting is None:
                raise Block(
                    "a repository template can install hooks or config",
                    "git.config-indirect",
                    step="run it without --template (and without init.templateDir).",
                )
            check_setting("-c", setting, gcwd, ctx, defs)
    elif sub == "remote":
        action = next((a for a in args if not a.startswith("-")), "")
        if action in ("add", "set-url", "rename", "rm", "remove"):
            raise Block(f"git remote {action} is not allowed", "git.remote-change")
    elif sub == "push":
        check_push(args, gcwd, ctx, run_git, PROTECTED_BRANCHES, Block, Ask)
    elif sub in ("send-pack", "http-push"):
        raise Block(f"git {sub} skips the pre-push hook", "git.push-remote")
    elif sub in ("add", "stage"):
        check_add(args, gcwd, ctx)
    elif sub == "commit":
        check_commit(args, gcwd, ctx)
    elif sub == "update-index":
        check_update_index(args, gcwd, ctx)
    elif sub in ("commit-tree", "fast-import"):
        raise Block(
            f"git {sub} makes commits without running the git hooks",
            "git.hookless-commit",
        )
    elif sub and sub not in GIT_COMMON | {"difftool", "filter-branch"}:
        check_alias(sub, args, gcwd, ctx, defs, run_git, deeper, walk, check_git)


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
            path = rel
    return path + "/" if os.path.isdir(absp) and not os.path.islink(absp) else path


def check_paths(paths: list[str], ctx: dict, how: str, cwd: str) -> None:
    if not paths:
        return
    if "patterns" not in ctx:
        ctx["patterns"] = load_patterns()
    folds = ctx.setdefault("fold", {})
    if cwd not in folds:
        folds[cwd] = ignores_case(cwd)
    for p in paths:
        hit = never_stage(p, ctx["patterns"], ctx.get("ignorecase", folds[cwd]))
        if hit:
            if re.search(r"[a-zA-Z][\w+.-]*:/", p):
                p = "<URL>"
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


def check_add(args: list[str], cwd: str, ctx: dict) -> None:
    flags, specs = add_words(args)
    for s in specs:
        if runtime(s) >= 0 or "$" in s or "`" in s:
            raise Block(
                f"git add path '{s}' is known only at run time",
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
    found = IndexPaths(args)
    if found.stdin:
        raise Block(
            f"git update-index --{found.stdin} reads the paths from stdin, "
            "so they can't be checked",
            "git.pathspec-file",
        )
    if found.unknown():
        raise Block(
            f"git update-index path '{found.unknown()}' uses shell expansion",
            "git.add-expansion",
        )
    check_paths(
        [repo_rel(cwd, p) for p in found.paths] + [p for p in found.named if p],
        ctx,
        "staging",
        cwd,
    )


def check_git_config(args: list[str], cwd: str, ctx: dict) -> None:
    global_write, setting = read_config(
        args, PROTECTED_BRANCHES, Block, cwd, ctx, run_git
    )
    if global_write:
        raise Block(
            "writes to the global or system git config are not allowed",
            "git.config-global",
        )
    if setting:
        key, value = setting
        if key.startswith("alias."):  # for a later use
            ctx["defs"][key[6:].removesuffix(".command")] = value
        check_config_value(key, value, cwd, ctx)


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
            f"docker mount source '{src}' has an unresolved variable",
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


# A merge needs one of these words, or text the shell fills in at run time.
MERGE_TEXT = re.compile(r"(?i)gh|merge|graphql|enqueue")


def name_checked(ctx: dict, argv: list[str]) -> bool:
    """Under all groups allow a runtime name when the line shows it."""
    if ctx["groups"] != ALL_GROUPS - {"wait"}:
        return True
    from mergeguard import name_shown

    return not name_shown(argv[0], ctx["raw"], ctx["vars"])


FETCHERS = {"curl", "wget"}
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


def check_shell_env(
    words: list[str], cmd: Command, cwd: str, ctx: dict, gitrun: bool, keyword: bool
) -> bool:
    """Check overrides and git config variables. Return the new set -k state."""
    argv = cmd.argv
    name = name_of(argv)
    extra = [w for w in argv[1:] if ASSIGN.match(w)] if keyword else []
    assigned = cmd.prefix + extra
    if name in SETTERS:
        assigned += [w for w in argv[1:] if ASSIGN.match(w)]
    shell_values(cmd, assigned, cwd, ctx)
    for w in assigned:
        value = w.partition("=")[2]
        if name != "read" or var_name(w) != "IFS":
            ctx["vars"][var_name(w)] = Expands(value) if runtime(w) >= 0 else value
        if GIT_RUNS.fullmatch(var_name(w)):
            check_git_runs(value, cwd, ctx, gitrun)
    named = [var_name(w) for w in cmd.prefix + extra]
    setters = names_changed(words, cmd, ctx)
    aliases = aliases_set(assigned, ctx["aliases"])
    if any(not alias or re.search(r"[$`]", alias) for alias, _ in aliases) or (
        "BASH_ALIASES" in setters and name not in ("declare", "typeset", "unset")
    ):
        raise Block(
            "a shell alias set this way cannot be checked",
            "parse.unparsable",
            step="run the command itself instead of an alias.",
        )
    for alias, text in aliases:
        check_shell_alias(alias, text, cwd, ctx)
    isgit = not argv or runs(argv, {"git"}, cwd)
    hit = next(
        (n for n in named + setters + cmd.unset if OVERRIDE_NAME.fullmatch(n)), ""
    )
    step = ""
    if gitrun and (not hit or not isgit):
        texts = written(words, argv if isgit else None)
        if name in ("grep", "rg", "egrep", "fgrep"):
            texts = [w for w in texts if not OVERRIDE_NAME.fullmatch(w)]
        found = (m.group() for w in texts if (m := OVERRIDE_NAME.search(w)))
        hit, step = hit or next(found, ""), OWN_STEP
    if hit:
        raise Block(
            f"{hit} is a human-only override", "git.override-variable", step=step
        )
    built = argv[:1] and "=" in argv[0] and re.search(r"[$`]", var_name(argv[0]))
    if built or dynamic_setter(setters, gitrun, ctx):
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
    keyword = keyword_mode(argv, keyword)
    why = ""
    config = [n for n in named if CONFIG_NAME.fullmatch(n)]
    changed = [n for n in setters if CONFIG_NAME.fullmatch(n)]
    if config and ((isgit and gitrun) or (argv and config_call(argv, ctx, cwd))):
        why = f"{config[0]} is set for git"
    elif not gitrun:
        return keyword
    elif isgit and (cmd.cleared or any(CONFIG_NAME.fullmatch(n) for n in cmd.unset)):
        why = "HOME is cleared or unset for git"
    elif (
        argv
        and isgit
        and (set(cmd.wrappers) & {"sudo", "doas", "pkexec"} or name in SU)
    ):
        why = "git runs as another user"
    elif changed:
        why = f"{changed[0]} is changed in a command that runs git"
    if why:
        raise Block(
            f"{why}: git then reads another config, without the git hooks",
            "git.config-environment",
        )
    return keyword


def check_git_runs(value: str, cwd: str, ctx: dict, gitrun: bool) -> None:
    """The value of a variable such as GIT_EDITOR, which git runs, is checked
    as core.editor is. On a line without git, one it cannot read is left."""
    unread = "unread" in ctx["found"]
    try:
        check_value(value, cwd, ctx, deeper, walk)
    except (Block, ParseError) as exc:
        if gitrun or getattr(exc, "rule", "parse.unparsable") != "parse.unparsable":
            raise
    if not gitrun and not unread:
        ctx["found"].pop("unread", None)


def check_shell_alias(alias: str, text: str, cwd: str, ctx: dict) -> None:
    """alias name='text' or BASH_ALIASES[name]='text': the text is checked as
    the command it stands for, and again with the arguments of each use."""
    with deeper(ctx, alias=False):
        walk(pipelines(text), cwd, ctx, text, gitrun=True)
    ctx["aliases"][alias] = text


def walk(
    pipes: list[list[list[str]]], cwd: str, ctx: dict, raw: str, gitrun: bool = False
) -> None:
    """Check each command of `pipes`, and the commands inside them that a
    shell, eval or su runs. `gitrun`: an outer command runs git."""
    groups = ctx["groups"]
    gitrun = gitrun or any(
        runs(Command(expand(s, cwd)).argv, {"git"}, cwd) for p in pipes for s in p
    )
    # Text that only names a download, as in grep "bash <(curl x)", runs none.
    fetched = any(name_of(strip_wrappers(s)) in FETCHERS for p in pipes for s in p)
    if "(" in raw or "function" in raw:
        ctx.setdefault("functions", {}).update(functions(raw))
    keyword = False
    run_cwd = cwd
    stack = []
    text_check = groups & MERGES and (
        "<(" in raw or MERGE_TEXT.search(re.sub(r"['\"\\]", "", raw))
    )
    if text_check:
        from mergeguard import check_config_write, check_text

        check_text([seg for pipe in pipes for seg in pipe], Block)
    for pipe in pipes:
        if "fetch" in groups:
            check_fetch(pipe, raw if fetched and pipe is pipes[0] else "")
        if groups & MERGES:
            argvs = [strip_wrappers(s) for s in pipe]
            fed = [
                i
                for i, a in enumerate(argvs)
                if fed_code(a) and not via_xargs(pipe[i], a)
            ]
            if fed or "<(" in raw or any(INTERP.match(name_of(a)) for a in argvs):
                from mergeguard import check_fed

                try:
                    check_fed(argvs, fed, Block)
                except Block as exc:
                    if exc.rule != "parse.unparsable":
                        raise
                    # A refusal further on names the command, so it wins.
                    ctx["found"].setdefault("unread", exc)
        for seg in pipe:
            words = expand(seg, run_cwd)
            cmd = Command(words)
            argv = cmd.argv
            if text_check:
                check_config_write(seg, argv, run_cwd, Block)
            if argv and isinstance(argv[0], Glob) and name_checked(ctx, argv):
                raise Block(
                    "a command name with *, ? or [ cannot be checked",
                    "parse.unparsable",
                    step="write the command name out in full.",
                )
            name = name_of(argv)
            if "git" in groups:
                keyword = check_shell_env(words, cmd, run_cwd, ctx, gitrun, keyword)
                for word in argv[1:] if name == "alias" else []:
                    if runtime(word) >= 0:
                        raise ParseError(
                            "cannot check a run-time alias",
                            "write the alias literally.",
                        )
                    alias, eq, text = word.partition("=")
                    if eq and alias[:1] != "-":
                        check_shell_alias(alias, text, run_cwd, ctx)
                text = ctx["aliases"].pop(argv[0], None) if argv else None
                if text is not None:  # an alias does not stand for itself
                    with deeper(ctx, alias=False):
                        calls = with_args(text, argv, ctx["aliases"])
                        walk(calls, run_cwd, ctx, text, gitrun)
                    ctx["aliases"].setdefault(argv[0], text)
            if argv and runtime(argv[0]) >= 0 and name_checked(ctx, argv):
                raise Block(
                    "a command name known only at run time cannot be checked",
                    "parse.unparsable",
                    step="write the command name out in full.",
                )
            if name in ("cd", "pushd", "popd"):
                run_cwd = directories(argv, run_cwd, stack, ctx)
            elif name == "git" and "git" in groups:
                where, local = command_context(cmd, run_cwd, ctx)
                later(ctx, check_git, argv, where, local)
            elif name in ("docker", "podman") and "docker" in groups:
                later(ctx, check_docker, argv, run_cwd)
            elif name.lower() in ("gh", "gh.exe") and groups & MERGES:
                from mergeguard import check

                check(
                    "gh",
                    argv,
                    Block,
                    cmd.wrappers,
                    config_changed=bool(
                        {"GH_CONFIG_DIR", "XDG_CONFIG_HOME"} & set(ctx["vars"])
                    )
                    or any(
                        w.startswith(("GH_CONFIG_DIR=", "XDG_CONFIG_HOME="))
                        for w in cmd.prefix
                    ),
                    gh="gh" in groups,
                    cwd=run_cwd,
                )
            elif name in ("curl", "wget") and groups & MERGES:
                from mergeguard import check

                check(name, argv, Block, cmd.wrappers, cwd=run_cwd, values=ctx["vars"])
            inner = inner_command(argv)
            if inner is not None:
                with deeper(ctx, alias=False):
                    where, local = command_context(cmd, run_cwd, ctx, inner)
                    walk(pipelines(inner), where, local, inner, gitrun)
    if "sql" in groups:
        later(ctx, check_sql, pipes, raw)


def later(ctx: dict, check: Callable[..., None], *args: object) -> None:
    """Run a check; a question it raises waits until the whole command is
    checked, so a refusal further on still wins."""
    try:
        check(*args)
    except Ask as exc:
        ctx["found"].setdefault("ask", exc)


def guard(cmd: str, cwd: str, groups: set[str]) -> None:
    # The parser reads past a NUL, but a shell may not: refuse what can't be
    # checked as it would run.
    if "\0" in cmd:
        raise Block(
            "the command holds a NUL character, so it cannot be checked",
            "parse.unparsable",
            step="take the NUL character out and run the command again.",
        )
    ctx: dict = {
        "groups": groups,
        "vars": {},
        "depth": 0,
        "defs": {},
        "aliases": {},
        "raw": cmd,
        "found": {},  # shared with the copies made for a nested shell
    }
    try:
        ctx["lookups"] = {}
        walk(pipelines(cmd), cwd, ctx, cmd)
    except ParseError as exc:
        raise Block(
            str(exc), "parse.unparsable", step=exc.step or PARSE_STEP.get(str(exc), "")
        ) from None
    for kind in ("unread", "ask"):
        if kind in ctx["found"]:
            raise ctx["found"][kind]


ALL_GROUPS = {"git", "docker", "fetch", "sql", "gh", "wait"}
MERGES = {"gh", "fetch"}  # the groups that run mergeguard.py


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


def say(text: str) -> None:
    """Print to stderr. A stream that is closed or full must not change the
    exit code, also not when Python flushes it at the end."""
    try:
        if sys.stderr:
            print(text, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        sys.stderr = None


def polls(cmd: str) -> str:
    """waitloop.polls(): the keyword of a waiting loop; "" without waitloop.py."""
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
        hook = sys.argv[1]
        if not LOAD_ERROR:
            return pre_commit(hook)
        record("error", "internal.crash", f"cannot load {LOAD_ERROR}", hook=hook)
        say(f"{hook}: bash-guard cannot load {LOAD_ERROR} [internal.crash]")
        return 2
    utf8_io()
    groups = set(sys.argv[1:]) & ALL_GROUPS or ALL_GROUPS
    cmd = ""
    try:
        data = json.load(sys.stdin)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        record("error", "input.invalid", "invalid hook input")
        say(
            "BLOCKED: bash-guard got invalid hook input [input.invalid]\n"
            f"Next: {CHECK_STEP}"
        )
        return 2
    if LOAD_ERROR:
        reason = f"bash-guard cannot load {LOAD_ERROR}"
        record("error", "internal.crash", reason, data)
        say(f"BLOCKED: {reason} [internal.crash]\nNext: {CHECK_STEP}")
        return 2
    try:
        tool_input = data.get("tool_input")
        cmd = tool_input.get("command") if isinstance(tool_input, dict) else ""
        cmd = str(cmd or "")
        if groups - {"wait"}:
            guard(cmd, str(data.get("cwd") or os.getcwd()), groups - {"wait"})
    except Block as exc:
        record("block", exc.rule, str(exc), data)
        say(f"BLOCKED: {shown(str(exc))} [{exc.rule}]\nNext: {shown(exc.step)}")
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
    except (ImportError, SyntaxError) as exc:
        filename = (
            f"{exc.name}.py"
            if isinstance(exc, ImportError)
            else os.path.basename(exc.filename or "")
        )
        reason = f"bash-guard cannot load {filename}"
        record("error", "internal.crash", reason, data)
        say(f"BLOCKED: {reason} [internal.crash]\nNext: {CHECK_STEP}")
        return 2
    except Exception as exc:
        # A bug in the guard refuses the command; it does not crash.
        name = type(exc).__name__
        record("error", "internal.crash", f"bash-guard failed ({name})", data)
        say(
            f"BLOCKED: bash-guard failed ({name}); the command was not checked"
            f" [internal.crash]\nNext: {CHECK_STEP}"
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
