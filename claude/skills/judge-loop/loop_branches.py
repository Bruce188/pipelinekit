"""The GitHub repository, gh calls and branch checks of the judge loop."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from loop_text import GH_TIMEOUT, SHA, clean, count, say, show_relative_branch

ISSUE_REF = re.compile(r"(?<![\w/#])#([1-9][0-9]{0,8})\b")
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# The host of a remote URL (scheme://[user@]host or user@host:path).
REMOTE_HOST = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]+@)?|[^@/:]+@)([^/:]+)")
REMOTE_REPO = re.compile(
    r"(?:[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]+@)?[^/]+/|[^@/:]+@[^/:]+:)"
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


@dataclass
class BranchChecks:
    lines: list[str] = field(default_factory=list)
    repairs: set[str] = field(default_factory=set)
    fetches: list[str] = field(default_factory=list)

    def report(self, repair, line):
        self.lines.append(line)
        self.repairs.add(repair)


def branch_problems(loop, numbers, every=True):
    """Each build branch with unpushed commits or no open or merged pull
    request, both when both hold. A gh that cannot answer counts as a problem.
    Without every, a branch that is not pushed is named for that alone."""
    ctx = loop.ctx
    out = BranchChecks()
    if loop.kind != "build":
        return out
    if not ctx.has_remote:
        say("note: no remote, so no branch is checked for a push or a pull request")
        return out
    github = on_github(ctx)
    if not github:
        say("note: the remote is not on GitHub, so no pull request is checked")
    for name, designated in loop_branches(loop.st).items():
        shown = show_relative_branch(name, ctx.branch, prefix="branch ")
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
        pulls = [p for p in prs if isinstance(p, dict)] if isinstance(prs, list) else []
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
        if pr and numbers:
            body = pr.get("body")
            absent = missing_refs(body if isinstance(body, str) else "", numbers)
            if absent:
                out.report(
                    "references",
                    f"{shown}: pull request #{pr.get('number')} is missing "
                    f"follow-ups {', '.join(absent)}",
                )
        local = f"refs/heads/{name}"
        upstream = f"refs/remotes/{ctx.remote}/{name}"
        has_local = ctx.git.code("rev-parse", "--verify", "-q", local) == 0
        has_up = ctx.git.code("rev-parse", "--verify", "-q", upstream) == 0
        if has_local and not has_up and pr and pr["state"] == "MERGED":
            # GitHub can delete the branch after merging. Its PR head still
            # tells us which commits were pushed.
            head = pr.get("headRefOid")
            if isinstance(head, str) and SHA.fullmatch(head):
                upstream = ctx.resolve(head)
                has_up = bool(upstream)
            if not has_up:
                number = pr.get("number")
                repair = "gh"
                if (
                    type(number) is int
                    and number > 0
                    and isinstance(head, str)
                    and SHA.fullmatch(head)
                ):
                    out.fetches.append(
                        f"git fetch {ctx.remote} refs/pull/{number}/head"
                    )
                    repair = "fetch"
                out.report(
                    repair,
                    f"{shown}: cannot verify the push against the merged "
                    f"pull request #{pr.get('number')}",
                )
                continue
        if has_local and not has_up:
            out.report("push", f"{shown}: not pushed")
            if not every:
                continue
        elif has_local:
            ahead = int(ctx.git.out("rev-list", "--count", f"{upstream}..{local}"))
            if ahead:
                out.report("push", f"{shown}: {count(ahead, 'commit')} not pushed")
                if not every:
                    continue
        if not github:
            continue
        if why:
            out.report("gh", f"{shown}: cannot check its pull request ({why})")
        elif not pr:
            closed = next(
                (p.get("number") for p in pulls if p.get("state") == "CLOSED"), None
            )
            if type(closed) is int and closed > 0:
                out.report(
                    "pr",
                    f"{shown}: pull request #{closed} is closed. "
                    f"Run gh pr reopen {closed}",
                )
                continue
            which = f" #{designated}" if designated else ""
            out.report("pr", f"{shown}: no pull request{which}")
    return out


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
    ssh = ("@" in url and "://" not in url) or url.lower().startswith("ssh://")
    if ssh and re.fullmatch(r"github(?:\.com)?-[a-z0-9_-]+", host):
        return True
    return host in (
        "github.com",
        "ssh.github.com",
        os.environ.get("GH_HOST", "github.com").lower(),
    )
