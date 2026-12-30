#!/usr/bin/env python3
"""Stacks of pull requests.

Stacks in ship: a pull request of a judged stack merges bottom-up, once its
own items and those below it are cleared and nothing unjudged came on its
branch; after a merge, the pull requests based on the merged branch move to
the branch it merged into and are brought up to date by a merge.

The update command merges each base into the branch built on it:

  python3 ship_stack.py update [BRANCH] [--push] [--remote origin]

BRANCH (default: the current branch) is the top of the stack. The order comes
from GitHub, never from a list typed by hand: the base of each open pull
request, read with gh from the repository of --remote, down to the bottom. The
bottom is the first branch without an open pull request, or the default branch,
or another long-lived branch (develop, staging, release/1.x): the walk never
goes through those, so a release pull request is left alone. A branch with
several open pull requests is refused, since the order is then not clear;
pull requests from forks do not count.

Bottom-up, each pull request's base is merged into its head with `git merge`.
The bottom is merged from its remote-tracking branch, so commits that are only
in a local copy of it stay out. Before each merge the pull request is read
again, and a base that already holds its head is refused as the wrong
direction: pushed, it would make GitHub close the pull request as merged.

A branch checked out in a worktree is merged there, after checking that the
worktree still has it checked out, unchanged and clean; any other branch is
merged in a temporary detached worktree and its ref is then moved with
`git update-ref` from the commit it had. A branch behind or diverged from its
remote branch, or with a rebase or bisect going on in some worktree, is refused
before anything changes, after a fetch. The first conflict or failed step stops
the run: the merge is aborted, and the output names the branch, its base, what
is left and the command to run again after resolving it by hand. A branch that
already holds its base is left alone, so that command goes on where this one
stopped.

Only branches whose local commits beyond their remote branch are merges and
commits from their base are pushed: the ones this run or a stopped earlier run
updated. A branch with commits of its own is named and left, with the branches
above it. --push checks every branch it is about to push against the open pull
requests into it, the stack's next head included, and pushes nothing when one
would be closed as merged; then it pushes with a plain `git push`, never forced.
Without --push the push commands are printed. Names reach a printed command only
when they are plain (letters, digits and . _ / + @ -).

Exit code: 0 done, 1 stopped or refused, 2 could not run (not a repository, a
remote that is not on GitHub, gh missing or failing).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ship_rest  # noqa: E402
from ship_base import (  # noqa: E402
    DEPLOY_WORDS,
    MAINLINES,
    RELEASE_LINE,
    STAGE_HEADS,
    STAGE_PREFIXES,
    TOPIC_PREFIXES,
    WORK_BASES,
    WORK_PREFIXES,
    gh_name,
    gh_run,
    git_said,
    run,
    short,
)
from ship_behind import branch_name, is_branch_name, plain, shown  # noqa: E402
from ship_judged import (  # noqa: E402
    UNFINISHED,
    Unreadable,
    checked,
    clean,
    is_int,
    linked,
    stop_why,
    t3_left,
    tracked_loops,
    untrack_loops,
)

# The pre-push guard: it reads a remote URL the same way.
GUARD = os.path.normpath(os.path.join(HERE, "..", "..", "hooks", "pr_merge_guard.py"))
ZERO = "0" * 40
DEPTH = 50  # pull requests in one stack, at most
GH_TIMEOUT = 60
GIT_TIMEOUT = 300
FIELDS = "number,state,baseRefName,headRefName,isCrossRepository"
SCRIPT = os.path.abspath(__file__)


# ------------------------------------------------- the stack gate of a merge

NAME = "stack"
# The judge loop's own cap on its state (MAX_STATE in judge-loop/loop_text.py);
# a test holds the two equal.
MAX_STATE = 5 * 1000 * 1000
SHOWN = 5
# A loop that ended judged: the items it left are follow-up issues.
JUDGED = ("done", "budget", "accepted")
REPAIR = "repair it or move it away"  # of a damaged record


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def first_line(text, rc):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return (lines[-1] if lines else f"exit {rc}").rstrip(".")[:200]


def worktrees(repo):
    """The folders of every worktree of the repository, this one first."""
    out = [Path(repo.root)]
    rc, text, _ = repo.try_git("worktree", "list", "--porcelain")
    if rc:
        return out
    for line in text.splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree ") :])
            if path not in out:
                out.append(path)
    return out


def read_state(path):
    """(state, None) for a stack loop, (None, None) for a loop without a stack and
    (None, why) for a record that cannot be read."""
    try:
        if path.is_symlink() or not path.is_file():
            return None, "a link or not a file"
        if path.stat().st_size > MAX_STATE:
            return None, f"over the cap of {MAX_STATE} bytes"
        st = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return None, "unreadable"
    except (ValueError, RecursionError):
        return None, "not JSON"
    if not isinstance(st, dict):
        return None, "not a JSON object"
    stack = st.get("stack")
    if not stack:
        return None, None
    if not isinstance(stack, dict):
        return None, "its stack is not an object"
    prs = stack.get("prs")
    if not isinstance(prs, list) or not all(isinstance(e, dict) for e in prs):
        return None, "its stack has no list of pull requests"
    return st, None


def record_why(repo, root, path, st):
    """(why the record of a stack loop does not count, its repair); (None, None)
    when it counts. One that git tracks or that a link leads to may come from
    anyone, whatever its schema says."""
    if linked(root, path.parent.parent.name):
        return "reached through a link", "replace the link with a plain folder"
    rc, tracked, err = tracked_loops(repo, root)
    if rc:
        why = f"git could not say whether it is tracked: {git_said(err or tracked, rc)}"
        return why, f"fix git in {root.as_posix()}"
    if tracked:
        return (
            "files under docs/loops are tracked by git there",
            untrack_loops(root),
        )
    if not is_int(st.get("schema")):
        return "its schema is not a number", REPAIR
    if st["schema"] == 1:
        return None, None
    try:
        known = checked(st)
    except Unreadable:
        return "not a readable judge record", REPAIR
    if not known:
        return "written by another version of the kit", "run the installer"
    prs = st["stack"]["prs"]
    if st["kind"] != "build" or not prs or prs[-1].get("branch") != st["branch"]:
        return "not the build loop of the top branch of its stack", REPAIR
    return None, None


def stack_states(repo):
    """(path, state) of every stack loop in any worktree, oldest first, and
    (path, why, repair) of every loop record that cannot be read: it may be a
    stack's."""
    found, damaged = [], []
    for root in worktrees(repo):
        for path in sorted((root / "docs" / "loops").glob("*/build/state.json")):
            (st, why), repair = read_state(path), REPAIR
            if st:
                why, repair = record_why(repo, root, path, st)
            if why:
                damaged.append((path, why, repair))
            elif st:
                try:
                    found.append((path.stat().st_mtime, str(path), path, st))
                except OSError:
                    damaged.append((path, "unreadable", REPAIR))
    found.sort(key=lambda entry: entry[:2])
    return [(path, st) for _, _, path, st in found], damaged


def find_stack(states, number):
    """(path, state) of the newest stack loop that holds this pull request; None
    when it is in none."""
    found = [
        (path, st)
        for path, st in states
        if any(e.get("pr") == number for e in st["stack"]["prs"])
    ]
    return found[-1] if found else None


def owner_below(states, path, entries, k, base):
    """The pull request whose branch is the base of this one: one below it in its
    own stack, or one of another stack this one is based on; None for neither."""
    lower = {e.get("branch"): e.get("pr") for e in entries[:k]}
    if base in lower:
        return lower[base]
    if k:
        return None
    for other, st in reversed(states):
        if other == path:
            continue
        for e in st["stack"]["prs"]:
            if e.get("branch") == base and isinstance(e.get("pr"), int):
                return e["pr"]
    return None


def open_at_or_below(st, below):
    """The open items on a pull request at or below this one; an item that
    names no pull request holds every pull request of the stack."""
    items = st.get("items") if isinstance(st.get("items"), dict) else {}
    out = []
    for key, it in items.items():
        if not isinstance(it, dict) or not it.get("open"):
            continue
        settled = it.get("settled")
        if isinstance(settled, dict) and settled and not settled.get("raised_again"):
            continue
        if "pr" not in it or it["pr"] in below:
            out.append(key)
    return out


def stack_gate(repo, pr, gate):
    """The stack gate of one pull request."""
    number = pr.get("number")
    states, damaged = stack_states(repo)
    if damaged:
        path, why, repair = damaged[0]
        return gate(
            NAME,
            "fail",
            f"cannot read the judge loop's record {path.as_posix()} ({why}): "
            f"{repair}, then ship again",
        )
    found = find_stack(states, number)
    if not found:
        return gate(NAME, "pass", "not in a judged stack")
    path, st = found
    entries = st["stack"]["prs"]
    numbers = [e.get("pr") for e in entries]
    k = numbers.index(number)
    where = path.parent.as_posix()
    rounds = [r for r in st.get("rounds") or [] if isinstance(r, dict)]
    again = f"judge the stack again (loop.py brief in {where})"
    if not rounds:
        return gate(NAME, "fail", f"the stack loop in {where} has no judged round yet")
    if st.get("outcome") not in JUDGED:
        left = open_at_or_below(st, set(numbers[: k + 1]))
        outcome, new = st.get("outcome"), st["schema"] == 2
        unread = new and outcome in UNFINISHED and t3_left(st)
        waiting = new and outcome in ("blocked", "spent")
        if waiting or unread:
            name = f"the judge loop {path.parent.parent.name} of its stack"
            if waiting:
                detail = (
                    f"the stack loop in {where} is waiting for the user: loop.py status"
                )
                reason = f"{name} is waiting for the user"
                why = stop_why(st)
            else:
                step = "brief" if outcome == "open" else "status"
                detail = (
                    "the strongest judge was called and has not read the stack: "
                    f"loop.py {step} in {where}"
                )
                if k == len(entries) - 1:
                    return gate(NAME, "fail", detail)
                reason = f"{name} is waiting for the strongest judge"
                why = "The strongest judge was called and has not read the work."
            result = gate(NAME, "fail", detail, stop=True)
            # The owner's issue is public: it names the loop, never a local path.
            result["owner_reason"] = reason
            result["owner_findings"], result["owner_why"] = left, why
            return result
        if left:
            shown = ", ".join(left[:SHOWN]) + (", ..." if len(left) > SHOWN else "")
            return gate(
                NAME,
                "fail",
                f"{plural(len(left), 'item')} open at or below #{number} ({shown}): "
                f"fix each on its pull request's branch, merge it up with "
                f"ship_stack.py update <top>, then {again}",
            )
    base = pr.get("baseRefName") or ""
    below = owner_below(states, path, entries, k, base)
    if below is not None:
        return gate(
            NAME,
            "fail",
            f"#{below} below it merges first: a stack merges bottom-up; once "
            f"#{below} has merged, set the base of #{number} to the branch #{below} "
            "merged into",
        )
    heads = rounds[-1].get("heads")
    judged = heads.get(str(number)) if isinstance(heads, dict) else None
    n = len(rounds)
    if not isinstance(judged, str) or not judged:
        return gate(NAME, "fail", f"round {n} of the stack has no head of #{number}")
    head = pr.get("headRefOid") or repo.head
    rc, out, _ = repo.try_git(
        "rev-list",
        "--no-merges",
        f"{judged}..{head}",
        f"^refs/remotes/{repo.remote}/{base}",
        "--",
    )
    if rc:
        return gate(
            NAME,
            "fail",
            f"cannot compare the head with the head judged in round {n}: fetch, "
            "then ship again",
        )
    new = [line for line in out.splitlines() if line.strip()]
    if new:
        return gate(
            NAME,
            "fail",
            f"{plural(len(new), 'commit')} on #{number} not judged since round {n}: "
            f"{again}",
        )
    return gate(
        NAME,
        "pass",
        f"judged in round {n} of the stack; no item open at or below #{number}",
    )


def retarget(repo, merged, into, login):
    """Move the open pull requests based on the merged branch to `into` and merge
    `into` into each of them. `login` gives the user's login, '' when unknown.
    The lines that say what was done; only the user's own pull requests move."""
    if not merged or not into:
        return []
    rc, out, err = repo.gh(
        "pr", "list", "--base", merged, "--state", "open",
        "--json", "number,author,isCrossRepository,headRefName",
    )  # fmt: skip
    by_hand = f"set the base of each pull request on {merged} to {into} by hand"
    if rc:
        return [
            f"Not moved: {gh_name('pr list')} failed ({first_line(err or out, rc)}); "
            f"{by_hand}."
        ]
    try:
        found = json.loads(out or "[]")
    except ValueError:
        found = None
    if not isinstance(found, list):
        return [
            f"Not moved: {gh_name('pr list')} gave an unreadable answer; {by_hand}."
        ]
    lines, me = [], None
    for entry in found:
        number = entry.get("number") if isinstance(entry, dict) else None
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        if me is None:
            me = login()
        author = entry.get("author") if isinstance(entry.get("author"), dict) else {}
        if entry.get("isCrossRepository") or not me or author.get("login") != me:
            lines.append(
                f"Not moved: #{number} on {merged} is not yours; ask its author to "
                f"set its base to {into}."
            )
            continue
        rc, out, err = repo.gh("pr", "edit", str(number), "--base", into)
        if rc:
            why = first_line(err or out, rc)
            lines.append(
                f"Not moved: #{number}: {gh_name('pr edit')} failed ({why}); "
                f"set its base to {into} by hand."
            )
            continue
        rc, out, err = repo.gh("pr", "update-branch", str(number), timeout=120)
        if rc:
            why = first_line(err or out, rc)
            branch = entry.get("headRefName") or "its branch"
            lines.append(
                f"Moved #{number} to {into}, not updated: "
                f"{gh_name('pr update-branch')} failed "
                f"({why}); merge {into} into {branch} by hand (never rebase)."
            )
            continue
        lines.append(f"Moved #{number} to {into} and merged {into} into its branch.")
    return lines


# ------------------------------------------------------------ updating a stack


class Stop(Exception):
    """The run ends here; the text says why and what to do."""

    def __init__(self, text, code=1):
        super().__init__(text)
        self.text = text
        self.code = code


class Failed(Exception):
    """A step failed; the caller adds the branch, what is left and the rerun."""

    def __init__(self, text, by_hand=False):
        super().__init__(text)
        self.text = text
        self.by_hand = by_hand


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
    rc, out, _ = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", cwd=cwd)
    return out if rc == 0 else ""


def holds(cwd, tip, commit):
    """`tip` has `commit` in its history (a commit holds itself)."""
    if not tip or not commit:
        return False
    rc, _, _ = git("merge-base", "--is-ancestor", commit, tip, cwd=cwd)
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
    rc, out, err = ship_rest.call(args, repo.cwd, GH_TIMEOUT, gh_run)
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
        + ["--json", FIELDS, "--limit", "20"],
        what,
    )
    found = [normal(x) for x in data] if isinstance(data, list) else [None]
    if None in found:
        raise unreadable(what)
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


# ---------------------------------------------------------------- worktrees


def checked_out(cwd):
    """{branch: path} of every worktree with a branch checked out; a worktree
    whose folder is gone (prunable) does not count."""
    rc, out, err = git("worktree", "list", "--porcelain", cwd=cwd)
    if rc:
        raise Stop(f"git worktree list failed: {why(err, rc)}", 2)
    trees, path = {}, None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree ") :]
        elif line.startswith("branch refs/heads/") and path and os.path.isdir(path):
            trees[line[len("branch refs/heads/") :]] = path
    return trees


def dirty(path):
    rc, out, _ = git("status", "--porcelain", "--untracked-files=no", cwd=path)
    return rc != 0 or bool(out)


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def busy(repo, branch):
    """A rebase or bisect of `branch` going on in some worktree, else ''."""
    rc, common, _ = git(
        "rev-parse", "--path-format=absolute", "--git-common-dir", cwd=repo.cwd
    )
    if rc:
        return ""
    gitdirs = [common]
    extra = os.path.join(common, "worktrees")
    if os.path.isdir(extra):
        gitdirs += [os.path.join(extra, x) for x in sorted(os.listdir(extra))]
    for gd in gitdirs:
        where = os.path.dirname(read_text(os.path.join(gd, "gitdir"))) or (
            os.path.dirname(common)
        )
        for sub in ("rebase-merge", "rebase-apply"):
            if read_text(os.path.join(gd, sub, "head-name")) == f"refs/heads/{branch}":
                return f"a rebase of {name(branch)} is going on in {where}"
        if read_text(os.path.join(gd, "BISECT_START")) == branch:
            return f"a bisect started on {name(branch)} is going on in {where}"
    return ""


def merging(path):
    """A merge, cherry-pick or revert waiting to be finished in `path`, else ''."""
    for ref in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if sha(ref, path):
            return ref.split("_")[0].lower().replace("cherry", "cherry-pick")
    return ""


# ---------------------------------------------------------------- checks


def held(repo, base_tip, head):
    """`base_tip` holds the local or the remote-tracking tip of `head`."""
    return any(holds(repo.cwd, base_tip, t) for t in repo.tips(head) if t)


def wrong_direction(repo, pr):
    n, head, base = pr["number"], name(pr["head"]), name(pr["base"])
    text = (
        f"wrong direction: {base} already holds {head}, the head of pull request #{n} "
        f"({head} into {base}). "
    )
    remote = f"{name(repo.remote)}/{base}"
    if held(repo, repo.tips(pr["base"])[1], pr["head"]):
        return text + (
            f"{remote} holds it too, so GitHub closes #{n} as merged: handle it there"
        )
    if plain(repo.remote, pr["base"]):
        how = f" (git branch -f {base} {remote}, or git reset --keep {remote} on it)"
    else:
        how = ""
    return text + (
        f"Pushing {base} would make GitHub close #{n} as merged. A stack is updated "
        f"by merging each base into the branch built on it: reset {base} to "
        f"{remote}{how}, then run this again"
    )


def own_commits(repo, head, base_tip):
    """Commits on the local `head` not on its remote branch nor in its base."""
    local, tracking = repo.tips(head)
    if not local:
        return 0
    args = ["rev-list", "--count", "--no-merges", local, f"^{base_tip}"]
    if tracking:
        args.append(f"^{tracking}")
    rc, out, _ = git(*args, cwd=repo.cwd)
    return int(out) if rc == 0 and out.isdigit() else 1


def preflight(repo, pairs, trees):
    """Everything that can be refused before a branch moves."""
    bottom = repo.bottom
    local, tracking = repo.tips(bottom)
    if not tracking:
        raise Stop(
            f"{name(bottom)}, the bottom of the stack, is not on {name(repo.remote)}; "
            "nothing was changed"
        )
    if local and local != tracking:
        rc, out, _ = git("rev-list", "--count", local, f"^{tracking}", cwd=repo.cwd)
        if rc == 0 and out.isdigit() and int(out):
            print(
                f"Note: {name(bottom)} has {commits(int(out))} not on "
                f"{name(repo.remote)}/{name(bottom)}; they are left out, the stack "
                f"is merged with {name(repo.remote)}/{name(bottom)}"
            )
    for pr in pairs:
        head = pr["head"]
        local, tracking = repo.tips(head)
        if not local and not tracking:
            raise Stop(
                f"{name(head)} is neither a local branch nor on "
                f"{name(repo.remote)}; nothing was changed"
            )
        if local and tracking and not holds(repo.cwd, local, tracking):
            state = "behind" if holds(repo.cwd, tracking, local) else "diverged from"
            raise Stop(
                f"{name(head)} is {state} {name(repo.remote)}/{name(head)}: bring it "
                "up to date with its remote branch first (no force push), then run "
                "this again; nothing was changed"
            )
        doing = busy(repo, head)
        if doing:
            raise Stop(f"{doing}: finish or abort it first; nothing was changed")
        path = trees.get(head)
        if path and (dirty(path) or merging(path)):
            raise Stop(
                f"{name(head)} is checked out in {path} with uncommitted changes "
                "or an unfinished merge: commit or stash them there, then run this "
                "again; nothing was changed"
            )
        if held(repo, repo.tip(pr["base"]), head):
            raise Stop(wrong_direction(repo, pr) + "; nothing was changed")
    for pr in pairs:
        repo.own[pr["head"]] = own_commits(repo, pr["head"], repo.tip(pr["base"]))


# ---------------------------------------------------------------- one merge


def merge_in(path, message, commit):
    """Merge `commit` into the branch or detached HEAD of `path`; the new commit."""
    rc, out, err = git("merge", "--no-ff", "--no-edit", "-m", message, commit, cwd=path)
    if rc == 0:
        return sha("HEAD", path)
    _, files, _ = git("diff", "--name-only", "--diff-filter=U", cwd=path)
    git("merge", "--abort", cwd=path)
    if files.strip():
        listed = [name(f) for f in files.splitlines()]
        more = f" and {len(listed) - 10} more" if len(listed) > 10 else ""
        raise Failed(f"conflicts in {', '.join(listed[:10])}{more}", by_hand=True)
    raise Failed(f"git merge failed: {why(err or out, rc)}", by_hand=True)


def check_worktree(path, head, head_tip):
    """The worktree still has `head` checked out at `head_tip`, clean."""
    rc, ref, _ = git("symbolic-ref", "--quiet", "HEAD", cwd=path)
    if rc or ref != f"refs/heads/{head}":
        raise Failed(f"{path} no longer has {name(head)} checked out")
    if sha("HEAD", path) != head_tip:
        raise Failed(f"{name(head)} moved in {path} during the run")
    if dirty(path) or merging(path):
        raise Failed(f"{path} has uncommitted changes or an unfinished merge")


def merge_step(repo, pr, trees):
    head, base = pr["head"], pr["base"]
    head_local, head_tracking = repo.tips(head)
    head_tip, base_tip = head_local or head_tracking, repo.tip(base)
    where = repo.ref_name(base)
    message = (
        f"Merge branch '{base}' into {head}"
        if where == base
        else f"Merge remote-tracking branch '{where}' into {head}"
    )
    path = trees.get(head)
    if path:
        check_worktree(path, head, head_tip)
        return merge_in(path, message, base_tip)
    tmp = tempfile.mkdtemp(prefix="ship-stack-")
    try:
        rc, _, err = git(
            "worktree", "add", "--quiet", "--detach", tmp, head_tip, cwd=repo.cwd
        )
        if rc:
            raise Failed(f"a temporary worktree could not be made: {why(err, rc)}")
        new = merge_in(tmp, message, base_tip)
        doing = busy(repo, head) or (
            f"{name(head)} was checked out in a worktree during the run"
            if head in checked_out(repo.cwd)
            else ""
        )
        if doing:
            raise Failed(f"{doing}; the branch was left as it was")
        rc, _, err = git(
            "update-ref",
            "-m",
            f"ship_stack: merge {base}",
            f"refs/heads/{head}",
            new,
            head_local or ZERO,
            cwd=repo.cwd,
        )
        if rc:
            raise Failed(
                "the branch moved during the merge and was left as it was: "
                f"{why(err, rc)}"
            )
        return new
    finally:
        git("worktree", "remove", tmp, cwd=repo.cwd)
        shutil.rmtree(tmp, ignore_errors=True)
        git("worktree", "prune", cwd=repo.cwd)


def step(repo, pr, trees):
    n, head, base = pr["number"], pr["head"], pr["base"]
    try:
        again = pr_by_number(n, repo)
    except Stop as stop:
        raise Failed(stop.text) from None
    if (again["state"], again["head"], again["base"], again["cross"]) != (
        "OPEN",
        head,
        base,
        False,
    ):
        now = (
            f"{name(again['head'])} into {name(again['base'])}, "
            f"{again['state'].lower()}"
        )
        raise Failed(
            f"pull request #{n} changed on GitHub since the stack was read (now: {now})"
        )
    head_tip, base_tip = repo.tip(head), repo.tip(base)
    if held(repo, base_tip, head):
        raise Failed(wrong_direction(repo, pr))
    if holds(repo.cwd, head_tip, base_tip):
        print(f"{name(head)} (#{n}): up to date with {name(base)}")
        return
    new = merge_step(repo, pr, trees)
    print(
        f"{name(head)} (#{n}): merged {name(repo.ref_name(base))} "
        f"({short(head_tip)} -> {short(new)})"
    )


# ---------------------------------------------------------------- pushing


def to_push(repo, pairs, upto):
    """(branches to push bottom-up, notes): up to the first with commits of its own."""
    todo, notes = [], []
    for i, pr in enumerate(pairs[:upto]):
        head = pr["head"]
        own = repo.own.get(head, 0)
        if own:
            above = [name(p["head"]) for p in pairs[i + 1 :]]
            rest = f", nor the branches above it ({', '.join(above)})" if above else ""
            notes.append(
                f"{name(head)} has {commits(own)} of its own that "
                f"{name(repo.remote)}/{name(head)} lacks: it is not pushed{rest}. "
                "Push them yourself once they are tested"
            )
            break
        if repo.ahead(head):
            todo.append(head)
    return todo, notes


def push_problems(repo, pairs, todo):
    """Why pushing `todo` would close an open pull request as merged."""
    problems = []
    heads = [p["head"] for p in pairs]
    for branch in todo:
        tip = repo.tip(branch)
        i = heads.index(branch)
        if i + 1 < len(pairs) and holds(repo.cwd, tip, repo.tip(heads[i + 1])):
            problems.append(wrong_direction(repo, pairs[i + 1]))
            continue
        try:
            into = repo.guard.open_prs(repo.gh, branch)
        except repo.guard.Skip as err:
            problems.append(
                f"the open pull requests into {name(branch)} could not be read ({err})"
            )
            continue
        for found in into:
            if repo.guard.holds(tip, found.get("headRefOid")):
                head = name(str(found.get("headRefName") or "?"))
                n = found.get("number") if isinstance(found.get("number"), int) else "?"
                problems.append(
                    f"{name(branch)} holds the head of open pull request #{n} "
                    f"({head} into {name(branch)}): pushed, GitHub would close it "
                    "as merged"
                )
    return problems


def finish(repo, args, pairs, upto):
    """(lines, failed): push or list the updated branches below pair `upto`."""
    todo, lines = to_push(repo, pairs, upto)
    if not todo:
        return lines + ["Nothing to push."], False
    if not args.push:
        lines.append("To push the updated branches (plain pushes, bottom-up):")
        for b in todo:
            if plain(repo.remote, b):
                lines.append(f"  git push {repo.remote} {b}")
            else:
                lines.append(
                    f"  push {shown(b)} by hand: its name is not printed in a command"
                )
        return lines, False
    try:
        problems = push_problems(repo, pairs, todo)
    except Stop as stop:
        problems = [stop.text]
    if problems:
        lines.append("STOP: Nothing was pushed: " + "; ".join(problems))
        return lines, True
    for b in todo:
        rc, out, err = run(
            ["git", "push", repo.remote, b], cwd=repo.cwd, timeout=GIT_TIMEOUT
        )
        if rc:
            lines.append(
                f"STOP: the push of {name(b)} to {name(repo.remote)} failed: "
                f"{why(err or out, rc)}; the branches above it were not pushed"
            )
            return lines, True
        lines.append(f"{name(b)}: pushed to {name(repo.remote)}")
    return lines, False


# ---------------------------------------------------------------- the run


def rerun(args, top):
    if not plain(top, args.remote):
        return "the same command again"
    # In double quotes, as the skill's allowed-tools rule writes the path, so
    # the rerun runs without a prompt; a path double quotes cannot hold safely
    # is quoted for the shell instead (and asks).
    path = shlex.quote(SCRIPT) if re.search(r'["$`\\\n]', SCRIPT) else f'"{SCRIPT}"'
    cmd = f"python3 {path} update {top}"
    if args.push:
        cmd += " --push"
    if args.remote != "origin":
        cmd += f" --remote {args.remote}"
    return cmd


def stopped(repo, args, top, pairs, i, failed):
    pr = pairs[i]
    head, base = name(pr["head"]), name(pr["base"])
    left = ", ".join(name(p["head"]) for p in pairs[i:])
    lines = [
        f"STOP: Stopped at {head} (#{pr['number']}): merging {base} into it: "
        f"{failed.text}.",
        f"Left: {left}",
    ]
    if failed.by_hand:
        where = repo.ref_name(pr["base"])
        shown_ref = where if plain(where, pr["head"]) else "its base"
        lines.append(
            f"The merge was aborted and {head} is as it was. Resolve it by hand: "
            f"on {head} run git merge {shown_ref}, fix the conflicts, commit and "
            f"run the tests; then run {rerun(args, top)}"
        )
    else:
        lines.append(f"Check that, then run {rerun(args, top)}")
    return lines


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


def update(args):
    # bash-guard allows a typed push to `origin` only; this push runs where it
    # cannot see it, so the same rule holds here.
    if args.push and args.remote != "origin":
        raise Stop(
            f"--push pushes to origin only, not to {name(args.remote)}: run this "
            "without --push, which prints the push commands; nothing was changed",
            2,
        )
    cwd = os.getcwd()
    rc, _, err = git("rev-parse", "--show-toplevel", cwd=cwd)
    if rc:
        raise Stop(f"not a git repository: {why(err, rc)}", 2)
    top = args.branch
    if not top:
        rc, out, _ = git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=cwd)
        if rc or not is_branch_name(out):
            raise Stop("HEAD is not on a branch: name the top branch of the stack", 2)
        top = out
    rc, _, err = git("remote", "get-url", args.remote, cwd=cwd)
    if rc:
        raise Stop(f"there is no remote {name(args.remote)}: {why(err, rc)}", 2)
    repo = Repo(cwd, args.remote)
    repo.guard = load_guard()
    repo.guard.TIMEOUT = GH_TIMEOUT  # this module's own copy: a run may wait longer
    repo.gh = github_of(repo, args.remote, repo.guard)
    rc, _, err = git("fetch", "--quiet", args.remote, cwd=cwd)
    if rc:
        raise Stop(
            f"git fetch {name(args.remote)} failed: {why(err, rc)}; nothing was changed"
        )
    repo.default = default_branch(repo)
    pairs = read_stack(top, repo)
    repo.bottom = pairs[0]["base"]
    chain = " <- ".join(
        [name(repo.bottom)] + [f"{name(p['head'])} (#{p['number']})" for p in pairs]
    )
    print(f"Stack, bottom-up: {chain}")
    trees = checked_out(cwd)
    preflight(repo, pairs, trees)
    for i, pr in enumerate(pairs):
        try:
            step(repo, pr, trees)
        except Failed as failed:
            lines, _ = finish(repo, args, pairs, i)
            print("\n".join(lines))
            raise Stop("\n".join(stopped(repo, args, top, pairs, i, failed))) from None
    lines, failed = finish(repo, args, pairs, len(pairs))
    print("\n".join(lines))
    if failed:
        return 1
    print("Done.")
    return 0


def parser():
    p = argparse.ArgumentParser(
        prog="ship_stack.py",
        description="Bring a stack of pull requests up to date, bottom-up.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser(
        "update",
        help="merge each pull request's base into its head, bottom-up",
        description="Merge each pull request's base into its head, from the bottom "
        "of the stack up to BRANCH. The order comes from the open pull requests.",
    )
    up.add_argument(
        "branch",
        nargs="?",
        type=branch_name,
        help="the top of the stack (default: current)",
    )
    up.add_argument(
        "--push",
        action="store_true",
        help="push the updated branches to origin, never forced, after checking them",
    )
    up.add_argument(
        "--remote", default="origin", type=branch_name, help="default: origin"
    )
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return update(args)
    except Stop as stop:
        print(stop.text if stop.text.startswith("STOP: ") else f"STOP: {stop.text}")
        return stop.code


if __name__ == "__main__":
    sys.exit(main())
