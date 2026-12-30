"""The cloud part of /kit: which parts of the kit are active in this cloud
session, and what holds the rules where one is not.

A setup script writes the kit to ~/.claude, and whether a session loads all of
it depends on the kind of session. So nothing is taken for granted: a part is
active when something in this session shows it, not active when the sign is
missing, and not known when this program cannot see it. Outside a cloud session
the part is left out. Nothing here is a `[fail]`.
"""

from __future__ import annotations

import json
import os
import shutil

from check_base import (
    PLAIN_BRANCH,
    PLAIN_NAME,
    SESSION,
    as_dict,
    as_list,
    git_value,
    plural,
    run,
    same_path,
)
from check_core import state_dir

SECTION = "parts"
HOOKS = "settings hooks"


def git_hooks_problem(c) -> str:
    """Check Git's effective path and the files recorded by the installer."""
    path = git_value("config", "--path", "--get", "core.hooksPath")
    if not same_path(path, c.path("git-hooks")):
        return "git uses another core.hooksPath or none here"
    files = (c.manifest or {}).get("files", {})
    hooks = [rel for rel in files if rel.startswith("git-hooks/")]
    if not hooks:
        return "the install manifest lists no git hooks"
    problems = []
    for rel in hooks:
        name = rel.removeprefix("git-hooks/")
        if not PLAIN_NAME.fullmatch(name):
            return "invalid git hook name in the install manifest"
        if not os.path.isfile(c.path(rel)):
            problems.append(f"{name} missing")
        elif not os.access(c.path(rel), os.X_OK):
            problems.append(f"{name} not executable")
    return ", ".join(problems)


def check_hooks(c, git_hooks: bool) -> None:
    """session-check.py leaves a file per session it started in."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    marker = os.path.join(state_dir(), "cloud-sessions", session)
    off = os.environ.get("PIPELINEKIT_SESSION_CHECK") == "0"
    held = (
        "the git hooks refuse a bad commit message, a file over the size "
        "limit and a push to main; for the rest"
        if git_hooks
        else "only"
    )
    if not SESSION.fullmatch(session) or off:
        why = "PIPELINEKIT_SESSION_CHECK=0" if off else "this session has no id"
        c.add(SECTION, "info", f"{HOOKS}: not known ({why})")
    elif not os.path.islink(marker) and os.path.isfile(marker):
        c.add(SECTION, "pass", f"{HOOKS}: active, the session-start hook ran")
    else:
        c.add(
            SECTION,
            "warn",
            f"{HOOKS}: not active, the session-start hook did not run in this "
            f"session. Instead: {held} CI and branch protection",
        )

    permissions = as_dict(as_dict(c.settings).get("permissions"))
    if c.settings is not None and not any(
        as_list(permissions.get(kind)) for kind in ("deny", "ask")
    ):
        c.add(
            SECTION,
            "warn",
            "permission rules: not active, no deny or ask rules in settings.json. "
            f"Instead: {held} CI and branch protection",
        )
    else:
        c.add(
            SECTION,
            "info",
            "permission rules: not known, the hook cannot confirm enforcement. "
            f"Instead: {held} CI and branch protection",
        )


def check_git_hooks(c, problem: str) -> None:
    if not problem:
        c.add(SECTION, "pass", "git hooks: active for every commit and push here")
    else:
        c.add(
            SECTION,
            "warn",
            f"git hooks: not active, {problem}. Instead: only CI and branch protection",
        )


def check_loaded(c, from_skill: bool) -> None:
    """What only the session itself can see; the skill tells it to look."""
    if from_skill:
        c.add(SECTION, "pass", "skills: active, this report comes from one")
    else:
        c.add(SECTION, "info", "skills: not known from here; active when /kit is there")
    c.add(
        SECTION,
        "info",
        "agents: not known from here; active when the session's list of agents has "
        "kit-judge. Instead: the judge loop with --agents fallback",
    )
    c.add(
        SECTION,
        "info",
        "CLAUDE.md: not known from here; active when the session was given "
        "~/.claude/CLAUDE.md. Instead: the project's own CLAUDE.md and the "
        "project instructions",
    )


def check_ci(c, top: str) -> None:
    try:
        files = os.listdir(os.path.join(top, ".github", "workflows"))
    except OSError:
        files = []
    count = sum(f.endswith((".yml", ".yaml")) for f in files)
    if count:
        c.add(SECTION, "pass", f"CI: {plural(count, 'workflow file')} in this checkout")
    else:
        c.add(SECTION, "warn", "CI: no workflow in this checkout, so it holds no rule")


def check_protection(c) -> None:
    ref = git_value("symbolic-ref", "-q", "refs/remotes/origin/HEAD")
    branch = ref.removeprefix("refs/remotes/origin/") or "main"
    if not PLAIN_BRANCH.fullmatch(branch):
        return
    state = None
    if shutil.which("gh"):
        path = f"repos/{{owner}}/{{repo}}/branches/{branch}"
        rc, out, _ = run(["gh", "api", path], timeout=10)
        try:
            data = json.loads(out) if rc == 0 else None
        except ValueError:
            data = None
        state = data.get("protected") if isinstance(data, dict) else None
    if state is True:
        c.add(SECTION, "pass", f"branch protection: GitHub protects {branch}")
    elif state is False:
        c.add(
            SECTION,
            "warn",
            f"branch protection: {branch} has none on GitHub, so it holds no rule",
        )
    else:
        c.add(SECTION, "info", "branch protection: not known, GitHub did not say")


def check_parts(c, from_skill: bool = False) -> None:
    if os.environ.get("CLAUDE_CODE_REMOTE", "").lower() != "true":
        return
    problem = git_hooks_problem(c)
    check_hooks(c, not problem)
    check_git_hooks(c, problem)
    check_loaded(c, from_skill)
    top = git_value("rev-parse", "--show-toplevel")
    if top and git_value("config", "--get", "remote.origin.url"):
        check_ci(c, top)
        if not c.quick:
            check_protection(c)
