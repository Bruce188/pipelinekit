"""GitHub issue commands for carry.py. Never called by the event hooks."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import openwork
from pr_merge_guard import github_repo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/ship"))
from ship_base import Repo, ToolError  # noqa: E402
from ship_links import BRANCH_ISSUE, listed_issues  # noqa: E402
from ship_open_work import not_ours  # noqa: E402

MARK = "<!-- pipelinekit-claim -->\n"
BRANCH = r"[a-zA-Z0-9][a-zA-Z0-9./_-]{0,119}"
BUILD = re.compile(
    rf"Building on branch `({BRANCH})`\. May take over at "
    r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC\."
)
SOLVED = re.compile(rf"Solved (?:on branch `({BRANCH})`|in pull request #([1-9]\d*))\.")
RELEASED = re.compile(rf"Released (?:branch `{BRANCH}`|pull request #[1-9]\d*)\.")
PRIVATE = re.compile(
    r"gh[pousr]_|github_pat_|\bsk-[a-z0-9_-]{20}|(?:akia|asia)[a-z0-9]{16}|"
    r"(?:token|secret)[_-][a-z0-9]{20}|[a-f0-9]{32}|(?=[a-z0-9]*[0-9])[a-z0-9]{32}|"
    r"glpat-|xox[baprs]-|built-by-ai|generated-by|co-authored|(?:^|[/._-])(?:home|users|root)/",
    re.I,
)


def safe(name):
    return (
        re.fullmatch(BRANCH, name)
        and name != "HEAD"
        and ".." not in name
        and not name.endswith(".")
        and all(
            part and not part.startswith(".") and not part.endswith(".lock")
            for part in name.split("/")
        )
        and not PRIVATE.search(name)
    )


def blocked(message):
    print("Skip build:", message)
    return 1


class Issue:
    def __init__(self, repo, number):
        self.repo = repo
        self.number = int(number)
        url = repo.git("remote", "get-url", repo.remote)
        target = github_repo(url, os.getenv("GH_HOST", ""))
        self.host, self.name = target.split("/", 1)
        os.environ["GH_HOST"] = self.host  # also pins Repo.user() to this host
        self.path = f"issues/{number}"

    def api(self, route, *args, missing_ok=False):
        rc, out, _ = self.repo.gh(
            "api", f"repos/{self.name}/{route}", "--hostname", self.host, *args
        )
        if rc:
            if missing_ok and out and str(json.loads(out).get("status")) == "404":
                return None
            raise ToolError("GitHub unavailable")
        return json.loads(out) if out else None

    def rows(self, route):
        pages = self.api(route + "?per_page=100", "--paginate", "--slurp")
        return (row for page in pages for row in page)

    def existing(self, resume, own_expired):
        def matches(branch):
            hit = BRANCH_ISSUE.match(branch)
            return hit and int(hit[1]) == self.number

        for pr in self.rows("pulls"):  # REST defaults to open, including drafts
            head = pr["head"]
            if (
                own_expired
                and pr.get("draft") is True
                and head["ref"] == resume
                and (head.get("repo") or {}).get("full_name", "").lower()
                == self.name.lower()
                and not not_ours(self.repo, {"author": pr.get("user")})
            ):
                continue
            text = pr["title"] + "\n" + (pr["body"] or "")
            if matches(head["ref"]) or self.number in listed_issues(text, self.name):
                return f"pull request #{int(pr['number'])}"
        branches = self.branches()
        found = next((b for b in sorted(branches) if b != resume and matches(b)), None)
        if not found:
            # A fix can have reached a release branch without the issue branch.
            remote = self.repo.remote
            commits = self.repo.git(
                "log",
                f"--remotes={remote}",
                "--format=%H",
                "-E",
                "-i",
                rf"--grep=(^|[^[:alnum:]_-])(close[sd]?|fix(es|ed)?|resolve[sd]?):? +#"
                rf"{self.number}([^[:alnum:]_]|$)",
            )
            for commit in commits.splitlines():
                prefix = f"refs/remotes/{remote}/"
                refs = self.repo.git(
                    "for-each-ref", "--format=%(refname)", "--contains", commit, prefix
                )
                found = next(
                    (
                        r[len(prefix) :]
                        for r in refs.splitlines()
                        if r[len(prefix) :] in branches
                    ),
                    None,
                )
                if found:
                    break
        if found:
            return f"branch {found}" if safe(found) else "branch (name withheld)"

    def solution_exists(self, solution):
        branch, number = solution.groups()
        if branch:
            return branch in self.branches()
        pr = self.api(f"pulls/{number}", missing_ok=True)
        if pr is None:
            return False
        return pr["state"] == "open" or pr["merged"] is True

    def branches(self):
        if not hasattr(self, "_branches"):
            self._branches = {row["name"] for row in self.rows("branches")}
        return self._branches

    def notes(self, release=None, posted=None):
        active, previous = [], []
        for row in self.rows(self.path + "/comments"):
            login = ((row.get("user") or {}).get("login") or "").lower()
            if not login or (
                login != self.repo.user().lower()
                and row.get("author_association")
                not in ("OWNER", "MEMBER", "COLLABORATOR")
            ):
                continue
            body = row["body"].replace("\r\n", "\n")
            if not body.startswith(MARK):
                continue
            text = body[len(MARK) :]
            hit = BUILD.fullmatch(text)
            if hit and safe(hit[1]):
                try:
                    until = datetime.fromisoformat(hit[2]).replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                now = datetime.now(timezone.utc)
                if until > now + timedelta(days=1, minutes=5):
                    continue
                live = until > now
            elif solution := SOLVED.fullmatch(text):
                if solution[1] and not safe(solution[1]):
                    continue
                live = (
                    release is not None
                    or int(row["id"]) == posted
                    or self.solution_exists(solution)
                )
            elif RELEASED.fullmatch(text):
                live = False
            else:
                continue
            if release and (
                login != self.repo.user().lower()
                or text not in (f"Solved in {release}.", f"Solved on {release}.")
                and not text.startswith(f"Building on {release}.")
            ):
                continue
            (active if live else previous).append((int(row["id"]), text, login))
        return min(active, default=None), sorted(previous)

    def edit(self, number, text):
        route = f"issues/comments/{number}"
        if text is None:
            try:
                self.api(route, "-X", "DELETE")
            except ToolError:
                self.api(route, "-X", "DELETE", missing_ok=True)
        else:
            self.api(route, "-X", "PATCH", "-f", "body=" + MARK + text)

    def run(self, verb, target, approved):
        pr = target.startswith("#")
        place = f"pull request {target}" if pr else f"branch `{target}`"
        active, previous = self.notes(release=place if verb == "release" else None)
        if verb in ("check", "claim"):
            if active:
                return blocked(active[1])
            # Only resume the same stopped branch. Still check open PRs
            # and closing commits, including commits on that branch.
            stopped = [
                (text, login)
                for _, text, login in previous
                if not SOLVED.fullmatch(text) and f"`{target}`" in text
            ]
            own_expired = any(
                BUILD.fullmatch(text) and login == self.repo.user().lower()
                for text, login in stopped
            )
            existing = self.existing(target if stopped else None, own_expired)
            if existing:
                return blocked(existing)
            if verb == "check":
                print("Issue clear.")
                return 0

        user = self.repo.user().lower()
        issue = self.api(self.path)
        if "pull_request" in issue:
            return blocked("expected an issue")
        if (
            not approved
            and issue["repository_url"].rstrip("/").split("/")[-2].lower() != user
            and not_ours(self.repo, {"author": issue["user"]})
        ):
            return blocked("ask the user before writing a claim, then use --approved")

        old = next((n for n, _, login in previous if login == user), None)
        if verb == "claim":
            until = datetime.now(timezone.utc) + timedelta(days=1)
            text = (
                f"Building on branch `{target}`. "
                f"May take over at {until:%Y-%m-%d %H:%M:%S} UTC."
            )
        else:
            text = f"Solved {'in' if pr else 'on'} {place}."
            if verb == "release":
                if not active:
                    return blocked("no matching claim or solution")
                text = f"Released {place}."

        if active:
            if active[2] != user:
                return blocked(active[1])
            self.edit(active[0], text)
        elif old and verb != "claim":
            self.edit(old, text)
        else:
            # Compete with distinct IDs even on takeover: two PATCHes of the
            # same expired note could each see their own write as the winner.
            new = self.api(
                self.path + "/comments", "-X", "POST", "-f", "body=" + MARK + text
            )
            mine = int(new["id"])
            try:
                winner, _ = self.notes(posted=mine)
            except ToolError:
                # Retry only the read. The POST already took effect.
                winner, _ = self.notes(posted=mine)
            if not winner:
                return blocked("unconfirmed claim")
            if winner[0] != mine:
                try:
                    self.edit(mine, None)
                except (ToolError, ValueError, OSError):
                    return blocked(f"{winner[1]} Could not remove the losing note.")
                return blocked(winner[1])
            if old:
                self.edit(old, text)
                self.edit(mine, None)
        print("Issue claimed." if verb == "claim" else "Issue note updated.", text)
        return 0


def command(verb, number, *args):
    approved = args[-1:] == ("--approved",)
    if approved:
        args = args[:-1]
    if not re.fullmatch("[1-9][0-9]{0,8}", number) or len(args) != int(verb != "check"):
        return blocked("expected issue number and target for writes")
    target = args[0] if args else ""
    if (
        args
        and not safe(target)
        and not (verb in ("solved", "release") and re.fullmatch("#[1-9][0-9]*", target))
    ):
        return blocked("use a public branch name or pull request number")
    try:
        repo = Repo()
        path = repo.root / "CLAUDE.md"
        rules = openwork.read(path, 256000)
        if rules is None:
            try:
                path.lstat()
            except FileNotFoundError:
                rules = b""
            else:
                print("Issue claims off. Could not read project rules.")
                return 0
        if any(
            line.strip().lower() == b"issue claims: off" for line in rules.splitlines()
        ):
            print("Issue claims off.")
            return 0
        return Issue(repo, number).run(verb, target, approved)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ToolError):
        print(
            "Issue claim could not be checked or written. Continue with local checks."
        )
        return 0
