"""The GitHub repository the kit runs in: branches and stacks that pile up.

Asked only in a full check, from inside a git repository whose `origin` is on
GitHub, with gh logged in. Every finding is a warning at most: a repository
that piles up work is untidy, not broken. `tidy.py` deletes what
`stale_branches` finds, after the user says yes.

PIPELINEKIT_REPO_CHECK=0 switches it off; PIPELINEKIT_STACK_LIMIT sets how many
stacked pull requests are fine (default 10).
"""

from __future__ import annotations

import json
import os
import re
import shutil

from check_base import run

STACK_LIMIT = 10
PROTECTED = frozenset({"main", "master"})
RELEASE = re.compile(r"(^|/)(release|hotfix)", re.I)
SEPARATOR = "\t"


def gh(*args: str, timeout: int = 20) -> tuple[object, str]:
    """(parsed JSON answer, error) of one gh call."""
    rc, out, err = run(["gh", *args], timeout=timeout)
    if rc != 0:
        first = (err or out).strip().splitlines()[:1]
        why = first[0][:160] if first else f"exit {rc}"
        return None, f"gh {args[0]} {args[1]} failed: {why}"
    try:
        return json.loads(out or "null"), ""
    except ValueError:
        return None, f"gh {args[0]} {args[1]} gave no JSON"


def on_github() -> bool:
    rc, out, _ = run(["git", "remote", "get-url", "origin"])
    return rc == 0 and "github.com" in out


def pull_requests(state: str) -> tuple[list[dict], str]:
    fields = "number,headRefName,headRefOid,baseRefName,isCrossRepository"
    data, error = gh("pr", "list", "--state", state, "--limit", "300", "--json", fields)
    if error:
        return [], error
    rows = data if isinstance(data, list) else []
    own = [
        p
        for p in rows
        if isinstance(p, dict)
        and not p.get("isCrossRepository")
        and isinstance(p.get("headRefName"), str)
    ]
    return own, ""


def branches(repo: str) -> tuple[dict[str, str], str]:
    """{name: tip sha} of the repository's branches on GitHub."""
    rc, out, err = run(
        [
            "gh", "api", "--paginate", f"repos/{repo}/branches?per_page=100",
            "-q", '.[] | [.name, .commit.sha] | join("\\t")',
        ],
        timeout=30,
    )  # fmt: skip
    if rc != 0:
        first = (err or out).strip().splitlines()[:1]
        return {}, f"gh api branches failed: {first[0][:160] if first else rc}"
    found = {}
    for line in out.splitlines():
        name, _, sha = line.partition(SEPARATOR)
        if name and sha:
            found[name] = sha
    return found, ""


def kept(name: str, default: str, open_prs: list[dict]) -> bool:
    """A branch the cleanup never deletes."""
    if name in PROTECTED or name == default or RELEASE.search(name):
        return True
    return any(name in (p.get("headRefName"), p.get("baseRefName")) for p in open_prs)


def stale_branches(
    tips: dict[str, str], merged: list[dict], open_prs: list[dict], default: str
) -> list[tuple[str, int]]:
    """(branch, pull request) for each branch whose pull request merged and that
    still points at the commit that was merged."""
    found = {}
    for p in merged:
        name = p["headRefName"]
        same = tips.get(name) and tips[name] == p.get("headRefOid")
        if same and not kept(name, default, open_prs):
            found[name] = p.get("number")
    return sorted(found.items())


def longest_stack(open_prs: list[dict], default: str) -> tuple[int, int, int]:
    """(stacked pull requests, bottom of the longest stack, its length)."""
    by_head = {p["headRefName"]: p for p in open_prs}
    stacked = [
        p
        for p in open_prs
        if p.get("baseRefName") not in (default, None)
        and not RELEASE.search(str(p.get("baseRefName")))
    ]
    bottom, length = 0, 0
    for p in stacked:
        seen, here = {p["headRefName"]}, p
        while here.get("baseRefName") in by_head:
            below = by_head[here["baseRefName"]]
            if below["headRefName"] in seen:
                break
            seen.add(below["headRefName"])
            here = below
        if len(seen) > length:
            bottom, length = here.get("number"), len(seen)
    return len(stacked), bottom, length


def stack_limit() -> int:
    try:
        return max(0, int(os.environ.get("PIPELINEKIT_STACK_LIMIT", STACK_LIMIT)))
    except ValueError:
        return STACK_LIMIT


def survey() -> tuple[dict, str]:
    """What check_repo and tidy.py need, or why it could not be read."""
    if not shutil.which("gh") or not on_github():
        return {}, ""
    data, error = gh(
        "repo", "view", "--json", "nameWithOwner,deleteBranchOnMerge,defaultBranchRef"
    )
    if error or not isinstance(data, dict):
        return {}, error or "gh repo view gave no answer"
    repo = data.get("nameWithOwner")
    default = (data.get("defaultBranchRef") or {}).get("name") or "main"
    if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return {}, "gh repo view named no repository"
    open_prs, error = pull_requests("open")
    merged, error2 = pull_requests("merged")
    tips, error3 = branches(repo)
    error = error or error2 or error3
    if error:
        return {}, error
    return {
        "repo": repo,
        "default": default,
        "auto_delete": data.get("deleteBranchOnMerge"),
        "open": open_prs,
        "stale": stale_branches(tips, merged, open_prs, default),
    }, ""


def check_repo(c) -> None:
    if c.quick or not c.remote or os.environ.get("PIPELINEKIT_REPO_CHECK") == "0":
        return
    found, error = survey()
    if error:
        c.add("repository", "info", f"repository not checked: {error}")
    if not found:
        return
    repo = found["repo"]
    if found["auto_delete"] is False:
        c.add(
            "repository",
            "warn",
            f"{repo} keeps the branches of merged pull requests "
            "(automatically delete head branches is off)",
            fix=f"gh repo edit {repo} --delete-branch-on-merge",
        )
    stale = found["stale"]
    if stale:
        n = len(stale)
        c.add(
            "repository",
            "warn",
            f"{n} branch{'es' if n != 1 else ''} of merged pull requests "
            f"left on GitHub",
            fix="/kit tidy deletes them after asking",
        )
    count, bottom, length = longest_stack(found["open"], found["default"])
    limit = stack_limit()
    if count > limit:
        c.add(
            "repository",
            "warn",
            f"{count} open pull requests stacked on feature branches "
            f"(more than {limit}); the longest stack ({length}) starts at #{bottom}",
            fix=f"merge #{bottom} and the rest of its stack before starting a new one",
        )
