"""Git configuration and aliases checked by bash-guard.py.

Reads command-line settings, config writes and aliases with the same option
rules, including when a git alias supplies another command line. shellrun.py
and shellwords.py, in the same directory, do the reading. Stdlib only.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from shellrun import config_args, resolve_path, split_words, with_args
from shellwords import (
    CONFIG_READS,
    CONFIG_WRITES,
    UNCLOSED,
    Glob,
    ParseError,
    pipelines,
    runtime,
    skips_hooks,
)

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
        if key in ("-c", "--config-env"):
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


def push_config(cwd: str, ctx: dict, run_git: Callable) -> dict[str, str] | None:
    """The settings of PUSH_CONFIG that hold for a git push in `cwd`, with the
    ones of its own command line; None when the repository is unknown."""
    opts = in_repository(ctx)
    rc, out = 128, ""
    if not re.search(r"[$`]", os.path.join(cwd, ctx.get("git_dir") or "")):
        rc, out = run_git(cwd, *opts, "config", "-z", "--get-regexp", PUSH_CONFIG)
    if rc > 1:
        return None
    found = dict(entry.partition("\n")[::2] for entry in out.split("\0") if entry)
    found.update(ctx.get("push_settings", ()))
    return found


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
    target = value.rpartition(":")[2]
    return (
        value in ("", ":")
        or value.startswith("+")
        or "*" in value
        or target.removeprefix("refs/heads/") in protected
    )


def check_push_write(key: str, value: str, protected: set[str], Block: type) -> None:
    """A write to a setting that decides where or what git push sends. The
    message leaves the key out: a url.<base>.insteadOf can hold a password."""
    if PUSH_URL.fullmatch(key):
        raise Block(
            "this git config setting changes the URL of a remote", "git.remote-change"
        )
    if push_setting_is_risky(key, value, protected):
        raise Block("this git config setting may push main/master too", "git.push-all")
    if key != "push.default" and not harmless(key, value):
        raise Block(
            "this git config setting changes the push destination", "git.push-remote"
        )


def check_push_settings(
    settings: list,
    cwd: str,
    ctx: dict,
    protected: set[str],
    check_push: Callable,
    Block: type,
) -> None:
    """The `-c` settings of a `git push` that change where or what it sends."""
    for key, value in settings:
        if key.endswith(".push"):
            check_push(["origin", "--", value], cwd, ctx)
    if any(
        k.endswith(".mirror") or (k == "push.default" and v == "matching")
        for k, v in settings
    ):
        raise Block("git config may push multiple branches", "git.push-all")
    if any(
        not harmless(k, v) and not (k == "push.default" and v in PUSH_ONE)
        for k, v in settings
    ):
        raise Block("git config overrides the push destination", "git.push-remote")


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
        return
    with deeper(ctx):
        sub, args, _ = split_git(["git", *words], cwd, ctx, {}, check_setting)
    if skips_hooks(args):
        raise Block(f"git {sub} --no-verify skips the git hooks", "git.no-verify")
    if sub == "commit":
        read_commit(args)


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


def read_config(
    args: list[str], protected: set[str], Block: type, cwd: str = "."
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
    if opts & {"global", "system"} or is_global_file(path, cwd):
        return True, None
    if "remove-section" in opts:
        if any(p.lower() == "core" for p in positional):
            raise Block(
                "removing the core section removes core.hooksPath",
                "git.config-hookspath",
            )
        return False, None
    unset = opts & {"unset", "unset-all"}
    key = positional[0].lower() if positional else ""
    value = positional[1] if len(positional) >= 2 and not unset else ""
    if PUSH_SETTING.fullmatch(key):
        check_push_write(key, value, protected, Block)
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
