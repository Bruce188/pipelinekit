"""Stacks in ship: a pull request of a judged stack merges bottom-up, once its
own items and those below it are cleared and nothing unjudged came on its
branch; after a merge, the pull requests based on the merged branch move to
the branch it merged into and are brought up to date by a merge."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from ship_base import git_said
from ship_judged import (
    UNFINISHED,
    Unreadable,
    checked,
    is_int,
    linked,
    stop_why,
    t3_left,
    tracked_loops,
)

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
            f"git -C {shlex.quote(root.as_posix())} rm -r --cached docs/loops",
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
        if new and outcome in ("blocked", "spent") and (left or unread):
            result = gate(
                NAME,
                "fail",
                f"the stack loop in {where} is waiting for the user: loop.py status",
                stop=True,
            )
            # The owner's issue is public: it names the loop, never a local path.
            result["owner_reason"] = (
                f"the judge loop {path.parent.parent.name} of its stack is waiting "
                "for the user"
            )
            result["owner_findings"], result["owner_why"] = left, stop_why(st)
            return result
        if left:
            shown = ", ".join(left[:SHOWN]) + (", ..." if len(left) > SHOWN else "")
            return gate(
                NAME,
                "fail",
                f"{plural(len(left), 'item')} open at or below #{number} ({shown}): "
                f"fix each on its pull request's branch, merge it up, then {again}",
            )
        if unread:
            step = "brief" if outcome == "open" else "status"
            return gate(
                NAME,
                "fail",
                "the strongest judge was called and has not read the stack: loop.py "
                f"{step} in {where}",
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
