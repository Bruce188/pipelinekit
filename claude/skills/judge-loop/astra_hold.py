"""Check the exact entries that a held patch may replace."""

import os
import stat

from astra_commit import secret
from astra_git import git


def candidates(wt, pin, files):
    """Stop at the first obstruction. Never give Git a directory pathspec."""
    tree = git(wt, "ls-tree", "-rt", "-z", "HEAD", pin=pin)
    if tree.returncode:
        raise OSError("cannot read HEAD")
    head = {
        row.partition("\t")[2]: row.split(" ", 1)[0]
        for row in tree.stdout.split("\0")
        if row
    }
    blocked = pin["blocked"] = {}
    safe = []
    for name in files:
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            rel = "/".join(parts[:i])
            path = os.path.join(wt, rel)
            if rel in blocked:
                break
            try:
                mode = os.lstat(path).st_mode
            except FileNotFoundError:
                mode = 0
            except OSError:
                blocked[rel] = ""
                break
            if rel != name:
                if not mode or (
                    stat.S_ISDIR(mode)
                    and not os.path.lexists(os.path.join(path, ".git"))
                ):
                    continue
            elif (
                head.get(rel) in (None, "100644", "100755", "120000")
                and not secret(rel)
                and (
                    not mode
                    or (stat.S_ISREG(mode) and os.access(path, os.R_OK))
                    or (stat.S_ISLNK(mode) and head.get(rel) in (None, "120000"))
                )
            ):
                safe.append(rel)
                break
            blocked[rel] = ""
            break
    return safe, head
