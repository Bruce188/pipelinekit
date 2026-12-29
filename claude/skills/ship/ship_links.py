"""The linked gate of ship.py, and what follows a merge for the issues it closes.

GitHub closes an issue when a pull request that says `Closes #N` merges into
the default branch, and only then. A pull request into any other branch merges
without closing its issue; the release pull request that later brings that
branch into the default one has to carry the keywords instead.

The issues of a pull request are the number in its branch name
(`<type>/<issue#>-<slug>`) and every issue its body names after a closing
keyword (`Closes`, `Fixes`, `Resolves` and their other forms) or after a word
that looks like a misspelt one. GitHub's own list, `closingIssuesReferences`,
decides whether a pull request into the default branch closes them.
Each declaration must occur equally often in the Markdown parser's output
and GitHub's visible rendering of the same body.
A missing rendering or disagreement stops the gate. A body that says
`Part of #N` does only part of that issue's work. Plain references add no work.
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
from collections import Counter
from dataclasses import dataclass
from html import unescape

from ship_base import *
from ship_blocks import checklist_prose, visible_lines
from ship_judged import clean
from ship_render import UnclearHTML, rendered_lines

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
ISSUE_NUMBER = r"(?P<n>\d{1,9})_{0,2}(?![\w-])"
ISSUE = "#" + ISSUE_NUMBER
# `Closes #4` and the issues listed after it, which GitHub does not close:
# `Closes #4, #5` and `Fixes #4 and #5` close #4 alone.
KEYWORD = (
    r"(?<![\w-])_{0,2}(?P<word>close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?:[ \t]*:)?[ \t]+"
)
CLOSING = re.compile(
    KEYWORD + ISSUE + r"(?P<more>(?:[ \t]*(?:,|&|\band\b)[ \t]*#\d{1,9}(?![\w-]))*)",
    re.I,
)
# Any word right before an issue, to find a keyword that is misspelt.
WORD_ISSUE = re.compile(r"(?<![\w-])(?P<word>[A-Za-z]{3,12})(?:[ \t]*:)?[ \t]+" + ISSUE)
BRANCH_ISSUE = re.compile(r"[A-Za-z]+/(\d{1,9})(?:[-_]|$)")
# `Part of #4`: the pull request does part of the issue's work.
PART = re.compile(r"(?<![\w-])_{0,2}part[ \t]+of(?:[ \t]*:)?[ \t]+" + ISSUE, re.I)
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


def prose(body, *, keep_inline=False, declarations=True):
    """Drop code and HTML comments, keeping inline code for checklist text."""
    if keep_inline:
        return checklist_prose(body)
    return "\n".join(
        shown if not reason else ""
        for _, _, _, reason, shown in visible_lines(body, declarations=declarations)
    )


def _references(text, name_with_owner):
    """Local issue numbers, including owner/repo#N and links to the issue."""
    here = re.escape(name_with_owner)
    host = re.escape(os.environ.get("GH_HOST") or "github.com")
    reference = re.compile(
        rf"(?<![\w/.-])(?:(?:{here})?#|https://{host}/{here}/issues/)" + ISSUE_NUMBER,
        re.I,
    )
    return {int(m["n"]) for m in reference.finditer(text)}


def _named(text):
    """{issue: how the body names it}, in the order the body names them.

    ('closes', word): right after a keyword; ('only', word, first): listed
    after the issue a keyword closes; ('word', text): after a misspelt keyword.
    """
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


REPOSITORY = r"[\w-]+/[\w.-]+"
COVERAGE_MARKER = re.compile(r"(?<!\w)(?:__)?covers(?:\*\*|__)?\s*:", re.I)


def closing_reference():
    host = re.escape(os.environ.get("GH_HOST") or "github.com")
    return re.compile(
        KEYWORD
        + rf"(?:(?P<short>{REPOSITORY})?#|https://{host}/(?P<url>{REPOSITORY})/issues/)"
        + ISSUE_NUMBER,
        re.I,
    )


def visibility_problem(rows):
    closing = closing_reference()
    for number, raw, _, reason, shown in rows:
        if reason.startswith("ambiguous") and (
            PART.search(shown) or closing.search(shown) or COVERAGE_MARKER.search(shown)
        ):
            return (
                f"line {number} ({reason}): {raw.strip()}. "
                "Put the declaration on its own line between blank lines. "
                "Keep Covers: lines outside code and HTML."
            )
    return ""


COVERS = re.compile(
    r"(?:covers:|(?P<bold>\*\*|__)(?:covers:(?P=bold)|covers(?P=bold):))\s*(?P<name>.*)",
    re.I,
)
LOOKS_LIKE_COVERS = re.compile(
    r"^[\W\d_]*?(?:<[^>\n]+>\s*)?covers(?:\*\*|__)?\s*:", re.I
)


def coverage_lines(rows):
    """Apply the declaration boundary rule only to ordinary paragraph text."""
    boundary = True
    for number, raw, label, reason, shown in rows:
        text = shown.strip(" \t")
        if not raw.strip(" \t"):
            boundary = True
            continue
        if (
            (not reason or reason.startswith("ambiguous"))
            and (prefix := LOOKS_LIKE_COVERS.search(raw))
            and "\x00" in shown[: prefix.end()]
        ):
            reason = "hidden in inline markup"
        if not reason and not boundary:
            reason = "missing block break"
        match = COVERS.fullmatch(label.strip())
        if (
            not match
            and label.startswith(("**", "__"))
            and label.rstrip().endswith(label[:2])
        ):
            match = COVERS.fullmatch(label.rstrip()[2:-2])
        if (
            match
            or LOOKS_LIKE_COVERS.search(raw)
            or (reason.startswith("ambiguous") and COVERAGE_MARKER.search(shown))
        ):
            yield number, raw, match, reason
        # A standalone issue declaration can introduce a coverage block.
        boundary = not reason and (
            bool(match)
            or PART.fullmatch(text.strip())
            or CLOSING.fullmatch(text.strip())
        )


@dataclass
class Declarations:
    how: dict
    parts: list
    closing: set
    listed: set
    coverage: list

    def partial_problem(self):
        if len(self.parts) > 1:
            return (
                f"only one `Part of #N` issue is allowed, found {numbers(self.parts)}"
            )
        return ""

    def closed_by(self):
        return {n for n, how in self.how.items() if how[0] == "closes"}

    def wanted(self, head):
        """(issues, how, part): the issues a pull request is for, how its body names
        them, and the issue this pull request does only part of."""
        how, issues = self.how, []
        part = next((n for n in self.parts if n not in how), None)
        m = BRANCH_ISSUE.match(head or "")
        if m and int(m[1]) != part:
            issues.append(int(m[1]))
        issues += [n for n in how if n not in issues]
        return issues, how, part

    def covered_names(self, found, errors=None):
        for number, raw, match, reason in self.coverage:
            if reason or not match:
                if errors is not None:
                    errors.append(
                        f"line {number} ({reason or 'invalid prefix'}): {raw.strip()}"
                    )
                continue
            name = match["name"].strip()
            if name not in found and name.startswith("`") and name.endswith("`"):
                name = name[1:-1].strip()
            yield name


def words(name):
    return tuple(re.findall(r"[^\W_]+", name))


def issue_keys(text, here):
    for m in closing_reference().finditer(text):
        yield (m["word"].lower(), (m["short"] or m["url"] or here).lower(), int(m["n"]))
    for m in PART.finditer(text):
        yield ("part of", here.lower(), int(m["n"]))


def _markdown(rows, here):
    """The parser side only. No gate may act on it before comparison."""
    text = "\n".join(shown if not reason else "" for _, _, _, reason, shown in rows)
    return Declarations(
        _named(text),
        list(dict.fromkeys(int(m["n"]) for m in PART.finditer(text))),
        set(),
        _references(text, here),
        list(coverage_lines(rows)),
    )


def declarations(body, html, here):
    """Return checked declarations or a diagnostic made only from source text."""
    rows = list(visible_lines(body))
    if problem := visibility_problem(rows):
        return None, problem
    lines = [row[1] for row in rows] or [""]
    parsed = _markdown(rows, here)
    raw = []
    for i, _, _, reason, line in rows:
        if not reason:
            raw.extend((key, i) for key in issue_keys(line, here))
    for i, _, match, reason in parsed.coverage:
        if match and not reason:
            name = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", match["name"])
            raw.append((("covers", words(unescape(name))), i))

    def fail(i, why):
        return None, (
            f"line {i} ({why}): {lines[i - 1].strip()}. "
            "Put the declaration on its own line between blank lines."
        )

    candidates = [
        i
        for i, line in enumerate(lines, 1)
        if COVERAGE_MARKER.search(line)
        or PART.search(line)
        or closing_reference().search(line)
    ]
    visible = Counter()
    listed = set()
    if not isinstance(html, str) or not html.strip():
        if candidates or raw:
            return fail(
                candidates[0] if candidates else raw[0][1],
                "missing or empty GitHub rendering",
            )
    else:
        try:
            for keys, names in rendered_lines(html, here):
                visible.update(issue_keys(keys, here))
                listed.update(_references(keys, here))
                if m := re.match(r"\s*covers:", keys, re.I):
                    visible["covers", words(names[m.end() :])] += 1
        except UnclearHTML:
            return fail(
                candidates[0] if candidates else 1, "unclear GitHub HTML nesting"
            )
    for key, i in raw:
        if not visible[key]:
            return fail(i, "counted in Markdown but missing from GitHub")
        visible[key] -= 1
    for key, count in visible.items():
        if count:
            locations = [
                i
                for i, line in enumerate(lines, 1)
                if key in issue_keys(line, here)
                or (key[0] == "covers" and COVERAGE_MARKER.search(line))
            ]
            i = next(
                (
                    i
                    for i in locations
                    if not any(j == i and k[0] == key[0] for k, j in raw)
                ),
                None,
            )
            return fail(
                i or (locations or candidates or [1])[0],
                "visible on GitHub but skipped by the Markdown parser",
            )
    parsed.closing = {key[1:] for key, _ in raw if key[0] not in ("covers", "part of")}
    parsed.listed &= listed
    return parsed, ""


def login_of(pr):
    """The login of whoever opened `pr`, cleaned; '' for a deleted account."""
    author = pr.get("author")
    login = author.get("login") if isinstance(author, dict) else None
    return clean(login) if isinstance(login, str) else ""


def issue_repository(item):
    where = item.get("repository")
    if isinstance(where, dict):
        owner, name = where.get("owner"), where.get("name")
        login = owner.get("login") if isinstance(owner, dict) else None
        if isinstance(login, str) and isinstance(name, str):
            return f"{login}/{name}".lower()
    return ""


def github_closes(data, name_with_owner):
    """The issues of this repository GitHub will close, as numbers."""
    out = []
    refs = data.get("closingIssuesReferences")
    if not isinstance(refs, list):
        return out
    for item in refs:
        if not isinstance(item, dict):
            continue
        n = item.get("number")
        local = issue_repository(item) in ("", name_with_owner.lower())
        if type(n) is int and local and n not in out:
            out.append(n)
    return out


def closing_issues(data, here):
    """All (repository, number) pairs to test, or None for an unreadable list.
    An empty repository means the current one.
    """
    refs = data.get("closingIssuesReferences")
    if not isinstance(refs, list):
        return None
    issues = set()
    for item in refs:
        if not isinstance(item, dict) or type(item.get("number")) is not int:
            return None
        if item["number"] <= 0:
            return None
        name = issue_repository(item)
        if "repository" in item and not re.fullmatch(REPOSITORY, name):
            return None
        issues.add((name, item["number"]))

    issues.update(data["declarations"].closing)
    return {("" if name == here.lower() else name, n) for name, n in issues}


def clear_links_cache(repo):
    repo.__dict__.pop("_links", None)


def links(repo, number):
    """(data, error): the body of a pull request and the issues GitHub links.

    Share a read across gates until the next merge check or follow-up.
    """
    cache = repo.__dict__.setdefault("_links", {})
    if str(number) not in cache:
        cache[str(number)] = read_links(repo, number)
    return cache[str(number)]


LINK_QUERY = """
query($owner:String!, $name:String!, $number:Int!) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      body bodyHTML
      closingIssuesReferences(first:100) {
        nodes { number repository { name owner { login } } }
        pageInfo { hasNextPage }
      }
    }
  }
}
"""
RELEASE_QUERY = """
query($owner:String!, $name:String!, $branch:String!) {
  repository(owner:$owner, name:$name) {
    pullRequests(first:30, states:OPEN, headRefName:$branch) {
      nodes { number author { login } body bodyHTML isCrossRepository baseRefName }
    }
  }
}
"""


def graphql(repo, query, variable, path):
    return repo.gh(
        "api",
        "graphql",
        "-F",
        "owner={owner}",
        "-F",
        "name={repo}",
        "-f",
        "query=" + query,
        "-F" if query == LINK_QUERY else "-f",
        variable,
        "--jq",
        ".data.repository." + path,
    )


def read_links(repo, number):
    rc, out, err = graphql(repo, LINK_QUERY, f"number={number}", "pullRequest")
    if rc:
        return {}, answer(err, rc)
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {}, "unreadable answer from gh api graphql"
    if not isinstance(data.get("body"), str):
        return {}, "cannot read the pull request body"
    refs = data.get("closingIssuesReferences")
    if not isinstance(refs, dict) or not isinstance(refs.get("pageInfo"), dict):
        return {}, "cannot read GitHub's closing issues list"
    if refs["pageInfo"].get("hasNextPage") is not False:
        return {}, "cannot verify all closing issues on one page"
    data["closingIssuesReferences"] = refs.get("nodes")
    found, error = declarations(
        data["body"], data.pop("bodyHTML", None), repo.info().get("nameWithOwner") or ""
    )
    if error:
        return {}, error
    data["declarations"] = found
    if closing_issues(data, "") is None:
        return {}, "cannot read GitHub's closing issues list"
    return data, ""


def release_pr(repo, base, default):
    """(pull request, error): the open one from `base` into the default branch.

    When none is open, the open one from `base` into any other branch: in a
    stack (feat/5-b -> feat/4-a -> release/1 -> main) the `Closes` lines then
    travel one pull request at a time.
    """
    rc, out, err = graphql(repo, RELEASE_QUERY, "branch=" + base, "pullRequests.nodes")
    if rc:
        return None, answer(err, rc)
    try:
        found = json.loads(out)
    except ValueError:
        found = None
    if not isinstance(found, list):
        return None, "unreadable answer from gh api graphql"
    if any(
        not isinstance(p, dict)
        or type(p.get("number")) is not int
        or not isinstance(p.get("baseRefName"), str)
        or not isinstance(p.get("body"), str)
        for p in found
    ):
        return None, "unreadable answer from gh api graphql"
    found = [p for p in found if not p.get("isCrossRepository")]
    home = [p for p in found if p["baseRefName"] == default] or found
    return (min(home, key=lambda p: p["number"]) if home else None), ""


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
    found, problem = declarations(
        other["body"],
        other.pop("bodyHTML", None),
        repo.info().get("nameWithOwner") or "",
    )
    if problem:
        return "fail", f"{them}: {problem}"
    if set(issues) <= found.closed_by():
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
    found = data["declarations"]
    problem = found.partial_problem()
    if problem:
        return gate("linked", "fail", problem)
    if followups:
        here = repo.info().get("nameWithOwner") or ""
        listed = found.listed
        # A follow-up after a keyword closes on this merge or on the release one.
        closing = set(found.how) | set(github_closes(data, here))
        missing = [n for n in followups if n not in listed or n in closing]
        if missing:
            return gate(
                "linked",
                "fail",
                f"list {numbers(missing)} in the pull request body as follow-ups "
                "without a closing keyword",
            )
    issues, how, part = found.wanted(pr.get("headRefName"))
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
    """Fetch the edited body and rendering together."""
    rc, out, err = repo.gh(
        "api",
        f"repos/{{owner}}/{{repo}}/pulls/{number}",
        "-H",
        "Accept: application/vnd.github.full+json",
    )
    if rc:
        return None, answer(err, rc)
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("body"), str):
        return None, "unreadable answer from gh api"
    return data, ""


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
    found, problem = declarations(
        body, other.pop("bodyHTML", None), repo.info().get("nameWithOwner") or ""
    )
    if problem:
        return [
            f"Release pull request #{number}: {problem} Add missing lines by hand:",
            *(f"  Closes #{n}" for n in issues),
        ]
    there = found.closed_by()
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
    for delay in (0, *CLOSE_WAITS):
        if delay:
            time.sleep(delay * poll_seconds() / 15)
        data, error = body_of(repo, number)
        if error:
            break
        now, error = declarations(
            data["body"],
            data.pop("body_html", None),
            repo.info().get("nameWithOwner") or "",
        )
        if not error:
            break
    lost = missing if error else [n for n in missing if n not in now.closed_by()]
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
    clear_links_cache(repo)
    try:
        default = default_of(repo)
        data, error = links(repo, number)
        if error:
            return stuck(number, head, f"cannot read the issues it closes: {error}")
        issues, _, _ = data["declarations"].wanted(head)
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
