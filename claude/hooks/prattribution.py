"""Attribution in GitHub text, shared by bash-guard and the PR history scan."""

from __future__ import annotations

import os
import re
import stat

CREDIT = re.compile(r"(?i)\b(?:built[\s-]+by|co-authored-by|generated\s+with)\b")
# A model mentioned in a sentence is fine. Match a signature or an author
# field, including the version and builder names used in loop records.
VERSION = r"\d+(?:\.\d+)*"
MODEL = (
    rf"(?:claude(?:[ -]{VERSION})?(?:[ -](?:code|opus|sonnet|haiku|fable))?|"
    rf"opus|sonnet|haiku|fable|gpt(?:[ -]?{VERSION}[a-z]?)?(?:[ -](?:astra|codex))?|"
    r"astra|chatgpt|(?:openai )?codex|(?:github )?copilot|gemini|cursor)"
    rf"(?:[ -]{VERSION})?(?: (?:through|via) codex)?(?: \([^)]*\))?"
)
BYLINE = re.compile(
    r"(?i)(?:(?:author(?:s)?|model|by|signed-off-by|"
    r"(?:written|authored|generated|implemented|created) by)[:\s-]+)?"
    rf"{MODEL}(?: and {MODEL})?(?: <[^>]+>)?\.?"
)


def has_attribution(text: str) -> bool:
    if CREDIT.search(text):
        return True
    for line in text.splitlines():
        # Markdown signatures may be bold, quoted, or set off by a dash.
        plain = line.replace("**", "").lstrip(" \t>*#_-\u2013\u2014\ufeff\U0001f916")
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


# Skip the values of unrelated flags even when a label looks like a flag.
OTHER_FLAGS = re.compile(
    r"--(?:(?:add-|remove-)?(?:assignee|label|project|reviewer)|"
    r"base|head|milestone|recover|repo|template)|-[defw]*[aBHlmprRT]"
)
TEXT_FLAGS = {"--title", "-t", "--body", "-b", "--body-file", "-F"}
SHORT = re.compile(r"-[defw]*([tbF])(.*)", re.S)
# A common way to pass literal Markdown. A quoted delimiter disables expansion.
CAT_BODY = re.compile(
    r"""\$\(cat[ \t]+<<[ \t]*(['"])(\w+)\1[ \t]*\n(.*?)^\2\n\)""", re.M | re.S
)


def check(args: list[str], cwd: str, Block: type) -> None:  # noqa: N803
    """Check only the gh commands that create issues or create or edit PRs."""
    from mergeguard import command_words
    from shellwords import runtime

    words = command_words(args)
    if [word for _, word in words] not in (
        ["pr", "create"],
        ["pr", "edit"],
        ["issue", "create"],
    ):
        return
    rest = iter(args[words[-1][0] + 1 :])
    for arg in rest:
        if arg == "--":
            break
        if OTHER_FLAGS.fullmatch(arg):
            next(rest, None)
            continue
        flag, eq, value = arg.partition("=")
        dynamic = runtime(arg) >= 0
        if short := SHORT.fullmatch(arg):
            flag = "-" + short[1]
            eq = short[2]
            value = eq.removeprefix("=")
        if flag not in TEXT_FLAGS:
            continue
        if not eq:
            value = next(rest, "")
            dynamic = runtime(value) >= 0
        try:
            if flag in ("--body-file", "-F"):
                if dynamic:
                    raise ValueError
                value = body_file(value, cwd)
            elif dynamic:
                body = CAT_BODY.fullmatch(value)
                if not body:
                    raise ValueError
                value = body[3]
        except (OSError, ValueError):
            raise Block(
                "the GitHub title or body cannot be checked for attribution",
                "parse.unparsable",
                step="write the text literally or use --body-file with a readable "
                "UTF-8 file of at most 1 MiB.",
            ) from None
        if has_attribution(value):
            raise Block(
                "attribution is not allowed in pull requests or issues",
                "gh.attribution",
                step="remove the attribution from the title or body and run "
                "the command again.",
            )
