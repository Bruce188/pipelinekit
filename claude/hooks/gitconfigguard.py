"""Git configuration and aliases checked by bash-guard.py.

Read command-line settings, config writes and aliases with the same option
rules, including when a git alias supplies another command line.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

from shellrun import config_args, resolve_path, split_words
from shellwords import (
    CONFIG_READS,
    CONFIG_WRITES,
    UNCLOSED,
    ParseError,
    joined,
    pipelines,
    rejoin,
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
    """(subcommand, args, the directory git runs in) after git's global
    options. Each -c or --config-env setting is checked on the way; an alias
    one sets goes into `defs`."""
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


# Settings that can make a plain `git push` force, mirror or push every
# branch, main too, when given one of the values push_setting_is_risky names.
PUSH_ALL_KEY = re.compile(r"(?i)remote\..+\.(push|mirror)|push\.default")
GIT_FALSE = {"false", "no", "off", "0"}


def push_setting_is_risky(key: str, value: str, protected: set[str]) -> bool:
    """Whether setting `key` to `value` lets a plain push force, mirror or
    reach main/master: push.default=matching, a true remote.<name>.mirror, or
    a remote.<name>.push refspec with +, a wildcard, a bare : or main/master
    as its target. A value known only at run time counts as risky."""
    if not PUSH_ALL_KEY.fullmatch(key):
        return False
    value = value.strip()
    if "$" in value or "`" in value:
        return True
    key = key.lower()
    if key == "push.default":
        return value.lower() == "matching"
    if key.endswith(".mirror"):
        return value.lower() not in GIT_FALSE
    if value.startswith("+") or "*" in value or value in ("", ":"):
        return True
    target = value.rpartition(":")[2]
    return target.removeprefix("refs/heads/") in protected


def check_push_settings(
    settings: list, cwd: str, protected: set[str], check_push: Callable, Block: type
) -> None:
    """The `-c` settings of a `git push`: refuse one that makes it force,
    mirror or reach main/master, or that sends it to another repository."""
    for key, value in settings:
        if key.endswith(".push") and value:
            check_push(["origin", "--", str(value)], cwd)
        if push_setting_is_risky(key, value, protected):
            raise Block(f"git -c {key} may push main/master too", "git.push-all")
        if not PUSH_ALL_KEY.fullmatch(key):
            raise Block("git config overrides the push destination", "git.push-remote")


def read_setting(
    how: str, setting: str, variables: dict, Block: type
) -> tuple[str, str]:
    """A `-c key=value` or `--config-env key=VAR` given to git."""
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
    key = key.strip().lower()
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
    """A config value git may run as a command (core.pager, core.editor,
    a credential.helper that starts with !, ...) is checked as one. A value
    the shell could not read is left."""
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
        words = None
    if words is not None:
        with deeper(ctx):
            sub, args, _ = split_git(["git", *words], cwd, ctx, {}, check_setting)
        if skips_hooks(args):
            raise Block(f"git {sub} --no-verify skips the git hooks", "git.no-verify")
        if sub == "commit":
            read_commit(args)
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
                raise ParseError("cannot locate the repository for a git alias")
            return
        value = out.removesuffix("\n")
    with deeper(ctx):
        if value.lstrip().startswith("!"):
            text = joined([value.lstrip()[1:], rejoin(args, quoted=True)])
            walk(pipelines(text), cwd, ctx, text)
            return
        try:
            words = split_words(value)
        except ParseError:
            return
        check_git(["git", *words, *args], cwd, ctx, defs)


def read_config(
    args: list[str], protected: set[str], Block: type
) -> tuple[bool, tuple[str, str] | None]:
    """Whether a write is global or system-wide, and any key/value to check."""
    mode, opts, positional = config_args(args)
    if opts & CONFIG_READS:
        return False, None
    if "edit" in opts:
        raise Block(
            "git config --edit opens the config in an editor, where any setting "
            "can change",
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
        )
    if not (mode or opts & CONFIG_WRITES or len(positional) >= 2):
        return False, None
    if any(p.lower() == "core.hookspath" for p in positional):
        raise Block(
            "changing core.hooksPath bypasses the git hooks",
            "git.config-hookspath",
        )
    unset = opts & {"unset", "unset-all", "remove-section"}
    if (
        len(positional) >= 2
        and not unset
        and push_setting_is_risky(positional[0], positional[1], protected)
    ):
        raise Block("this git config setting may push main/master too", "git.push-all")
    if len(positional) >= 2 and not unset and positional[0].lower()[:6] == "alias.":
        check_alias_options(positional[1], Block)
    if opts & {"global", "system"}:
        return True, None
    if len(positional) < 2 or unset:
        return False, None
    key, value = positional[0].lower(), positional[1]
    if key.startswith("alias.") and re.search(r"[$`]", key):
        raise Block(
            "a git alias named at run time cannot be checked",
            "parse.unparsable",
            step="write the name of the alias out literally.",
        )
    if key.startswith(("include.", "includeif.")):
        raise Block(
            "a git include, or an alias read from a variable, cannot be checked",
            "git.config-indirect",
        )
    return False, (key, value)
