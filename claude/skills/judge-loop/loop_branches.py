"""The GitHub repository, gh calls and branch checks of the judge loop."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

from loop_text import GH_TIMEOUT, SHA, clean, count, say, show_branch

ISSUE_REF = re.compile(r"(?<![\w/#])#([1-9][0-9]{0,8})\b")
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# The host of a remote URL (scheme://[user@]host or [user@]host:path).
REMOTE_HOST = re.compile(
    r"(?:[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]+@)?|"
    r"(?=[^/:]{2,}:)(?:[^@/:]+@)?)([^/:]+)"
)
REMOTE_REPO = re.compile(
    r"(?:[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]+@)?[^/]+/|(?:[^@/:]+@)?[^/:]+:)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?"
)


def repo_of(url):
    """OWNER/REPO of a remote URL; "" for a local path, which gh resolves
    from the checkout; None for a URL it cannot be read from."""
    if not REMOTE_HOST.match(url):
        return ""
    hit = REMOTE_REPO.fullmatch(url)
    return hit[1] if hit else None


def remote_repo(ctx):
    """The repository to pass to gh, empty for a local path."""
    proc = ctx.git.run("remote", "get-url", ctx.remote, ok=None)
    return repo_of(os.fsdecode(proc.stdout).strip()) if not proc.returncode else None


def run_gh(ctx, args, timeout=GH_TIMEOUT):
    """(stdout, '') of a gh command, or (None, why it failed). Issue and pull
    request commands name the remote's repository, so a gh default set to
    another repository cannot receive them."""
    gh = shutil.which("gh")
    if not gh:
        return None, "gh is not installed"
    if args[0] in ("issue", "pr"):
        repo = remote_repo(ctx)
        if repo is None:
            return None, "cannot read OWNER/REPO from the remote URL"
        if repo:
            args = [*args, "--repo", repo]
    try:
        proc = subprocess.run(
            [gh, *args],
            cwd=ctx.root,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"gh gave no answer in {timeout} seconds"
    except (OSError, subprocess.SubprocessError):
        return None, "gh did not run"
    if proc.returncode:
        said = clean(proc.stderr.decode("utf-8", "replace"), 160)
        return None, f"gh failed with code {proc.returncode}" + (
            f": {said}" if said else ""
        )
    return proc.stdout.decode("utf-8", "replace"), ""


def gh_json(ctx, args):
    out, why = run_gh(ctx, args)
    if why:
        return None, why
    try:
        return json.loads(out), ""
    except ValueError:
        return None, "gh gave no JSON"


# Branches -----------------------------------------------------------------------


def loop_branches(st):
    """Each branch and its designated PR, if this build is a stack."""
    names = {st["branch"]: None} if st.get("branch") else {}
    for entry in (st.get("stack") or {}).get("prs", []):
        names[entry["branch"]] = entry["pr"]
    return names


def missing_refs(text, numbers):
    """Whole issue references only: #120 is not a reference to #12."""
    present = {int(hit) for hit in ISSUE_REF.findall(COMMENT.sub("", text))}
    return [f"#{n}" for n in numbers if n not in present]


def valid_pulls(prs):
    """Distinguish a valid empty result from an incomplete gh reply."""
    return isinstance(prs, list) and all(
        isinstance(p, dict)
        and type(p.get("number")) is int
        and p["number"] > 0
        and p.get("state") in ("OPEN", "MERGED", "CLOSED")
        for p in prs
    )


def branch_problems(loop, numbers, *, stop=False):
    """Problems and next steps for build branches and their pull requests.
    A gh that cannot answer counts as a problem.
    On a stop line the next step refers to a single branch by default."""
    ctx = loop.ctx
    if loop.kind != "build":
        return [], []
    if not ctx.has_remote:
        say("note: no remote, so no branch is checked for a push or a pull request")
        return [], []
    github = on_github(ctx)
    if not github:
        say("note: the remote is not on GitHub, so no pull request is checked")
    out, steps = [], []
    for name, designated in loop_branches(loop.st).items():
        shown = show_branch(name)
        prs, why = None, ""
        if github:
            prs, why = gh_json(
                ctx,
                [
                    "pr",
                    "list",
                    "--head",
                    name,
                    "--state",
                    "all",
                    "--json",
                    "number,state,headRefOid" + (",body" if numbers else ""),
                ],
            )
        pulls = prs if isinstance(prs, list) else []
        if github and not why and not valid_pulls(prs):
            pulls = []
            why = "gh gave no list of pull requests"
        if designated is not None:
            pulls = [p for p in pulls if p.get("number") == designated]
        pr = next(
            (
                p
                for state in ("OPEN", "MERGED")
                for p in pulls
                if p.get("state") == state
            ),
            None,
        )
        merged = pr and pr["state"] == "MERGED"
        subject = "the branch" if stop else "each branch"
        if loop.st.get("stack"):
            subject = shown
        if pr and numbers:
            body = pr.get("body")
            absent = missing_refs(body if isinstance(body, str) else "", numbers)
            if absent:
                steps.append(f"list missing issues in pull request #{pr.get('number')}")
                out.append(
                    f"branch {shown}: pull request #{pr.get('number')} is missing "
                    f"follow-ups {', '.join(absent)}"
                )
        local = f"refs/heads/{name}"
        upstream = f"refs/remotes/{ctx.remote}/{name}"
        has_local = bool(ctx.git.out("rev-parse", "--verify", "-q", local, ok=(0, 1)))
        has_up = bool(ctx.git.out("rev-parse", "--verify", "-q", upstream, ok=(0, 1)))
        if has_local and not has_up and merged:
            # GitHub can delete the branch after merging. Its PR head still
            # tells us which commits were pushed.
            head = pr.get("headRefOid")
            if isinstance(head, str) and SHA.fullmatch(head):
                upstream = ctx.resolve(head)
                has_up = bool(upstream)
            if not has_up:
                steps.append(
                    f"fetch the merged head of pull request #{pr.get('number')}"
                )
                out.append(
                    f"branch {shown}: cannot verify the push against the merged "
                    f"pull request #{pr.get('number')}"
                )
                continue
        unpushed = has_local and not has_up
        if unpushed:
            out.append(f"branch {shown}: not pushed")
        elif has_local:
            ahead = int(ctx.git.out("rev-list", "--count", f"{upstream}..{local}"))
            if ahead:
                unpushed = True
                out.append(f"branch {shown}: {count(ahead, 'commit')} not pushed")
        if unpushed:
            if merged:
                steps.append(
                    f"review extra commits on {shown} against merged "
                    f"pull request #{pr.get('number')}"
                )
            else:
                steps.append(f"push {subject}")
        if not github:
            continue
        if why:
            steps.append("fix gh (gh auth status)")
            out.append(f"branch {shown}: cannot check its pull request ({why})")
        elif not pr:
            closed = next(
                (p.get("number") for p in pulls if p.get("state") == "CLOSED"), None
            )
            if type(closed) is int and closed > 0:
                steps.append(f"gh pr reopen {closed}")
                out.append(
                    f"branch {shown}: pull request #{closed} is closed. "
                    f"Run gh pr reopen {closed}"
                )
                continue
            steps.append(
                f"open a pull request for {shown}"
                if loop.st.get("stack")
                else "open its pull request"
            )
            which = f" #{designated}" if designated else ""
            out.append(f"branch {shown}: no pull request{which}")
    return out, steps


def on_github(ctx):
    """True unless the remote's URL names a host other than GitHub (a path
    or a URL gh cannot place counts as GitHub, so gh is asked)."""
    proc = ctx.git.run("remote", "get-url", ctx.remote, ok=None)
    url = os.fsdecode(proc.stdout).strip() if proc.returncode == 0 else ""
    hit = REMOTE_HOST.match(url)
    if not hit:
        return True
    host = hit.group(1).lower()
    # SSH configs often give each GitHub account its own github-<name> host.
    ssh = "://" not in url or url.lower().startswith("ssh://")
    if ssh and re.fullmatch(r"github(?:\.com)?-[a-z0-9_-]+", host):
        return True
    return host in (
        "github.com",
        "ssh.github.com",
        os.environ.get("GH_HOST", "github.com").lower(),
    )
