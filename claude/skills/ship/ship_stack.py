#!/usr/bin/env python3
"""Update a stack of pull requests: merge each base into the branch built on it.

  python3 ship_stack.py update [BRANCH] [--push] [--remote origin]

BRANCH (default: the current branch) is the top of the stack. The order comes
from GitHub, never from a list typed by hand: the base branch of each open pull
request, read with `gh pr view`, down to a branch without an open pull request
(the bottom: main, release/1.0). Then, bottom-up, each pull request's base is
merged into its head with `git merge`. Before each merge the pull request is
read again, and a base that already holds its head is refused as the wrong
direction: pushed, it would make GitHub close the pull request as merged.

A branch checked out in a worktree is merged there (a worktree with uncommitted
changes is refused); any other branch is merged in a temporary detached
worktree, and its ref is then moved with `git update-ref` from the commit it
had. A branch behind or diverged from its remote-tracking branch is refused
before anything changes, after a fetch. The first conflict or failed step stops
the run: the merge is aborted, and the output names the branch, its base, what
is left and the command to run again after resolving it by hand. A branch that
already holds its base is left alone, so that command goes on where this one
stopped. --push pushes each updated branch with a plain `git push`, never
forced; without it the push commands are printed. Names reach a printed
command only when they are plain (letters, digits and . _ / + @ -).

Exit code: 0 done, 1 stopped or refused, 2 could not run (not a repository,
gh missing or failing).
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ship_base import git_said, run, short  # noqa: E402
from ship_behind import branch_name, is_branch_name, plain, shown  # noqa: E402
from ship_judged import clean  # noqa: E402

ZERO = "0" * 40
DEPTH = 50  # pull requests in one stack, at most
GH_TIMEOUT = 60
GIT_TIMEOUT = 300
FIELDS = "number,state,baseRefName,headRefName"
SCRIPT = os.path.abspath(__file__)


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


def why(err, rc):
    return clean(git_said(err, rc))


def git(*args, cwd, timeout=GIT_TIMEOUT):
    return run(["git", *args], cwd=cwd, timeout=timeout)


def sha(ref, cwd):
    rc, out, _ = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", cwd=cwd)
    return out if rc == 0 else ""


def holds(cwd, tip, commit):
    """`tip` has `commit` in its history (a commit holds itself)."""
    rc, _, _ = git("merge-base", "--is-ancestor", commit, tip, cwd=cwd)
    return rc == 0


# ---------------------------------------------------------------- the stack


def pr_view(key, cwd):
    """The pull request gh finds for a branch or number, or None when there is none."""
    rc, out, err = run(
        ["gh", "pr", "view", key, "--json", FIELDS], cwd=cwd, timeout=GH_TIMEOUT
    )
    if rc:
        if "no pull requests found" in (err or "").lower():
            return None
        raise Stop(
            f"gh could not read the pull request of {name(key)}: {why(err, rc)}", 2
        )
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("number"), int):
        raise Stop(f"gh gave an answer about {name(key)} that could not be read", 2)
    return {
        "number": data["number"],
        "state": str(data.get("state") or ""),
        "base": str(data.get("baseRefName") or ""),
        "head": str(data.get("headRefName") or ""),
    }


def read_stack(top, cwd):
    """The open pull requests from `top` down, returned bottom-up."""
    pairs, seen, branch = [], {top}, top
    while True:
        found = pr_view(branch, cwd)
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
        if len(pairs) >= DEPTH:
            raise Stop(
                f"more than {DEPTH} pull requests in one stack; nothing was changed"
            )
    if not pairs:
        raise Stop(f"{name(top)} has no open pull request: there is no stack to update")
    return pairs[::-1]


def worktrees(cwd):
    """{branch: path} of every worktree with a branch checked out."""
    rc, out, err = git("worktree", "list", "--porcelain", cwd=cwd)
    if rc:
        raise Stop(f"git worktree list failed: {why(err, rc)}", 2)
    trees, path = {}, None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree ") :]
        elif line.startswith("branch refs/heads/") and path:
            trees[line[len("branch refs/heads/") :]] = path
    return trees


def dirty(path):
    rc, out, _ = git("status", "--porcelain", "--untracked-files=no", cwd=path)
    return rc != 0 or bool(out)


class Repo:
    def __init__(self, cwd, remote):
        self.cwd = cwd
        self.remote = remote

    def tips(self, branch):
        """(local branch, remote-tracking branch) commits, "" where there is none."""
        return (
            sha(f"refs/heads/{branch}", self.cwd),
            sha(f"refs/remotes/{self.remote}/{branch}", self.cwd),
        )

    def tip(self, branch):
        local, tracking = self.tips(branch)
        return local or tracking

    def ref_name(self, branch):
        """What `git merge` would be given: the local branch, else the remote one."""
        local, _ = self.tips(branch)
        return branch if local else f"{self.remote}/{branch}"

    def check_branch(self, branch):
        local, tracking = self.tips(branch)
        if not local and not tracking:
            raise Stop(
                f"{name(branch)} is neither a local branch nor on {name(self.remote)}; "
                "nothing was changed"
            )
        if local and tracking and not holds(self.cwd, local, tracking):
            state = "behind" if holds(self.cwd, tracking, local) else "diverged from"
            raise Stop(
                f"{name(branch)} is {state} {name(self.remote)}/{name(branch)}: "
                "bring it up to date with its remote branch first (no force "
                "push), then run this "
                "again; nothing was changed"
            )

    def ahead(self, branch):
        """The local branch has commits its remote branch lacks."""
        local, tracking = self.tips(branch)
        return bool(local) and local != tracking


def wrong_direction(pr):
    n, head, base = pr["number"], name(pr["head"]), name(pr["base"])
    return (
        f"wrong direction: {base} already holds {head}, the head of pull request #{n} "
        f"({head} into {base}). Pushing {base} would make GitHub close #{n} as merged. "
        f"A stack is updated by merging each base into the branch built on it; repair "
        f"{base} by hand first"
    )


def preflight(repo, pairs, trees):
    """Everything that can be refused before a branch moves."""
    for branch in [pairs[0]["base"]] + [pr["head"] for pr in pairs]:
        repo.check_branch(branch)
    for pr in pairs:
        path = trees.get(pr["head"])
        if path and dirty(path):
            raise Stop(
                f"{name(pr['head'])} is checked out in {path} with uncommitted "
                "changes: "
                "commit or stash them there, then run this again; nothing was changed"
            )
        if holds(repo.cwd, repo.tip(pr["base"]), repo.tip(pr["head"])):
            raise Stop(wrong_direction(pr) + "; nothing was changed")


# ---------------------------------------------------------------- one merge


def merge_in(path, message, commit):
    """Merge `commit` into the branch or detached HEAD of `path`; the new commit."""
    rc, out, err = git("merge", "--no-ff", "--no-edit", "-m", message, commit, cwd=path)
    if rc == 0:
        return sha("HEAD", path)
    _, files, _ = git("diff", "--name-only", "--diff-filter=U", cwd=path)
    git("merge", "--abort", cwd=path)
    if files.strip():
        listed = [name(f) for f in files.split()]
        more = f" and {len(listed) - 10} more" if len(listed) > 10 else ""
        raise Failed(f"conflicts in {', '.join(listed[:10])}{more}", by_hand=True)
    raise Failed(f"git merge failed: {why(err or out, rc)}", by_hand=True)


def merge_step(repo, pr, trees):
    head, base = pr["head"], pr["base"]
    head_local, head_tracking = repo.tips(head)
    head_tip, base_tip = head_local or head_tracking, repo.tip(base)
    message = (
        f"Merge branch '{base}' into {head}"
        if repo.tips(base)[0]
        else f"Merge remote-tracking branch '{repo.remote}/{base}' into {head}"
    )
    path = trees.get(head)
    if path:
        if dirty(path):
            raise Failed(f"{path} has uncommitted changes")
        return merge_in(path, message, base_tip)
    tmp = tempfile.mkdtemp(prefix="ship-stack-")
    try:
        rc, _, err = git(
            "worktree", "add", "--quiet", "--detach", tmp, head_tip, cwd=repo.cwd
        )
        if rc:
            raise Failed(f"a temporary worktree could not be made: {why(err, rc)}")
        new = merge_in(tmp, message, base_tip)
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


def push_branch(repo, head):
    if not repo.ahead(head):
        return
    rc, out, err = run(
        ["git", "push", repo.remote, head], cwd=repo.cwd, timeout=GIT_TIMEOUT
    )
    if rc:
        raise Failed(f"the push to {name(repo.remote)} failed: {why(err or out, rc)}")
    print(f"{name(head)}: pushed to {name(repo.remote)}")


# ---------------------------------------------------------------- the run


def rerun(args, top):
    if not plain(top, args.remote):
        return "the same command again"
    cmd = f"python3 {shlex.quote(SCRIPT)} update {top}"
    if args.push:
        cmd += " --push"
    if args.remote != "origin":
        cmd += f" --remote {args.remote}"
    return cmd


def push_lines(repo, heads):
    todo = [h for h in heads if repo.ahead(h)]
    if not todo:
        return ["Nothing to push."]
    lines = ["To push the updated branches (plain pushes, bottom-up):"]
    for h in todo:
        if plain(repo.remote, h):
            lines.append(f"  git push {repo.remote} {h}")
        else:
            lines.append(
                f"  push {shown(h)} by hand: its name is not printed in a command"
            )
    return lines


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
            "run the tests; then "
            f"run {rerun(args, top)}"
        )
    else:
        lines.append(f"Fix that, then run {rerun(args, top)}")
    if not args.push:
        lines += push_lines(repo, [p["head"] for p in pairs[:i]])
    return "\n".join(lines)


def update(args):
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
    rc, _, err = git("fetch", "--quiet", args.remote, cwd=cwd)
    if rc:
        raise Stop(
            f"git fetch {name(args.remote)} failed: {why(err, rc)}; nothing was changed"
        )
    repo = Repo(cwd, args.remote)
    pairs = read_stack(top, cwd)
    chain = " <- ".join(
        [name(pairs[0]["base"])]
        + [f"{name(p['head'])} (#{p['number']})" for p in pairs]
    )
    print(f"Stack, bottom-up: {chain}")
    trees = worktrees(cwd)
    preflight(repo, pairs, trees)
    for i, pr in enumerate(pairs):
        try:
            step(repo, args, pr, trees)
        except Failed as failed:
            raise Stop(stopped(repo, args, top, pairs, i, failed)) from None
    if not args.push:
        print("\n".join(push_lines(repo, [p["head"] for p in pairs])))
    print("Done.")
    return 0


def step(repo, args, pr, trees):
    n, head, base = pr["number"], pr["head"], pr["base"]
    again = pr_view(str(n), repo.cwd)
    if again is None or (again["state"], again["head"], again["base"]) != (
        "OPEN",
        head,
        base,
    ):
        now = (
            "not found"
            if again is None
            else f"{name(again['head'])} into {name(again['base'])}, "
            f"{again['state'].lower()}"
        )
        raise Failed(
            f"pull request #{n} changed on GitHub since the stack was read (now: {now})"
        )
    head_tip, base_tip = repo.tip(head), repo.tip(base)
    if holds(repo.cwd, base_tip, head_tip):
        raise Failed(wrong_direction(pr))
    if holds(repo.cwd, head_tip, base_tip):
        print(f"{name(head)} (#{n}): up to date with {name(base)}")
    else:
        new = merge_step(repo, pr, trees)
        print(
            f"{name(head)} (#{n}): merged {name(base)} "
            f"({short(head_tip)} -> {short(new)})"
        )
    if args.push:
        push_branch(repo, head)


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
        "--push", action="store_true", help="push each updated branch, never forced"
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
