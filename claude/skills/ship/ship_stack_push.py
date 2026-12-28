"""Check all outgoing branches, then push them bottom-up or print the commands."""

from __future__ import annotations

import subprocess

from ship_base import run
from ship_behind import plain, shown
from ship_stack_merge import wrong_direction
from ship_stack_read import GIT_TIMEOUT, Stop, commits, holds, name, why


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
    """Why a push would close a pull request or could not be checked."""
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
        if len(into) >= repo.guard.LIMIT:
            problems.append(
                f"{name(branch)} has {repo.guard.LIMIT} or more open pull requests "
                "into it and the list may be incomplete"
            )
        for found in into:
            try:
                held = repo.guard.holds(tip, found.get("headRefOid"))
            except subprocess.TimeoutExpired:
                raise Stop(
                    f"git timed out comparing pull requests into {name(branch)}"
                ) from None
            if held:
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
