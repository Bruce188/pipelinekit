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
import json
import os
import re
import shlex
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ship_behind import branch_name, is_branch_name, plain  # noqa: E402
from ship_judged import COMMIT, is_issue, read_plain  # noqa: E402
from ship_stack_merge import Failed, checked_out, preflight, step  # noqa: E402
from ship_stack_push import finish  # noqa: E402
from ship_stack_read import (  # noqa: E402
    GH_TIMEOUT,
    Repo,
    Stop,
    default_branch,
    git,
    github_of,
    load_guard,
    name,
    read_stack,
    why,
)

SCRIPT = os.path.abspath(__file__)


# ------------------------------------------------- the stack gate of a merge

NAME = "stack"
# The judge loop's own cap on its state (MAX_STATE in judge-loop/loop_text.py);
# a test holds the two equal.
MAX_STATE = 5 * 1000 * 1000
SHOWN = 5
# A loop that ended judged: the items it left are follow-up issues.
JUDGED = ("done", "budget", "accepted")


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def first_line(text, rc):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return (lines[-1] if lines else f"exit {rc}").rstrip(".")[:200]


def worktrees(repo):
    """The folders of every worktree of the repository, this one first."""
    out = [Path(repo.root)]
    rc, text, _ = repo.try_git("worktree", "list", "--porcelain")
    if rc or not text:
        return None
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
        data = read_plain(path, MAX_STATE)
        if not isinstance(data, bytes):
            return None, "unreadable"
        st = json.loads(data.decode("utf-8"))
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
    if any(
        not is_issue(e.get("pr")) or not isinstance(e.get("branch"), str) for e in prs
    ):
        return None, "invalid stack member"
    rounds = st.get("rounds", [])
    if not isinstance(rounds, list) or not all(isinstance(r, dict) for r in rounds):
        return None, "invalid stack rounds"
    return st, None


def stack_states(roots):
    """(path, state) of every stack loop in any worktree, oldest first, and
    (path, why) of every loop record that cannot be read: it may be a stack's."""
    found, damaged = [], []
    for root in roots:
        for path in sorted((root / "docs" / "loops").glob("*/build/state.json")):
            st, why = read_state(path)
            if why:
                damaged.append((path, why))
            elif st:
                try:
                    found.append((path.stat().st_mtime, str(path), path, st))
                except OSError:
                    damaged.append((path, "unreadable"))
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
    """The gate and the record it cleared for the judged gate."""
    number = pr.get("number")
    roots = worktrees(repo)
    if not roots:
        return gate(NAME, "fail", "git cannot list worktrees for stack records"), None
    states, damaged = stack_states(roots)
    if damaged:
        path, why = damaged[0]
        return gate(
            NAME,
            "fail",
            f"cannot read the judge loop's record {path.as_posix()} ({why}): "
            "repair it or move it away, then ship again",
        ), None
    found = find_stack(states, number)
    if not found:
        return gate(NAME, "pass", "not in a judged stack"), None
    result = member_gate(repo, pr, gate, states, *found)
    if result["state"] != "pass":
        return result, None
    st = found[1]
    top = st["stack"]["prs"][-1]["pr"] == number
    judged = st["rounds"][-1]["heads"][str(number)]
    # A lower branch that only took in its base passes this gate, but the
    # stack's record stands for the exact head it judged and no other.
    return result, found if top or judged == pr.get("headRefOid") else None


def member_gate(repo, pr, gate, states, path, st):
    number = pr.get("number")
    entries = st["stack"]["prs"]
    numbers = [e.get("pr") for e in entries]
    k = numbers.index(number)
    where = path.parent.as_posix()
    rounds = st.get("rounds", [])
    again = f"judge the stack again (loop.py brief in {where})"
    if not rounds:
        return gate(NAME, "fail", f"the stack loop in {where} has no judged round yet")
    if st.get("outcome") not in JUDGED:
        left = open_at_or_below(st, set(numbers[: k + 1]))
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
    if not isinstance(judged, str) or not COMMIT.fullmatch(judged):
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
    if pr.get("headRefName") != repo.branch or entries[k]["branch"] != repo.branch:
        return gate(NAME, "fail", f"the stack names a different branch for #{number}")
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
            f"Not moved: gh pr list failed ({first_line(err or out, rc)}); {by_hand}."
        ]
    try:
        found = json.loads(out or "[]")
    except ValueError:
        found = None
    if not isinstance(found, list):
        return [f"Not moved: gh pr list gave an unreadable answer; {by_hand}."]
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
                f"Not moved: #{number}: gh pr edit failed ({why}); set its base to "
                f"{into} by hand."
            )
            continue
        rc, out, err = repo.gh("pr", "update-branch", str(number), timeout=120)
        if rc:
            why = first_line(err or out, rc)
            branch = entry.get("headRefName") or "its branch"
            lines.append(
                f"Moved #{number} to {into}, not updated: gh pr update-branch failed "
                f"({why}); merge {into} into {branch} by hand (never rebase)."
            )
            continue
        lines.append(f"Moved #{number} to {into} and merged {into} into its branch.")
    return lines


# ---------------------------------------------------------------- the run


def rerun(args, top):
    if not plain(top, args.remote):
        return "the same command again"
    # Double quotes match ship's allowed-tools rule. In judge-loop the rerun
    # asks once. Use shell quoting for paths unsafe in double quotes.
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


def update(args):
    # bash-guard allows a typed push to `origin` only; this push runs where it
    # cannot see it, so the same rule holds here.
    if args.push and args.remote != "origin":
        raise Stop(
            f"--push pushes to origin only, not to {name(args.remote)}: run this "
            "without --push, which prints the push commands; nothing was changed"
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
