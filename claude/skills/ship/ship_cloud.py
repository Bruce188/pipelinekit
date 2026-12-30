"""The merge of ship.py where GitHub answers over its REST API only.

A cloud session is refused GitHub's GraphQL API, which `gh pr merge` needs.
`ship.py merge` reads every gate there as it does anywhere (ship_rest.py gives
the facts) and then merges through REST, here. `gh pr merge` looks at the pull
request once more before it merges, and GitHub's REST API does not: so
`last_look` does, with the rules of the base branch (ship_rules.py). The merge
names the commit that was checked, and GitHub refuses it when the pull request
has a newer one.

A separate ref serializes cloud merges into each base. Other writers can
still move the base, so check it before the merge and inspect the result.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import contextlib
import json
import re
import time
import uuid
from urllib.parse import quote

from ship_base import *
from ship_gates import SHALLOW_REPAIR, sort_checks
from ship_judged import clean
from ship_open_work import NEEDS_OWNER, labels_of
from ship_rest import Failed, Rest, reviews_of, rollup, validate_pull
from ship_rules import unmet

READY = ("clean", "unstable", "has_hooks")
HTTP = re.compile(r"\(HTTP (\d{3})\)")
LEASE = 600
MERGE_TIMEOUT = 120
TRIES = 3  # how often a base that moves is checked again
HAND_OVER = (
    "Run ship.py export here, then ship.py import and ship.py merge on a machine "
    "that may."
)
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


class Stopped(Exception):
    """The merge did not happen: its last line, and the exit code.

    `stays`: no later run here gets further, since the merge is the user's or
    the session may not make it. Then a draft goes back to being a draft.
    """

    def __init__(self, line, code=EXIT_FAIL, may_not=False):
        super().__init__(line)
        self.line, self.code, self.may_not = line, code, may_not
        self.stays = may_not or code == EXIT_STOP


def may_not(number, why):
    """Stopped for a session whose account GitHub does not let merge."""
    why = clean(why).rstrip(".")
    line = f"Not merged: this session may not merge #{number}: {why}."
    return Stopped(line, may_not=True)


def forbidden(text):
    """True when GitHub's answer says that this account may not do it."""
    code = HTTP.search(text or "")
    said_so = code and code[1] in ("403", "404", "405")
    return bool(said_so) and "rate limit" not in text.lower()


def last_line(repo, number, exc, was_draft):
    """What to print for `exc`; a draft is put back when the merge stays."""
    note = ""
    if was_draft:
        note = f" #{number} is no longer a draft."
        if exc.stays and not repo.gh("pr", "ready", str(number), "--undo")[0]:
            note = f" #{number} is a draft again."
    if exc.may_not:
        return f"{exc.line}{note or ' Nothing was changed.'} {HAND_OVER}"
    if exc.code == EXIT_STOP:
        return f"{exc.line.removesuffix(' Ask the user.')}{note} Ask the user."
    return f"{exc.line}{note}"


def may_merge(repo, pr, method):
    """Before anything is changed: may this session merge into the base at all?

    Raises Stopped. The checks and reviews a rule asks for are read right
    before the merge; what no wait brings is read here.
    """
    number, rest = pr.get("number"), rest_of(repo)
    try:
        info = rest.one(f"repos/{rest.repo}")
        name = clean(str(info["full_name"]))
        if (info.get("permissions") or {}).get("push") is not True:
            raise may_not(number, f"its GitHub account cannot write to {name}")
        if info.get("archived"):
            raise may_not(number, f"{name} is archived")
        why = unmet(rest, pr.get("baseRefName") or "", method)
    except (Failed, *ODD) as exc:
        why = f"cannot read what #{number} needs to be merged: {clean(str(exc))}"
        raise Stopped(f"Not merged: {why}.") from None
    if why:
        raise stopped(problem("rules", why, stop=True))


def stopped(found):
    """Stopped for one gate that does not hold."""
    detail = found["detail"].rstrip(".")
    if found["stop"]:
        return Stopped(f"STOP: {detail}. Ask the user.", EXIT_STOP)
    return Stopped(f"Not merged: {detail}.")


def tip_of(repo, base):
    """The base as this checkout last fetched it, which the gates read."""
    ref = f"refs/remotes/{repo.remote}/{base}^{{commit}}"
    rc, out, _ = repo.try_git("rev-parse", "-q", "--verify", ref)
    return "" if rc else out


def base_now(repo, base):
    """The commit the base branch is at on GitHub, this moment."""
    rest = rest_of(repo)
    obj = rest.one(f"repos/{rest.repo}/git/ref/heads/{quote(base)}")["object"]
    if obj["type"] != "commit":
        raise Failed("invalid base ref")
    return commit_id(obj["sha"])


def last_look(repo, pr, method, required):
    """The pull request as GitHub has it now, or the gate that does not hold."""
    rest, number = rest_of(repo), pr.get("number")
    for look in range(UNKNOWN_LOOKS):
        if look:
            time.sleep(min(poll_seconds(), 3))
        data = rest.one(f"repos/{rest.repo}/pulls/{number}")
        validate_pull(data, number)
        if data["title"] != pr["title"]:
            return problem(
                "release", f"#{number} title changed: check again", stop=True
            )
        if NEEDS_OWNER in labels_of(data):
            return problem(
                "review", f"#{number} carries the {NEEDS_OWNER} label", stop=True
            )
        if data["requested_reviewers"] or data["requested_teams"]:
            return problem("review", "review requested", stop=True)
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
        if data["draft"] is not False:
            return problem("draft", f"#{number} is a draft")
        ready = data["mergeable_state"]
        if ready in READY and data["mergeable"] is True:
            latest = dict(reviews_of(rest, number))
            if any(r["state"] == "CHANGES_REQUESTED" for r in latest.values()):
                return problem("review", "a reviewer requested changes", stop=True)
            why = unmet(rest, base, method, number, head, required)
            return problem("rules", why, stop=True) if why else None
        if ready not in (None, "", "unknown"):
            detail = f"GitHub says #{number} cannot be merged now: {clean(str(ready))}"
            if ready == "blocked":
                detail = "branch protection blocks the merge"
            return problem("review", detail, stop=ready == "blocked")
    detail = (
        f"GitHub has not said whether #{number} can be merged: run ship.py merge again"
    )
    return problem("mergeable", detail, "pending")


def on_base(repo, base, made, tip):
    if made == tip:
        return True
    # Another writer may already have advanced the base beyond the merge.
    if repo.try_git("fetch", "-q", repo.remote, f"refs/heads/{base}")[0]:
        raise Failed(f"cannot fetch {base}")
    if repo.try_git("rev-parse", "--verify", "FETCH_HEAD")[:2] != (0, tip):
        raise Failed(f"{base} changed during fetch")
    rc = repo.try_git("merge-base", "--is-ancestor", made, tip)[0]
    if rc == 0:
        return True
    status, shallow, _ = repo.try_git("rev-parse", "--is-shallow-repository")
    if not status and shallow == "true":
        raise Failed(SHALLOW_REPAIR)
    if status or shallow != "false":
        raise Failed(f"cannot verify the history of {base}")
    if rc == 1:
        return False
    # A fresh clone may never have seen the discarded merge. Only a
    # successful walk of the fetched history can then prove its absence.
    rc, history, _ = repo.try_git("rev-list", tip)
    if rc:
        raise Failed(f"cannot read the history of {base}")
    return made in history.splitlines()


def confirmed(repo, number, base, checked, answer=None):
    """Keep the merging lock until both independent reads confirm the result."""
    rest = rest_of(repo)
    try:
        data = rest.one(f"repos/{rest.repo}/pulls/{number}")
        tip = base_now(repo, base)
        made = commit_id(data["merge_commit_sha"])
        if (
            data["number"] == int(number)
            and data["merged"] is True
            and data["state"] == "closed"
            and data["head"]["sha"] == repo.head
            and data["base"]["ref"] == base
            and (answer is None or commit_id(answer["sha"]) == made)
            and made not in (checked, repo.head)
            and tip != checked
            and on_base(repo, base, made, tip)
        ):
            return made
    except (Failed, OSError, *ODD):
        pass
    raise Stopped(
        f"Merge of #{number} uncertain. Check the pull request and {clean(base)} "
        "on GitHub before retrying. The merge lock remains in place.",
        EXIT_TOOL,
    )


def ask(repo, number, method, subject, base, checked):
    """Ask GitHub for the merge: its commit, or None when the base just moved."""
    rc, out, err = repo.gh(
        *command(number, repo.head, method, subject), timeout=MERGE_TIMEOUT
    )
    try:
        answer = json.loads(out)
        if not rc and answer["merged"] is True:
            return confirmed(repo, number, base, checked, answer)
    except (Failed, *ODD):
        pass
    why = clean(said(err or out, rc)).rstrip(".")
    code = HTTP.search(err or "")
    if code and code[1].startswith("4"):
        if "base branch was modified" in why.lower():
            return None
        # A merge that came first can conflict with this one: a plain 405.
        with contextlib.suppress(Failed, *ODD):
            if code[1] == "405" and base_now(repo, base) != checked:
                return None
        if forbidden(err):
            raise may_not(number, why)
        line = f"Not merged: GitHub refused the merge of #{number}: {why}."
        raise Stopped(line)
    # No clear answer: the merge may have gone through all the same.
    return confirmed(repo, number, base, checked)


def landed(repo, base, made, checked, method):
    """'' when the merge was made on the checked base; else what came between.

    The branch holds the checked base, so the merge has exactly its files, and
    nothing but the merge itself came onto the base.
    """
    unsure = (
        f"But what it was merged onto could not be read: compare {clean(base)} with "
        "the tested commit, and read CI on it, before anything else merges."
    )
    ref = f"refs/remotes/{repo.remote}/{base}"
    if repo.try_git("fetch", "-q", repo.remote, f"+refs/heads/{base}:{ref}")[0]:
        return unsure
    trees = [repo.try_git("rev-parse", f"{x}^{{tree}}") for x in (made, repo.head)]
    if method == "rebase":  # one new commit for each of the branch's own
        ours = ("rev-list", "--count", "--no-merges", f"{checked}..{repo.head}")
        rc, own, _ = repo.try_git(*ours)
    else:
        rc, own = 0, "1"
    walk = ("rev-list", "--count", "--first-parent", f"{checked}..{made}")
    failed, new, _ = repo.try_git(*walk)
    if rc or failed or any(t[0] for t in trees):
        return unsure
    between = int(new) - int(own)
    if not between and trees[0][1] == trees[1][1]:
        return ""
    came = f"{count(between, 'commit')} came" if between > 0 else "something came"
    return (
        f"But {came} onto {clean(base)} between the last check and the merge, so the "
        f"two were not tested together: read CI on {clean(base)}, or run its tests, "
        "before anything else merges."
    )


def commit_id(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise Failed("missing or unreadable commit id")
    return value


def now():
    return int(time.time())


class MergeLock:
    """Each change of owner or phase is a unique child of the observed tip.

    GitHub accepts only fast forwards. Two children of the same commit
    cannot both win, even if a paused checker wakes after a takeover.
    Keep the idle tip to prevent an old request from recreating the lock.
    """

    def __init__(self, repo, base, number, checked):
        self.repo = repo
        self.rest = rest_of(repo)
        self.git = f"repos/{self.rest.repo}/git"
        self.base = base
        self.ref = "ship-locks/" + quote(base, safe="")
        self.path = quote(self.ref)
        self.number, self.tip = number, commit_id(checked)

    def verify(self, data):
        if data["ref"] != "refs/" + self.ref or data["object"]["type"] != "commit":
            raise Failed("wrong lock ref")
        return commit_id(data["object"]["sha"])

    def read(self):
        return self.verify(self.rest.one(f"{self.git}/ref/{self.path}"))

    def acquire(self):
        try:
            self.tip = self.read()
        except Failed as exc:
            if "(HTTP 404)" not in str(exc):
                raise
            create = True
        else:
            create = False
        previous = self.rest.one(f"{self.git}/commits/{self.tip}")
        if previous["sha"] != self.tip:
            raise Failed("wrong lock commit")
        self.tree = commit_id(previous["tree"]["sha"])
        if not create:
            match = re.fullmatch(
                r"ship (idle|checking|merging) (\d+) (\d+) [0-9a-f]{32}"
                r"(?: ([0-9a-f]{40}))?",
                previous["message"],
            )
            if not match:
                raise Failed("unrecognized merge lock")
            phase, owner, since, _ = match.groups()
            left = int(since) + LEASE - now()
            if phase == "checking" and left > 0:
                raise Failed(
                    f"another session is checking #{owner}. Wait {left} seconds "
                    "for its lock to expire"
                )
            if phase == "merging":
                self.check_owner(owner, left)
        self.move("checking", create)

    def check_owner(self, owner, left):
        """Only a confirmed merge onto this base ends a lease early."""
        try:
            pr = self.rest.one(f"repos/{self.rest.repo}/pulls/{owner}")
        except Failed as exc:
            raise Failed(
                f"{exc}. Ask a maintainer to check access to #{owner} "
                "and inspect the merge lock"
            ) from None
        base = (pr.get("base") or {}).get("ref")
        state = pr.get("state")
        if (
            pr.get("number") != int(owner)
            or not isinstance(base, str)
            or not base.strip()
        ):
            raise Failed(f"check the pull request and base for lock #{owner}")
        commit_id((pr.get("head") or {}).get("sha"))
        tip = base_now(self.repo, self.base)
        if pr.get("merged") is True and state == "closed" and pr.get("merged_at"):
            made = commit_id(pr.get("merge_commit_sha"))
            if base == self.base:
                # The PR may have landed at a newer head after the owner died.
                if on_base(self.repo, self.base, made, tip):
                    return
                if left > 0:
                    raise Failed(
                        f"cannot confirm #{owner} on {self.base}. "
                        f"Wait {left} seconds for its lock to expire"
                    )
                return
        elif not (
            state in ("open", "closed")
            and pr.get("merged") is False
            and "merged_at" in pr
            and pr["merged_at"] is None
        ):
            raise Failed(f"check the merge status of #{owner} on GitHub")
        if left > 0:
            reason = "changed base" if base != self.base else "has not merged"
            raise Failed(
                f"#{owner} {reason}. Wait {left} seconds for its lock to expire"
            )

    def move(self, phase, create=False):
        message = f"ship {phase} {self.number} {now()} {uuid.uuid4().hex}"
        if phase == "merging":
            message += " " + commit_id(self.repo.head)
        made = self.rest.send(
            "POST",
            f"{self.git}/commits",
            {
                "message": message,
                "tree": self.tree,
                "parents": [self.tip],
            },
        )
        sha = commit_id(made["sha"])
        path = f"{self.git}/refs"
        if create:
            data = self.rest.send("POST", path, {"ref": "refs/" + self.ref, "sha": sha})
        else:
            data = self.rest.send("PATCH", f"{path}/{self.path}", {"sha": sha})
        if self.verify(data) != sha or self.read() != sha:
            raise Failed("merge lock changed")
        self.tip = sha


def final_checks(rest, head, earlier, required, expected=True):
    checks = rollup(rest, head)

    def key(item):
        return item["__typename"], item.get("name") or item.get("context")

    remaining = [key(item) for item in checks]
    if required - {name for _, name in remaining}:
        raise Failed("a required check disappeared")
    for item in earlier:
        if key(item) not in remaining:
            raise Failed("a check disappeared")
        remaining.remove(key(item))
    if not checks and expected:
        raise Failed("no check results")
    _, failed, pending = sort_checks(checks)
    if pending:
        raise Failed(f"check {key(pending[0])[1]} is still running")
    if failed:
        raise Failed(f"check {key(failed[0])[1]} did not pass")


def attempt(repo, pr, method, subject, checked, allow_no_checks):
    number, base = pr["number"], pr["baseRefName"]
    lock = MergeLock(repo, base, number, checked)
    lock.acquire()
    release = True
    try:
        required = set()
        found = last_look(repo, pr, method, required)
        if found:
            raise stopped(found)
        if base_now(repo, base) != checked:
            return None
        deadline = now() + LEASE - MERGE_TIMEOUT
        lock.move("merging")
        expected = repo.expects_checks(base) and not allow_no_checks
        final_checks(lock.rest, repo.head, pr["statusCheckRollup"], required, expected)
        if base_now(repo, base) != checked:
            return None
        # A session paused during the final reads may have lost its lease.
        if lock.read() != lock.tip or now() >= deadline:
            raise Failed("merge lock expired or changed")
        release = False
        try:
            made = ask(repo, number, method, subject, base, checked)
        except Stopped as exc:
            release = exc.code != EXIT_TOOL
            raise
        release = True
        return made
    finally:
        if release:
            try:
                lock.move("idle")
            except (Failed, OSError, *ODD) as exc:
                print(f"Could not release the merge lock for {clean(base)}: {exc}")


def merge(repo, pr, method, subject, checked, again, allow_no_checks=False):
    """Merge the pull request at the checked commit; '' or a warning about it.

    `checked`: the commit of the base the gates were read against. `again`
    checks every gate once more and raises Stopped when one does not hold.
    """
    base = pr.get("baseRefName") or ""
    for _ in range(TRIES):
        try:
            made = attempt(repo, pr, method, subject, checked, allow_no_checks)
        except (Failed, OSError, *ODD) as exc:
            if "(HTTP 403)" in str(exc) and forbidden(str(exc)):
                raise may_not(pr["number"], str(exc)) from None
            why = f"merge lock or final checks for {clean(base)}: {clean(str(exc))}"
            raise Stopped(f"Not merged: {why}. Run ship.py merge again.") from None
        if made:
            return landed(repo, base, made, checked, method)
        print(f"{clean(base)} moved since the gates were read: checking them again.")
        again()
        checked = tip_of(repo, base)
    raise Stopped(f"Not merged: {clean(base)} keeps moving: run ship.py merge again.")
