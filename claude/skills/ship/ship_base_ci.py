"""After the merge: wait for CI on the base branch at the merge commit.

A red run opens an issue assigned to you that links the failing runs, unless
one for this base is open; `merge` then exits non-zero. Runs that do not
finish in time, or that cannot be read, are said and leave no issue.
"""

from __future__ import annotations

import json
import re
import time

from ship_base import poll_seconds
from ship_ci import events, names_event, push_runs, read_on
from ship_judged import COMMIT, clean
from ship_links import answer
from ship_open_work import open_issue

BASE_CI_TIMEOUT = 900  # seconds; `merge --base-timeout`
RED = ("failure", "timed_out", "startup_failure")
SHOWN = 5
FIRST_RUN = 60  # seconds to wait for a run to show up at all


def runs_on_push(repo, branch):
    """A workflow here runs on a push to `branch`."""
    for text in repo.workflows():
        try:
            found = events(read_on(text))
        except ValueError:
            if names_event(text, "push"):
                return True
            continue
        if "push" in found and push_runs(found["push"], branch):
            return True
    return False


def merge_commit(repo, number):
    """(oid, error) of the merge commit GitHub made for the pull request."""
    rc, out, err = repo.gh("pr", "view", number, "--json", "mergeCommit")
    if rc:
        return "", answer(err or out, rc)
    try:
        oid = (json.loads(out).get("mergeCommit") or {}).get("oid")
    except (ValueError, AttributeError):
        oid = None
    if not isinstance(oid, str) or not COMMIT.fullmatch(oid):
        return "", "GitHub named no merge commit"
    return oid, ""


def base_runs(repo, base, oid):
    """(runs, error): the push runs on `base` for the commit `oid`."""
    rc, out, err = repo.gh(
        "run", "list", "--branch", base, "--commit", oid, "--event", "push",
        "--json", "databaseId,status,conclusion,url,workflowName", "--limit", "50",
    )  # fmt: skip
    if rc:
        return [], answer(err or out, rc)
    try:
        runs = json.loads(out)
    except ValueError:
        runs = None
    if not isinstance(runs, list):
        return [], "unreadable answer from gh run list"
    return [r for r in runs if isinstance(r, dict)], ""


def wait_for_runs(repo, base, oid, timeout):
    """(failed runs, note): once every run finished, or when the time is up."""
    start, seen = time.monotonic(), None
    while True:
        waited = time.monotonic() - start
        runs, error = base_runs(repo, base, oid)
        if error:
            return [], f"cannot read the CI runs on {base}: {error}"
        left = [r for r in runs if r.get("status") != "completed"]
        # GitHub supplies databaseId. Runs missing it compare by count alone.
        ids = sorted(str(r.get("databaseId")) for r in runs)
        if runs and not left and (ids == seen or waited >= timeout):
            # The same runs, all done, twice in a row: a late one had its chance.
            return [r for r in runs if r.get("conclusion") in RED], ""
        seen = ids if runs and not left else None
        if not runs and waited >= min(timeout, FIRST_RUN):
            return [], f"no CI run started on {base} at {oid[:7]} within {waited:.0f} s"
        if waited >= timeout:
            what = f"{len(left)} still running" if runs else "no run started"
            return [], (
                f"CI on {base} not finished after {timeout:g} s ({what}): "
                f"gh run list --branch {base} --commit {oid[:7]}"
            )
        time.sleep(poll_seconds())


def red_issue(repo, pr, oid, failed):
    """(where, error): the issue that holds the failed runs."""
    number, base = pr.get("number"), pr.get("baseRefName")
    prefix = f"CI fails on {base}"
    title = f"{prefix} after #{number}"
    pattern = re.compile(rf"{re.escape(prefix)}(?: after #[0-9]+)?")
    known, error = open_issue(
        repo, lambda name: isinstance(name, str) and pattern.fullmatch(name),
        "--search", f'"{prefix}" in:title',
    )
    if error:
        return "", f"cannot look for an open issue: {error}"
    if known:
        return f"#{known} already holds it", ""
    runs = []
    for run in failed[:SHOWN]:
        name = clean(run.get("workflowName") or "", 80).replace("`", "").strip()
        runs.append(f"- `{name or 'workflow'}`: {clean(run.get('url'), 200)}")
    body = "\n".join(
        [
            f"After #{number} merged, CI failed on `{base}` at {oid[:7]}:",
            "",
            *runs,
            "",
            "The base branch stays red until a fix lands. Close this issue then.",
        ]
    )
    cmd = ["issue", "create", "--title", title, "--body", body, "--assignee", "@me"]
    rc, out, err = repo.gh(*cmd)
    if rc:
        return "", answer(err or out, rc)
    return clean(out), ""


def base_ci(repo, pr, timeout):
    """(lines, red): what the base branch's CI said about the merge."""
    base = pr.get("baseRefName") or ""
    if timeout <= 0 or not runs_on_push(repo, base):
        return [], False
    oid, error = merge_commit(repo, str(pr.get("number")))
    if error:
        return [f"Base CI not checked: {error.rstrip('.')}."], False
    print(f"Waiting for CI on {base} at {oid[:7]}...", flush=True)
    failed, note = wait_for_runs(repo, base, oid, timeout)
    if note:
        return [f"{note}."], False
    if not failed:
        return [f"CI passed on {base} at {oid[:7]}."], False
    where, error = red_issue(repo, pr, oid, failed)
    urls = [f"  {clean(r.get('url'), 200)}" for r in failed[:SHOWN]]
    if error:
        why = error.rstrip(".")
        return [*urls, f"Could not open an issue for it: {why}. Tell the user."], True
    if where.startswith("#"):
        return [*urls, f"{where}."], True
    return [*urls, f"Opened {where} for it."], True
