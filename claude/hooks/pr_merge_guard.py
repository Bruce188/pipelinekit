#!/usr/bin/env python3
"""pre-push: refuse a push that would make GitHub close an open pull request as merged.

GitHub marks a pull request as merged, and closes it for good, as soon as its
base branch holds its head commit. A stack update that merges in the wrong
direction (each base takes in the branch built on it) does exactly that on a
plain push. For each pushed branch X this asks gh for the open pull requests
into X and refuses when the new tip of X holds the head commit of one of them.

  pr_merge_guard.py REMOTE URL < refs      (called by claude/git-hooks/pre-push)

stdin holds the lines git gives pre-push: <local ref> <local sha> <remote ref>
<remote sha>. Deletions and tags are not checked, nor is a remote that is not
on GitHub (github.com, or the host in $GH_HOST). An ssh host alias is resolved
with `ssh -G`; one that names github but does not resolve to it is skipped with
a line saying so. gh is always given the host (--repo github.com/owner/name),
and $GH_HOST is kept from it for a github.com remote. The check fails open:
without gh, when gh fails or gives no answer within TIMEOUT seconds, or when a
branch has more than LIMIT open pull requests into it, that branch is not
checked, nor are the branches after it (gh is not asked again), and one line
says so and why; the push goes on unless a branch checked before holds an
open pull request's head. Human override:
ALLOW_PR_MERGE_PUSH=1, logged as an override. Exit 3 refuses; any other exit
lets the push through. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from urllib.parse import quote, urlsplit

HOOK = "pre-push"
RULE = "pre-push.pr-merged-by-push"
OVERRIDE = "pre-push.allow-pr-merge"
SKIPPED = "pre-push.pr-check-skipped"
REFUSE = 3
TIMEOUT = 5
SSH_TIMEOUT = 2
LIMIT = 1000  # open pull requests read per pushed branch
PAGE = 100  # and per page of GitHub's REST API
# What gh says where a session has no GraphQL API, which `gh pr` needs.
NO_GRAPHQL = re.compile(r"graphql[^\n]{0,80}not available", re.I)
GITHUB = {"github.com", "www.github.com", "ssh.github.com"}
PART = r"(?!\.)[A-Za-z0-9_.-]{1,100}"
OWNER_REPO = re.compile(rf"{PART}/{PART}")
SCP = re.compile(r"(?:[^@/:]+@)?([^/:]+):(.*)")  # [user@]host:owner/repo.git
OID = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
NOT_PLAIN = re.compile(r"[^A-Za-z0-9._/+@-]")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class Skip(Exception):
    """The check could not be made; the push goes on."""


def split_url(url: str) -> tuple[str, str, bool]:
    """(host, owner/name, over ssh) of a remote URL; ('', '', False) if not one."""
    url = (url or "").strip()
    if "://" in url:
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http", "ssh", "git"):
            return "", "", False
        try:
            host = (parts.hostname or "").lower()
        except ValueError:
            return "", "", False
        path, ssh = parts.path, parts.scheme == "ssh"
    else:
        found = SCP.fullmatch(url)
        if not found:
            return "", "", False
        host, path, ssh = found.group(1).lower(), found.group(2), True
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not host or not OWNER_REPO.fullmatch(path):
        return "", "", False
    return host, path, ssh


def on_host(host: str, path: str, extra_host: str) -> str:
    if host in GITHUB:
        return f"github.com/{path}"
    extra = extra_host.strip().lower()
    if extra and host == extra:
        return f"{host}/{path}"
    return ""


def github_repo(url: str, extra_host: str = "") -> str:
    """host/owner/name of a GitHub remote URL (github.com or $GH_HOST), else ''."""
    host, path, _ = split_url(url)
    return on_host(host, path, extra_host) if host else ""


def ssh_hostname(alias: str) -> str:
    """The host ssh connects to for `alias` (its ssh config), else ''."""
    if alias.startswith("-"):
        return ""
    try:
        p = subprocess.run(
            ["ssh", "-G", alias],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=SSH_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in p.stdout.splitlines() if p.returncode == 0 else []:
        key, _, value = line.strip().partition(" ")
        if key.lower() == "hostname":
            return value.strip().lower()
    return ""


def resolve(url: str, extra_host: str = "") -> tuple[str, str]:
    """(host/owner/name, '') of a GitHub remote, ssh aliases resolved.

    ('', why) for a remote that looks meant for GitHub but is not checked,
    ('', '') for any other remote.
    """
    host, path, ssh = split_url(url)
    if not host:
        return "", ""
    found = on_host(host, path, extra_host)
    if found or not ssh:
        return found, ""
    real = ssh_hostname(host)
    found = on_host(real, path, extra_host) if real else ""
    if found:
        return found, ""
    if "github" in host:
        return "", (
            f"the ssh host {plain(host)} is not github.com nor $GH_HOST "
            "(ssh -G did not resolve it to one)"
        )
    return "", ""


def pushed(text: str) -> list[tuple[str, str]]:
    """(remote branch, new tip) of each branch the push creates or updates."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        _lref, tip, rref, _old = parts
        if not rref.startswith("refs/heads/") or not tip.strip("0"):
            continue
        out.append((rref[len("refs/heads/") :], tip))
    return out


def plain(text: object) -> str:
    """A name from GitHub as it may be printed: odd characters become '?'."""
    return NOT_PLAIN.sub("?", str(text))[:80]


def first_line(text: str) -> str:
    """The first line of gh's message, control characters replaced."""
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    line = " ".join((lines[0] if lines else "no message").split())
    return CONTROL.sub("?", line)[:200]


def open_prs(repo: str, base: str) -> list[dict]:
    """The open pull requests into `base` (raises Skip when gh cannot say)."""
    cmd = [
        "gh",
        "pr",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--base",
        base,
        "--json",
        "number,headRefName,headRefOid",
        "--limit",
        str(LIMIT),
    ]
    env = dict(os.environ, GH_PROMPT_DISABLED="1", NO_COLOR="1")
    if repo.startswith("github.com/"):
        env.pop("GH_HOST", None)  # --repo names the host; GH_HOST must not move it
    p = run_gh(cmd, env)
    if p.returncode and NO_GRAPHQL.search(p.stderr or ""):
        return open_prs_rest(repo, base, env)
    return rows(p)


def run_gh(cmd: list[str], env: dict) -> subprocess.CompletedProcess:
    """What gh answered (raises Skip when it gave no answer)."""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT,
            stdin=subprocess.DEVNULL,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        raise Skip("gh is not installed") from None
    except subprocess.TimeoutExpired:
        raise Skip(f"gh gave no answer within {TIMEOUT} s") from None
    except OSError as err:
        raise Skip(f"gh could not run: {err.strerror or err}") from None


def open_prs_rest(repo: str, base: str, env: dict) -> list[dict]:
    """open_prs in a cloud session, where only `gh api` answers."""
    host, _, name = repo.partition("/")
    more = [] if host == "github.com" else ["--hostname", host]
    path = f"repos/{name}/pulls?state=open&base={quote(base, safe='')}"
    out: list[dict] = []
    for page in range(1, LIMIT // PAGE + 1):
        where = f"{path}&per_page={PAGE}&page={page}"
        found = rows(run_gh(["gh", "api", *more, where], env))
        for pr in found:
            head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
            names = {"headRefName": head.get("ref"), "headRefOid": head.get("sha")}
            out.append({"number": pr.get("number"), **names})
        if len(found) < PAGE:
            break
    return out


def rows(p: subprocess.CompletedProcess) -> list[dict]:
    """The entries of the list gh printed (raises Skip when it is none)."""
    if p.returncode:
        raise Skip(f"gh failed: {first_line(p.stderr or p.stdout)}")
    try:
        data = json.loads(p.stdout)
    except ValueError:
        data = None
    if not isinstance(data, list):
        raise Skip("gh gave an answer the check could not read")
    return [pr for pr in data if isinstance(pr, dict)]


def holds(tip: str, oid: object) -> bool:
    """The commit `tip` has `oid` in its history."""
    if not isinstance(oid, str) or not OID.fullmatch(oid):
        return False
    p = subprocess.run(
        ["git", "merge-base", "--is-ancestor", oid, tip],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )
    return p.returncode == 0


def log(kind: str, rule: str, reason: str) -> None:
    """One line in the kit's event log; never fails."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import kitlog

        kitlog.log(HOOK, kind, rule, reason)
    except Exception:  # noqa: BLE001 - logging must not change the decision
        pass


def skipped(why: str, logged: bool = True, goes_on: bool = True) -> int:
    tail = "; the push goes on" if goes_on else ""
    print(
        f"pre-push: open pull request check skipped: {why}{tail} [{SKIPPED}]",
        file=sys.stderr,
    )
    if logged:
        log("error", SKIPPED, why)
    return 0


def check(argv: list[str], stdin: str) -> int:
    url = argv[1] if len(argv) > 1 else ""
    remote = argv[0] if argv and argv[0] != url else ""
    refs = pushed(stdin)
    if not refs:
        return 0
    repo, note = resolve(url, os.environ.get("GH_HOST", ""))
    if note:
        return skipped(note, logged=False)
    if not repo:
        return 0
    hits, skips = [], []
    for i, (branch, tip) in enumerate(refs):
        try:
            prs = open_prs(repo, branch)
        except Skip as err:
            # gh missing, failing or slow fails the same way for every branch
            # left: one line names them all, and gh is not asked again.
            left = ", ".join(plain(b) for b, _ in refs[i:])
            skips.append(f"{err} ({left} not checked)")
            break
        found = [(branch, pr) for pr in prs if holds(tip, pr.get("headRefOid"))]
        if not found and len(prs) >= LIMIT:
            skips.append(
                f"{plain(branch)} has {LIMIT} or more open pull requests into "
                f"it and only the first {LIMIT} were read"
            )
        hits += found
    # The branches that could not be checked are skipped on one line; a hit on
    # a branch checked before still refuses.
    for why in skips:
        skipped(why, logged="not installed" not in why, goes_on=not hits)
    if not hits:
        return 0
    override = os.environ.get("ALLOW_PR_MERGE_PUSH") == "1"
    for branch, pr in hits:
        number, head, base = (
            plain(pr.get("number")),
            plain(pr.get("headRefName")),
            plain(branch),
        )
        what = f"pull request #{number} ({head} into {base})"
        where = f"{plain(remote)}/{base}" if remote else "its remote copy"
        if override:
            print(
                f"pre-push: ALLOW_PR_MERGE_PUSH=1: this push closes {what} as merged",
                file=sys.stderr,
            )
            log(
                "override",
                OVERRIDE,
                f"ALLOW_PR_MERGE_PUSH=1 let a push close #{number}",
            )
            continue
        print(
            f"pre-push: push to {base} refused: its new tip holds the head of "
            f"open {what}, so GitHub would close it as merged. Bring a stack up "
            "to date by merging each base into the branch built on it "
            f"(git merge {base} on {head}), never the other way round: undo the "
            f"merge on {base} (git branch -f {base} {where} when it holds no "
            "other work), then run python3 ~/.claude/skills/ship/ship_stack.py "
            f"update {head} "
            f"(humans: ALLOW_PR_MERGE_PUSH=1) [{RULE}]",
            file=sys.stderr,
        )
    if override:
        return 0
    log(
        "block",
        RULE,
        f"push to {plain(hits[0][0])} would close "
        f"#{plain(hits[0][1].get('number'))} as merged",
    )
    return REFUSE


def main(argv: list[str], stdin: str) -> int:
    try:
        return check(argv, stdin)
    except Exception as err:  # noqa: BLE001 - fail open on a bug in the guard
        return skipped(f"the check itself failed ({type(err).__name__})")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.read()))
