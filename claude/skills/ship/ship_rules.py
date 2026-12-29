"""What a branch asks of a merge, for the merge over REST in ship_cloud.py.

`gh pr merge` refuses by itself while a rule of the base branch is not met.
GitHub's REST API merges for an account that may bypass the rule, without a
word. So the rules and the protection of the base are read here, and a merge
needs every one of them to hold. A rule this file does not know, or cannot
check, stops the merge: then it is the user's.
"""

from __future__ import annotations

from urllib.parse import quote

from ship_gates import sort_checks
from ship_judged import clean
from ship_rest import Failed, protected, review_count, reviews_of, rollup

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


class Asks:
    """Everything the rules and the protection of one branch ask for."""

    def __init__(self):
        self.approvals, self.contexts = 0, set()
        self.methods, self.linear, self.other = None, False, []

    def reviews(self, asks):
        self.approvals = max(self.approvals, review_count(asks))
        allowed = asks.get("allowed_merge_methods")
        if allowed is not None and (not isinstance(allowed, list) or not allowed):
            raise Failed("unreadable allowed merge methods")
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
            checks = asks["required_status_checks"]
            if not isinstance(checks, list) or not checks:
                raise Failed("missing required checks")
            self.contexts.update(c["context"] for c in checks)
        elif kind == "required_linear_history":
            self.linear = True
        elif kind not in FREE_RULES:
            self.other.append(kind)

    def setting(self, name, value):
        """One key of the classic branch protection."""
        if name in FREE_SETTINGS or value is None:
            return
        if name == "required_pull_request_reviews":
            self.reviews(value)
        elif name == "required_status_checks":
            if not {"contexts", "checks"}.intersection(value):
                raise Failed("missing required checks")
            contexts, checks = value.get("contexts", []), value.get("checks", [])
            if not isinstance(contexts, list) or not isinstance(checks, list):
                raise Failed("unreadable required checks")
            if not contexts and not checks:
                raise Failed("empty required checks")
            self.contexts.update(contexts)
            self.contexts.update(c["context"] for c in checks)
        elif (
            isinstance(value, dict)
            and "enabled" in value
            and type(value["enabled"]) is not bool
        ):
            raise Failed("unreadable branch protection setting")
        elif (
            value is False or isinstance(value, dict) and value.get("enabled") is False
        ):
            return
        elif name == "required_linear_history":
            self.linear = True
        else:
            self.other.append(name)


def asks_of(rest, base):
    """What `base` asks for. Raises when its rules or protection cannot be read."""
    asks, name = Asks(), quote(base, safe="")
    for rule in rest.pages(f"repos/{rest.repo}/rules/branches/{name}"):
        asks.rule(rule)
    if protected(rest, name):
        found = rest.one(f"repos/{rest.repo}/branches/{name}/protection")
        if not found.keys() - FREE_SETTINGS:
            raise Failed("empty branch protection")
        for key, value in found.items():
            asks.setting(key, value)
    return asks


def approvals(rest, number, head):
    """How many people who can write here approve exactly this commit."""
    last = dict(reviews_of(rest, number))
    return sum(
        review["state"] == "APPROVED"
        and review.get("commit_id") == head
        and review.get("author_association") in WRITERS
        for review in last.values()
    )


def missing_checks(rest, head, required):
    passed, _, pending = sort_checks(rollup(rest, head))
    for check in pending:
        name = check.get("name") or check.get("context")
        if name in required:
            raise Failed(f"check {name} is still running")
    return required - {c.get("name") or c.get("context") for c in passed}


def unmet(rest, base, method, number="", head="", required=None):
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
    if required is not None:
        required.update(asks.contexts)
    missing = missing_checks(rest, head, asks.contexts) if asks.contexts else ()
    if missing:
        names = clean(", ".join(sorted(missing)))
        return f"{where} asks for checks that did not pass: {names}"
    return ""
