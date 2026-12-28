"""What a branch asks of a merge, for the merge over REST in ship_cloud.py.

`gh pr merge` refuses by itself while a rule of the base branch is not met.
GitHub's REST API merges for an account that may bypass the rule, without a
word. So the rules and the protection of the base are read here, and a merge
needs every one of them to hold. A rule this file does not know, or cannot
check, stops the merge: then it is the user's.
"""

from __future__ import annotations

from urllib.parse import quote

from ship_judged import clean
from ship_rest import login_of, rollup

# These say nothing about a merge of a pull request.
FREE_RULES = {"deletion", "non_fast_forward", "creation", "branch_name_pattern"}
FREE_ASKS = {"dismiss_stale_reviews_on_push", "dismiss_stale_reviews", "url"}
FREE_ASKS |= {"dismissal_restrictions", "bypass_pull_request_allowances"}
FREE_SETTINGS = {
    "url",
    "protection_url",
    "enforce_admins",
    "allow_force_pushes",
    "allow_deletions",
    "allow_fork_syncing",
    "block_creations",
}
COUNT = "required_approving_review_count"
WRITERS = ("OWNER", "MEMBER", "COLLABORATOR")
PASSED = ("SUCCESS", "NEUTRAL", "SKIPPED")


class Asks:
    """Everything the rules and the protection of one branch ask for."""

    def __init__(self):
        self.approvals, self.contexts = 0, set()
        self.methods, self.linear, self.other = None, False, []

    def reviews(self, asks):
        self.approvals = max(self.approvals, int(asks.get(COUNT) or 0))
        allowed = asks.get("allowed_merge_methods")
        if allowed:
            old = set(allowed) if self.methods is None else self.methods
            self.methods = old & set(allowed)
        known = FREE_ASKS | {COUNT, "allowed_merge_methods"}
        self.other += [name for name, on in asks.items() if on and name not in known]

    def rule(self, rule):
        kind, asks = str(rule["type"]), rule.get("parameters") or {}
        if kind == "pull_request":
            self.reviews(asks)
        elif kind == "required_status_checks":
            self.contexts |= {c["context"] for c in asks["required_status_checks"]}
        elif kind == "required_linear_history":
            self.linear = True
        elif kind not in FREE_RULES:
            self.other.append(kind)

    def setting(self, name, value):
        """One key of the classic branch protection."""
        on = value.get("enabled", True) if isinstance(value, dict) else value
        if not on or name in FREE_SETTINGS:
            return
        if name == "required_pull_request_reviews":
            self.reviews(value)
        elif name == "required_status_checks":
            self.contexts |= set(value.get("contexts") or [])
            self.contexts |= {c["context"] for c in value.get("checks") or []}
        elif name == "required_linear_history":
            self.linear = True
        else:
            self.other.append(name)


def asks_of(rest, base):
    """What `base` asks for. Raises when its rules or protection cannot be read."""
    asks, name = Asks(), quote(base, safe="")
    for rule in rest.pages(f"repos/{rest.repo}/rules/branches/{name}"):
        asks.rule(rule)
    if rest.one(f"repos/{rest.repo}/branches/{name}")["protected"] is not False:
        found = rest.one(f"repos/{rest.repo}/branches/{name}/protection")
        for key, value in found.items():
            asks.setting(key, value)
    return asks


def approvals(rest, number, head):
    """How many people who can write here approve exactly this commit."""
    last = {}
    for review in rest.pages(f"repos/{rest.repo}/pulls/{number}/reviews"):
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            last[login_of(review.get("user"))] = review
    return sum(
        review["state"] == "APPROVED"
        and review.get("commit_id") == head
        and review.get("author_association") in WRITERS
        for review in last.values()
    )


def passed(rest, head):
    """The names of the checks that passed on the commit."""
    return {
        check.get("name") or check.get("context")
        for check in rollup(rest, head)
        if (check.get("conclusion") or check.get("state")) in PASSED
    }


def unmet(rest, base, method, number="", head=""):
    """Why the rules of `base` keep the merge with the user, or ''.

    Reviews and checks are read with `number` and `head`: right before the
    merge, when all of them have to be there.
    """
    asks, where = asks_of(rest, base), clean(base)
    if asks.other:
        what = clean(", ".join(x.replace("_", " ") for x in asks.other))
        return f"{where} has a rule that cannot be checked over REST: {what}"
    if method and asks.linear and method == "merge":
        return f"{where} asks for a linear history, and this is a merge commit"
    if method and asks.methods is not None and method not in asks.methods:
        allowed = clean(", ".join(sorted(asks.methods)) or "none")
        return f"{where} does not take {method} merges (allowed: {allowed})"
    if not head:
        return ""
    if asks.approvals:
        there = approvals(rest, number, head)
        if there < asks.approvals:
            return (
                f"{where} asks for {asks.approvals} approving review(s), and "
                f"{there} on this commit count"
            )
    missing = asks.contexts - passed(rest, head) if asks.contexts else ()
    if missing:
        names = clean(", ".join(sorted(missing)))
        return f"{where} asks for checks that did not pass: {names}"
    return ""
