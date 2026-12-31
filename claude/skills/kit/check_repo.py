"""The GitHub repository the kit runs in: branches and stacks that pile up.

Asked only in a full check, from inside a git repository whose `origin` is on
GitHub, with gh logged in; every gh call names that repository, never the one
gh would pick (an `upstream` remote, say). Every finding is a warning at most:
a repository that piles up work is untidy, not broken. `tidy.py` deletes what
`stale_branches` finds, after the user says yes.

PIPELINEKIT_REPO_CHECK=0 switches it off; PIPELINEKIT_STACK_LIMIT sets how many
stacked pull requests are fine (default 10).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
import time

from check_base import load_json, run
from check_core import state_dir

STACK_LIMIT = 10
OPEN_LIMIT = 1000  # more open pull requests than this: the cleanup is not safe
MERGED_LIMIT = 1000  # older merged pull requests are not read
ORIGIN = re.compile(
    r"^(?:[a-z][\w+.-]*://)?(?:[^@/\s]+@)?(?:ssh\.)?github\.com(?::\d+)?[:/]"
    r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?$",  # owner/name
    re.I,
)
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


def origin_repo() -> str:
    """owner/name of the `origin` remote when it is on GitHub, else ""."""
    rc, out, _ = run(["git", "remote", "get-url", "origin"])
    match = ORIGIN.search(out.strip()) if rc == 0 else None
    return f"{match[1]}/{match[2]}" if match else ""


def pull_requests(repo: str, state: str, limit: int) -> tuple[list[dict], str]:
    """The pull requests in that state, those from forks included."""
    fields = "number,headRefName,headRefOid,baseRefName,isCrossRepository"
    data, error = gh(
        "pr", "list", "-R", repo, "--state", state, "--limit", str(limit),
        "--json", fields, timeout=60,
    )  # fmt: skip
    if error:
        return [], error
    rows = data if isinstance(data, list) else []
    return [
        p for p in rows if isinstance(p, dict) and isinstance(p.get("headRefName"), str)
    ], ""


def own(prs: list[dict]) -> list[dict]:
    """The pull requests whose branch lives in this repository, not in a fork."""
    return [p for p in prs if not p.get("isCrossRepository")]


def branches(repo: str) -> tuple[dict[str, str], set[str], str]:
    """({name: tip sha}, protected names, error) of the branches on GitHub."""
    rc, out, err = run(
        [
            "gh", "api", "--paginate", f"repos/{repo}/branches?per_page=100",
            "-q", '.[] | [.name, .commit.sha, (.protected | tostring)] | join("\\t")',
        ],
        timeout=30,
    )  # fmt: skip
    if rc != 0:
        first = (err or out).strip().splitlines()[:1]
        return {}, set(), f"gh api branches failed: {first[0][:160] if first else rc}"
    found, guarded = {}, set()
    for line in out.splitlines():
        name, sha, protected = (line.split(SEPARATOR) + ["", ""])[:3]
        if name and sha:
            found[name] = sha
            if protected != "false":
                guarded.add(name)
    return found, guarded, ""


def kept(name: str, default: str, open_prs: list[dict], guarded=frozenset()) -> bool:
    """A branch the cleanup never deletes."""
    if name in PROTECTED or name in guarded or name == default or RELEASE.search(name):
        return True
    return any(name in (p.get("headRefName"), p.get("baseRefName")) for p in open_prs)


def stale_branches(
    tips: dict[str, str],
    merged: list[dict],
    open_prs: list[dict],
    default: str,
    guarded=frozenset(),
) -> list[tuple[str, int]]:
    """(branch, pull request) for each branch whose pull request merged and that
    still points at the commit that was merged. A branch that is protected on
    GitHub or targeted by a merge in the surveyed history stays, as does the
    base of any open pull request, a fork's too."""
    bases = {p.get("baseRefName") for p in merged}
    found = {}
    for p in own(merged):
        name = p["headRefName"]
        same = tips.get(name) and tips[name] == p.get("headRefOid")
        if same and name not in bases and not kept(name, default, open_prs, guarded):
            found[name] = p.get("number")
    return sorted(found.items())


def longest_stack(open_prs: list[dict], default: str) -> tuple[int, int, int]:
    """(stacked pull requests, bottom of the longest stack, its length); pull
    requests from forks are not stacks of this repository."""
    open_prs = own(open_prs)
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


def repository_settings(origin: str = "") -> tuple[dict, str]:
    """Read the settings of origin without listing branches or pull requests."""
    origin = origin or origin_repo()
    if not shutil.which("gh") or not origin:
        return {}, ""
    data, error = gh(
        "repo", "view", origin,
        "--json", "nameWithOwner,deleteBranchOnMerge,defaultBranchRef",
    )  # fmt: skip
    if error or not isinstance(data, dict):
        return {}, error or "gh repo view gave no answer"
    repo = data.get("nameWithOwner")
    default = (data.get("defaultBranchRef") or {}).get("name") or "main"
    if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return {}, "gh repo view named no repository"
    return {
        "origin": origin,
        "repo": repo,
        "default": default,
        "auto_delete": data.get("deleteBranchOnMerge"),
    }, ""


def survey(origin: str = "") -> tuple[dict, str]:
    """What check_repo and tidy.py need, or why it could not be read."""
    settings, error = repository_settings(origin)
    if not settings:
        return {}, error
    repo = settings["repo"]
    open_prs, error = pull_requests(repo, "open", OPEN_LIMIT)
    if not error and len(open_prs) >= OPEN_LIMIT:
        error = f"{OPEN_LIMIT} or more open pull requests, too many to read"
    merged, error2 = pull_requests(repo, "merged", MERGED_LIMIT)
    tips, guarded, error3 = branches(repo)
    error = error or error2 or error3
    if error:
        return {}, error
    return {
        **settings,
        "open": open_prs,
        "tips": tips,
        "stale": stale_branches(tips, merged, open_prs, settings["default"], guarded),
    }, ""


def repository_cache(origin: str) -> str:
    key = hashlib.sha256(origin.lower().encode()).hexdigest()
    return os.path.join(state_dir(), f"repository-{key}.json")


def invalidate_repository_cache(origin: str) -> None:
    with contextlib.suppress(OSError):
        os.unlink(repository_cache(origin))


def repository_summary() -> tuple[dict, str]:
    """Cache only successful report data. Tidy always calls survey directly."""
    origin = origin_repo()
    if not origin or not shutil.which("gh"):
        return {}, ""
    path = repository_cache(origin)
    directory = os.path.dirname(path)
    cached, _ = load_json(path)
    now = time.time()
    if cached:
        at = cached.get("checked_at")
        stack = cached.get("stack")
        if (
            type(at) in (float, int)
            and now - 86400 < at <= now
            and isinstance(cached.get("repo"), str)
            and re.fullmatch(r"[\w.-]+/[\w.-]+", cached["repo"])
            and cached["repo"].lower() == origin.lower()
            and "auto_delete" in cached
            and type(cached["auto_delete"]) in (bool, type(None))
            and isinstance(stack, list)
            and len(stack) == 3
            and all(
                type(n) is int and n >= 0 for n in [*stack, cached.get("stale_count")]
            )
        ):
            return cached, ""

    found, error = survey(origin)
    if not found:
        return {}, error
    summary = {
        "checked_at": now,
        "repo": found["repo"],
        "auto_delete": found["auto_delete"],
        "stale_count": len(found["stale"]),
        "stack": longest_stack(found["open"], found["default"]),
    }
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            pending = os.path.join(tmp, "summary.json")
            with open(pending, "w", encoding="utf-8") as f:
                json.dump(summary, f)
            os.replace(pending, path)
    except OSError:
        pass  # The next check can ask GitHub again.
    return summary, ""


def check_repo(c) -> None:
    if c.quick or not c.remote or os.environ.get("PIPELINEKIT_REPO_CHECK") == "0":
        return
    found, error = repository_summary()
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
            fix="/kit protect asks before running "
            f"gh repo edit {repo} --delete-branch-on-merge",
        )
    n = found["stale_count"]
    if n:
        c.add(
            "repository",
            "warn",
            f"{n} branch{'es' if n != 1 else ''} of merged pull requests "
            f"left on GitHub",
            fix="/kit tidy deletes them after asking",
        )
    count, bottom, length = found["stack"]
    limit = stack_limit()
    if count > limit:
        c.add(
            "repository",
            "warn",
            f"{count} open pull requests stacked on feature branches "
            f"(more than {limit}); the longest stack ({length}) starts at #{bottom}",
            fix=f"merge #{bottom} and the rest of its stack before starting a new one",
        )
