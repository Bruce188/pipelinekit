"""The merge of ship.py where GitHub answers over its REST API only.

A cloud session is refused GitHub's GraphQL API, which `gh pr merge` needs.
`ship.py merge` reads every gate there as it does anywhere (ship_rest.py gives
the facts) and then merges through REST, here. `gh pr merge` looks at the pull
request once more before it merges, and GitHub's REST API does not: so
`last_look` does. The merge names the commit that was checked, and GitHub
refuses it when the pull request has a newer one.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re
import time

from ship_base import *
from ship_judged import clean
from ship_rest import Failed, Rest

READY = ("clean", "unstable", "has_hooks")
HTTP = re.compile(r"\(HTTP (\d{3})\)")
ODD = (KeyError, TypeError, AttributeError, ValueError)


def rest_of(repo):
    return Rest(["pr", "merge"], repo.root, 60, gh_run)


def command(number, head, method, subject):
    """The gh arguments that merge `number` only while its head is `head`."""
    cmd = ["api", "-X", "PUT", f"repos/{{owner}}/{{repo}}/pulls/{number}/merge"]
    cmd += ["-f", f"sha={head}", "-f", f"merge_method={method}"]
    return [*cmd, "-f", f"commit_title={subject}"] if subject else cmd


def problem(name, detail, state="fail", stop=False):
    return gate(name, state, detail, stop=stop)


def last_look(repo, pr):
    """The pull request as GitHub has it now, or the gate that does not hold."""
    rest, number = rest_of(repo), pr.get("number")
    for look in range(UNKNOWN_LOOKS):
        if look:
            time.sleep(min(poll_seconds(), 3))
        data = rest.one(f"repos/{rest.repo}/pulls/{number}")
        if data["state"] != "open":
            return problem("pr", f"#{number} is no longer open")
        head, base = data["head"]["sha"], data["base"]["ref"]
        if head != repo.head:
            detail = (
                f"the head of #{number} is now {short(head)}, the tested commit is "
                f"{short(repo.head)}: pull and test again"
            )
            return problem("current", detail)
        if base != pr.get("baseRefName"):
            detail = f"#{number} now goes into {clean(base)}: run ship.py merge again"
            return problem("pr", detail)
        if data["draft"]:
            return problem("draft", f"#{number} is a draft")
        ready = data["mergeable_state"]
        if ready in READY:
            return None
        if ready not in (None, "", "unknown"):
            detail = f"GitHub says #{number} cannot be merged now: {clean(str(ready))}"
            return problem("review", detail, stop=ready == "blocked")
    detail = (
        f"GitHub has not said whether #{number} can be merged: run ship.py merge again"
    )
    return problem("mergeable", detail, "pending")


def merged_here(repo, number):
    """True when the pull request is merged at the commit that was checked."""
    rest = rest_of(repo)
    data = rest.one(f"repos/{rest.repo}/pulls/{number}")
    return bool(data["merged"]) and data["head"]["sha"] == repo.head


def merge(repo, pr, method, subject):
    """Merge the pull request at the checked commit; None, or why it did not."""
    number = pr.get("number")
    try:
        found = last_look(repo, pr)
    except (Failed, *ODD) as exc:
        return problem("pr", f"cannot read #{number} right before the merge: {exc}")
    if found:
        return found
    rc, out, err = repo.gh(*command(number, repo.head, method, subject), timeout=120)
    try:
        if not rc and json.loads(out)["merged"] is True:
            return None
    except ODD:
        pass
    why = clean(said(err or out, rc)).rstrip(".")
    code = HTTP.search(err or "")
    if code and code[1].startswith("4"):
        return problem("merge", f"GitHub refused the merge of #{number}: {why}")
    # No clear answer: the merge may have gone through all the same.
    try:
        if merged_here(repo, number):
            return None
    except (Failed, *ODD):
        detail = (
            f"no clear answer to the merge of #{number} ({why}): look at it on GitHub"
        )
        return problem("merge", detail)
    return problem("merge", f"the merge of #{number} failed: {why}")
