"""The standard checks of ship.py: a green base, the acceptance criteria of the
issue, and the lines in a project's CLAUDE.md that switch one of them off."""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re
from collections import Counter

from ship_base import *
from ship_judged import MAX_TEXT_FILE, base_blob, show_branch
from ship_links import (
    CLOSING,
    LIST_MARKER,
    PART,
    closing_issues,
    links,
    partial_problem,
    prose,
    wanted,
)

# `Green base: off`, `Acceptance test: off`, `Combined test: off`: on its own
# line, after the same lead `Release files:` may have. A sentence that only
# mentions the line does not count.
SWITCH = re.compile(
    r"^[*_]*(green base|acceptance test|combined test)[*_]*\s*:[*_]*\s*off"
    r"[*_.\s]*(?:-->)?\s*$",
    re.I,
)
CRITERION = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.+?)\s*$")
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


def issue_checklist(repo, name, n):
    """(the checklist items of issue `n`, error)."""
    project = ("--repo", name) if name else ()
    rc, out, err = repo.gh("issue", "view", str(n), *project, "--json", "body")
    if rc:
        return [], f"cannot read issue {name}#{n}: {said(err or out, rc)}"
    try:
        body = json.loads(out).get("body")
    except (ValueError, AttributeError):
        body = None
    if not isinstance(body, str):
        return [], f"cannot read issue {name}#{n}: unreadable answer from gh issue view"
    found = []
    for line in prose(body, keep_inline=True).splitlines():
        m = CRITERION.match(line)
        if m:
            found.append((m[2], m[1] == " "))
    return found, ""


COVERS = re.compile(
    r"(?:covers:|(?P<bold>\*\*|__)(?:covers:(?P=bold)|covers(?P=bold):))\s*(?P<name>.*)",
    re.I,
)
FENCE = re.compile(r"(`{3,})(?!`)[^`]*|(~{3,}).*")
# CommonMark HTML blocks 1–5 have explicit terminators. Types 6 and 7
# consume everything up to the next blank line, even apparent fences.
BLANK = re.compile("^$")
TAG_NAMES = """
    address article aside base basefont blockquote body caption center col colgroup
    dd details dialog dir div dl dt fieldset figcaption figure footer form frame
    frameset h1 h2 h3 h4 h5 h6 head header hr html iframe legend li link main menu
    menuitem nav noframes ol optgroup option p param search section summary table
    tbody td tfoot th thead title tr track ul
"""
BLOCK_TAGS = frozenset(TAG_NAMES.split())
TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9-]*)(?= |/?>|$)")
COMPLETE_TAG = re.compile(
    r"""(?:</[a-zA-Z][\w-]* *>|<[a-zA-Z][\w-]*"""
    r"""(?: +[a-zA-Z_:][\w.:-]*(?: *= *(?:"[^"]*"|'[^']*'|[^ "'=<>`]+))?)* */?>) *""",
    re.ASCII,
)
RAW_TAG = r"(?:pre|script|style|textarea)"
HTML_BLOCKS = (
    (
        re.compile(r"<" + RAW_TAG + r"(?= |>|$)", re.I | re.ASCII),
        re.compile(r"</" + RAW_TAG + ">", re.I | re.ASCII),
    ),
    (re.compile(r"<!--"), re.compile(r"-->")),
    (re.compile(r"<\?"), re.compile(r"\?>")),
    (re.compile(r"<![a-zA-Z]"), re.compile(r">")),
    (re.compile(r"<!\[CDATA\["), re.compile(r"\]\]>")),
)
THEMATIC = re.compile(r"(?:(?:- *){3,}|(?:_ *){3,}|(?:\* *){3,})$")
HEADING = re.compile(r"#{1,6}(?: |$)")
UNDERLINE = re.compile(r" {0,3}(?:=+|-+) *$")
LOOKS_LIKE_COVERS = re.compile(
    r"^[\W\d_]*?(?:<[^>\n]+>\s*)?covers(?:\*\*|__)?\s*:", re.I
)


def block_end(content, paragraph):
    """Recognize openers only at the content edge of a Markdown container."""
    if fence := FENCE.fullmatch(content):
        mark = fence[1] or fence[2]
        return "code fence", re.compile(rf"^ {{0,3}}{mark}{mark[0]}* *$")
    if content.startswith("<"):
        for start, stop in HTML_BLOCKS:
            if start.match(content):
                kind = "HTML comment" if content.startswith("<!--") else "HTML block"
                return kind, stop
        tag = TAG.match(content)
        if (tag and tag[1].lower() in BLOCK_TAGS) or (
            not paragraph and COMPLETE_TAG.fullmatch(content)
        ):
            return "HTML block", BLANK
    return "", None


def interrupts_paragraph(text):
    return (
        text.startswith(">")
        or re.match(r"(?:[-+*]|0*1[.)]) +\S", text)
        or block_end(text, True)[0]
        or HEADING.match(text)
        or THEMATIC.match(text)
    )


def block_lines(lines):
    """Keep the original lines for diagnostics, even inside hidden blocks."""
    ambiguous_comment = False
    paragraph = False
    columns = [0]  # Absolute content column of each enclosing list item.
    end = None
    block = ""
    uncertain = None
    separated = True
    quoted_paragraph = False
    empty_item = False
    for number, raw in enumerate(lines, 1):
        line = raw.expandtabs(4)
        text = line.lstrip(" ")
        if not text:
            if empty_item:
                columns.pop()
                empty_item = False
            if end is BLANK:
                end = None
            paragraph = False
            separated = True
            quoted_paragraph = False
            yield number, raw, "", ""
            continue

        empty_item = False
        indent = len(line) - len(text)
        # A dedent ends the container AND its leaf block. Reprocess the
        # whole line in the parent, where even a bare fence is an opener.
        # A lazy continuation of a list paragraph keeps the item's column
        # for subsequent lines. Block openers interrupt the paragraph.
        lazy = (
            paragraph
            and indent < columns[-1]
            and not interrupts_paragraph(text)
            and not LIST_MARKER.match(text + " ")
        )
        while not lazy and indent < columns[-1]:
            if end and block == "code fence":
                uncertain = columns[-1]
            paragraph = False
            columns.pop()
            end = None

        if quoted_paragraph and (
            LIST_MARKER.match(text + " ") or interrupts_paragraph(text)
        ):
            paragraph = quoted_paragraph = False
        label = text
        continuing = paragraph
        reason = ""
        if end:
            reason = block
            if end.search(line[columns[-1] :]):
                end = None
        else:
            while indent - columns[-1] < 4:
                if THEMATIC.match(label):
                    break
                # An empty item has one virtual padding space. A second
                # blank line ends it before any indented content can join.
                marker = LIST_MARKER.match(label + " ")
                if not marker or (paragraph and not interrupts_paragraph(label)):
                    break
                paragraph = continuing = False
                uncertain = None
                if marker.end() > len(label):
                    columns.append(indent + len(label.rstrip()) + 1)
                    empty_item = True
                    label = ""
                    break
                padding = len(marker[1])
                indent += marker.end()
                columns.append(indent if padding <= 4 else indent - padding + 1)
                label = label[marker.end() :]
            if indent - columns[-1] >= 4:
                reason = "indented code"
            elif label.startswith(">"):
                reason = "quote"
                uncertain = None
            elif HEADING.match(label) or THEMATIC.match(label):
                reason = "heading or thematic break"
            else:
                block, end = block_end(label, paragraph)
                reason = block
                if end and block != "code fence" and end.search(label):
                    end = None
                if block:
                    uncertain = None
                elif uncertain is not None and indent >= uncertain:
                    reason = "ambiguous indentation after unclosed list fence"
                elif separated:
                    uncertain = None
        # Indented lines continue existing paragraphs, but the coverage
        # syntax still requires an unindented declaration in that container.
        paragraph = bool(label) and (
            not reason or (continuing and reason == "indented code")
        )
        # A complete tag (type 7) cannot interrupt a lazy continuation
        # of a quoted paragraph either.
        if reason == "quote":
            quoted = label[1:].lstrip(" ")
            paragraph = bool(quoted and not block_end(quoted, False)[0])
            quoted_paragraph = paragraph
        elif quoted_paragraph:
            reason = "quote"
        separated = False
        # A second comment opener after a terminator on the same line
        # leaves author intent unclear. Keep tracking real blocks meanwhile.
        if ambiguous_comment or reason == "HTML comment":
            if "-->" in line:
                ambiguous_comment = "<!--" in line.rsplit("-->", 1)[1]
            if ambiguous_comment and not reason:
                reason = "ambiguous HTML comment"
        if continuing and UNDERLINE.fullmatch(line, columns[-1]):
            paragraph = False
        if not reason and number < len(lines):
            following = lines[number].expandtabs(4)
            if UNDERLINE.fullmatch(following, columns[-1]):
                reason = "setext heading"
        yield number, raw, label, reason


def coverage_lines(body):
    """Apply the declaration boundary rule only to ordinary paragraph text."""
    boundary = True
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for number, raw, label, reason in block_lines(lines):
        text = raw.strip(" \t")
        if not text:
            boundary = True
            continue
        if not reason and not boundary:
            reason = "missing block break"
        match = COVERS.fullmatch(label.strip())
        if (
            not match
            and label.startswith(("**", "__"))
            and label.rstrip().endswith(label[:2])
        ):
            match = COVERS.fullmatch(label.rstrip()[2:-2])
        if match or LOOKS_LIKE_COVERS.search(raw):
            yield number, raw, match, reason
        # A standalone issue declaration can introduce a coverage block.
        boundary = not reason and (
            bool(match)
            or PART.fullmatch(text.strip())
            or CLOSING.fullmatch(text.strip())
        )


def covered_names(body, found, errors=None):
    for number, raw, match, reason in coverage_lines(body):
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


def current_criteria(repo, pr):
    """(required items, error, count left for later) for the issues the work is for."""
    body = ""
    closing = set()
    if pr:
        data, error = links(repo, pr.get("number"))
        if error:
            return [], f"cannot read the PR body and closing issues: {error}", None
        body = data.get("body")
        problem = partial_problem(body)
        if problem:
            return [], problem, None
        closing = closing_issues(data, repo.info().get("nameWithOwner") or "")
        if closing is None:
            return [], "cannot read GitHub's closing issues list", None
    head = (pr or {}).get("headRefName") or repo.branch
    numbers, _, part = wanted(head, body)
    issues = [("", n) for n in numbers]
    issues += sorted(closing.difference(issues))
    if ("", part) in closing:
        part = None
    elif part:
        issues.append(("", part))
    if not issues:
        return [], NO_ISSUE, None
    left = None
    out = []
    for name, n in issues:
        items, error = issue_checklist(repo, name, n)
        if error:
            return [], error, None
        found = [text for text, _ in items]
        if not found:
            return [], f"issue {name}#{n} has no acceptance criteria checklist", None
        if not name and n == part:
            errors = []
            names = set(covered_names(body, found, errors))
            if errors:
                fix = (
                    "put Covers: lines after a blank line outside quotes, code and HTML"
                )
                return [], f"{'; '.join(errors)}. {fix}", None
            hint = f"add 'Covers: <criterion text>' for each tested item of #{n}"
            if not names or "" in names:
                return [], hint, None
            unknown = names.difference(found)
            if unknown:
                why = f"no matching criterion in #{n}: {min(unknown)}"
                return [], f"{why}; {hint}", None
            selected = [item for item in found if item in names]
            if len(selected) != len(names):
                return [], f"give duplicate criteria in #{n} distinct names", None
            left = sum(open_item and text not in names for text, open_item in items)
            found = selected
        out += [f"{name}#{n} {text}" for text in found]
    return out, "", left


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


def missing_criteria(stored, current, *, partial=False):
    """Match each recorded item once. A closing issue can add a follow-up."""
    stored = stored if isinstance(stored, list) else []
    covered = Counter(c for c in stored if isinstance(c, str))
    # A follow-up suffix is optional only for a unique criterion stem.
    suffix = re.compile(r"\s+#\d{1,9}$")
    stems = Counter(suffix.sub("", item) for item in current)
    recorded = Counter(suffix.sub("", item) for item in covered.elements())
    missing = []
    for item in current:
        key = item
        if not partial and not covered[key]:
            stem = suffix.sub("", item)
            if stems[stem] == recorded[stem] == 1:
                key = stem
        if covered[key]:
            covered[key] -= 1
        else:
            missing.append(item)
    return missing
