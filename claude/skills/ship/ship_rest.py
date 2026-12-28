"""The read-only gh calls of the kit over GitHub's REST API.

`gh pr`, `gh issue` and `gh repo` ask GitHub's GraphQL API. A cloud session is
refused that API and only `gh api` answers there. `call` runs the gh command as
it is; when gh says that GraphQL is refused, it reads the same facts with
`gh api` and gives them back in the shape gh would have printed. Everywhere
else nothing changes: any other failure of gh stays the failure it was.

Two facts have no REST form. The issues GitHub links to a pull request are
given as none, and the review decision is worked out from the reviews and the
branch rules, leaning towards "a review is required". `ship.py merge` never
merges on these answers: it refuses while GraphQL is refused.

One call that writes is served too, `gh issue create`: the judge loop opens an
issue for each item it leaves. A refused call has created nothing, so it is not
opened twice. The text goes to gh in a file, never through a shell.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from urllib.parse import quote

REFUSED = re.compile(
    r"graphql[^\n]{0,80}not available|http 403[^\n]{0,20}graphql", re.I
)
# Set once gh has said so: the next read goes to the REST API at once.
SEEN = {"refused": False}
MAX_PAGES = 20
PER_PAGE = 100
PERMISSIONS = (
    ("admin", "ADMIN"),
    ("maintain", "MAINTAIN"),
    ("push", "WRITE"),
    ("triage", "TRIAGE"),
    ("pull", "READ"),
)
NO_NUMBER = (
    "GraphQL: Could not resolve to an issue or pull request with the number of {}."
)


class Failed(Exception):
    """A REST read that gave no answer; the text is what gh said."""


def rest_only():
    """True once gh has said in this run that it has no GraphQL API here."""
    return SEEN["refused"]


def refused(text):
    """True when gh says that this session has no GraphQL API."""
    return bool(REFUSED.search(text or ""))


def run_gh(args, cwd, timeout):
    """(exit code, stdout, stderr), never raising."""
    try:
        p = subprocess.run(
            ["gh", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return 127, "", "gh is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"gh gave no answer within {timeout} s"
    except OSError as exc:
        return 126, "", f"gh could not run: {exc.strerror or exc}"
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def call(args, cwd=None, timeout=30, run=run_gh):
    """The gh command `args`, over REST where GraphQL is refused."""
    args = [str(a) for a in args]
    known = args[:2] in FORMS
    if not (known and SEEN["refused"]):
        rc, out, err = run(args, cwd, timeout)
        if not rc or not refused(f"{err} {out}"):
            return rc, out, err
        SEEN["refused"] = True
        if not known:
            return rc, out, err
    return over_rest(args, cwd, timeout, run)


def over_rest(args, cwd, timeout, run):
    rest = Rest(args, cwd, timeout, run)
    try:
        found = HANDLERS[tuple(args[:2])](rest)
    except Failed as exc:
        return 1, "", str(exc)
    except (KeyError, TypeError, AttributeError, ValueError):
        return 1, "", "unreadable answer from gh api"
    if isinstance(found, str):
        return 0, found, ""
    return 0, json.dumps(found), ""


# ---------------------------------------------------------------- arguments

VALUED = [
    "--json",
    "--jq",
    "--repo",
    "--state",
    "--head",
    "--base",
    "--limit",
    "--label",
    "--author",
    "--search",
    "--title",
    "--body-file",
    "--assignee",
    "--body",
]


class Rest:
    """One gh command: its options, and the REST reads that answer it."""

    def __init__(self, args, cwd, timeout, run):
        self.cwd, self.timeout, self.run = cwd, timeout, run
        self.words, self.options, self.labels = [], {}, []
        rest = list(args[2:])
        while rest:
            word = rest.pop(0)
            name, eq, value = word.partition("=")
            if name not in VALUED:
                self.words.append(word)
                continue
            if not eq:
                value = rest.pop(0) if rest else ""
            if name == "--label":
                self.labels.append(value)
            self.options[name] = value
        fields = self.options.get("--json", "")
        self.fields = [f for f in fields.split(",") if f]
        named = self.options.get("--repo") or ""
        if not named and args[:2] == ["repo", "view"] and self.words:
            named = self.words[0]
        parts = named.split("/")
        self.host = parts[0] if len(parts) == 3 else ""
        self.owner = parts[-2] if len(parts) >= 2 else "{owner}"
        self.repo = f"{self.owner}/{parts[-1] if len(parts) >= 2 else '{repo}'}"

    def api(self, path, *more):
        """The JSON answer of `gh api <path>`; Failed when there is none."""
        host = ["--hostname", self.host] if self.host else []
        rc, out, err = self.run(["api", *host, path, *more], self.cwd, self.timeout)
        if rc:
            raise Failed(" ".join((err or out).split())[:300] or f"gh api: exit {rc}")
        try:
            return json.loads(out)
        except ValueError:
            raise Failed("unreadable answer from gh api") from None

    def one(self, path):
        data = self.api(path)
        if not isinstance(data, dict):
            raise Failed("unreadable answer from gh api")
        return data

    def pages(self, path, key="", most=MAX_PAGES):
        """Every entry of a listing, page by page. A listing longer than the
        pages read is a failure: half a list must not pass for the whole."""
        out = []
        sign = "&" if "?" in path else "?"
        for page in range(1, most + 1):
            data = self.api(f"{path}{sign}per_page={PER_PAGE}&page={page}")
            rows = data.get(key) if key and isinstance(data, dict) else data
            if not isinstance(rows, list):
                raise Failed("unreadable answer from gh api")
            out += [row for row in rows if isinstance(row, dict)]
            if len(rows) < PER_PAGE:
                return out
        raise Failed(f"gh api: more than {most * PER_PAGE} entries")

    def pick(self, values):
        """The fields the command asked for; a field with no REST form fails."""
        unknown = [f for f in self.fields if f not in values]
        if unknown:
            raise Failed(f"no REST form for the field {unknown[0]}")
        return {f: got(values[f]) for f in self.fields}


def got(value):
    return value() if callable(value) else value


def login_of(data):
    return (data or {}).get("login") or ""


def names(rows):
    return [{"name": row.get("name")} for row in rows or [] if isinstance(row, dict)]


# ---------------------------------------------------------------- pull requests


def pr_state(data):
    if data.get("merged_at"):
        return "MERGED"
    return "OPEN" if data.get("state") == "open" else "CLOSED"


def pr_fields(rest, data):
    head, base = data["head"], data["base"]
    of = (head.get("repo") or {}).get("full_name")
    values = {
        "number": data["number"],
        "url": data.get("html_url"),
        "title": data.get("title"),
        "body": data.get("body") or "",
        "state": pr_state(data),
        "isDraft": bool(data.get("draft")),
        "isCrossRepository": of != (base.get("repo") or {}).get("full_name"),
        "baseRefName": base["ref"],
        "headRefName": head["ref"],
        "headRefOid": head["sha"],
        "author": {"login": login_of(data.get("user"))},
        "labels": names(data.get("labels")),
        "closingIssuesReferences": [],
    }
    if "mergeable_state" not in data:  # a row of a listing has less in it
        return values
    can = {True: "MERGEABLE", False: "CONFLICTING"}.get(data.get("mergeable"))
    values.update(
        mergeable=can or "UNKNOWN",
        mergeStateStatus=str(data["mergeable_state"] or "unknown").upper(),
        reviewRequests=[
            {"login": login_of(u)} for u in data.get("requested_reviewers") or []
        ]
        + [
            {"name": t.get("name"), "slug": t.get("slug")}
            for t in data.get("requested_teams") or []
        ],
        reviewDecision=lambda: review_decision(rest, data),
        statusCheckRollup=lambda: rollup(rest, head["sha"]),
    )
    return values


def review_decision(rest, data):
    """What the reviews and the rules of the base branch add up to."""
    last = {}
    for review in rest.pages(f"repos/{rest.repo}/pulls/{data['number']}/reviews"):
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            last[login_of(review.get("user"))] = review["state"]
    if "CHANGES_REQUESTED" in last.values():
        return "CHANGES_REQUESTED"
    if not needs_review(rest, data["base"]["ref"]):
        return ""
    ready = data.get("mergeable_state") in ("clean", "unstable", "has_hooks")
    if ready and "APPROVED" in last.values():
        return "APPROVED"
    return "REVIEW_REQUIRED"


def needs_review(rest, base):
    """A rule or the protection of the base branch asks for a review; a
    protection that cannot be read counts as one that does."""
    name = quote(base, safe="")
    for rule in rest.pages(f"repos/{rest.repo}/rules/branches/{name}"):
        asks = (rule.get("parameters") or {}).get("required_approving_review_count")
        if rule.get("type") == "pull_request" and asks:
            return True
    if not rest.one(f"repos/{rest.repo}/branches/{name}").get("protected"):
        return False
    try:
        found = rest.one(f"repos/{rest.repo}/branches/{name}/protection")
    except Failed:
        return True
    asks = found.get("required_pull_request_reviews") or {}
    return bool(
        asks.get("required_approving_review_count")
        or asks.get("require_code_owner_reviews")
    )


def rollup(rest, sha):
    """The check runs and the commit statuses of a commit, as gh lists them."""
    runs = rest.pages(f"repos/{rest.repo}/commits/{sha}/check-runs", "check_runs")
    states = rest.pages(f"repos/{rest.repo}/commits/{sha}/status", "statuses")
    return [
        {
            "__typename": "CheckRun",
            "name": run.get("name"),
            "status": str(run.get("status") or "").upper(),
            "conclusion": str(run.get("conclusion") or "").upper(),
            "detailsUrl": run.get("details_url"),
        }
        for run in runs
    ] + [
        {
            "__typename": "StatusContext",
            "context": state.get("context"),
            "state": str(state.get("state") or "").upper(),
            "targetUrl": state.get("target_url"),
        }
        for state in states
    ]


def by_head(rest, branch, state="all"):
    where = f"head={rest.owner}%3A{quote(branch, safe='')}"
    return rest.pages(f"repos/{rest.repo}/pulls?state={state}&{where}")


def pr_view(rest):
    if rest.words:
        number = int(rest.words[0])
    else:
        branch = current_branch(rest)
        found = by_head(rest, branch) if branch else []
        found.sort(key=lambda p: (pr_state(p) == "OPEN", p["number"]))
        if not found:
            raise Failed(f'no pull requests found for branch "{branch}"')
        number = found[-1]["number"]
    data = rest.one(f"repos/{rest.repo}/pulls/{number}")
    return shape(rest, rest.pick(pr_fields(rest, data)))


def current_branch(rest):
    try:
        p = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=rest.cwd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.strip()


def pr_list(rest):
    state = rest.options.get("--state") or "open"
    asked = "closed" if state == "merged" else state
    head, base = rest.options.get("--head"), rest.options.get("--base")
    if head:
        rows = by_head(rest, head, asked)
    else:
        where = f"&base={quote(base, safe='')}" if base else ""
        rows = rest.pages(f"repos/{rest.repo}/pulls?state={asked}{where}")
    if base:
        rows = [p for p in rows if p["base"]["ref"] == base]
    if state == "merged":
        rows = [p for p in rows if p.get("merged_at")]
    author = who(rest)
    out = []
    for row in rows:
        values = pr_fields(rest, row)
        labels = {label["name"] for label in values["labels"]}
        mine = not author or values["author"]["login"].lower() == author.lower()
        if mine and labels.issuperset(rest.labels):
            out.append(rest.pick(values))
    return out[: int(rest.options.get("--limit") or 30)]


def who(rest):
    """The login `--author` or `--assignee` names, @me resolved."""
    name = rest.options.get("--author") or rest.options.get("--assignee") or ""
    return login_of(rest.one("user")) if name == "@me" else name


# ---------------------------------------------------------------- issues


def issue_state(data):
    if (data.get("pull_request") or {}).get("merged_at"):
        return "MERGED"
    return "OPEN" if data.get("state") == "open" else "CLOSED"


def issue_fields(rest, data):
    path = f"repos/{rest.repo}/issues/{data['number']}/comments"
    return {
        "number": data["number"],
        "title": data.get("title"),
        "url": data.get("html_url"),
        "body": data.get("body") or "",
        "state": issue_state(data),
        "labels": names(data.get("labels")),
        "assignees": [{"login": login_of(u)} for u in data.get("assignees") or []],
        "comments": lambda: [{"body": c.get("body")} for c in rest.pages(path)],
    }


def issue_view(rest):
    number = int(rest.words[0])
    try:
        data = rest.one(f"repos/{rest.repo}/issues/{number}")
    except Failed as exc:
        if "404" in str(exc):
            raise Failed(NO_NUMBER.format(number)) from None
        raise
    return shape(rest, rest.pick(issue_fields(rest, data)))


def shape(rest, values):
    """`--jq .field` of one object, the only filter the kit uses."""
    wanted = rest.options.get("--jq")
    if wanted is None:
        return values
    if wanted.lstrip(".") not in values:
        raise Failed("no REST form for this --jq filter")
    return str(values[wanted.lstrip(".")] or "")


def issue_list(rest):
    state = rest.options.get("--state") or "open"
    author = who(rest)
    where = f"&creator={quote(author, safe='')}" if author else ""
    phrase = re.fullmatch(r'"([^"]*)" in:title', rest.options.get("--search") or "")
    if rest.options.get("--search") and not phrase:
        raise Failed("no REST form for this search")
    rows = rest.pages(f"repos/{rest.repo}/issues?state={state}{where}")
    rows = [
        row
        for row in rows
        if not row.get("pull_request")
        and (not phrase or phrase.group(1).lower() in str(row.get("title")).lower())
    ]
    limit = int(rest.options.get("--limit") or 30)
    return [rest.pick(issue_fields(rest, row)) for row in rows[:limit]]


def issue_create(rest):
    """Open an issue; its address, as gh prints it."""
    body = rest.options.get("--body")
    if body is None:
        with open(rest.options["--body-file"], encoding="utf-8") as fh:
            body = fh.read()
    data = {"title": rest.options["--title"], "body": body, "labels": rest.labels}
    if rest.options.get("--assignee"):
        data["assignees"] = [who(rest)]
    fd, path = tempfile.mkstemp(prefix="ship-issue-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        made = rest.api(f"repos/{rest.repo}/issues", "-X", "POST", "--input", path)
    finally:
        os.unlink(path)
    return str(made["html_url"])


# ---------------------------------------------------------------- the repository


def repo_view(rest):
    data = rest.one(f"repos/{rest.repo}")
    can = data.get("permissions") or {}
    return rest.pick(
        {
            "nameWithOwner": data["full_name"],
            "defaultBranchRef": {"name": data["default_branch"]},
            "mergeCommitAllowed": bool(data.get("allow_merge_commit")),
            "squashMergeAllowed": bool(data.get("allow_squash_merge")),
            "rebaseMergeAllowed": bool(data.get("allow_rebase_merge")),
            "viewerPermission": next((w for k, w in PERMISSIONS if can.get(k)), ""),
        }
    )


HANDLERS = {
    ("pr", "view"): pr_view,
    ("pr", "list"): pr_list,
    ("issue", "view"): issue_view,
    ("issue", "list"): issue_list,
    ("issue", "create"): issue_create,
    ("repo", "view"): repo_view,
}
FORMS = [list(pair) for pair in HANDLERS]
