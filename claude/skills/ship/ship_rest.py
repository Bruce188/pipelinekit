"""The gh calls of the kit over GitHub's REST API.

`gh pr`, `gh issue` and `gh repo` ask GitHub's GraphQL API. A cloud session is
refused that API and only `gh api` answers there. `call` runs the gh command as
it is; when gh says that GraphQL is refused, it reads the same facts with
`gh api` and gives them back in the shape gh would have printed. Everywhere
else nothing changes: any other failure of gh stays the failure it was.

Two facts have no REST form of their own. The issues a pull request closes are
worked out from its body as GitHub reads it; REST tells that an issue was linked
by hand, not which one, so then the read fails. The review decision is worked
out from the reviews and the branch rules, leaning towards "a review is
required".

Calls that write are served too: a new issue, a comment, a label, the body and
the base of a pull request, an update of its branch, and marking a draft ready.
A refused call has changed nothing, so nothing happens twice. The text goes to
gh in a file, never through a shell. `gh pr merge` has no form here: the merge
has checks of its own, in ship_cloud.py.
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
    except (KeyError, TypeError, AttributeError, ValueError, OSError):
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
    "--add-label",
    "--color",
    "--description",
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

    def send(self, method, path, data=None):
        """Change something; the JSON answer, {} when GitHub sent none."""
        host = ["--hostname", self.host] if self.host else []
        fd, name = tempfile.mkstemp(prefix="ship-send-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data or {}, fh)
            cmd = ["api", *host, path, "-X", method, "--input", name]
            rc, out, err = self.run(cmd, self.cwd, self.timeout)
        finally:
            os.unlink(name)
        if rc:
            raise Failed(" ".join((err or out).split())[:300] or f"gh api: exit {rc}")
        try:
            found = json.loads(out)
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}

    def one(self, path):
        data = self.api(path)
        if not isinstance(data, dict):
            raise Failed("unreadable answer from gh api")
        return data

    def pages(self, path, key="", most=MAX_PAGES, *, head=None):
        """Every entry of a listing, page by page. A listing longer than the
        pages read is a failure: half a list must not pass for the whole."""
        out = []
        total = combined = None
        sign = "&" if "?" in path else "?"
        for page in range(1, most + 1):
            data = self.api(f"{path}{sign}per_page={PER_PAGE}&page={page}")
            if key:
                if not isinstance(data, dict):
                    raise Failed("missing listing from gh api")
                count = data.get("total_count")
                if type(count) is not int or (total is not None and total != count):
                    raise Failed("missing or inconsistent count from gh api")
                total = count
                if key == "statuses":
                    if data.get("sha") != head:
                        raise Failed("commit statuses for the wrong commit")
                    if combined is not None and data.get("state") != combined:
                        raise Failed("commit status changed while reading it")
                    combined = data["state"]
            rows = data.get(key) if key else data
            if not isinstance(rows, list) or len(rows) > PER_PAGE:
                raise Failed("unreadable answer from gh api")
            if not all(isinstance(row, dict) for row in rows):
                raise Failed("unreadable entry from gh api")
            out.extend(rows)
            if len(rows) < PER_PAGE:
                if total is not None and len(out) != total:
                    raise Failed("incomplete listing from gh api")
                if key == "statuses":
                    states = {row["state"] for row in out}
                    expected = "success"
                    if states & {"error", "failure"}:
                        expected = "failure"
                    elif not states or "pending" in states:
                        expected = "pending"
                    if combined != expected:
                        raise Failed("inconsistent commit status")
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


def validate_pull(data, number):
    """Missing fields must never look like a ready PR with no reviewers."""
    if (
        data["number"] != int(number)
        or data["state"] not in ("open", "closed")
        or type(data["draft"]) is not bool
        or not data["title"]
        or not data["head"]["ref"]
        or not data["base"]["ref"]
        or not data["base"]["repo"]["full_name"]
        or not login_of(data["user"])
        or (data["mergeable"] is not None and type(data["mergeable"]) is not bool)
        or not data["head"]["sha"]
        or not data["head"]["repo"]["full_name"]
        or "body" not in data
        or "merged_at" not in data
    ):
        raise Failed("invalid pull request")
    for field in ("requested_reviewers", "requested_teams", "labels"):
        if not isinstance(data[field], list):
            raise Failed(f"missing {field}")
    if any(not label["name"] for label in data["labels"]):
        raise Failed("unreadable label")


def pr_fields(rest, data):
    head, base = data["head"], data["base"]
    of = (head.get("repo") or {}).get("full_name")
    values = {
        "number": data["number"],
        "url": data.get("html_url"),
        "title": data.get("title"),
        "body": lambda: data["body"] or "",
        "state": pr_state(data),
        "isDraft": bool(data.get("draft")),
        "isCrossRepository": of != (base.get("repo") or {}).get("full_name"),
        "baseRefName": base["ref"],
        "headRefName": head["ref"],
        "headRefOid": head["sha"],
        "author": {"login": login_of(data.get("user"))},
        "labels": names(data.get("labels")),
        "closingIssuesReferences": lambda: closing(rest, data),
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


# `Closes #4`, and the longer names GitHub reads after a keyword.
CLOSES = re.compile(
    r"(?<![\w-])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?:[ \t]*:)?[ \t]+"
    r"(?:(?P<repo>[\w.-]+/[\w.-]+)?#|GH-|https?://[\w.:-]+/(?P<url>[\w.-]+/[\w.-]+)"
    r"/issues/)(?P<n>\d{1,9})(?![\w-])",
    re.I,
)
BY_HAND = (
    "an issue was linked by hand in the sidebar of #{}, and GitHub's REST API does "
    "not say which one: unlink it there and name it in the body, or merge on "
    "a desktop"
)


def closing(rest, data):
    """The issues of this repository that merging a pull request closes.

    Keywords count on a pull request into the default branch only. Links made
    by hand count anywhere, and REST shows only that there are some.
    """
    from ship_links import prose  # it imports this module

    number, base = data["number"], data["base"]
    events = [
        row["event"]
        for row in rest.pages(f"repos/{rest.repo}/issues/{number}/timeline")
    ]
    if events.count("connected") > events.count("disconnected"):
        raise Failed(BY_HAND.format(number))
    default = base["repo"].get("default_branch")
    default = default or rest.one(f"repos/{rest.repo}")["default_branch"]
    if base["ref"] != default:
        return []
    here, found = base["repo"]["full_name"].lower(), []
    for m in CLOSES.finditer(prose(data["body"])):
        n = int(m["n"])
        named = m["repo"] or m["url"] or here
        if named.lower() == here and n not in found and is_issue(rest, n):
            found.append(n)
    return [{"number": n} for n in found]


def is_issue(rest, number):
    try:
        return not rest.one(f"repos/{rest.repo}/issues/{number}").get("pull_request")
    except Failed as exc:
        if "HTTP 404" in str(exc):
            return False
        raise


def reviews_of(rest, number):
    for review in rest.pages(f"repos/{rest.repo}/pulls/{number}/reviews"):
        state = review.get("state")
        if state in ("COMMENTED", "PENDING"):
            continue
        who = login_of(review.get("user"))
        if not who or state not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            raise Failed("unreadable review")
        yield who, review


def review_count(asks):
    count = asks.get("required_approving_review_count")
    if type(count) is not int or count < 0:
        raise Failed("missing or unreadable review count")
    return count


def protected(rest, name):
    value = rest.one(f"repos/{rest.repo}/branches/{name}").get("protected")
    if type(value) is not bool:
        raise Failed("cannot tell whether the branch is protected")
    return value


def review_decision(rest, data):
    """What the reviews and the rules of the base branch add up to."""
    last = {who: r["state"] for who, r in reviews_of(rest, data["number"])}
    if "CHANGES_REQUESTED" in last.values():
        return "CHANGES_REQUESTED"
    required = needs_review(rest, data["base"]["ref"])
    if required is None:
        if "APPROVED" in last.values():
            raise Failed("cannot read branch protection")
        return "REVIEW_REQUIRED"
    if not required:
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
        if rule["type"] == "pull_request" and review_count(rule["parameters"]):
            return True
    if not protected(rest, name):
        return False
    try:
        found = rest.one(f"repos/{rest.repo}/branches/{name}/protection")
    except Failed:
        return None
    if not found:
        raise Failed("empty branch protection")
    asks = found.get("required_pull_request_reviews")
    return asks is not None and bool(
        review_count(asks) or asks.get("require_code_owner_reviews")
    )


CHECK_STATES = {"completed", "in_progress", "queued", "pending", "requested", "waiting"}


def rollup(rest, sha):
    """The check runs and the commit statuses of a commit, as gh lists them."""
    runs = rest.pages(f"repos/{rest.repo}/commits/{sha}/check-runs", "check_runs")
    states = rest.pages(f"repos/{rest.repo}/commits/{sha}/status", "statuses", head=sha)
    if not runs and not states:
        raise Failed("no check results on the commit")
    for run in runs:
        if (
            not isinstance(run.get("name"), str)
            or not run["name"].strip()
            or run.get("status") not in CHECK_STATES
            or "conclusion" not in run
            or (run["status"] == "completed") != bool(run["conclusion"])
            or (
                run["conclusion"] is not None and not isinstance(run["conclusion"], str)
            )
        ):
            raise Failed("unreadable check run")
    for state in states:
        if (
            not isinstance(state.get("context"), str)
            or not state["context"].strip()
            or state["state"] not in ("pending", "success", "failure", "error")
        ):
            raise Failed("unreadable commit status")
    if any(run.get("head_sha") != sha for run in runs):
        raise Failed("check runs for the wrong commit")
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
    if "mergeable" in rest.fields or "reviewRequests" in rest.fields:
        validate_pull(data, number)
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
    if data["state"] not in ("open", "closed"):
        raise Failed("missing issue state")
    if (data.get("pull_request") or {}).get("merged_at"):
        return "MERGED"
    return "OPEN" if data.get("state") == "open" else "CLOSED"


def issue_fields(rest, data):
    path = f"repos/{rest.repo}/issues/{data['number']}/comments"
    return {
        "number": data["number"],
        "title": data.get("title"),
        "url": data.get("html_url"),
        "body": lambda: data["body"] or "",
        "state": lambda: issue_state(data),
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
    data = {"title": rest.options["--title"], "body": body(rest), "labels": rest.labels}
    if rest.options.get("--assignee"):
        data["assignees"] = [who(rest)]
    return str(rest.send("POST", f"repos/{rest.repo}/issues", data)["html_url"])


# ---------------------------------------------------------------- other changes


def body(rest):
    """The text the command gives, from `--body` or from its file."""
    if "--body" in rest.options:
        return rest.options["--body"]
    with open(rest.options["--body-file"], encoding="utf-8", newline="") as fh:
        return fh.read()


def issue_comment(rest):
    path = f"repos/{rest.repo}/issues/{int(rest.words[0])}/comments"
    return str(rest.send("POST", path, {"body": body(rest)}).get("html_url") or "")


def label_create(rest):
    name = rest.words[0]
    data = {"name": name}
    for option in ("--color", "--description"):
        if option in rest.options:
            data[option[2:]] = rest.options[option]
    try:
        rest.send("POST", f"repos/{rest.repo}/labels", data)
    except Failed as exc:
        try:
            rest.one(f"repos/{rest.repo}/labels/{quote(name, safe='')}")
        except Failed:
            raise exc from None
        raise Failed(f"label with name {name} already exists") from None
    return ""


def pr_edit(rest):
    """`--add-label`, `--base` and `--body-file`, one at a time as the kit does."""
    number = int(rest.words[0])
    if "--add-label" in rest.options:
        path = f"repos/{rest.repo}/issues/{number}/labels"
        rest.send("POST", path, {"labels": [rest.options["--add-label"]]})
        return ""
    base = rest.options.get("--base")
    data = {"base": base} if base else {"body": body(rest)}
    rest.send("PATCH", f"repos/{rest.repo}/pulls/{number}", data)
    return ""


def pr_update_branch(rest):
    path = f"repos/{rest.repo}/pulls/{int(rest.words[0])}/update-branch"
    rest.send("PUT", path)
    return ""


def pr_ready(rest):
    """REST proper cannot do this; a cloud session has a route of its own."""
    draft = "--undo" in rest.words
    number = next(int(w) for w in rest.words if w != "--undo")
    route = "convert_to_draft" if draft else "ready_for_review"
    rest.send("POST", f"repos/{rest.repo}/pulls/{number}/ccr/{route}")
    return ""


# ---------------------------------------------------------------- the repository


def allowed(data, key):
    if type(data.get(key)) is not bool:
        raise Failed(f"missing or invalid {key}")
    return data[key]


def repo_view(rest):
    data = rest.one(f"repos/{rest.repo}")
    can = data.get("permissions") or {}
    return rest.pick(
        {
            "nameWithOwner": data["full_name"],
            "defaultBranchRef": {"name": data["default_branch"]},
            "mergeCommitAllowed": lambda: allowed(data, "allow_merge_commit"),
            "squashMergeAllowed": lambda: allowed(data, "allow_squash_merge"),
            "rebaseMergeAllowed": lambda: allowed(data, "allow_rebase_merge"),
            "viewerPermission": next((w for k, w in PERMISSIONS if can.get(k)), ""),
        }
    )


HANDLERS = {
    ("pr", "view"): pr_view,
    ("pr", "list"): pr_list,
    ("issue", "view"): issue_view,
    ("issue", "list"): issue_list,
    ("issue", "create"): issue_create,
    ("issue", "comment"): issue_comment,
    ("label", "create"): label_create,
    ("pr", "edit"): pr_edit,
    ("pr", "ready"): pr_ready,
    ("pr", "update-branch"): pr_update_branch,
    ("repo", "view"): repo_view,
}
FORMS = [list(pair) for pair in HANDLERS]
