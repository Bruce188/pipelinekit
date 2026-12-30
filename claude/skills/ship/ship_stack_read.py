"""Read the stack from GitHub and resolve its branches in the local repository."""

from __future__ import annotations

import importlib.util
import json
import os
import re

from ship_base import (
    DEPLOY_WORDS,
    MAINLINES,
    RELEASE_LINE,
    STAGE_HEADS,
    STAGE_PREFIXES,
    TOPIC_PREFIXES,
    WORK_BASES,
    WORK_PREFIXES,
    git_said,
    run,
)
from ship_behind import is_branch_name, plain, shown
from ship_judged import clean

HERE = os.path.dirname(os.path.abspath(__file__))
# The pre-push guard: it reads a remote URL the same way.
GUARD = os.path.normpath(os.path.join(HERE, "..", "..", "hooks", "pr_merge_guard.py"))
DEPTH = 50  # pull requests in one stack, at most
GH_TIMEOUT = 60
GIT_TIMEOUT = 300
FIELDS = "number,state,baseRefName,headRefName,isCrossRepository"


class Stop(Exception):
    """The run ends here; the text says why and what to do."""

    def __init__(self, text, code=1):
        super().__init__(text)
        self.text = text
        self.code = code


def name(branch):
    """A branch name as it may be printed in a sentence."""
    return branch if plain(branch) else shown(branch)


def commits(n):
    return f"{n} commit{'' if n == 1 else 's'}"


def why(err, rc):
    return clean(git_said(err, rc))


def git(*args, cwd, timeout=GIT_TIMEOUT):
    return run(["git", *args], cwd=cwd, timeout=timeout)


def sha(ref, cwd):
    """The commit `ref` names, "" when there is none; a failed read stops the run."""

    def read(what):
        return git("rev-parse", "--verify", "--quiet", what, cwd=cwd)

    rc, out, err = read(f"{ref}^{{commit}}")
    if rc == 0:
        return out
    # Exit 1 is git's answer for "no such ref", but also for a broken ref, which
    # it names in a warning, and, without a word, for one whose commit is gone.
    if rc == 1 and ref not in err:
        if not ref.startswith("refs/"):
            return ""
        rc, _, err = read(ref)
        if rc == 1 and ref not in err:
            return ""
        if rc == 0:
            err = "the commit it names is missing"
    raise Stop(f"git could not read {name(ref)}: {why(err, rc)}")


def holds(cwd, tip, commit):
    """`tip` has `commit` in its history (a commit holds itself)."""
    if not tip or not commit:
        return False
    rc, _, err = git("merge-base", "--is-ancestor", commit, tip, cwd=cwd)
    if rc not in (0, 1):
        raise Stop(f"git could not compare {tip[:8]} with {commit[:8]}: {why(err, rc)}")
    return rc == 0


def long_lived(branch, default):
    """The default branch, a release line or a shared working branch."""
    if branch == default:
        return True
    low = branch.lower()
    first = low.split("/", 1)[0]
    if "/" in low and first in TOPIC_PREFIXES:
        return False
    return bool(
        low in MAINLINES
        or low in STAGE_HEADS
        or low in WORK_BASES
        or ("/" in low and first in STAGE_PREFIXES | WORK_PREFIXES)
        or RELEASE_LINE.match(branch)
        or set(re.split(r"[/_.-]+", low)) & DEPLOY_WORDS
    )


def load_guard():
    try:
        spec = importlib.util.spec_from_file_location("pr_merge_guard", GUARD)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except (OSError, ImportError, AttributeError, SyntaxError) as err:
        raise Stop(
            f"the kit's hook helper {GUARD} could not be loaded "
            f"({type(err).__name__}): reinstall the kit",
            2,
        ) from None
    return mod


# ---------------------------------------------------------------- GitHub


class Repo:
    def __init__(self, cwd, remote):
        self.cwd = cwd
        self.remote = remote
        self.gh = ""  # host/owner/name for gh --repo
        self.default = ""
        self.bottom = ""
        self.own = {}  # head -> commits of its own, not on its remote branch
        self.guard = None  # pr_merge_guard, for the check before a push

    def tips(self, branch):
        """(local branch, remote-tracking branch) commits, "" where there is none."""
        return (
            sha(f"refs/heads/{branch}", self.cwd),
            sha(f"refs/remotes/{self.remote}/{branch}", self.cwd),
        )

    def tip(self, branch):
        """The commit merged in as `branch`: the remote one for the bottom."""
        local, tracking = self.tips(branch)
        if branch == self.bottom:
            return tracking
        return local or tracking

    def ref_name(self, branch):
        """What `git merge` would be given for `branch`."""
        local, _ = self.tips(branch)
        if branch == self.bottom or not local:
            return f"{self.remote}/{branch}"
        return branch

    def ahead(self, branch):
        """The local branch has commits its remote branch lacks."""
        local, tracking = self.tips(branch)
        return bool(local) and local != tracking


def gh_json(repo, args, what):
    rc, out, err = run(["gh", *args], cwd=repo.cwd, timeout=GH_TIMEOUT)
    if rc:
        raise Stop(f"gh could not read {what}: {why(err or out, rc)}", 2)
    try:
        return json.loads(out)
    except ValueError:
        raise Stop(
            f"gh gave an answer about {what} that could not be read", 2
        ) from None


def unreadable(what):
    return Stop(f"gh gave an answer about {what} that could not be read", 2)


def default_branch(repo):
    what = f"the default branch of {repo.gh}"
    data = gh_json(repo, ["repo", "view", repo.gh, "--json", "defaultBranchRef"], what)
    ref = data.get("defaultBranchRef") if isinstance(data, dict) else None
    found = ref.get("name") if isinstance(ref, dict) else None
    if not isinstance(found, str) or not is_branch_name(found):
        raise unreadable(what)
    return found


def normal(data):
    if not isinstance(data, dict) or not isinstance(data.get("number"), int):
        return None
    return {
        "number": data["number"],
        "state": str(data.get("state") or ""),
        "base": str(data.get("baseRefName") or ""),
        "head": str(data.get("headRefName") or ""),
        "cross": bool(data.get("isCrossRepository")),
    }


def find_pr(branch, repo):
    """The open pull request whose head is `branch`, or None when there is none."""
    what = f"the pull requests of {name(branch)}"
    data = gh_json(
        repo,
        ["pr", "list", "--repo", repo.gh, "--head", branch, "--state", "open"]
        + ["--json", FIELDS, "--limit", "1000"],
        what,
    )
    found = [normal(x) for x in data] if isinstance(data, list) else [None]
    if None in found:
        raise unreadable(what)
    if len(found) >= 1000:
        raise Stop(f"possibly incomplete list of {what}: cannot determine the stack")
    # A pull request from a fork may have a head of the same name; only the
    # repository's own pull requests shape the stack.
    found = [p for p in found if not p["cross"]]
    if len(found) > 1:
        listed = ", ".join(f"#{p['number']} into {name(p['base'])}" for p in found)
        raise Stop(
            f"{name(branch)} has {len(found)} open pull requests ({listed}), so the "
            "order of the stack is not clear: close the extra ones or update it by "
            "hand; nothing was changed"
        )
    return found[0] if found else None


def pr_by_number(number, repo):
    what = f"pull request #{number}"
    data = gh_json(
        repo, ["pr", "view", str(number), "--repo", repo.gh, "--json", FIELDS], what
    )
    found = normal(data)
    if not found:
        raise unreadable(what)
    return found


def read_stack(top, repo):
    """The open pull requests from `top` down to the bottom, returned bottom-up."""
    if long_lived(top, repo.default):
        kind = "the default branch" if top == repo.default else "a long-lived branch"
        raise Stop(
            f"{name(top)} is {kind}, not the top of a stack: check out the top "
            "branch of the stack or name it (update <branch>)"
        )
    pairs, seen, branch = [], {top}, top
    while not long_lived(branch, repo.default):
        found = find_pr(branch, repo)
        if found is None or found["state"] != "OPEN":
            break
        n, head, base = found["number"], found["head"], found["base"]
        if head != branch:
            raise Stop(
                f"gh gave pull request #{n} for {name(branch)}, but its head is "
                f"{name(head)}; nothing was changed"
            )
        if not is_branch_name(base):
            raise Stop(
                f"pull request #{n} has a base that is not a branch name: {shown(base)}"
            )
        if base in seen:
            raise Stop(
                f"pull request #{n} closes a loop: {name(base)} is already in the stack"
            )
        pairs.append(found)
        seen.add(base)
        branch = base
        if len(pairs) > DEPTH:
            raise Stop(
                f"more than {DEPTH} pull requests in one stack; nothing was changed"
            )
    if not pairs:
        raise Stop(f"{name(top)} has no open pull request: there is no stack to update")
    if branch != repo.default and long_lived(branch, repo.default):
        try:
            below = find_pr(branch, repo)
        except Stop:
            below = None
        if below:
            print(
                f"Note: stopped at {name(branch)}: it looks long-lived; its pull "
                f"request #{below['number']} into {name(below['base'])} and those "
                "below are left alone"
            )
    return pairs[::-1]


def github_of(repo, remote, guard):
    """host/owner/name of the remote, as the configured URL or its rewritten one."""
    gh_host = os.environ.get("GH_HOST", "")
    urls = []
    rc, out, _ = git("config", "--get", f"remote.{remote}.url", cwd=repo.cwd)
    if rc == 0:
        urls.append(out)
    rc, out, _ = git("remote", "get-url", remote, cwd=repo.cwd)
    if rc == 0:
        urls.append(out)
    for url in urls:
        found, _ = guard.resolve(url, gh_host)
        if found:
            return found
    raise Stop(
        f"the remote {name(remote)} is not a GitHub repository (github.com or "
        "$GH_HOST): the order of a stack comes from its pull requests",
        2,
    )
