#!/usr/bin/env python3
"""Delete the GitHub branches of merged pull requests in this repository.

Usage:
  tidy.py list               the branches that would go, one per line, then
                             the command that deletes them
  tidy.py delete NAME...     delete those of them the user agreed to

A branch goes only when its pull request merged, it still points at the commit
that was merged, and it is not `main`, `master`, the default branch, a release
or hotfix branch, a protected branch, a branch a merged pull request went into,
or the head or base of an open pull request (a fork's included). `delete` works
the list out again right before it deletes and skips a name no longer on it.
Branches of forks are left alone. Exit 0 = done, 1 = a branch could not be
deleted or was skipped, 2 = no list.
"""

from __future__ import annotations

import os
import shlex
import sys
import urllib.parse

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from check_base import run  # noqa: E402
from check_repo import survey  # noqa: E402


def main(argv: list[str]) -> int:
    if argv != ["list"] and not (len(argv) > 1 and argv[0] == "delete"):
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    found, error = survey()
    if not found:
        why = error or "not a GitHub repository, or gh is missing"
        print(f"tidy.py: cannot list the branches: {why}", file=sys.stderr)
        return 2
    stale = found["stale"]
    if not stale and argv == ["list"]:
        print("No branches of merged pull requests left on GitHub.")
        return 0
    if argv == ["list"]:
        for name, number in stale:
            print(f"{name} (#{number} merged)")
        print(f"{len(stale)} to delete in {found['repo']}.")
        names = [name for name, _ in stale]
        me = os.path.abspath(__file__)
        print("Delete them with: " + shlex.join(["python3", me, "delete", *names]))
        return 0
    failed, now = 0, dict(stale)
    for name in dict.fromkeys(argv[1:]):
        number = now.get(name)
        if number is None:
            failed += 1
            print(f"Skipped {name}: not a merged branch that is safe to delete.")
            continue
        ref = urllib.parse.quote(name, safe="/")
        rc, out, err = run(
            ["gh", "api", "-X", "DELETE", f"repos/{found['repo']}/git/refs/heads/{ref}"]
        )
        if rc == 0:
            print(f"Deleted {name} (#{number} merged).")
        else:
            failed += 1
            first = ((err or out).strip().splitlines() or [f"exit {rc}"])[0][:160]
            print(f"Could not delete {name}: {first}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
