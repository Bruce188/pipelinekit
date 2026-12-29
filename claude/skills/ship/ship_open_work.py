"""What a merge must not leave behind: criteria, parked findings, owner stops.

The `criteria` gate reads the issues a pull request is for. Each `- [ ]` line
of an issue's body, the checklist the `tested` gate reads too, is ticked, or
names the open follow-up issue or pull request that holds it (`#M`); otherwise
the merge would close the issue with that criterion unbuilt.

A passed test is not recorded while the tester's report holds a finding of
`note` severity, or one called out of scope, that is neither fixed nor filed.

When ship stops for the owner, the pull request gets the `needs-owner` label
and an issue assigned to the owner names what is stuck, so that the stop does
not live in one chat only. `status` lists the pull requests that wait, and the
`review` gate holds a pull request while it carries the label or an open owner
issue names it. Nothing is
written to GitHub for someone else's pull request or a repository you cannot
write to.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re

from ship_base import *
from ship_judged import clean, read_plain
from ship_links import (
    answer,
    closing_issues,
    default_of,
    github_closes,
    links,
    numbers,
    partial_issues,
    prose,
    visibility_problem,
    wanted,
)

UNTICKED = re.compile(r"[ \t>]*(?:[-*+]|\d{1,9}[.)])[ \t]+\[ \][ \t]+(\S.*)")
FOLLOW_UP = re.compile(r"(?<![\w&])#(\d{1,9})\b")
SHOWN = 5
NEEDS_OWNER = "needs-owner"
OWNER_PHRASE = "waits for the owner"
WRITERS = ("ADMIN", "MAINTAIN", "WRITE")
MAX_REPORT = 1024 * 1024
FINDING_ID = r"(`F\d{1,4}`|F\d{1,4})"
FINDING_PREFIX = re.compile(
    r" {0,3}(?:\|[ \t]*)?(?:#{1,6}[ \t]+|"
    r"(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[(?P<task>[ xX])\][ \t]+)?)?"
)
FINDING_START = re.compile(rf"(?:\*\*|__)?{FINDING_ID}(?![\w-])")
# `- F1 (blocker), F2 (note)`: each id of a list on one line starts its own part.
NEXT_ID = re.compile(rf"[,;][ \t]*(?=(?:\*\*|__)?{FINDING_ID}(?![\w-]))")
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


def issue_body(repo, name, n):
    """(body, error) of issue `n`: the checklist the tested gate reads too."""
    project = ("--repo", name) if name else ()
    rc, out, err = repo.gh("issue", "view", str(n), *project, "--json", "body,state")
    if rc:
        return "", answer(err or out, rc)
    try:
        data = json.loads(out)
        body, state = data.get("body"), data.get("state")
    except (ValueError, AttributeError):
        body = state = None
    if not isinstance(body, str) or state not in ("OPEN", "CLOSED"):
        return "", "unreadable answer from gh issue view"
    previous = repo.issue_states.setdefault((name, n), state)
    if previous != state:
        return "", f"issue {name}#{n} changed from {previous} to {state}"
    return body, ""


def unticked(texts, own=()):
    """(text, numbers) of each `- [ ]` line: the issue numbers it names.

    Inline code can be the whole criterion, but a number inside it is no
    follow-up. The issue's own number and the pull request's do not count.
    """
    own = {str(x) for x in own}
    out = []
    for text in texts:
        for line in prose(text, keep_inline=True).split("\n"):
            m = UNTICKED.fullmatch(line.rstrip())
            # Keep the list marker so literal fence characters stay inline.
            if m:
                visible = prose(line, declarations=False)
                out.append((m.group(1), set(FOLLOW_UP.findall(visible)) - own))
    return out


def follow_up_state(repo, name, m):
    """(state, error) of follow-up #m as gh reports it; 'NOT FOUND' when there
    is no issue or pull request of that number."""
    project = ("--repo", name) if name else ()
    rc, out, err = repo.gh("issue", "view", m, *project, "--json", "state")
    if rc:
        why = answer(err or out, rc)
        missing = "could not resolve to an issue or pull request" in why.lower()
        return ("NOT FOUND", "") if missing else ("", why)
    try:
        state = json.loads(out).get("state")
    except (ValueError, AttributeError):
        state = None
    if not isinstance(state, str) or state.upper() not in ("OPEN", "CLOSED", "MERGED"):
        return "", "unreadable answer from gh issue view"
    return state.upper(), ""


def criteria_gate(repo, pr):
    """Every criterion of the issues the pull request closes is ticked, or names
    an open follow-up issue or pull request; or why not."""
    number = pr.get("number")
    data, error = links(repo, number)
    if error:
        return criteria("fail", f"cannot read the body of #{number}: {error}")
    here = repo.info().get("nameWithOwner") or ""
    if problem := visibility_problem(data.get("body")):
        return criteria("fail", problem)
    closing = closing_issues(data, here)
    parts = partial_issues(data["body"])
    for n in parts:
        if repo.merge_pr and ("", n) not in closing:
            _, error = issue_body(repo, "", n)
            if error:
                return criteria("fail", f"cannot read partial issue #{n}: {error}")
    into_default = pr.get("baseRefName") == default_of(repo)
    if into_default:
        issues = github_closes(data, here)
        if not issues and parts:
            return criteria(
                "fail",
                f"the pull request does part of #{parts[0]}, and a merge into the "
                "default branch must close an issue: open an issue for this part "
                f"with its criteria, close that one (`Closes #M`) and keep "
                f"#{parts[0]} open with `Part of #{parts[0]}`",
            )
    else:
        # A later pull request into the default branch carries the closing lines.
        issues, _, part = wanted(pr.get("headRefName"), data.get("body"))
        issues.extend(n for name, n in sorted(closing) if not name and n not in issues)
        if not issues and part and not closing:
            return criteria("pass", f"part of #{part}: its criteria stay open with it")
    if not issues and (into_default or not closing):
        return criteria(
            "fail",
            "the pull request closes no issue: add `Closes #N` for the issue "
            "that holds the criteria",
        )
    # Keep follow-up numbers scoped to the repository of each checklist.
    groups = {"": issues} if issues else {}
    for name, n in sorted(closing):
        if name:
            groups.setdefault(name, []).append(n)
    details = []
    for name, group in groups.items():
        result = checklist_gate(repo, name, group, number)
        if result["state"] != "pass":
            return result
        details.append(result["detail"])
    return criteria("pass", "; ".join(details))


def checklist_gate(repo, name, issues, number):
    own = issues if name else (*issues, number)
    lines = []
    for n in issues:
        body, error = issue_body(repo, name, n)
        if error:
            return criteria("fail", f"cannot read the criteria of {name}#{n}: {error}")
        if repo.merge_pr:
            repo.criteria_bodies[name, n] = body
        # A follow-up this merge closes as well is no follow-up.
        lines += [(n, *line) for line in unticked([body], own)]
    # Each number once: a closed issue, or a merged pull request, holds nothing.
    states = {}
    for m in sorted({m for *_, nums in lines for m in nums}, key=int):
        states[m], error = follow_up_state(repo, name, m)
        if error:
            return criteria(
                "fail", f"cannot tell whether follow-up {name}#{m} is open: {error}"
            )
    missing = [
        (n, text, nums)
        for n, text, nums in lines
        if not any(states[m] == "OPEN" for m in nums)
    ]
    if not missing:
        labels = numbers(issues).replace("#", f"{name}#")
        return criteria(
            "pass", f"every criterion of {labels} is ticked or has an issue"
        )
    n, line, nums = missing[0]
    more = f" (and {len(missing) - 1} more)" if len(missing) > 1 else ""
    why = "; ".join(f"#{m} is {states[m].lower()}" for m in sorted(nums, key=int))
    detail = (
        f'{name}#{n} has an unticked criterion: "{clean(line, 120)}"'
        f"{': ' + why if why else ''}{more}: tick it once it is built, or write the "
        "number of an open follow-up issue (#M) on the line"
    )
    hints = [f"{name}#{k}: - [ ] {clean(text, 120)}" for k, text, _ in missing[1:SHOWN]]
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
        pieces = [(None, line)]
        if m:
            current = m[1].strip("`")
            level = len(heading[1]) if heading else above
            pieces, start = [], 0
            for cut in NEXT_ID.finditer(line, m.end()):
                pieces.append(line[start : cut.start()])
                start = cut.end()
            pieces.append(line[start:])
            ids = [current] + [FINDING_START.match(p)[1].strip("`") for p in pieces[1:]]
            pieces = list(zip(ids, pieces, strict=True))
            for i, _ in pieces:
                if i not in sections:
                    order.append(i)
                    sections[i] = []
        elif heading and len(heading.group(1)) <= level:
            current, level = None, 7
        if heading:
            above = len(heading.group(1))
        for i, piece in pieces:
            if i or current:
                sections[i or current].append(piece)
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
        return f"Pull request #{pr.get('number')} {OWNER_PHRASE}"
    return f"Branch {clean(repo.branch, 80)} {OWNER_PHRASE}"


def titles_for(repo, pr):
    """The titles of the owner issue of this work: a stop before the pull
    request opened named the branch."""
    return [title_for(repo, pr), title_for(repo, None)] if pr else [title_for(repo, pr)]


def owner_issues(repo):
    """(issues, error): your open owner issues, as [{number, title}]."""
    # ponytail: the first 200 owner issues; page through them if a user has more.
    rc, out, err = repo.gh(
        "issue", "list", "--state", "open", "--author", "@me",
        "--search", f'"{OWNER_PHRASE}" in:title',
        "--json", "number,title", "--limit", "200",
    )  # fmt: skip
    if rc:
        return [], answer(err or out, rc).rstrip(".")
    try:
        found = json.loads(out)
    except ValueError:
        found = None
    if not isinstance(found, list):
        return [], "unreadable answer from gh issue list"
    return [i for i in found if isinstance(i, dict)], ""


def pick(found, titles):
    """The number of the first issue with one of these titles, in their order."""
    for title in titles:
        for item in found:
            if item.get("title") == title and type(item.get("number")) is int:
                return item["number"]
    return None


def labels_of(pr):
    return {
        label.get("name") for label in pr.get("labels") or [] if isinstance(label, dict)
    }


def owner_hold(repo, pr):
    """The `review` gate while the pull request waits for the owner, else None.

    It waits while it carries the label, or while an open owner issue names it
    or its branch: a stop before the pull request opened, or one whose label
    could not be set, leaves only the issue."""
    number = pr.get("number")
    labelled = NEEDS_OWNER in labels_of(pr)
    found, error = owner_issues(repo)
    known = pick(found, titles_for(repo, pr))
    decided = "once they have decided"
    if labelled and (known or error):
        issue = f"issue #{known}" if known else "the owner issue"
        lookup = f". Could not look it up: {error}" if error else ""
        detail = (
            f"#{number} carries the {NEEDS_OWNER} label, so it waits for the owner "
            f"({issue}): the owner takes the label off and closes that issue "
            f"{decided}{lookup}"
        )
    elif labelled:
        detail = (
            f"#{number} carries the {NEEDS_OWNER} label, but no open owner issue of "
            "ship names it, so the label may have been set by someone else: ask the "
            "user whether it may come off"
        )
    elif known:
        detail = (
            f"issue #{known} asks the owner about #{number}, so it waits for the "
            f"owner: the owner closes that issue {decided}"
        )
    elif error:
        return gate(
            "review",
            "fail",
            f"cannot look for an open owner issue of #{number}: {error}",
        )
    else:
        return None
    return gate("review", "fail", detail, stop=True)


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


def cannot_write(repo):
    """Why you may not open an issue in this repository, or ''."""
    rc, out, err = repo.gh("repo", "view", "--json", "viewerPermission")
    if rc:
        why = answer(err or out, rc).rstrip(".")
        return f"cannot tell whether you can write to this repository: {why}"
    try:
        found = json.loads(out).get("viewerPermission")
    except (ValueError, AttributeError):
        found = None
    if found not in WRITERS:
        return f"you cannot write to this repository ({clean(found or 'unknown', 20)})"
    return ""


def park(repo, reason, findings):
    """Hand an acceptance test stop to the owner, even before there is a PR.

    Nothing is written to GitHub for someone else's pull request, one from a
    fork, or, before there is one, a repository you cannot write to."""
    lines = []
    try:
        pr = repo.pr()
    except ToolError as exc:
        pr = None
        lines.append(f"Could not read the pull request: {str(exc).rstrip('.')}.")
    if pr:
        why = not_ours(repo, pr)
        if why:
            return lines + [
                f"#{pr.get('number')} not labelled {NEEDS_OWNER} and no owner issue "
                f"opened: {why}. Nothing was filed: tell the user."
            ]
    else:
        why = cannot_write(repo)
        if why:
            return lines + [
                f"No owner issue opened: {why}. Nothing was filed: tell the user."
            ]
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


def last_text(repo, n):
    """The last comment of issue `n`, or its body; '' when gh cannot say."""
    rc, out, _ = repo.gh("issue", "view", str(n), "--json", "body,comments")
    try:
        data = json.loads(out) if rc == 0 else {}
        texts = [data.get("body")] + [c.get("body") for c in data.get("comments") or []]
    except (ValueError, AttributeError):
        return ""
    texts = [t for t in texts if isinstance(t, str)]
    return texts[-1] if texts else ""


def park_pr(repo, pr, reason, findings, evidence, then):
    """Label the pull request and open an issue for the owner; lines to print.

    Called only for your own pull request, or without one where you can write."""
    lines = []
    done = bool(pr) and NEEDS_OWNER in labels_of(pr)
    labelled = done
    if not done:
        rc, out, err = repo.gh(
            "label", "create", NEEDS_OWNER, "--color", "D93F0B",
            "--description", "ship stopped: the owner decides",
        )  # fmt: skip
        labelled = rc == 0 or "already exists" in f"{err} {out}".lower()
    if pr and not done:
        number = str(pr.get("number"))
        rc, out, err = repo.gh("pr", "edit", number, "--add-label", NEEDS_OWNER)
        if rc:
            why = answer(err or out, rc).rstrip(".")
            lines.append(f"Could not label #{number} {NEEDS_OWNER}: {why}.")
        else:
            lines.append(f"Labelled #{number} {NEEDS_OWNER}.")
    found, error = owner_issues(repo)
    known = pick(found, titles_for(repo, pr))
    # A judge's key includes the role as well as an id of up to 20 characters.
    stuck = ", ".join(clean(str(f), 40) for f in findings)
    stuck = f"Stuck findings: {stuck}." if stuck else "No finding is named."
    if error:
        lines.append(
            f"Could not look for an open issue for the owner: {error}. None "
            "opened: tell the user."
        )
        return lines
    where = f"#{pr.get('number')} ({clean(repo.branch, 80)})" if pr else "the branch"
    if known:
        said = last_text(repo, known)
        # A retry says the same, line for line: a reason that is part of an
        # earlier one is a new stop.
        lines_said = said.splitlines()
        before = [
            f"ship stopped on {w}: {clean(reason)}." for w in (where, "the branch")
        ]
        retry = f"ship stopped again: {clean(reason)}. {stuck}" in lines_said or (
            any(line in lines_said for line in before)
            and any(line.startswith(stuck) for line in lines_said)
        )
        if retry:
            lines.append(
                f"Issue #{known} already asks the owner about this stop; nothing added."
            )
            return lines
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
    cmd = ["issue", "create", "--title", title_for(repo, pr), "--body", body]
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


def waiting(repo, pr=None):
    """([pull request numbers], [lines], error): your open pull requests that
    wait for the owner, each with its owner issue and the step that ends it.

    Those with the label, and the open pull request `pr` while an owner issue
    names it or its branch."""
    rc, out, err = repo.gh(
        "pr", "list", "--state", "open", "--label", NEEDS_OWNER, "--author", "@me",
        "--json", "number,headRefName", "--limit", "50",
    )  # fmt: skip
    try:
        found = json.loads(out) if rc == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, list):
        why = "unreadable answer from gh pr list"
        if rc:
            why = answer(err or out, rc).rstrip(".")
        line = f"Could not list the pull requests that wait for the owner: {why}."
        return [], [line], why
    rows = [p for p in found if isinstance(p, dict) and type(p.get("number")) is int]
    here = pr and pr.get("state") == "OPEN" and type(pr.get("number")) is int
    if not rows and not here:
        return [], [], ""
    issues, _ = owner_issues(repo)
    named = here and pr["number"] not in {p["number"] for p in rows}
    if named and pick(issues, titles_for(repo, pr)):
        rows.append({"number": pr["number"], "headRefName": pr.get("headRefName")})
    if not rows:
        return [], [], ""
    lines = []
    for p in rows:
        head = clean(p.get("headRefName"), 80)
        titles = [
            f"Pull request #{p['number']} {OWNER_PHRASE}",
            f"Branch {head} {OWNER_PHRASE}",
        ]
        known = pick(issues, titles)
        where = f" (issue #{known})" if known else ""
        lines.append(f"Waiting for the owner: #{p['number']} {head}{where}")
    lines.append(
        f"  Once the owner decides, they take the {NEEDS_OWNER} label off the pull "
        "request and close its owner issue."
    )
    return [p["number"] for p in rows], lines, ""
