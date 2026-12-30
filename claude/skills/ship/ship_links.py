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
GitHub's rendering determines where declarations stand and which issues
they name. Only ordinary paragraphs and list items count. Markdown must
confirm every occurrence and supplies exact checklist spelling for Covers:.
Local issue URLs and owner/repo#N travel as Closes #N. For other repositories
ship prints the full reference to add by hand.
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
from functools import lru_cache
from html import unescape

from ship_base import *
from ship_blocks import checklist_prose, inline_ranges, visible_lines
from ship_judged import clean
from ship_render import UnclearHTML, UnreadableReference, ordinary, rendered_lines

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
REPOSITORY = r"[\w-]+/[\w.-]+"
KEYWORD = (
    r"(?<![\w-])_{0,2}(?P<word>close[sd]?|fix(?:e[sd])?|resolve[sd]?|part[ \t]+of)"
    r"(?:[ \t]*:)?[ \t]+"
)
REFERENCE_START = re.compile(
    KEYWORD + rf"(?=(?:{REPOSITORY})?#\d|https?://[^/\s]+/{REPOSITORY}/issues/)", re.I
)
BRANCH_ISSUE = re.compile(r"[A-Za-z]+/(\d{1,9})(?:[-_]|$)")


@lru_cache
def reference(prefix, host):
    return re.compile(
        prefix
        + rf"(?:(?P<short>{REPOSITORY})?#|https://{re.escape(host)}/(?P<url>{REPOSITORY})/issues/)"
        + ISSUE_NUMBER,
        re.I,
    )


def issue_pattern(prefix=KEYWORD):
    return reference(prefix, os.environ.get("GH_HOST") or "github.com")


def repository(match, here):
    return (match["short"] or match["url"] or here).lower()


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


def _references(text, here):
    return {
        int(m["n"])
        for m in issue_pattern(r"(?<![\w/.-])").finditer(text)
        if repository(m, here) == here.lower()
    }


def _named(text, here):
    """Include local issues listed after a keyword and likely misspellings."""
    found = {}
    more = issue_pattern(r"[ \t]*(?:,|&|\band\b)[ \t]*")
    for m in issue_pattern().finditer(text):
        if repository(m, here) != here.lower() or m["word"].lower() not in KEYWORDS:
            continue
        first = int(m["n"])
        found[first] = ("closes", m["word"])
        pos = m.end()
        while extra := more.match(text, pos):
            if repository(extra, here) == here.lower():
                found.setdefault(int(extra["n"]), ("only", m["word"], first))
            pos = extra.end()
    words = issue_pattern(r"(?<![\w-])(?P<word>[A-Za-z]{3,12})(?:[ \t]*:)?[ \t]+")
    for m in words.finditer(text):
        n, word = int(m["n"]), m["word"].lower()
        if (
            repository(m, here) == here.lower()
            and n not in found
            and looks_like_keyword(word)
        ):
            found[n] = ("word", " ".join(m.group(0).split()))
    return found


COVERAGE_MARKER = re.compile(r"(?<!\w)(?:__)?covers(?:\*\*|__)?\s*:", re.I)


MOVE = (
    "Move the declaration to its own line between blank lines at the left margin, "
    "outside quotes, headings, tables, code, HTML, footnotes and link definitions. "
    "Remove any hidden copies."
)
HIDDEN = "Remove the line or close the comment or HTML element opened above it."
PLAIN_NAME = (
    "Change the text in the issue and on the Covers: line to the same plain words."
)
PLAIN_REF = (
    "Write the reference as Closes #N or Part of #N in plain text. "
    "For another repository use Closes owner/repo#N."
)


def visibility_problem(rows):
    closing = issue_pattern()
    for number, raw, _, reason, shown in rows:
        if reason.startswith("ambiguous") and (
            closing.search(shown) or COVERAGE_MARKER.search(shown)
        ):
            fix = MOVE
            if "HTML" in reason:
                fix += " Remove the raw HTML around Closes, Part of and Covers: lines."
            elif "link" in reason or "code span" in reason:
                hint = PLAIN_NAME if COVERAGE_MARKER.search(shown) else PLAIN_REF
                fix += " " + hint
            return f"line {number} ({reason}): {raw.strip()}. {fix}"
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
    previous_ordinary = False
    for number, raw, label, reason, shown in rows:
        if not raw.strip(" \t"):
            boundary = True
            continue
        if (
            (not reason or reason.startswith("ambiguous"))
            and (prefix := LOOKS_LIKE_COVERS.search(raw))
            and "\x00" in shown[: prefix.end()]
        ):
            reason = "hidden in inline markup"
        # A new item after ordinary prose can start its own coverage block.
        new_item = previous_ordinary and label != raw.expandtabs(4).lstrip(" ")
        previous_ordinary = not reason
        if not reason and not boundary and not new_item:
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
            bool(match) or issue_pattern().fullmatch(label.strip())
        )


@dataclass
class Declarations:
    how: dict
    parts: list
    closing: set
    listed: set
    coverage: list

    def manual(self, here):
        return [
            f"Closes {repo}#{n}"
            for repo, n in sorted(self.closing)
            if repo != here.lower()
        ]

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
        accepted = {m[0] for _, _, m, reason in self.coverage if m and not reason}
        for number, raw, match, reason in self.coverage:
            if reason or not match:
                if reason in (
                    "code fence",
                    "indented code",
                    "HTML comment",
                    "hidden in inline markup",
                ):
                    # An inert example may repeat an already confirmed declaration.
                    example = raw.strip().removeprefix("<!--").removesuffix("-->")
                    if example.strip("` ") in accepted:
                        continue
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
    return re.sub(r"[\s*_~\\`]", "", name)


def source_name(name):
    """Protect code before removing link brackets and destinations."""
    code = []
    text = ""
    pos = 0
    for start, end in inline_ranges(name, {}):
        text += name[pos:start]
        fragment = name[start:end]
        if fragment.startswith("`"):
            code.append(fragment)
            text += "\0"
        elif fragment.startswith("(") and text.endswith("]"):
            left, _, label = text[:-1].rpartition("[")
            text = left + label
        else:
            text += fragment
        pos = end
    parts = (text + name[pos:]).split("\0")
    return words(
        unescape(parts[0])
        + "".join(
            span + unescape(rest) for span, rest in zip(code, parts[1:], strict=False)
        )
    )


def issue_keys(text, here):
    for m in issue_pattern().finditer(text):
        yield (" ".join(m["word"].lower().split()), repository(m, here), int(m["n"]))


def _read(text, here, coverage):
    """Read issues from ordinary visible lines and retain exact coverage spelling."""
    keys = list(issue_keys(text, here))
    return Declarations(
        _named(text, here),
        list(
            dict.fromkeys(
                n
                for word, repo, n in keys
                if word == "part of" and repo == here.lower()
            )
        ),
        {(repo, n) for word, repo, n in keys if word != "part of"},
        _references(text, here),
        coverage,
    )


def declarations(body, html, here):
    """GitHub establishes place and content. Markdown confirms each declaration."""
    rows = list(visible_lines(body))
    parsed = Counter()
    candidates = {}
    for i, line, _, reason, shown in rows:
        keys = list(issue_keys(line, here))
        if marker := COVERAGE_MARKER.search(line):
            keys.append(("covers", source_name(line[marker.end() :])))
        if keys or REFERENCE_START.search(line):
            candidates[i] = keys
        if not reason:
            parsed.update(issue_keys(shown, here))
    coverage = list(coverage_lines(rows))
    for _, _, match, reason in coverage:
        if match and not reason:
            parsed["covers", source_name(match["name"])] += 1

    def fail(why, fix, key=None, number=None):
        locations = [i for i, keys in candidates.items() if not key or key in keys]
        if not number and len(locations) == 1:
            number = locations[0]
        if number:
            context = f"line {number} ({why}): {rows[number - 1][1].strip()}"
        else:
            label = key[0].capitalize() if key else "declaration"
            if locations:
                label = " / ".join(
                    dict.fromkeys(rows[i - 1][1].strip() for i in locations)
                )
            context = f"{label} ({why})"
        return None, f"{context}. {fix}"

    visible = Counter()
    ordinary_lines = []
    if problem := visibility_problem(rows):
        return None, problem
    if not isinstance(html, str) or not html.strip():
        if body.rfind("<!--") > body.rfind("-->"):
            for number in candidates:
                if rows[number - 1][3] == "HTML comment":
                    return fail("open HTML comment", HIDDEN, number=number)
        if candidates or parsed:
            return fail(
                "missing or empty GitHub rendering",
                "Run the command again. If it persists, save the body again on GitHub.",
                number=next(iter(candidates), None),
            )
    else:
        try:
            lines = rendered_lines(html, here)
        except UnreadableReference:
            return fail("unreadable issue reference", PLAIN_REF)
        except UnclearHTML:
            return fail(
                "unclear GitHub HTML nesting", "Remove the raw HTML from the body."
            )
        for text, names, blocks in lines:
            if any(
                not issue_pattern().match(text, m.start())
                for m in REFERENCE_START.finditer(text)
            ):
                return fail("unreadable issue reference", PLAIN_REF)
            keys = list(issue_keys(text, here))
            if m := re.match(r"\s*covers:", text, re.I):
                keys.append(("covers", words(names[m.end() :])))
            if not ordinary(blocks):
                if keys:
                    return fail(
                        "outside an ordinary paragraph or list item", MOVE, keys[0]
                    )
                continue
            for key in keys:
                if key[0] == "part of" and key[1] != here.lower():
                    return fail("unreadable local issue reference", PLAIN_REF, key)
            visible.update(keys)
            ordinary_lines.append(text)
    extra = visible - parsed
    for key in parsed - visible:
        if key[0] == "covers" and any(k[0] == "covers" for k in extra):
            return fail("unreadable criterion name", PLAIN_NAME, key)
        return fail("counted in Markdown but missing from GitHub", HIDDEN, key)
    for key in extra:
        fix = MOVE if key[0] == "covers" else f"{MOVE} {PLAIN_REF}"
        return fail("visible on GitHub but skipped by the Markdown parser", fix, key)
    return _read("\n".join(ordinary_lines), here, coverage), ""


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
    state, detail = (
        release_note(repo, base, default, issues) if issues else ("pass", "")
    )
    manual = found.manual(repo.info().get("nameWithOwner") or "")
    if manual:
        detail = "; ".join(
            filter(
                None,
                [
                    detail,
                    "add by hand to the release pull request: " + ", ".join(manual),
                ],
            )
        )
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
        if not default:
            return []
        lines = carry(repo, base, default, issues) if issues else []
        manual = data["declarations"].manual(repo.info().get("nameWithOwner") or "")
        if manual:
            lines += ["Add by hand to the release pull request:", *manual]
        return lines
    except Exception as exc:  # noqa: BLE001 - the merge stands; say what failed
        if isinstance(exc, ToolError):
            return stuck(number, head, answer(str(exc), 1))
        return stuck(number, head, answer(f"{type(exc).__name__}: {exc}", 1))
