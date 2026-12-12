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
on GitHub (github.com, or the host in $GH_HOST). The check fails open: without
gh, or when gh fails or gives no answer within TIMEOUT seconds, the push goes on
and one line says the check was skipped and why. Human override:
ALLOW_PR_MERGE_PUSH=1, logged as an override. Exit 3 refuses; any other exit
lets the push through. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from urllib.parse import urlsplit

HOOK = "pre-push"
RULE = "pre-push.pr-merged-by-push"
OVERRIDE = "pre-push.allow-pr-merge"
SKIPPED = "pre-push.pr-check-skipped"
REFUSE = 3
TIMEOUT = 5
LIMIT = 100  # open pull requests read per pushed branch
GITHUB = {"github.com", "www.github.com", "ssh.github.com"}
PART = r"(?!\.)[A-Za-z0-9_.-]{1,100}"
OWNER_REPO = re.compile(rf"{PART}/{PART}")
SCP = re.compile(r"(?:[^@/:]+@)?([^/:]+):(.*)")  # [user@]host:owner/repo.git
OID = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
NOT_PLAIN = re.compile(r"[^A-Za-z0-9._/+@-]")


class Skip(Exception):
    """The check could not be made; the push goes on."""


def github_repo(url: str, extra_host: str = "") -> str:
    """owner/name of a GitHub remote URL (host/owner/name on $GH_HOST), else ''."""
    url = (url or "").strip()
    if "://" in url:
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http", "ssh", "git"):
            return ""
        try:
            host = (parts.hostname or "").lower()
        except ValueError:
            return ""
        path = parts.path
    else:
        found = SCP.fullmatch(url)
        if not found:
            return ""
        host, path = found.group(1).lower(), found.group(2)
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not OWNER_REPO.fullmatch(path):
        return ""
    if host in GITHUB:
        return path
    extra = extra_host.strip().lower()
    if extra and host == extra:
        return f"{host}/{path}"
    return ""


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
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    return " ".join((lines[0] if lines else "no message").split())[:200]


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
    try:
        p = subprocess.run(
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


def skipped(why: str, logged: bool = True) -> int:
    print(
        f"pre-push: open pull request check skipped: {why}; "
        f"the push goes on [{SKIPPED}]",
        file=sys.stderr,
    )
    if logged:
        log("error", SKIPPED, why)
    return 0


def check(argv: list[str], stdin: str) -> int:
    url = argv[1] if len(argv) > 1 else ""
    repo = github_repo(url, os.environ.get("GH_HOST", ""))
    refs = pushed(stdin)
    if not repo or not refs:
        return 0
    hits = []
    try:
        for branch, tip in refs:
            for pr in open_prs(repo, branch):
                if holds(tip, pr.get("headRefOid")):
                    hits.append((branch, pr))
    except Skip as err:
        return skipped(str(err), logged="not installed" not in str(err))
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
            f"(git merge {base} on {head}), never the other "
            f"way round (humans: ALLOW_PR_MERGE_PUSH=1) [{RULE}]",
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
