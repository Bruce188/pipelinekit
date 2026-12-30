#!/usr/bin/env python3
"""/kit protect: a GitHub ruleset that keeps force pushes and deletion off the
default branch of the repository in the current directory.

Usage:
  protect.py plan    say what would change; changes nothing
  protect.py apply OWNER/NAME   create the ruleset if still needed

The ruleset targets the default branch, refuses its deletion and any push that
is not a fast-forward, wants every change through a pull request (no approval
needed) and lets nobody bypass it. Running `apply` again changes nothing and
says so. The last line of the output says what happened:
`Already protected: ...`, `No ruleset doing all of this ... Apply with: ...`,
`Created ruleset ...`, `Outcome unknown: ...` or `Cannot protect: ...`.

check.py uses state() for its warning about an unprotected default branch.
Stdlib only; talks to GitHub through `gh`.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from urllib.parse import quote

sys.dont_write_bytecode = True

NAME = "Protect default branch"
RULES = ("deletion", "non_fast_forward", "pull_request")
RULESET = {
    "name": NAME,
    "target": "branch",
    "enforcement": "active",
    "bypass_actors": [],
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "rules": [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {
            "type": "pull_request",
            "parameters": {
                "required_approving_review_count": 0,
                "dismiss_stale_reviews_on_push": False,
                "require_code_owner_review": False,
                "require_last_push_approval": False,
                "required_review_thread_resolution": False,
            },
        },
    ],
}
WHAT = (
    "refuses force pushes to the default branch and its deletion, and wants "
    "every change through a pull request; nobody may "
    "bypass it"
)
TIMEOUT = 20
SHOWN = re.compile(r"[^\x20-\x7e]")


class Refused(Exception):
    """gh could not do it; the text says why."""


def shown(text: object, limit: int = 120) -> str:
    """One line of plain characters: names come from GitHub."""
    return SHOWN.sub("", str(text))[:limit]


def gh(*args: str, stdin: str | None = None, timeout: int = TIMEOUT) -> object:
    """The JSON gh prints for `gh ARGS`. Refused when it fails."""
    if not shutil.which("gh"):
        raise Refused(
            "gh is not installed. Next: install gh from https://cli.github.com/."
        )
    env = dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    try:
        p = subprocess.run(
            ["gh", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Refused(
            f"gh did not answer ({type(exc).__name__}). Next: try again."
        ) from None
    if p.returncode != 0:
        lines = (p.stderr or p.stdout).strip().splitlines() or ["no message"]
        message = f"gh {args[0]} failed: {shown(lines[-1], 200)}"
        if re.search(r"\bHTTP (403|404)\b", " ".join(lines)):
            message += (
                ". Next: run gh auth login as a repository admin or check "
                "that your plan includes rulesets."
            )
        raise Refused(message)
    try:
        return json.loads(p.stdout or "null")
    except ValueError:
        raise Refused(f"gh {args[0]} gave no JSON") from None


def repository(timeout: int = TIMEOUT) -> tuple[str, str, bool]:
    """(owner/name, default branch, viewer is an admin) of the repository here."""
    data = gh(
        "repo",
        "view",
        "--json",
        "nameWithOwner,defaultBranchRef,viewerPermission",
        timeout=timeout,
    )
    if not isinstance(data, dict):
        raise Refused("gh repo view gave no repository")
    name = data.get("nameWithOwner")
    branch = as_dict(data.get("defaultBranchRef")).get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
        raise Refused("gh repo view gave no repository name")
    if not isinstance(branch, str) or not branch:
        raise Refused("the repository has no default branch yet")
    return name, branch, data.get("viewerPermission") == "ADMIN"


def covers(ruleset: object, branch: str) -> bool:
    """Does an active ruleset refuse deletion and force pushes of `branch`,
    want a pull request, and let nobody past?"""
    if not isinstance(ruleset, dict):
        return False
    if ruleset.get("target") != "branch" or ruleset.get("enforcement") != "active":
        return False
    if ruleset.get("bypass_actors") or ruleset.get("current_user_can_bypass") not in (
        None,
        "never",
    ):
        return False
    ref = as_dict(as_dict(ruleset.get("conditions")).get("ref_name"))
    names = {"~DEFAULT_BRANCH", "~ALL", f"refs/heads/{branch}"}
    if not names & set(ref.get("include") or []):
        return False
    for p in ref.get("exclude") or []:  # ref patterns are fnmatch globs
        if p in names or (
            isinstance(p, str) and fnmatch.fnmatchcase(f"refs/heads/{branch}", p)
        ):
            return False
    types = {r.get("type") for r in ruleset.get("rules") or [] if isinstance(r, dict)}
    return set(RULES) <= types


def existing(name: str, branch: str) -> str:
    """The name of a ruleset that already does what this one would, or "".
    Refused when a ruleset of this name is there but does less: GitHub would
    refuse a second one with the same name."""
    found = gh("api", f"repos/{name}/rulesets?includes_parents=true&per_page=100")
    ours = False
    for entry in found if isinstance(found, list) else []:
        if not isinstance(entry, dict):
            continue
        ours = ours or entry.get("name") == NAME
        rid = entry.get("id")
        if entry.get("target") != "branch":
            continue
        if not isinstance(rid, int) or isinstance(rid, bool):
            continue
        if covers(gh("api", f"repos/{name}/rulesets/{rid}"), branch):
            return shown(entry.get("name") or f"#{rid}")
    if ours:
        raise Refused(
            f"ruleset {NAME!r} exists but is disabled or changed; enable or fix "
            "it under Settings > Rules > Rulesets"
        )
    return ""


def state(timeout: int = TIMEOUT) -> tuple[str, str, str, bool]:
    """(state, owner/name, default branch, viewer is an admin) for check.py.
    `protected` when GitHub refuses force pushes to and deletion of the branch,
    `open` when it does not. Refused when gh cannot tell, also when it cannot read
    the branch protection (only admins may)."""
    name, branch, admin = repository(timeout)
    at = f"repos/{name}/branches/{quote(branch, safe='')}"
    rules = gh(
        "api", f"repos/{name}/rules/branches/{quote(branch, safe='')}", timeout=timeout
    )
    shown_as = (shown(name), shown(branch), admin)
    needed = {"deletion", "non_fast_forward"}
    if not isinstance(rules, list):
        raise Refused("could not read branch rules")
    # Only the ruleset detail says whether these rules bind the current user.
    types = {as_dict(rule).get("type") for rule in rules}
    if needed <= types:
        checked = {}
        for rule in rules:
            kind = as_dict(rule).get("type")
            if kind not in needed:
                continue
            rid = rule.get("ruleset_id")
            if not isinstance(rid, int) or isinstance(rid, bool):
                raise Refused("branch rule has no ruleset id")
            if rid not in checked:
                detail = gh("api", f"repos/{name}/rulesets/{rid}", timeout=timeout)
                if not isinstance(detail, dict) or not detail:
                    raise Refused(f"could not read ruleset {rid}")
                checked[rid] = detail.get("current_user_can_bypass", "never") == "never"
            if checked[rid]:
                needed.remove(kind)
                if not needed:
                    return ("protected", *shown_as)
    info = gh("api", at, timeout=timeout)
    if isinstance(info, dict) and info.get("protected") is True:
        try:
            prot = gh("api", f"{at}/protection", timeout=timeout)
        except Refused as exc:  # GitHub answers 404 when there is none
            if "Branch not protected" in str(exc):
                return ("open", *shown_as)
            raise  # not an admin, a timeout, a server error: it cannot tell
        allowed = ("allow_force_pushes", "allow_deletions")
        if isinstance(prot, dict) and not any(
            as_dict(prot.get(k)).get("enabled") for k in allowed
        ):
            return ("protected", *shown_as)
    return ("open", *shown_as)


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def plan() -> int:
    name, branch, _ = repository()
    found = existing(name, branch)
    if found:
        print(
            f"Already protected: ruleset {found!r} on {name} {WHAT}. Nothing to change."
        )
        return 0
    print(
        f"Would create the ruleset {NAME!r} on {name}: it {WHAT}. "
        "The new rule requires no approvals."
    )
    # The branch can still refuse force pushes and deletion: see state().
    print(
        f"No ruleset doing all of this on {name} ({shown(branch)}). "
        f"Apply with: python3 {shlex.quote(os.path.abspath(__file__))} apply {name}"
    )
    return 0


def apply(expected: str) -> int:
    name, branch, _ = repository()
    if name != expected:
        raise Refused(
            f"expected {shown(expected)}, found {name}. Next: run protect.py plan."
        )
    found = existing(name, branch)
    if found:
        print(
            f"Already protected: ruleset {found!r} on {name} {WHAT}. Nothing changed."
        )
        return 0
    try:
        made = gh(
            "api",
            "--method",
            "POST",
            f"repos/{name}/rulesets",
            "--input",
            "-",
            stdin=json.dumps(RULESET),
        )
    except Refused as exc:
        # A lost response can mean the write succeeded. Never retry the POST.
        try:
            found = existing(name, branch)
        except Refused:
            found = ""
        if found:
            print(f"Created ruleset {found!r} on {name} ({shown(branch)}): it {WHAT}.")
            return 0
        if re.search(r"\bHTTP 4\d\d\b", str(exc)):
            raise  # GitHub said no: nothing was created
        reason = str(exc).partition(" Next:")[0].rstrip(".")
        print(f"Outcome unknown: {reason}. Next: run protect.py plan to check {name}.")
        return 1
    rid = made.get("id") if isinstance(made, dict) else None
    print(
        f"Created ruleset {NAME!r} (id {shown(rid)}) on {name} ({shown(branch)}): "
        f"it {WHAT}."
    )
    return 0


def main(argv: list[str]) -> int:
    if argv != ["plan"] and not (len(argv) == 2 and argv[0] == "apply"):
        print("usage: protect.py plan | apply OWNER/NAME", file=sys.stderr)
        return 2
    try:
        return plan() if argv == ["plan"] else apply(argv[1])
    except Refused as exc:
        print(f"Cannot protect: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
