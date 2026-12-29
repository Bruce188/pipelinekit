"""The standard checks of ship.py: a green base, the acceptance criteria of the
issue, and the lines in a project's CLAUDE.md that switch one of them off."""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re

from ship_base import *
from ship_judged import MAX_TEXT_FILE, base_blob, show_branch
from ship_links import links, prose, wanted

# `Green base: off`, `Acceptance test: off`, `Combined test: off`: on its own
# line, after the same lead `Release files:` may have. A sentence that only
# mentions the line does not count.
SWITCH = re.compile(
    r"^[*_]*(green base|acceptance test|combined test)[*_]*\s*:[*_]*\s*off"
    r"[*_.\s]*(?:-->)?\s*$",
    re.I,
)
CRITERION = re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s+(.+?)\s*$")
MARKS = re.compile(r"\[([^\]]*)\]\([^)]*\)")
SHOWN_CRITERIA = 5
CRITERION_WIDTH = 80
NO_ISSUE = (
    "no issue to test against: name it in the branch (<type>/<issue#>-<slug>) "
    "or the pull request body"
)


def switch_name(raw):
    """The check a line switches off ('green base', ...), or None."""
    line = LINE_LEAD.sub("", raw.strip(), count=1).replace("`", "")
    m = SWITCH.match(line)
    return m.group(1).lower() if m else None


def off_checks(repo, base):
    """{check: where its off line stands} on the base branch as the remote has it.

    Never the checkout and never the user-level file: a branch cannot switch a
    check off for its own pull request.
    """
    found = {}
    if not base:
        return found
    ref = f"refs/remotes/{repo.remote}/{base}"
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        data = base_blob(repo, f"{ref}:{rel}")
        if data is None or len(data) > MAX_TEXT_FILE:
            continue
        text = data.decode("utf-8", "replace").lstrip("﻿")
        for number, raw in enumerate(text.splitlines(), 1):
            name = switch_name(raw)
            if name:
                found.setdefault(name, f"{rel}:{number} on {show_branch(base)}")
    return found


# ---------------------------------------------------------------- green base


def ci_workflow(repo, base=""):
    """(file name, text) of the CI workflow, or None without one.

    `ci.yml` or `ci.yaml`; else the first workflow file that runs on pull
    requests. The files on the base branch as the remote has it count first,
    then the checkout's: a branch that deletes its workflow does not skip the
    check for its own pull request.
    """
    texts = {}
    folder = repo.root / ".github" / "workflows"
    for path in sorted(p for p in folder.glob("*.y*ml") if p.is_file()):
        try:
            texts[path.name] = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            texts[path.name] = ""
    if base:
        ref = f"refs/remotes/{repo.remote}/{base}"
        rc, out, _ = repo.try_git("ls-tree", "--name-only", f"{ref}:.github/workflows")
        for name in sorted(out.splitlines()) if not rc else ():
            if name.endswith((".yml", ".yaml")):
                data = base_blob(repo, f"{ref}:.github/workflows/{name}")
                if data is not None and len(data) <= MAX_TEXT_FILE:
                    texts[name] = data.decode("utf-8", "replace")
    texts = dict(sorted(texts.items()))
    for name in ("ci.yml", "ci.yaml"):
        if name in texts:
            return name, texts[name]
    for name, text in texts.items():
        if "pull_request" in text:
            return name, text
    return None


def latest_run(repo, branch, workflow):
    """(the latest run of `workflow` on `branch` or None, error)."""
    rc, out, err = repo.gh(
        "run", "list", "--branch", branch, "--workflow", workflow, "--limit", "1",
        "--json", "databaseId,headSha,status,conclusion,url",
    )  # fmt: skip
    if rc:
        return None, f"gh run list: {said(err or out, rc)}"
    try:
        runs = json.loads(out or "[]")
    except ValueError:
        runs = None
    if not isinstance(runs, list):
        return None, "gh run list: unreadable answer"
    first = runs[0] if runs else None
    return (first if isinstance(first, dict) else None), ""


def tool_failure(detail):
    g = gate("green", "fail", detail)
    g["tool"] = True  # git or gh could not answer: `ship.py green` exits 2
    return g


def branch_green(repo, branch, tip, name, text):
    """The green gate for one branch tip; None when its latest run passed."""
    fix = f"run CI again with gh workflow run {name} --ref {branch}"
    if "workflow_dispatch" not in text:
        fix += f" (add workflow_dispatch to {name} first)"
    found, error = latest_run(repo, branch, name)
    if error:
        return tool_failure(error)
    if not found or found.get("headSha") != tip:
        return gate("green", "fail", f"no CI run on {short(tip)} of {branch}: {fix}")
    if found.get("status") != "completed":
        return gate("green", "pending", f"CI still running on {branch}")
    conclusion = found.get("conclusion") or "no conclusion"
    if conclusion != "success":
        detail = f"CI on {branch} at {short(tip)}: {conclusion}; {fix}"
        hint = f"read the log: gh run view {found.get('databaseId')} --log-failed"
        return gate("green", "fail", detail, hints=[hint])
    return None


def green_gate(repo, base, head_branch="", head_sha=""):
    """The latest CI run on the base tip (and on the head, when given) passed."""
    where = off_checks(repo, base).get("green base")
    if where:
        return gate("green", "pass", f"off: {where}")
    found = ci_workflow(repo, base)
    if not found:
        return gate("green", "pass", "no CI workflow")
    if not base:
        return gate("green", "fail", "no base branch to check CI on")
    rc, tip, err = repo.try_git(
        "rev-parse", "-q", "--verify", f"refs/remotes/{repo.remote}/{base}^{{commit}}"
    )
    if rc:
        why = git_said(err, rc) if err else f"{repo.remote}/{base} is not fetched"
        return tool_failure(f"cannot read the tip of {base}: {why}")
    tips = [(base, tip)]
    if head_branch and head_branch != base:
        tips.append((head_branch, head_sha))
    for branch, sha in tips:
        problem = branch_green(repo, branch, sha, *found)
        if problem:
            return problem
    names = " and ".join(f"{b} at {short(s)}" for b, s in tips)
    return gate("green", "pass", f"CI passed on {names}")


# ---------------------------------------------------------------- acceptance


def issue_checklist(repo, n):
    """(the checklist items of issue `n`, error)."""
    rc, out, err = repo.gh("issue", "view", str(n), "--json", "body")
    if rc:
        return [], f"cannot read issue #{n}: {said(err or out, rc)}"
    try:
        body = json.loads(out).get("body")
    except (ValueError, AttributeError):
        body = None
    if not isinstance(body, str):
        return (
            [],
            f"cannot read issue #{n}: unreadable answer from {gh_name('issue view')}",
        )
    found = []
    for line in prose(body).splitlines():
        m = CRITERION.match(line)
        if m:
            found.append(m.group(1))
    return found, ""


def current_criteria(repo, pr):
    """(["#<issue> <criterion>", ...], error) for the issues the work is for."""
    body = ""
    if pr:
        data, error = links(repo, pr.get("number"))
        if error:
            return [], f"cannot read the pull request body: {error}"
        body = data.get("body") or ""
    head = (pr or {}).get("headRefName") or repo.branch
    issues, _, part = wanted(head, body)
    if part and part not in issues:
        issues.append(part)  # part of an issue is tested against that issue
    if not issues:
        return [], NO_ISSUE
    out = []
    for n in issues:
        found, error = issue_checklist(repo, n)
        if error:
            return [], error
        if not found:
            return [], f"issue #{n} has no acceptance criteria checklist"
        out += [f"#{n} {text}" for text in found]
    return out, ""


def clip(text):
    text = MARKS.sub(r"\1", text)
    for mark in ("**", "__", "~~", "`"):
        text = text.replace(mark, "")
    text = " ".join(text.split())
    if len(text) > CRITERION_WIDTH:
        text = text[: CRITERION_WIDTH - 3].rstrip() + "..."
    return text


def show_criteria(items):
    """At most five criteria, each clipped, then how many more there are."""
    shown = "; ".join(clip(c) for c in items[:SHOWN_CRITERIA])
    more = len(items) - SHOWN_CRITERIA
    return f"{shown}; and {more} more" if more > 0 else shown


# An issue number written on a criterion line, as the criteria gate asks for a
# follow-up: it does not change what the criterion asks.
ISSUE_REF = re.compile(r"(?<![\w&])#\d{1,9}\b")


def criterion_key(text):
    """A stored criterion "#<issue> <text>" without the issue numbers in its text."""
    head, _, rest = str(text).partition(" ")
    return f"{head} {' '.join(ISSUE_REF.sub(' ', rest).split())}"


def missing_criteria(stored, current):
    """The current criteria a passed round did not cover."""
    stored = stored if isinstance(stored, list) else []
    covered = {criterion_key(c) for c in stored}
    return [c for c in current if criterion_key(c) not in covered]
