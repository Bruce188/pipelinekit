"""Git configuration and aliases checked by bash-guard.py.

Reads command-line settings, config writes and aliases with the same option
rules, including when a git alias supplies another command line. shellrun.py
and shellwords.py, in the same directory, do the reading. Stdlib only.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from shellrun import CONFIG_COMMAND, resolve_path, split_words, with_args
from shellwords import (
    COMMIT_LONG,
    COMMIT_VALUE,
    COMMIT_WITH_ARG,
    DYN,
    MASK,
    PUSH_LONG,
    PUSH_VALUE,
    RUNTIME_VALUES,
    UNCLOSED,
    Glob,
    ParseError,
    joined,
    pick,
    pipelines,
    rejoin,
    runtime,
    skips_hooks,
)

# git config's subcommands (git 2.46 and later), and its long options in the
# order a prefix of one is read as.
CONFIG_MODES = [
    "get",
    "list",
    "set",
    "unset",
    "edit",
    "rename-section",
    "remove-section",
]
CONFIG_LONG = [
    "get",
    "get-all",
    "get-regexp",
    "get-urlmatch",
    "get-color",
    "get-colorbool",
    "list",
    "unset",
    "unset-all",
    "add",
    "replace-all",
    "rename-section",
    "remove-section",
    "edit",
    "global",
    "system",
    "local",
    "worktree",
    "file",
    "blob",
    "type",
    "default",
    "comment",
    "value",
    "url",
    "fixed-value",
    "bool",
    "int",
    "bool-or-int",
    "bool-or-str",
    "path",
    "expiry-date",
    "null",
    "name-only",
    "includes",
    "no-includes",
    "show-origin",
    "show-scope",
    "all",
]
CONFIG_READS = set(
    [
        "get",
        "get-all",
        "get-regexp",
        "get-urlmatch",
        "get-color",
        "get-colorbool",
        "list",
    ]
)
CONFIG_WRITES = {"unset", "unset-all", "add", "replace-all", "remove-section"}
CONFIG_VALUE = {"file", "blob", "type", "default", "comment", "value", "url"}
CONFIG_SHORT = {"e": "edit", "l": "list", "z": "null", "f": "file"}

GIT_GLOBAL_WITH_ARG = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
    "--attr-source",
    "--shallow-file",
}
GIT_QUERY = {
    "-v",
    "-h",
    "--version",
    "--help",
    "--html-path",
    "--man-path",
    "--info-path",
    "--exec-path",
}


def split_git(
    argv: list[str], cwd: str, ctx: dict, defs: dict[str, str], check_setting: Callable
) -> tuple[str, list[str], str]:
    """Check global settings and return the subcommand, arguments and cwd."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        key, eq, val = argv[i].partition("=")
        if argv[i] in GIT_QUERY or key == "--list-cmds":
            return "", [], cwd
        if key in GIT_GLOBAL_WITH_ARG and not eq:
            val = argv[i + 1] if i + 1 < len(argv) else ""
            i += 1
        # A literal shell push prefix invoked immediately. check_alias
        # walks the push with the caller's arguments, including refspecs.
        if (
            key == "-c"
            and (m := re.fullmatch(r"alias\.([\w-]+)=!git push origin", val))
            and runtime(val) < 0
            and argv[i + 1 : i + 2] == [m[1]]
        ):
            defs[m[1].lower()] = "!git push origin"
        elif key in ("-c", "--config-env"):
            check_setting(key, val, cwd, ctx, defs)
        elif key == "--git-dir":
            ctx["git_dir"] = resolve_path(val, ctx)
        elif key == "-C" and val:
            val = resolve_path(val, ctx)
            cwd = os.path.join(cwd, os.path.expanduser(val))
        i += 1
    sub = argv[i] if i < len(argv) else ""
    return sub, argv[i + 1 :], cwd


PUSH_SETTING = re.compile(
    r"remote\..+\.(?:push|url|pushurl|mirror)|url\..+\.(?:push)?insteadof|"
    r"branch\..+\.(?:push)?remote|remote\.pushdefault|push\.default"
)
PUSH_URL = re.compile(r"remote\..+\.(?:push)?url|url\..+")
PUSH_MANY = re.compile(r"remote\..+\.(?:push|mirror)|push\.default")
GIT_FALSE = {"false", "no", "off", "0"}
# What decides where a push without a remote or a refspec goes, and the names
# of the remotes.
PUSH_CONFIG = r"^(branch\..*\.(remote|pushremote|merge)|remote\..*|push\.default)$"
PUSH_ONE = {"nothing", "simple", "current", "upstream", "tracking"}  # one branch


def harmless(key: str, value: str) -> bool:
    """Whether this branch.<name>.remote keeps a plain push on origin, or with
    `.` in the repository itself. Without a value it is unset."""
    return key.startswith("branch.") and (
        key.endswith(".remote") and value in ("", "origin", ".")
    )


def in_repository(ctx: dict) -> list[str]:
    """The options that make git read the repository --git-dir or GIT_DIR
    names; [] for the one of the working directory."""
    return ["--git-dir=" + ctx["git_dir"]] if ctx.get("git_dir") else []


def push_config(
    cwd: str, ctx: dict, run_git: Callable
) -> tuple[dict[str, str], list[str]] | None:
    """The settings of PUSH_CONFIG that hold for a git push in `cwd`, with the
    ones of its own command line; None when the repository is unknown."""
    opts = in_repository(ctx)
    rc, out = 128, ""
    if not re.search(r"[$`]", os.path.join(cwd, ctx.get("git_dir") or "")):
        rc, out = run_git(cwd, *opts, "config", "-z", "--get-regexp", PUSH_CONFIG)
    if rc < 0:
        raise ParseError(
            "cannot read git push settings", "check git config and try again."
        )
    if rc not in (0, 1):
        return None
    entries = [entry.partition("\n")[::2] for entry in out.split("\0") if entry]
    found = dict(entries)
    found.update(ctx.get("push_settings", ()))
    return found, [v for k, v in entries if k == "remote.origin.push"]


def push_remote(branch: str, config: dict[str, str]) -> str:
    """The remote git picks for a push that names none."""
    for key in (
        f"branch.{branch}.pushremote",
        "remote.pushdefault",
        f"branch.{branch}.remote",
    ):
        if config.get(key):
            return config[key]
    names = {k[7:].rpartition(".")[0] for k in config if k.startswith("remote.")}
    names.discard("")  # remote.pushDefault
    return names.pop() if len(names) == 1 else "origin"


def push_target(spec: str, config: dict[str, str]) -> str:
    """The branch that `spec`, a refspec without a colon, reaches: with
    push.default upstream, a local branch goes to the one it tracks."""
    if config.get("push.default") not in ("upstream", "tracking"):
        return spec
    branch = spec.removeprefix("refs/").removeprefix("heads/")
    return config.get(f"branch.{branch}.merge") or spec


def push_setting_is_risky(key: str, value: str, protected: set[str]) -> bool:
    """Whether writing `value` to `key` can make a plain push force, mirror or
    reach a protected branch. A value known only at run time can."""
    if not PUSH_MANY.fullmatch(key):
        return False
    if runtime(value) >= 0 or re.search(r"[$`]", value):
        return True
    value = value.strip()
    if key == "push.default":
        return value.lower() == "matching"
    if key.endswith(".mirror"):
        return value.lower() not in GIT_FALSE
    target = value.rpartition(":")[2].removeprefix("refs/")
    return (
        value in ("", ":")
        or value.startswith("+")
        or "*" in value
        or target.removeprefix("heads/") in protected
    )


def check_push_risk(key: str, value: str, protected: set[str], Block: type) -> None:
    if push_setting_is_risky(key, value, protected):
        raise Block("this git config setting may push main/master too", "git.push-all")


def check_push_write(key: str, value: str, Block: type) -> None:
    """A write to a setting that decides where or what git push sends. The
    message leaves the key out: a url.<base>.insteadOf can hold a password."""
    if PUSH_URL.fullmatch(key):
        raise Block(
            "this git config setting changes the URL of a remote", "git.remote-change"
        )
    if (key.endswith(".push") and value) or (
        not PUSH_MANY.fullmatch(key) and not harmless(key, value)
    ):
        raise Block(
            "this git config setting changes the push destination", "git.push-remote"
        )


def check_push_settings(settings: list, more: tuple) -> Exception | None:
    """The `-c` settings of a `git push` that change where or what it sends.
    Returns the question a forced refspec raises, for check_push to ask once
    nothing else is refused."""
    Block, Ask = more[4:]
    held = None
    for key, value in settings:
        if key.endswith(".push"):
            try:
                check_push_args(["origin", "--", value], *more)
            except Ask as exc:
                held = held or exc
    # The + of a refspec is that question; the rest of it can still be refused.
    if any(
        push_setting_is_risky(
            k, v.lstrip("+") if k.endswith(".push") and runtime(v) < 0 else v, more[3]
        )
        for k, v in settings
    ):
        raise Block("git config may push multiple branches", "git.push-all")
    if any(
        v not in PUSH_ONE if k == "push.default" else not harmless(k, v)
        for k, v in settings
        if not k.endswith(".mirror") and not (k.endswith(".push") and v.startswith("+"))
    ):
        raise Block("git config overrides the push destination", "git.push-remote")
    return held


REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def check_push(
    args: list[str],
    cwd: str,
    ctx: dict,
    run_git: Callable,
    protected: set[str],
    Block: type,
    Ask: type,
) -> None:
    """A git push: its `-c` settings, its remote and each branch it reaches."""
    more = (cwd, ctx, run_git, protected, Block, Ask)
    held = check_push_settings(ctx.get("push_settings", []), more)
    check_push_args(args, *more)
    if held:
        raise held


def check_push_args(
    args: list[str],
    cwd: str,
    ctx: dict,
    run_git: Callable,
    protected: set[str],
    Block: type,
    Ask: type,
) -> None:
    positional: list[str] = []
    remote = None
    force = ""
    delete = False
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
            delete = delete or name == "delete"
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:]):
                force = "-f" if ch == "f" else force
                delete = delete or ch == "d"
                if ch == "o":  # the rest of the word, or the next one, is its value
                    i += j == len(a) - 2
                    break
        else:
            positional.append(a)
        i += 1
    if remote is None and positional:
        remote = positional.pop(0)
    head = (*in_repository(ctx), "symbolic-ref", "--short", "-q", "HEAD")
    rc, head_name = run_git(cwd, *head)
    if rc < 0:
        raise ParseError(
            "cannot read HEAD for git push", "check git status and try again."
        )
    branch = head_name.strip()
    config = push_config(cwd, ctx, run_git)
    if config is None and (remote is None or ctx.get("push_settings")):
        raise ParseError(
            "cannot tell where this git push goes: its repository is not known",
            "cd to a literal path first, or name both: git push origin <branch>.",
        )
    config, saved = config or ({}, [])
    step = ""
    if remote is None:
        remote = push_remote(branch, config)
        # `.` is this repository itself; what the push changes is checked below.
        remote = "origin" if remote == "." else remote
        step = "name the remote: git push origin <branch>."
        if remote != "origin" and not any(
            k.startswith("remote.origin.") for k in config
        ):
            step = "ask the user to configure origin before pushing."
    if remote != "origin":
        # A URL can carry a password: only the name of a remote is repeated.
        named = REMOTE_NAME.fullmatch(remote)
        where = f"remote '{remote}'" if named else "a URL or path"
        why = " (git takes it from its config when none is named)" if step else ""
        raise Block(
            f"push to {where}{why} is not allowed; only origin",
            "git.push-remote",
            step=step,
        )
    if "remote.origin.mirror" in config:
        check_push_risk(
            "remote.origin.mirror", config["remote.origin.mirror"], protected, Block
        )
    if not positional:
        for spec in saved:
            check_push_risk("remote.origin.push", spec, protected, Block)
        if not saved:
            check_push_risk(
                "push.default", config.get("push.default", ""), protected, Block
            )
    refspecs = positional or saved or ([branch] if branch else [])
    for spec in refspecs:
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        if ":" not in spec and not delete:
            dst = push_target(spec, config)
        dst = dst.lstrip("+")
        if "*" in dst or spec.lstrip("+") == ":":
            raise Block(
                "git push with a wildcard or : refspec may push main/master too",
                "git.push-all",
            )
        if dst in ("HEAD", "@"):
            dst = branch
        if dst.startswith(("refs/heads/", "heads/")):
            dst = dst.split("heads/", 1)[1]
        if dst in protected and (delete or spec.lstrip("+")[:1] == ":"):
            raise Block(
                f"deleting {dst} on the remote is not allowed",
                "git.push-protected",
                step="ask the user to delete it, or name another branch.",
            )
        if dst in protected:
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


def read_commit(args: list[str], Block: type) -> tuple[bool, list[str]]:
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


def read_setting(
    how: str, setting: str, variables: dict, Block: type
) -> tuple[str, str]:
    """The key and value of a `-c key=value` or `--config-env key=VAR`."""
    key, _, value = (
        setting.rpartition("=")
        if how == "--config-env" and "=" in setting
        else setting.partition("=")
    )
    if "$" in key or "`" in key or 0 <= runtime(setting) <= len(key):
        raise Block(
            "a git config setting named at run time cannot be checked",
            "parse.unparsable",
            step="write the setting out literally.",
        )
    # The middle part, such as a branch name, is the only one with case.
    first, dot, rest = key.strip().partition(".")
    middle, last_dot, last = rest.rpartition(".")
    key = f"{first.lower()}{dot}{middle}{last_dot}{last.lower()}"
    by_name = how == "--config-env"
    if key.startswith("alias.") and runtime(setting) >= 0:
        raise ParseError(
            "a git alias built at run time cannot be checked",
            "write its command literally.",
        )
    if key.startswith(("include.", "includeif.")) or (
        by_name and key.startswith("alias.")
    ):
        raise Block(
            "a git include, or an alias read from a variable, cannot be checked",
            "git.config-indirect",
        )
    if by_name:
        value = variables.get(value, "$" + value)
    return key, value


def check_value(
    value: str, cwd: str, ctx: dict, deeper: Callable, walk: Callable
) -> None:
    """Check a command-valued setting such as core.editor or credential.helper."""
    value = value.lstrip()
    value = value[1:] if value.startswith("!") else value  # run in a shell
    try:
        pipes = pipelines(value)
    except ParseError as exc:
        if str(exc) == UNCLOSED:
            return
        raise
    with deeper(ctx):
        walk(pipes, cwd, ctx, value)


def check_alias_def(
    value: str,
    cwd: str,
    ctx: dict,
    deeper: Callable,
    check_setting: Callable,
    read_commit: Callable,
    check_git: Callable,
    Block: type,
) -> None:
    """A git alias being set: refuse one that runs a shell command or that
    skips the hooks."""
    if value.lstrip().startswith("!"):
        raise Block(
            "a git alias that runs a shell command cannot be checked",
            "git.config-indirect",
        )
    try:
        words = split_words(value)
    except ParseError:
        words = None
    if words is not None:
        with deeper(ctx):
            sub, args, _ = split_git(["git", *words], cwd, ctx, {}, check_setting)
        if skips_hooks(args, sub):
            raise Block(f"git {sub} --no-verify skips the git hooks", "git.no-verify")
        if sub == "commit":
            read_commit(args)
        if sub == "push" and args:
            with deeper(ctx):
                check_git(["git", *words], cwd, ctx)
    if re.search(r"(?i)core\.hookspath", value):
        raise Block(
            "a git alias that sets core.hooksPath bypasses the git hooks",
            "git.config-hookspath",
        )


def check_alias_options(value: str, Block: type) -> None:
    """Refuse an alias being written that sets core.hooksPath in one of git's
    own options, or takes git's programs from another directory."""
    try:
        words = split_words(value)
    except ParseError:
        return
    i = 0
    while i < len(words) and words[i].startswith("-"):
        key, eq, setting = words[i].partition("=")
        if words[i][:2] == "-c" and len(words[i]) > 2:
            setting = words[i][2:]
        elif key in GIT_GLOBAL_WITH_ARG and not eq:
            i += 1
            setting = words[i] if i < len(words) else ""
        if key == "--exec-path" or re.search(r"(?i)core\.hookspath", setting):
            raise Block(
                "a git alias that hides core.hooksPath or --exec-path in an "
                "option bypasses the git hooks",
                "git.config-indirect",
            )
        i += 1


def check_alias(
    sub: str,
    args: list[str],
    cwd: str,
    ctx: dict,
    defs: dict[str, str],
    run_git: Callable,
    deeper: Callable,
    walk: Callable,
    check_git: Callable,
) -> None:
    """A subcommand git does not have may be an alias: check what it runs."""
    cache = ctx["lookups"]
    if "commands" not in cache:
        cache["commands"] = set(
            run_git(".", "--list-cmds=builtins,main,others")[1].split()
        )
    if sub in cache["commands"]:
        return
    value = defs.get(sub.lower())
    if value is None:
        directory = ctx.get("git_dir")
        opts = ["--git-dir=" + directory] if directory else []
        unknown = bool(re.search(r"[$`]", os.path.join(cwd, directory or "")))
        if unknown:
            cwd, opts = ".", ["config", "--global"]
        else:
            opts.append("config")
        lookup = (cwd, *opts, "--get", f"alias.{sub}")
        if lookup not in cache:
            cache[lookup] = run_git(*lookup)
        rc, out = cache[lookup]
        if rc:
            if unknown or rc != 1:
                raise ParseError(
                    "cannot locate the repository for a git alias",
                    "name the git command itself instead of the alias, or cd to a "
                    "literal path first.",
                )
            return
        value = out.removesuffix("\n")
    with deeper(ctx):
        if value.lstrip().startswith("!"):
            text = value.lstrip()[1:]
            walk(with_args(text, [sub, *args], {}), cwd, ctx, text)
            return
        try:
            words = split_words(value)
        except ParseError:
            return
        check_git(["git", *words, *args], cwd, ctx, defs)


def is_global_file(path: str, cwd: str) -> bool:
    """Whether the file that `git config --file` names is the global or system
    config, by any path to it. One known only at run time may be."""
    if runtime(path) >= 0 or isinstance(path, Glob) or re.search(r"[$`]", path):
        return True
    if not path:
        return False
    home = os.path.expanduser("~")
    cwd = re.sub(r".*\$(?:HOME\b|\{HOME\})", lambda _: home, cwd)
    path = os.path.join(cwd, os.path.expanduser(path))
    if re.search(r"[$`]", path):  # the directory is known only at run time
        return re.search(r"(?i)/(?:\.?gitconfig|git/config)$", path) is not None
    names = [os.path.join(home, ".gitconfig"), "/etc/gitconfig"]
    for base in (os.path.join(home, ".config"), os.environ.get("XDG_CONFIG_HOME")):
        names += [os.path.join(base, "git", "config")] if base else []
    # Without case: macOS takes ~/.GitConfig as the same file.
    known = {os.path.realpath(name).casefold() for name in names}
    return os.path.realpath(path).casefold() in known


def rebase_execs(args: list[str]) -> list[str]:
    """The commands git rebase -x/--exec runs."""
    out: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if a.startswith("--"):
            key, eq, val = a[2:].partition("=")
            is_exec = len(key) > 1 and "exec".startswith(key)
            if not eq and (is_exec or key in ("onto", "strategy", "strategy-option")):
                val, i = (args[i] if i < len(args) else ""), i + 1
            if is_exec:
                out.append(val)
        elif a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:], 2):
                if ch == "S":  # -S[keyid]: the rest is its key id
                    break
                if ch in "sXCx":
                    val = a[k:]
                    if not val:
                        val, i = (args[i] if i < len(args) else ""), i + 1
                    if ch == "x":
                        out.append(val)
                    break
    return out


def difftool_commands(args: list[str]) -> list[str]:
    """The commands git difftool -x/--extcmd runs. An option difftool does not
    know is one of git diff, with the rest of its word."""
    out: list[str] = []
    i = 0
    while i < len(args) and args[i] != "--":
        a = args[i]
        i += 1
        key, eq, val = a.partition("=")
        if a[:2] == "--":
            kind = next((k for k in ("extcmd", "tool") if k.startswith(key[2:])), "")
            takes = bool(kind) and not eq
        else:
            m = re.match(r"-[dgy]*([xt])", a)
            kind = {"x": "extcmd", "t": "tool"}[m[1]] if m else ""
            val = a[m.end() :] if m else ""
            takes = bool(kind) and not val
        if takes:
            val, i = (args[i] if i < len(args) else ""), i + 1
        if kind == "extcmd":
            out.append(val)
    return out


def run_by_git(sub: str, args: list[str]) -> list[str]:
    """The commands that git rebase --exec, git bisect run, git submodule
    foreach and git difftool --extcmd run."""
    if sub == "rebase":
        return rebase_execs(args)
    if sub == "difftool":
        return difftool_commands(args)
    if sub == "bisect":
        args = [a for k, a in enumerate(args) if (k, a) != (1, "--")]
        return [rejoin(args[1:])] if args[:1] == ["run"] else []
    if sub != "submodule":
        return option_commands(sub, args)
    words = [k for k, a in enumerate(args) if a[:1] != "-"]
    if not words or args[words[0]] != "foreach":
        return []
    args = args[words[0] + 1 :]
    while args and args[0][:1] == "-":
        args = args[1:]
    # The first word is shell text; the others are its arguments.
    return [joined([args[0], rejoin(args[1:])])] if args else []


def option_commands(sub: str, args: list[str]) -> list[str]:
    """Command-valued options. The grep pager takes only an attached value."""
    if sub == "grep":
        names, short = ["open-files-in-pager"], "O"
    elif sub == "filter-branch":
        names = [
            k + "-filter"
            for k in ["env", "tree", "index", "parent", "msg", "commit", "tag-name"]
        ] + ["setup"]
        short = ""
    elif sub in ("clone", "fetch", "ls-remote", "pull"):
        names, short = ["upload-pack"], "u"
    elif sub == "push":
        names, short = ["receive-pack", "exec"], ""
    else:
        return []
    out = []
    words = iter(args)
    for word in words:
        if word == "--":
            break
        if (sub == "push" and word in ("-o", "--push-option", "--repo")) or (
            sub == "grep" and word in ("-e", "-f", "--file")
        ):
            next(words, None)
            continue
        if word.startswith("--"):
            key, eq, value = word.partition("=")
            if len(key) < 4 or not pick(key, names):
                continue
            if not eq and sub != "grep":
                value = next(words, "")
        elif short and (m := re.match(r"-[vqnils46]*" + short, word)):
            value = word[m.end() :]
            if not value and sub != "grep":
                value = next(words, "")
        else:
            continue
        if value:
            out.append(value)
    return out


def runtime_arg(sub: str, args: list[str]) -> str | None:
    """The first run-time argument outside a safe option value, if any."""
    split = False
    for a in args:
        raw = getattr(a, "raw", "")
        if (
            DYN + "$" + MASK["("] in raw
            or DYN + "`" in raw
            or DYN + "$" + MASK["{"] + MASK[" "] in raw
        ):
            if sub == "pull" and a == "--jobs=$(nproc)":
                continue
            split = True
    required, optional, checked, flags = RUNTIME_VALUES[sub]
    required, optional, checked = required.split(), optional.split(), checked.split()
    values = required + optional + checked
    long = {n for n in values + flags.split() if len(n) > 1}
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        at = runtime(a)
        prefix = a if at < 0 else a[:at]
        if a == "--":
            if split:
                break
            return next((w for w in args[i:] if runtime(w) >= 0), None)
        name = ""
        attached = False
        if prefix.startswith("--"):
            key, eq, _ = prefix[2:].partition("=")
            attached = bool(eq)
            matches = [n for n in long if n.startswith(key)]
            if key in long or len(matches) == 1:
                name = key if key in long else matches[0]
        elif prefix.startswith("-"):
            for k, ch in enumerate(prefix[1:], 2):
                if ch in values:
                    name, attached = ch, k < len(a)
                    break
        if (
            name in checked
            and sub != "rebase"
            and (
                (attached and at >= 0)
                or (not attached and i < len(args) and runtime(args[i]) >= 0)
            )
        ):
            step = {
                "repo": "replace --repo with a literal origin and branch.",
                "pathspec-from-file": "omit --pathspec-from-file, list paths after --.",
            }.get(name, f"omit --{name} or write its command literally.")
            raise ParseError(f"cannot check --{name} at run time", step)
        if at >= 0:
            if not attached or name not in required + optional:
                return a
        elif not attached and name in required + checked and i < len(args):
            # A literal value may itself look like an option.
            if name in checked and runtime(args[i]) >= 0:
                return args[i]
            i += 1
    if split:
        raise ParseError(
            "an unquoted substitution can add git options",
            'quote the substitution, for example "$(command)".',
        )
    return None


def config_args(args: list[str]) -> tuple[str, set[str], list[str], str]:
    """The mode, options, operands and --file of git config."""
    mode = args[0] if args and args[0] in CONFIG_MODES else ""
    opts: set[str] = {mode} if mode else set()
    positional: list[str] = []
    path = ""
    i = 1 if mode else 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positional += args[i + 1 :]
            break
        if a.startswith("--"):
            key, eq, val = a.partition("=")
            name = pick(key, CONFIG_LONG) or key[2:]
            opts.add(name)
            if name in CONFIG_VALUE and not eq:
                i += 1
                val = args[i] if i < len(args) else ""
            if name == "file":  # a run-time value keeps its mark
                path = a if runtime(a) >= 0 else val
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:]):
                opts.add(CONFIG_SHORT.get(ch, ch))
                if ch == "f":
                    path = a if runtime(a) >= 0 else a[j + 2 :]
                    if j == len(a) - 2:
                        i += 1
                        path = args[i] if i < len(args) else ""
                    break
        else:  # git reads no option after the first other word
            positional += args[i:]
            break
        i += 1
    return mode, opts, positional, path


def read_config(
    args: list[str],
    protected: set[str],
    Block: type,
    cwd: str,
    ctx: dict,
    run_git: Callable,
) -> tuple[bool, tuple[str, str] | None]:
    """Whether a write is global or system-wide, and any key/value to check."""
    mode, opts, positional, path = config_args(args)
    if opts & CONFIG_READS:
        return False, None
    if "edit" in opts:
        raise Block(
            "git config --edit can change any setting",
            "git.config-indirect",
            step="use git config <key> <value> for the one setting instead of "
            "the editor.",
        )
    if "rename-section" in opts and not all(
        p.lower().startswith("branch.") for p in positional
    ):
        if (
            len(positional) == 2
            and not path
            and opts <= {"local", "rename-section"}
            and all(
                re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]*", p)
                and p.lower()
                not in {
                    "alias",
                    "core",
                    "include",
                    "includeif",
                    "pager",
                    "credential",
                    "sendemail",
                    "remote",
                    "branch",
                    "push",
                    "init",
                    "url",
                    "extensions",
                    "safe",
                }
                for p in positional
            )
        ):
            before, after = (p.lower() for p in positional)
            rc, keys = run_git(
                cwd,
                *in_repository(ctx),
                "config",
                "--local",
                "-z",
                "--name-only",
                "--get-regexp",
                rf"^{before}\.",
            )
            if rc not in (0, 1):
                raise ParseError(
                    "cannot read the local section to rename",
                    "check git config --local --list first.",
                )
            if all(
                not CONFIG_COMMAND.fullmatch(f"{section}.{key.partition('.')[2]}")
                for section in (before, after)
                for key in keys.split("\0")
                if key
            ):
                return False, None
        raise Block(
            "renaming this section can turn one setting into another",
            "git.config-indirect",
            step="set the one key you need with git config <key> <value>, or ask "
            "the user to rename the section.",
        )
    if not (mode or opts & CONFIG_WRITES or len(positional) >= 2):
        return False, None
    if any(p.lower() == "core.hookspath" for p in positional):
        raise Block(
            "changing core.hooksPath bypasses the git hooks",
            "git.config-hookspath",
        )
    unset = opts & {"unset", "unset-all"}
    key = positional[0].lower() if positional else ""
    if key.startswith("alias.") and len(positional) >= 2 and not unset:
        if runtime(positional[1]) >= 0 or isinstance(positional[1], Glob):
            raise ParseError(
                "a git alias built at run time cannot be checked",
                "write its command literally.",
            )
        check_alias_options(positional[1], Block)
    value = positional[1] if len(positional) >= 2 and not unset else ""
    if len(positional) >= 2 and not unset:
        check_push_risk(key, value, protected, Block)
    if opts & {"global", "system"} or is_global_file(path, cwd):
        return True, None
    if "remove-section" in opts:
        if any(p.lower() == "core" for p in positional):
            raise Block(
                "removing the core section removes core.hooksPath",
                "git.config-hookspath",
            )
        return False, None
    if PUSH_SETTING.fullmatch(key):
        check_push_write(key, value, Block)
    if len(positional) < 2 or unset:
        return False, None
    if key.startswith("alias.") and re.search(r"[$`]", key):
        raise Block(
            "a git alias named at run time cannot be checked",
            "parse.unparsable",
            step="write the name of the alias out literally.",
        )
    if key.startswith(("include.", "includeif.")):
        raise Block("a git include cannot be checked", "git.config-indirect")
    return False, (key, value)
