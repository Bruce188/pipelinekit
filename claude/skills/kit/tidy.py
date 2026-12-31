#!/usr/bin/env python3
"""Manage GitHub branches after pull requests merge in this repository.

Usage:
  tidy.py protect-status     read the current automatic deletion setting
  tidy.py protect            enable automatic deletion on future merges
  tidy.py list               the branches that would go, one per line, then
                             the command that deletes them
  tidy.py delete NAME...     delete those of them the user agreed to

A branch goes only when its pull request merged, it still points at the commit
that was merged, and it is not `main`, `master`, the default branch, a release
or hotfix branch, a protected branch, a base among the 1,000 merged pull requests
returned in creation order (newest first), or the head or base of an open pull
request (including forks).
`delete` rebuilds the list and rechecks each tip just before deletion.
Branches of forks are left alone. Exit 0 = done, 1 = a change failed or a
branch was skipped, 2 = bad arguments or the repository could not be read.
"""

from __future__ import annotations

import os
import shlex
import sys
import urllib.parse

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from check_base import run  # noqa: E402
from check_repo import (  # noqa: E402
    invalidate_repository_cache,
    repository_settings,
    survey,
)


def protect(*, status_only: bool = False) -> int:
    settings, error = repository_settings()
    if not settings:
        why = error or "not a GitHub repository, or gh is missing"
        print(f"tidy.py: cannot read the repository: {why}", file=sys.stderr)
        return 2
    repo = settings["repo"]
    if settings["auto_delete"] is True:
        print(f"Automatic branch deletion is already on for {repo}.")
        return 0
    if settings["auto_delete"] is not False:
        print(
            f"Cannot determine the branch deletion setting for {repo}.", file=sys.stderr
        )
        return 2
    if status_only:
        print(f"Automatic branch deletion is off for {repo}.")
        return 0
    rc, out, err = run(["gh", "repo", "edit", repo, "--delete-branch-on-merge"])
    if rc != 0:
        first = ((err or out).strip().splitlines() or [f"exit {rc}"])[0][:160]
        print(
            f"Could not enable automatic branch deletion for {repo}: {first}",
            file=sys.stderr,
        )
        return 1
    invalidate_repository_cache(settings["origin"])
    print(f"Enabled automatic branch deletion on merge for {repo}.")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["protect-status"]:
        return protect(status_only=True)
    if argv == ["protect"]:
        return protect()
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
        rc, sha, _ = run(
            [
                "gh",
                "api",
                f"repos/{found['repo']}/git/ref/heads/{ref}",
                "-q",
                ".object.sha",
            ]
        )
        if rc != 0 or sha.strip() != found["tips"][name]:
            failed += 1
            print(f"Skipped {name}: tip changed or could not be read.")
            continue
        rc, out, err = run(
            ["gh", "api", "-X", "DELETE", f"repos/{found['repo']}/git/refs/heads/{ref}"]
        )
        if rc == 0:
            invalidate_repository_cache(found["origin"])
            print(f"Deleted {name} (#{number} merged).")
        else:
            failed += 1
            first = ((err or out).strip().splitlines() or [f"exit {rc}"])[0][:160]
            print(f"Could not delete {name}: {first}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
