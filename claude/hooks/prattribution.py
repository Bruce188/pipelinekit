"""Attribution in GitHub text, shared by bash-guard and the PR history scan."""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterator

CREDIT = re.compile(r"(?i)\b(?:built[\s-]+by|co-authored-by|generated\s+with)\b")
# A model mentioned in a sentence is fine. Match a signature or an author
# field, including the version and builder names used in loop records.
VERSION = r"\d+(?:\.\d+)*"
MODEL = (
    rf"(?:claude(?:[ -]{VERSION})?(?:[ -](?:code|opus|sonnet|haiku|fable))?|"
    rf"opus|sonnet|haiku|fable|gpt(?:[ -]?{VERSION}[a-z]?)?(?:[ -](?:astra|codex))?|"
    r"astra|chatgpt|(?:openai )?codex|(?:github )?copilot|gemini|cursor)"
    rf"(?:[ -]{VERSION})?(?: (?:through|via) (?:codex|claude code))?(?: \([^(\)]*\))?"
)
BYLINE = re.compile(
    r"(?i)(?:(?:author(?:s)?|model|by|signed-off-by|"
    r"(?:written|authored|generated|implemented|created) by)[:\s-]+)?"
    rf"{MODEL}(?: and {MODEL})?(?: <[^>]+>)?\.?"
)


MARKUP = str.maketrans("", "", "*_`")
LINK = re.compile(r"\[([^\[\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)")


def has_attribution(text: str) -> bool:
    # A line break written as an escape, and a Markdown link around a name.
    text = LINK.sub(r"\1", text.replace("\\n", "\n"))
    if CREDIT.search(text):
        return True
    for line in text.splitlines():
        # Markdown signatures may be bold, quoted, or set off by a dash.
        plain = line.translate(MARKUP).lstrip(" \t>*#_-\u2013\u2014\ufeff\U0001f916")
        plain = plain.rstrip(" \t*_")
        if BYLINE.fullmatch(plain):
            return True
    return False


MAX_BYTES = 1 << 20


def body_file(path: str, cwd: str) -> str:
    """Read only a bounded regular file, without waiting on a pipe."""
    if path == "-":
        raise ValueError
    fd = os.open(os.path.join(cwd, path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
    with open(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError
        return data.decode("utf-8")


# Per command: its short flags for literal text and for a text file, those that
# take another value, and those that take none; then the same long flags. The
# value of an unrelated flag is skipped, even when it looks like a flag.
FORM = (
    "tb",
    "F",
    "aBHlmprRT",
    "defw",
    ("title", "body"),
    ("body-file",),
    "assignee add-assignee remove-assignee label add-label remove-label "
    "project add-project remove-project reviewer add-reviewer remove-reviewer "
    "base head milestone recover repo template",
)
NOTE = ("b", "F", "R", "acerw", ("body",), ("body-file",), "repo")
RELEASE = (
    "tn",
    "F",
    "R",
    "dp",
    ("title", "notes"),
    ("notes-file",),
    "repo target notes-start-tag discussion-category tag",
)
COMMANDS = {
    ("pr", "create"): FORM,
    ("pr", "new"): FORM,
    ("pr", "edit"): FORM,
    ("pr", "comment"): NOTE,
    ("pr", "review"): NOTE,
    ("issue", "create"): FORM,
    ("issue", "new"): FORM,
    ("issue", "edit"): FORM,
    ("issue", "comment"): NOTE,
    ("release", "create"): RELEASE,
    ("release", "new"): RELEASE,
    ("release", "edit"): RELEASE,
}
# A common way to pass literal Markdown. A quoted delimiter disables expansion.
CAT_BODY = re.compile(
    r"""\$\(cat[ \t]+<<[ \t]*(['"])(\w+)\1[ \t]*\n(.*?)^\2\n\)""", re.M | re.S
)


# What `gh api` writes text to: a pull request, an issue, a comment, a review or
# a release, and the fields that hold it (`comments[][body]` too).
API_TEXT = re.compile(
    r"(?i)/(?:pulls|issues|comments|reviews|events|replies|releases)(?:/[^/]+)?/?$"
)
API_FIELD = re.compile(r"(?:^|\[)(?:title|body|name)\]?$")


def literal(value: str, dynamic: bool) -> str:
    """The text of a flag's value; ValueError if only the shell knows it."""
    if not dynamic:
        return value
    if body := CAT_BODY.fullmatch(value):
        return body[3]
    raise ValueError


def command_texts(args: list[str], form: tuple, cwd: str) -> Iterator[str]:
    """The titles and bodies that a gh command's flags give."""
    from shellwords import runtime

    text, file, other, plain, long_text, long_file, long_other = form
    short = re.compile(rf"-[{plain}]*([{text}{file}{other}])(.*)", re.S)
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            return
        dynamic = runtime(arg) >= 0
        if m := short.fullmatch(arg):
            is_text, is_file = m[1] in text, m[1] in file
            given, value = bool(m[2]), m[2].removeprefix("=")
        elif arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            is_text, is_file, given = name in long_text, name in long_file, bool(eq)
            if not (is_text or is_file or name in long_other.split()):
                continue
        else:
            continue
        if not given:
            value = next(rest, "")
            dynamic = runtime(value) >= 0
        if is_text:
            yield literal(value, dynamic)
        elif is_file:
            if dynamic:
                raise ValueError
            yield body_file(value, cwd)


def json_texts(data: object) -> Iterator[str]:
    """Every title, body and name in the JSON sent to the API."""
    if isinstance(data, list):
        for value in data:
            yield from json_texts(value)
    elif isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, str) and API_FIELD.search(key):
                yield value
            else:
                yield from json_texts(value)


def api_texts(args: list[str], cwd: str) -> Iterator[str]:
    """The titles and bodies that a `gh api` write sends."""
    import ghguard
    from shellwords import runtime

    method, endpoint, _, _ = ghguard.read_api(args)
    if not method or method in ghguard.READS:
        return
    path = ghguard.path_of(endpoint)
    graphql = path.lower().rstrip("/") in ghguard.GRAPHQL
    variables = []
    query = ""
    if not graphql and not API_TEXT.search("/" + path):
        return
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            return
        name, value, given = arg, "", False
        if arg.startswith("--"):
            name, eq, value = arg.partition("=")
            given = bool(eq)
            if name not in ghguard.VALUE_LONG:
                continue
        elif m := re.fullmatch(r"-[^XfFHqtp]*([XfFHqtp])(.*)", arg, re.S):
            name, given, value = "-" + m[1], bool(m[2]), m[2].removeprefix("=")
        else:
            continue
        dynamic = runtime(arg) >= 0
        if not given:
            value = next(rest, "")
            dynamic = runtime(value) >= 0
        if name == "--input":
            if dynamic:
                raise ValueError
            text = body_file(value, cwd)
            try:
                yield from json_texts(json.loads(text))
            except RecursionError:
                raise ValueError from None
        elif name in ghguard.FIELDS:
            key, eq, value = value.partition("=")
            if not eq and dynamic:
                raise ValueError
            if graphql:
                # ghguard already refuses GraphQL files and unknown queries.
                if key == "query":
                    query = literal(value, dynamic)
                else:
                    variables.append((value, dynamic))
                continue
            if not API_FIELD.search(key):
                continue
            if name in ("-F", "--field") and value.startswith("@"):
                if dynamic:
                    raise ValueError
                yield body_file(value[1:], cwd)
            else:
                yield literal(value, dynamic)

    if graphql:
        # A query also uses POST. Ignore comments and quoted strings when
        # deciding whether this document contains a mutation.
        tokens = re.compile(
            r'#.*?$|""".*?"""|"(?:[^"\\]|\\.)*"|\bmutation\b', re.M | re.S
        )
        if any(m[0] == "mutation" for m in tokens.finditer(query)):
            for value, dynamic in variables:
                yield literal(value, dynamic)
            for match in tokens.finditer(query):
                token = match[0]
                if token.startswith('"""'):
                    yield token[3:-3]
                elif token.startswith('"'):
                    yield json.loads(token)


def check(args: list[str], cwd: str, Block: type) -> None:  # noqa: N803
    """Check each gh command that writes a title, a body or release notes."""
    from mergeguard import command_words

    words = command_words(args)
    if words and words[0][1] == "api":
        texts = api_texts(args[words[0][0] + 1 :], cwd)
    elif form := COMMANDS.get(tuple(word for _, word in words)):
        texts = command_texts(args[words[-1][0] + 1 :], form, cwd)
    else:
        return
    try:
        found = any(has_attribution(text) for text in texts)
    except (OSError, ValueError):
        raise Block(
            "the GitHub title or body cannot be checked for attribution",
            "parse.unparsable",
            step="write the text literally, or first save it in a UTF-8 file of at "
            "most 1 MiB and pass that file (--body-file, or --input for gh api).",
        ) from None
    if found:
        raise Block(
            "attribution is not allowed in pull requests, issues, comments or releases",
            "gh.attribution",
            step="remove the attribution from the title or body and run "
            "the command again.",
        )
