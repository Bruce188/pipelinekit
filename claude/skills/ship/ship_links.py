"""The linked gate of ship.py, and what follows a merge for the issues it closes.

GitHub closes an issue when a pull request that says `Closes #N` merges into
the default branch, and only then. A pull request into any other branch merges
without closing its issue; the release pull request that later brings that
branch into the default one has to carry the keywords instead.

The issues of a pull request are the number in its branch name
(`<type>/<issue#>-<slug>`) and every issue its body names after a closing
keyword (`Closes`, `Fixes`, `Resolves` and their other forms) or after a word
that looks like a misspelt one. GitHub's own list, `closingIssuesReferences`,
decides whether a pull request into the default branch closes them. Keywords in
HTML comments and in code do not count, as on GitHub. A body that says
`Part of #N` or `Refs #N` of the branch's issue does only part of its work, and
the merge does not close it.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import contextlib
import difflib
import json
import os
import re
import tempfile
import time

from ship_base import *
from ship_judged import clean

KEYWORDS = (
    "close",
    "closes",
    "closed",
    "fix",
    "fixes",
    "fixed",
    "resolve",
    "resolves",
    "resolved",
)
# A keyword's real inflections (`Closing`, `fixs`, `Resolving`)...
INFLECTED = re.compile(r"(?:clos|fix|resolv)(?:e|es|ed|ing|s)?")
# ...or a near miss of one: same first letter, length within one, this alike.
NEAR = 0.85
ISSUE_NUMBER = r"(?P<n>\d{1,9})(?![\w-])"
ISSUE = "#" + ISSUE_NUMBER
# `Closes #4` and the issues listed after it, which GitHub does not close:
# `Closes #4, #5` and `Fixes #4 and #5` close #4 alone.
CLOSING = re.compile(
    r"(?<![\w-])(?P<word>close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?:[ \t]*:)?[ \t]+"
    + ISSUE
    + r"(?P<more>(?:[ \t]*(?:,|&|\band\b)[ \t]*#\d{1,9}(?![\w-]))*)",
    re.I,
)
# Any word right before an issue, to find a keyword that is misspelt.
WORD_ISSUE = re.compile(r"(?<![\w-])(?P<word>[A-Za-z]{3,12})(?:[ \t]*:)?[ \t]+" + ISSUE)
BRANCH_ISSUE = re.compile(r"[A-Za-z]+/(\d{1,9})(?:[-_]|$)")
# `Part of #4`, `Refs #4`: the pull request does part of the issue's work.
PART = re.compile(r"(?<![\w-])(?:part[ \t]+of|refs?)(?:[ \t]*:)?[ \t]+" + ISSUE, re.I)
# Text where GitHub acts on no keyword, whichever starts first: a fenced code
# block (to its closing fence, or to the end when it has none), an HTML
# comment, an inline code span (within one paragraph and one list item; an
# escaped backtick, `\``, opens none).
HIDDEN = re.compile(
    r"^ {0,3}(?P<ticks>`{3,})[^`\n]*$(?:.*?^ {0,3}(?P=ticks)`*[ \t]*$|.*)"
    r"|^ {0,3}(?P<tildes>~{3,})[^\n]*$(?:.*?^ {0,3}(?P=tildes)~*[ \t]*$|.*)"
    r"|<!--.*?(?:-->|(?P<open_comment>\Z))"
    r"|(?<!`)(?<!(?<!\\)\\)(?P<span>`+)(?!`)"
    r"(?:(?!\n[ \t]*\n|\n[ \t>]*(?:[-*+]|\d{1,9}[.)])[ \t]).)*?(?<!`)(?P=span)(?!`)",
    re.M | re.S,
)
NONE_NAMED = (
    "no issue named: the branch name has no issue number "
    "(<type>/<issue#>-<slug>) and the body no `Closes #N` line"
)
# Seconds between reads of an issue still open after the merge, at the default
# SHIP_POLL_SECONDS of 15 and in proportion to it: GitHub closes issues in a
# background job.
CLOSE_WAITS = (1, 2, 4, 8)


def answer(text, rc):
    """What a failed command said, on one line, without its closing full stop."""
    return clean(said(text, rc)).rstrip(".")


def looks_like_keyword(word):
    """`Closing #4`, `fixs #4`: a word meant as a closing keyword.

    `fixture #3`, `closure #9` or `files #4` are not.
    """
    if INFLECTED.fullmatch(word):
        return True
    size = len(word)
    alike = [k for k in KEYWORDS if k[0] == word[:1] and abs(len(k) - size) <= 1]
    return bool(difflib.get_close_matches(word, alike, 1, NEAR))


def numbers(issues):
    """`#1`, `#1 and #2`, `#1, #2 and #3`."""
    names = [f"#{n}" for n in issues]
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def prose(body, *, keep_inline=False):
    """Drop code and HTML comments, keeping inline code only with keep_inline=True."""
    text = body if isinstance(body, str) else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if keep_inline:
        # A code span can cross lines without starting a new list item.
        return HIDDEN.sub(lambda m: m[0].replace("\n", " ") if m["span"] else " ", text)
    return HIDDEN.sub(" ", text)


FORMATTED = re.compile(
    r"\s*(?:\*\*)?(?P<word>close[sd]?|fix(?:e[sd])?|resolve[sd]?|part of|refs?)"
    r":?(?:\*\*)?\s+(?:\*\*#(?P<bold>\d+)\*\*|#(?P<plain>\d+)"
    r"|(?:<|\[#\d+\]\()?https://(?P<repo>[^/ ]+/[^/ ]+/[^/ ]+)/"
    r"(?P<kind>issues|pull)/(?P<link>\d+)[>)]?)\s*",
    re.I,
)


def declaration_problem(body, here, closing=()):
    """Diagnose unsupported spellings without counting hidden examples."""
    if not isinstance(body, str):
        return "cannot read the pull request body"
    text = body.replace("\r\n", "\n").replace("\r", "\n")
    for match in HIDDEN.finditer(text):
        if match["open_comment"] is not None:
            line = text.count("\n", 0, match.start()) + 1
            return f"close the open HTML comment on line {line} with '-->'"
    visible = HIDDEN.sub(lambda m: " " + "\n" * m[0].count("\n"), text)
    local = (os.environ.get("GH_HOST") or "github.com") + "/" + here
    for i, line in enumerate(visible.split("\n"), 1):
        if line.expandtabs(4).startswith("    "):
            continue  # indented code example
        m = FORMATTED.fullmatch(line)
        if not m or (m["plain"] and "**" not in line):
            continue
        lead = f"line {i} ({clean(line.strip())})"
        if m["repo"] and m["repo"].lower() != local.lower():
            return f"{lead} is not local; check the repository and issue number"
        n = m["plain"] or m["bold"] or m["link"]
        if (m["kind"] or "").lower() == "pull":
            return (
                f"{lead} names a pull request, not an issue. Use the actual issue "
                f"number in place of #{n} in '{m['word']} #{n}'"
            )
        if m["link"] and int(n) in closing:
            continue  # GitHub already confirms this local issue link
        return f"{lead}. Write '{m['word']} #{n}' for issue #{n}"
    return ""


def listed_issues(body, name_with_owner):
    """Local issue numbers, including owner/repo#N and links to the issue."""
    here = re.escape(name_with_owner)
    host = re.escape(os.environ.get("GH_HOST") or "github.com")
    reference = re.compile(
        rf"(?<![\w/.-])(?:(?:{here})?#|https://{host}/{here}/issues/)" + ISSUE_NUMBER,
        re.I,
    )
    return {int(m["n"]) for m in reference.finditer(prose(body))}


def named(body):
    """{issue: how the body names it}, in the order the body names them.

    ('closes', word): right after a keyword; ('only', word, first): listed
    after the issue a keyword closes; ('word', text): after a misspelt keyword.
    """
    text = prose(body)
    found = {}
    for m in CLOSING.finditer(text):
        first = int(m["n"])
        found[first] = ("closes", m["word"])
        for extra in re.findall(r"#(\d{1,9})", m["more"]):
            found.setdefault(int(extra), ("only", m["word"], first))
    for m in WORD_ISSUE.finditer(text):
        n, word = int(m["n"]), m["word"].lower()
        if n not in found and looks_like_keyword(word):
            found[n] = ("word", " ".join(m.group(0).split()))
    return found


def wanted(head, body):
    """(issues, how, part): the issues a pull request is for, how its body names
    them, and the branch's issue when the body says it does only part of it."""
    how, part, issues = named(body), None, []
    m = BRANCH_ISSUE.match(head or "")
    if m:
        n = int(m.group(1))
        parts = {int(p["n"]) for p in PART.finditer(prose(body))}
        if n not in how and n in parts:
            part = n
        else:
            issues.append(n)
    issues += [n for n in how if n not in issues]
    return issues, how, part


def work_issues(repo, pr):
    """Include local issues GitHub closes even without a plain keyword."""
    data = {}
    if pr:
        data, error = links(repo, pr.get("number"))
        if error:
            return [], None, f"cannot read the pull request body: {error}"
    head = (pr or {}).get("headRefName") or repo.branch
    issues, _, part = wanted(head, data.get("body"))
    if data:
        here = repo.info().get("nameWithOwner") or ""
        issues.extend(n for n in github_closes(data, here) if n not in issues)
    return issues, part, ""


def closed_by(body):
    """The issues a body closes: each one right after a keyword."""
    return {n for n, how in named(body).items() if how[0] == "closes"}


def login_of(pr):
    """The login of whoever opened `pr`, cleaned; '' for a deleted account."""
    author = pr.get("author")
    login = author.get("login") if isinstance(author, dict) else None
    return clean(login) if isinstance(login, str) else ""


def github_closes(data, name_with_owner):
    """The issues of this repository GitHub will close, as numbers."""
    out = []
    for item in data.get("closingIssuesReferences") or []:
        if not isinstance(item, dict):
            continue
        n = item.get("number")
        where = item.get("repository")
        where = where if isinstance(where, dict) else {}
        owner = where.get("owner")
        owner = owner.get("login") if isinstance(owner, dict) else None
        owner = owner if isinstance(owner, str) else ""
        name = where.get("name") if isinstance(where.get("name"), str) else ""
        full = f"{owner}/{name}" if owner else ""
        here = not full or full.lower() == name_with_owner.lower()
        if type(n) is int and here and n not in out:
            out.append(n)
    return out


def links(repo, number):
    """(data, error): the body of a pull request and the issues GitHub links.

    The gates share one read. Refresh after the wait and again after merging.
    """
    cache = repo.__dict__.setdefault("_links", {})
    if str(number) not in cache:
        cache[str(number)] = read_links(repo, number)
    return cache[str(number)]


def read_links(repo, number):
    rc, out, err = repo.gh(
        "pr", "view", str(number), "--json", "body,closingIssuesReferences"
    )
    if rc:
        return {}, answer(err or out, rc)
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(
        data.get("closingIssuesReferences", []), list
    ):
        return {}, "unreadable answer from gh pr view"
    here = repo.info().get("nameWithOwner") or ""
    if problem := declaration_problem(
        data.get("body"), here, github_closes(data, here)
    ):
        return {}, problem
    return data, ""


def release_pr(repo, base, default):
    """(pull request, error): the open one from `base` into the default branch.

    When none is open, the open one from `base` into any other branch: in a
    stack (feat/5-b -> feat/4-a -> release/1 -> main) the `Closes` lines then
    travel one pull request at a time.
    """
    rc, out, err = repo.gh(
        "pr", "list", "--head", base, "--state", "open", "--limit", "30",
        "--json", "number,author,body,isCrossRepository,baseRefName",
    )  # fmt: skip
    if rc:
        return None, answer(err or out, rc)
    try:
        found = json.loads(out)
    except ValueError:
        found = None
    if not isinstance(found, list):
        return None, "unreadable answer from gh pr list"
    found = [
        p
        for p in found
        if isinstance(p, dict)
        and type(p.get("number")) is int
        and isinstance(p.get("baseRefName"), str)
        and not p.get("isCrossRepository")
    ]
    home = [p for p in found if p["baseRefName"] == default] or found
    if not home:
        return None, ""
    other = min(home, key=lambda p: p["number"])
    if problem := declaration_problem(
        other.get("body"), repo.info().get("nameWithOwner") or ""
    ):
        return None, f"pull request #{other['number']}: {problem}"
    return other, ""


def why_not(n, how):
    """Why GitHub does not list issue `n` among those a pull request closes."""
    lead = f"#{n} is not linked:"
    if how is None:
        return (
            f"{lead} the branch names it, the body has no `Closes #{n}` line "
            f"(or `Part of #{n}` when this pull request does only part of it)"
        )
    if how[0] == "only":
        word, first = how[1], how[2]
        return (
            f"{lead} it follows `{word} #{first}`, which closes only #{first}; "
            f"give #{n} a `Closes #{n}` line of its own"
        )
    if how[0] == "word":
        return (
            f"{lead} `{clean(how[1])}` is not a closing keyword; write `Closes #{n}`, "
            f"or reword the sentence if #{n} is only mentioned"
        )
    return (
        f"{lead} the body says `{how[1]} #{n}`, but GitHub does not list #{n} "
        "among the issues it closes; check that it is an issue of this repository"
    )


def default_of(repo):
    return (repo.info().get("defaultBranchRef") or {}).get("name") or ""


def pair(base, default):
    return f"({clean(base)} -> {clean(default)})"


def with_part(detail, part):
    """`detail`, then a word on the branch's issue the merge does only part of."""
    note = "" if part is None else f"part of #{part}: this merge does not close it"
    return "; ".join(x for x in (detail, note) if x) or NONE_NAMED


CARRIES = "carries the `Closes` lines on"


def target(other, base, default):
    """(words for `other`, True when it goes into the default branch).

    Only a pull request into the default branch closes issues; in a stack the
    next one only carries the `Closes` lines a hop further.
    """
    into = pair(base, other["baseRefName"])
    if other["baseRefName"] == default:
        return f"the release pull request #{other['number']} {into}", True
    return f"the next pull request #{other['number']} {into}", False


def release_note(repo, base, default, issues):
    """(state, detail): the release pull request that will close `issues`."""
    lead = f"GitHub does not close {numbers(issues)} on a merge into {clean(base)}"
    other, error = release_pr(repo, base, default)
    if error:
        return "fail", (
            f"{lead}, and cannot find the pull request from {clean(base)}: {error}"
        )
    if other is None:
        return "pass", (
            f"{lead}; no pull request from {clean(base)} is open: "
            "give the one you open one `Closes #N` line per issue"
        )
    them, release = target(other, base, default)
    if set(issues) <= closed_by(other.get("body")):
        word = "closes" if release else "carries"
        return "pass", f"{lead}; {them} already {word} {numbers(issues)}"
    how, lines = ("will", "the `Closes` lines") if release else (CARRIES, "them")
    author = login_of(other)
    if author and author.lower() == repo.user().lower():
        return "pass", f"{lead}; {them} {how}: ship adds {lines} to it after the merge"
    return "pass", (
        f"{lead}; {them} {how}: it was opened by {author or 'someone else'}, so "
        f"ship prints {lines} to add after the merge"
    )


def linked_gate(repo, pr, followups=()):
    """The pull request lists its follow-ups and accounts for issues it closes."""
    if followups is None:
        return gate(
            "linked",
            "fail",
            "each open item needs an issue in the closing report. "
            "Run loop.py leftovers --file, then loop.py finish",
        )
    number = pr.get("number")
    base, default = pr.get("baseRefName") or "", default_of(repo)
    if not default:
        return gate("linked", "fail", "gh repo view did not name the default branch")
    data, error = links(repo, number)
    if error:
        return gate(
            "linked", "fail", f"cannot read the issues #{number} closes: {error}"
        )
    body = data.get("body")
    if followups:
        here = repo.info().get("nameWithOwner") or ""
        listed = listed_issues(body, here)
        # A follow-up after a keyword closes on this merge or on the release one.
        closing = set(named(body)) | set(github_closes(data, here))
        missing = [n for n in followups if n not in listed or n in closing]
        if missing:
            return gate(
                "linked",
                "fail",
                f"list {numbers(missing)} in the pull request body as follow-ups "
                "without a closing keyword",
            )
    issues, how, part = wanted(pr.get("headRefName"), body)
    if base == default:
        closes = github_closes(data, repo.info().get("nameWithOwner") or "")
        missing = [n for n in issues if n not in closes]
        if missing:
            why = "; ".join(why_not(n, how.get(n)) for n in missing)
            return gate("linked", "fail", why)
        part = None if part in closes else part
        done = f"closes {numbers(closes)} on the merge into {clean(default)}"
        return gate("linked", "pass", with_part(done if closes else "", part))
    # A word that only looks like a keyword fails here as well, so that the
    # release pull request gets no `Closes` line the body did not ask for.
    misspelt = [n for n in issues if how.get(n, ("",))[0] == "word"]
    if misspelt:
        why = "; ".join(why_not(n, how[n]) for n in misspelt)
        return gate("linked", "fail", why)
    if not issues:
        return gate("linked", "pass", with_part("", part))
    state, detail = release_note(repo, base, default, issues)
    return gate("linked", state, with_part(detail, part))


# ---------------------------------------------------------------- after the merge


def issue_open(repo, n):
    """(True when issue `n` is open, error)."""
    rc, out, err = repo.gh("issue", "view", str(n), "--json", "state")
    if rc:
        return False, answer(err or out, rc)
    try:
        state = json.loads(out).get("state")
    except (ValueError, AttributeError):
        state = None
    if not isinstance(state, str):
        return False, "unreadable answer from gh issue view"
    return state.upper() != "CLOSED", ""


def check_closed(repo, issues):
    """Lines on the issues a merge into the default branch should have closed.

    GitHub closes them in a background job, so an issue still open, or one that
    could not be read, is read again after each pause of CLOSE_WAITS.
    """
    waits = [w * poll_seconds() / 15 for w in CLOSE_WAITS]
    left, failed = list(issues), {}
    for wait in (0, *waits):
        if wait:
            time.sleep(wait)
        now = []
        for n in left:
            is_open, error = issue_open(repo, n)
            failed.pop(n, None)
            if error:
                failed[n] = error
            if error or is_open:
                now.append(n)
        left = now
        if not left:
            break
    closed = [n for n in issues if n not in left]
    lines = [f"Closed: {numbers(closed)}."] if closed else []
    lines += [
        f"#{n} was not closed within {sum(waits):g} s of the merge; check again with "
        f"gh issue view {n}, and close it with gh issue close {n} if GitHub does not."
        for n in left
        if n not in failed
    ]
    lines += [f"Could not read #{n}: {why}." for n, why in failed.items()]
    return lines


def edit_body(repo, number, body):
    """Replace the body of pull request `number`; return an error or ''."""
    try:
        fd, path = tempfile.mkstemp(prefix="ship-body-", suffix=".md")
    except OSError as exc:
        return clean(f"cannot write the new body: {exc}")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        rc, out, err = repo.gh("pr", "edit", str(number), "--body-file", path)
    except OSError as exc:
        return clean(f"cannot write the new body: {exc}")
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)
    return answer(err or out, rc) if rc else ""


def body_of(repo, number):
    """(body, error): the body of pull request `number` as GitHub has it now."""
    rc, out, err = repo.gh("pr", "view", str(number), "--json", "body")
    if rc:
        return "", answer(err or out, rc)
    try:
        body = json.loads(out).get("body")
    except (ValueError, AttributeError):
        body = None
    if not isinstance(body, str):
        return "", "unreadable answer from gh pr view"
    return body, ""


def carry(repo, base, default, issues):
    """Put a `Closes` line per issue on the release pull request, or print them."""
    other, error = release_pr(repo, base, default)
    if error:
        lines = [f"Closes #{n}" for n in issues]
        head = f"Could not find the pull request from {clean(base)}: {error}."
        return [
            f"{head} Put these lines in the body of the pull request from "
            f"{clean(base)}:",
            *(f"  {x}" for x in lines),
        ]
    if other is None:
        lines = [f"Closes #{n}" for n in issues]
        return [
            f"GitHub does not close {numbers(issues)} on a merge into "
            f"{clean(base)}, and no pull request from {clean(base)} is open. "
            f"When you open the pull request from {clean(base)}, put these lines "
            "in its body:",
            *(f"  {x}" for x in lines),
        ]
    number, body = other["number"], other.get("body")
    body = body if isinstance(body, str) else ""
    there = closed_by(body)
    missing = [n for n in issues if n not in there]
    lines = [f"Closes #{n}" for n in missing]
    them, release = target(other, base, default)
    if not lines:
        word = "closes" if release else "carries"
        return [f"{them[0].upper()}{them[1:]} already {word} {numbers(issues)}."]
    author = login_of(other)
    if not author or author.lower() != repo.user().lower():
        return [
            f"{them[0].upper()}{them[1:]} was opened by {author or 'someone else'}: "
            "add these lines to its body:",
            *(f"  {x}" for x in lines),
        ]
    gap = "\n\n" if body.strip() else ""
    error = edit_body(repo, number, body.rstrip() + gap + "\n".join(lines) + "\n")
    if error:
        return [
            f"Could not edit {them}: {error}. Add these lines to its body:",
            *(f"  {x}" for x in lines),
        ]
    # Someone who edited the body between the read and the edit above may have
    # put back the old text: read it again.
    now, error = body_of(repo, number)
    lost = missing if error else [n for n in missing if n not in closed_by(now)]
    if lost:
        why = f"cannot read it back: {error}" if error else "they are not in it now"
        return [
            f"Added lines to {them}, but {why}. Check its body with "
            f"gh pr view {number}, and add any of these that are missing:",
            *(f"  Closes #{n}" for n in lost),
        ]
    return [f"Added to {them}: {'; '.join(lines)}."]


def stuck(number, head, why):
    """The lines for a follow-up that failed: what to check, the line to carry."""
    lead = (
        f"Could not follow up the issues of #{number}: {why}. Check them with "
        f"gh pr view {number} --json body,closingIssuesReferences"
    )
    m = BRANCH_ISSUE.match(head if isinstance(head, str) else "")
    if not m:
        return [
            f"{lead}; a merge into a branch other than the default one needs one "
            "`Closes #N` line per issue in the pull request from its base branch."
        ]
    return [
        f"{lead}; a merge into a branch other than the default one needs this line "
        "in the pull request from its base branch:",
        f"  Closes #{int(m.group(1))}",
    ]


def after_merge(repo, pr):
    """Lines on the issues of a pull request that was just merged; never raises.

    Into the default branch: which of its issues GitHub closed. Into another
    branch: the `Closes` lines go to the release pull request, which ship
    edits but never merges.
    """
    number, base = pr.get("number"), pr.get("baseRefName") or ""
    head = pr.get("headRefName")
    repo.__dict__.pop("_links", None)
    try:
        default = default_of(repo)
        data, error = links(repo, number)
        if error:
            return stuck(number, head, f"cannot read the issues it closes: {error}")
        issues, _, _ = wanted(head, data.get("body"))
        if default and base == default:
            closes = github_closes(data, repo.info().get("nameWithOwner") or "")
            issues = closes + [n for n in issues if n not in closes]
            return check_closed(repo, issues) if issues else []
        if not default or not issues:
            return []
        return carry(repo, base, default, issues)
    except Exception as exc:  # noqa: BLE001 - the merge stands; say what failed
        if isinstance(exc, ToolError):
            return stuck(number, head, answer(str(exc), 1))
        return stuck(number, head, answer(f"{type(exc).__name__}: {exc}", 1))
