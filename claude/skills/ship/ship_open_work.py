"""What a merge must not leave behind: criteria, parked findings, owner stops.

The `criteria` gate reads the issues a pull request is for. Each `- [ ]` line
of an issue (its body, and the comments of whoever opened it) is ticked, or
names the follow-up issue that holds it (`#M`); otherwise the merge would close
the issue with that criterion unbuilt.

A passed test is not recorded while the tester's report holds a finding of
`note` severity, or one called out of scope, that is neither fixed nor filed.

When ship stops for the owner, the pull request gets the `needs-owner` label
and an issue assigned to the owner names what is stuck, so that the stop does
not live in one chat only. `status` lists the pull requests that wait.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re

from ship_base import *
from ship_judged import clean, read_plain
from ship_links import (
    answer,
    default_of,
    github_closes,
    links,
    numbers,
    prose,
    wanted,
)

UNTICKED = re.compile(r"[ \t>]*(?:[-*+]|\d{1,9}[.)])[ \t]+\[ \][ \t]+(\S.*)")
FOLLOW_UP = re.compile(r"(?<![\w&])#(\d{1,9})\b")
SHOWN = 5
NEEDS_OWNER = "needs-owner"
MAX_REPORT = 1024 * 1024
FINDING_ID = r"(`F\d{1,4}`|F\d{1,4})"
FINDING_PREFIX = re.compile(
    r" {0,3}(?:\|[ \t]*)?(?:#{1,6}[ \t]+|"
    r"(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[(?P<task>[ xX])\][ \t]+)?)?"
)
FINDING_START = re.compile(rf"(?:\*\*|__)?{FINDING_ID}(?![\w-])")
HEADING = re.compile(r" {0,3}(#{1,6})[ \t]")
PARKED = re.compile(
    r"\bseverity\b\W{0,6}note\b|[(\[][`*_]{0,2}note[`*_]{0,2}[)\]]"
    r"|\bF\d{1,4}\W{1,6}note\b|\|[ \t]*[`*_]{0,2}note[`*_]{0,2}[ \t]*\|"
    r"|\bout of (?:the )?scope\b|\boutside (?:of )?(?:the )?(?:issue'?s? )?scope\b",
    re.I,
)
# What clears a finding: a line of its own that says `F3: fixed` or
# `F3: filed as #12`, not a word in the finding's own text.
CLEARED = re.compile(
    rf"\W{{0,6}}{FINDING_ID}[*_]{{0,2}}[ \t]*:[*_]{{0,2}}[ \t]*"
    r"(?:fixed(?:[ \t]+(?:in|by)[ \t]+(?:[0-9a-f]{7,40}|#\d{1,9})\b)?"
    r"|filed as #\d{1,9}\b)"
    r"[\W]*$",
    re.I,
)


# ---------------------------------------------------------------- criteria


def criteria(state, detail, hints=()):
    return gate("criteria", state, detail, hints=hints)


def login(item):
    author = item.get("author") if isinstance(item, dict) else None
    name = author.get("login") if isinstance(author, dict) else None
    return name if isinstance(name, str) else ""


def issue_texts(repo, n):
    """(texts, error): the body of issue `n` and the comments of its author."""
    rc, out, err = repo.gh("issue", "view", str(n), "--json", "author,body,comments")
    if rc:
        return [], answer(err or out, rc)
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return [], "unreadable answer from gh issue view"
    who = login(data)
    texts = [data.get("body")]
    for item in data.get("comments") or []:
        if who and login(item) == who:
            texts.append(item.get("body"))
    return [t for t in texts if isinstance(t, str)], ""


def unticked(texts, own=()):
    """The text of each `- [ ]` line that names no follow-up issue.

    Inline code can be the whole criterion, but a number inside it is no
    follow-up. The issue's own number and the pull request's do not count.
    """
    own = {str(x) for x in own}
    out = []
    for text in texts:
        for line in prose(text, keep_inline=True).split("\n"):
            m = UNTICKED.fullmatch(line.rstrip())
            # Keep the list marker so literal fence characters stay inline.
            if m and not set(FOLLOW_UP.findall(prose(line))) - own:
                out.append(m.group(1))
    return out


def criteria_gate(repo, pr):
    """Every criterion of the issues the pull request closes is ticked, or has
    its own issue; or why not."""
    number = pr.get("number")
    data, error = links(repo, number)
    if error:
        return criteria("fail", f"cannot read the body of #{number}: {error}")
    if pr.get("baseRefName") == default_of(repo):
        issues = github_closes(data, repo.info().get("nameWithOwner") or "")
    else:
        # A later pull request into the default branch carries the closing lines.
        issues, _, part = wanted(pr.get("headRefName"), data.get("body"))
        if not issues and part:
            return criteria("pass", f"part of #{part}: its criteria stay open with it")
    if not issues:
        return criteria(
            "fail",
            "the pull request closes no issue: add `Closes #N` for the issue "
            "that holds the criteria",
        )
    missing = []
    for n in issues:
        texts, error = issue_texts(repo, n)
        if error:
            return criteria("fail", f"cannot read the criteria of #{n}: {error}")
        missing += [(n, line) for line in unticked(texts, (n, number))]
    if not missing:
        return criteria(
            "pass", f"every criterion of {numbers(issues)} is ticked or has an issue"
        )
    n, line = missing[0]
    more = f" (and {len(missing) - 1} more)" if len(missing) > 1 else ""
    detail = (
        f'#{n} has an unticked criterion: "{clean(line, 120)}"{more}: tick it once '
        "it is built, or write the number of its follow-up issue (#M) on the line"
    )
    hints = [f"#{k}: - [ ] {clean(text, 120)}" for k, text in missing[1:SHOWN]]
    return criteria("fail", detail, hints)


# ---------------------------------------------------------------- parked findings


def report_file(repo):
    return repo.record_file.with_suffix(".md")


def parked_findings(text):
    """The ids of the note and out-of-scope findings that are not fixed or filed.

    A finding runs from the line that starts with its id (a heading, a list
    item, a bold line or a table row) to the next finding, or to the next
    heading of its own level or higher; a finding that is no heading takes the
    level of the heading above it. It is cleared by a line of its own:
    `F3: fixed`, `F3: fixed in <commit>`, `F3: filed as #12`.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    sections, order, current, level, above = {}, [], None, 7, 2
    cleared = set()
    for line in lines:
        # Parse the prefix once. A task's text cannot start a new heading.
        prefix = FINDING_PREFIX.match(line)
        task = prefix["task"]
        done = CLEARED.match(line, prefix.end() if task else 0)
        if done and task != " ":  # an unchecked task is still pending
            cleared.add(done[1].strip("`").upper())
            continue
        m = FINDING_START.match(line, prefix.end())
        heading = HEADING.match(line)
        if m:
            current = m[1].strip("`")
            level = len(heading[1]) if heading else above
            if current not in sections:
                order.append(current)
                sections[current] = []
        elif heading and len(heading.group(1)) <= level:
            current, level = None, 7
        if heading:
            above = len(heading.group(1))
        if current:
            sections[current].append(line)
    return [
        i for i in order if i not in cleared and PARKED.search("\n".join(sections[i]))
    ]


def parked_refusal(repo):
    """Why a pass cannot be recorded for the tester's parked findings, or ''."""
    path = report_file(repo)
    rel = path.relative_to(repo.root).as_posix()
    data = read_plain(path, MAX_REPORT)
    if data is None:
        return ""
    if data is False:
        return f"{rel} is not a plain file of at most 1 MB: make it one"
    left = parked_findings(data.decode("utf-8", errors="replace"))
    if not left:
        return ""
    return (
        f"{', '.join(left)} in {rel} {'is' if len(left) == 1 else 'are'} a note or "
        "out of scope, and neither fixed nor filed: open an issue for each one and "
        f"write `{left[0]}: filed as #N` on a line of its own in the report, or "
        f"`{left[0]}: fixed` once it is"
    )


# ---------------------------------------------------------------- owner stops


def title_for(repo, pr):
    if pr:
        return f"Pull request #{pr.get('number')} waits for the owner"
    return f"Branch {clean(repo.branch, 80)} waits for the owner"


def open_owner_issue(repo, title):
    """(number, error): your open issue with this title, labelled or not."""
    rc, out, err = repo.gh(
        "issue", "list", "--state", "open", "--author", "@me",
        "--json", "number,title", "--limit", "200",
    )  # fmt: skip
    if rc:
        return None, answer(err or out, rc).rstrip(".")
    try:
        found = json.loads(out)
    except ValueError:
        found = None
    if not isinstance(found, list):
        return None, "unreadable answer from gh issue list"
    for item in found:
        if isinstance(item, dict) and item.get("title") == title:
            return item.get("number"), ""
    return None, ""


def not_ours(repo, pr):
    """Why the pull request is not ours to label, as the `own` gate reads it."""
    try:
        user = repo.user()
    except ToolError as exc:
        return f"cannot tell whose it is: {str(exc).rstrip('.')}"
    author = (pr.get("author") or {}).get("login") or ""
    if author.lower() != user.lower():
        return f"opened by {author or 'someone else'}, not by {user}"
    if pr.get("isCrossRepository"):
        return "it comes from a fork"
    return ""


def park(repo, reason, findings):
    """Hand an acceptance test stop to the owner, even before there is a PR.
    Someone else's pull request is not labelled; the issue names the branch."""
    lines = []
    try:
        pr = repo.pr()
    except ToolError as exc:
        pr = None
        lines.append(f"Could not read the pull request: {str(exc).rstrip('.')}.")
    why = not_ours(repo, pr) if pr else ""
    if why:
        lines.append(f"#{pr.get('number')} not labelled {NEEDS_OWNER}: {why}.")
        pr = None
    report = report_file(repo).relative_to(repo.root).as_posix()
    evidence = (
        f"Their steps and evidence are in the local test report ({report}) "
        "of the checkout that ran the test."
    )
    then = "run the acceptance test again"
    return lines + park_pr(repo, pr, reason, findings, evidence, then)


def park_judge_stop(repo, pr, gates):
    """Use the PR and findings checked by the gates, only on our own open PR."""
    by_name = {g["gate"]: g for g in gates}
    judged = by_name["judged"]
    if "owner_findings" not in judged or by_name["own"]["state"] != "pass":
        return []
    evidence = " ".join(
        [
            judged.get("owner_why", ""),
            "The judge record is local to the checkout that ran the loop: "
            "loop.py status there shows the rounds and the items.",
        ]
    ).strip()
    then = "go on with the judge loop (/judge-loop)"
    return park_pr(repo, pr, judged["detail"], judged["owner_findings"], evidence, then)


def park_pr(repo, pr, reason, findings, evidence, then):
    """Label the pull request and open an issue for the owner; lines to print."""
    lines = []
    rc, out, err = repo.gh(
        "label", "create", NEEDS_OWNER, "--color", "D93F0B",
        "--description", "ship stopped: the owner decides",
    )  # fmt: skip
    labelled = rc == 0 or "already exists" in f"{err} {out}".lower()
    if pr:
        number = str(pr.get("number"))
        rc, out, err = repo.gh("pr", "edit", number, "--add-label", NEEDS_OWNER)
        if rc:
            why = answer(err or out, rc).rstrip(".")
            lines.append(f"Could not label #{number} {NEEDS_OWNER}: {why}.")
        else:
            lines.append(f"Labelled #{number} {NEEDS_OWNER}.")
    title = title_for(repo, pr)
    known, error = open_owner_issue(repo, title)
    # A judge's key includes the role as well as an id of up to 20 characters.
    stuck = ", ".join(clean(str(f), 40) for f in findings)
    stuck = f"Stuck findings: {stuck}." if stuck else "No finding is named."
    if error:
        lines.append(
            f"Could not look for an open issue for the owner: {error}. None "
            "opened: tell the user."
        )
        return lines
    if known:
        note = f"ship stopped again: {clean(reason)}. {stuck}"
        rc, out, err = repo.gh("issue", "comment", str(known), "--body", note)
        if rc:
            why = answer(err or out, rc).rstrip(".")
            lines.append(
                f"Issue #{known} already asks the owner; adding to it failed: {why}."
            )
        else:
            lines.append(
                f"Issue #{known} already asks the owner; added this stop to it."
            )
        return lines
    where = f"#{pr.get('number')} ({clean(repo.branch, 80)})" if pr else "the branch"
    body = "\n".join(
        [
            f"ship stopped on {where}: {clean(reason)}.",
            "",
            f"{stuck} {evidence}",
            "",
            "The work waits for a decision. Once it is made, take the "
            f"{NEEDS_OWNER} label off the pull request, close this issue and "
            f"{then}.",
        ]
    )
    cmd = ["issue", "create", "--title", title, "--body", body]
    cmd += ["--assignee", "@me"]
    if labelled:
        cmd += ["--label", NEEDS_OWNER]
    rc, out, err = repo.gh(*cmd)
    if rc:
        why = answer(err or out, rc).rstrip(".")
        lines.append(f"Could not open an issue for the owner: {why}. Tell the user.")
    else:
        lines.append(f"Opened {clean(out)} for the owner.")
    return lines


def waiting(repo):
    """([pull request numbers], [lines]): your open pull requests that wait."""
    rc, out, err = repo.gh(
        "pr", "list", "--state", "open", "--label", NEEDS_OWNER, "--author", "@me",
        "--json", "number,headRefName", "--limit", "50",
    )  # fmt: skip
    if rc:
        why = answer(err or out, rc).rstrip(".")
        return [], [f"Could not list the pull requests that wait for the owner: {why}."]
    try:
        found = json.loads(out)
    except ValueError:
        found = None
    if not isinstance(found, list):
        return [], [
            "Could not list the pull requests that wait for the owner: unreadable "
            "answer from gh pr list."
        ]
    rows = [p for p in found if isinstance(p, dict) and type(p.get("number")) is int]
    return [p["number"] for p in rows], [
        f"Waiting for the owner: #{p['number']} {clean(p.get('headRefName'), 80)}"
        for p in rows
    ]
