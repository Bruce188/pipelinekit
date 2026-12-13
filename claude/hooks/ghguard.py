"""bash-guard.py's gh group: what `gh api` may change on GitHub.

A write (`POST`, `PUT`, `PATCH`, `DELETE`) to a branch or tag ref, a ruleset
or branch protection is refused: those keep a force push or a deletion off the
default branch, and they are the user's to change. Reads pass. A GraphQL
mutation that changes the same things is refused too.

bash-guard.py imports this file only for a `gh` command and hands it its
Block class. Stdlib only.
"""

from __future__ import annotations

import re

# gh api flags that take a value: the next word, `--flag=value` or `-Xvalue`.
VALUE_LONG = {
    "--method", "--field", "--raw-field", "--header", "--input", "--jq",
    "--template", "--hostname", "--cache", "--preview",
}  # fmt: skip
VALUE_SHORT = set("XFfHqtp")
FIELDS = {"--field", "--raw-field", "-F", "-f"}
READS = {"GET", "HEAD", "OPTIONS"}
REFS = re.compile(r"(?i)(^|/)git/refs?(/|$)")
RULESETS = re.compile(r"(?i)(^|/)rulesets(/|$)")
PROTECTION = re.compile(r"(?i)(^|/)branches/.+/protection(/|$)")
MUTATION = re.compile(
    r"(?i)\b(?:create|update|delete)(refs?|branchprotectionrule|repositoryruleset)\b"
)
UNKNOWN = re.compile(r"[$`]")

STEP_REFS = (
    "push the work to a branch of your own with git push and merge it "
    "through a pull request."
)
STEP_RULES = (
    "leave branch protection and rulesets as they are; the user changes them "
    "on GitHub (/kit protect only adds the default-branch ruleset, after asking)."
)
STEP_UNKNOWN = "write the endpoint, the method and the GraphQL query out in full."


def read_api(args: list[str]) -> tuple[str, str, list[str], bool]:
    """(method, endpoint, field values, body from a file) of `gh api ARGS`.
    The method is "" when gh would pick it: GET, or POST with fields."""
    method, endpoint, fields, body = "", "", [], False
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            endpoint = endpoint or (args[i] if i < len(args) else "")
            break
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if name not in VALUE_LONG:
                continue
            if not eq:
                value = args[i] if i < len(args) else ""
                i += 1
        elif a.startswith("-") and len(a) > 1:
            name, value = "", ""
            for j, ch in enumerate(a[1:], 2):
                if ch in VALUE_SHORT:
                    name = f"-{ch}"
                    value = a[j:]
                    if not value:
                        value = args[i] if i < len(args) else ""
                        i += 1
                    break
            if not name:
                continue
        else:
            endpoint = endpoint or a
            continue
        if name in ("--method", "-X"):
            method = value.upper()
        elif name in FIELDS:
            fields.append(value)
        elif name == "--input":
            body = True
    if not method and (fields or body):
        method = "POST"
    return method, endpoint, fields, body


def path_of(endpoint: str) -> str:
    """The API path of an endpoint: no host, no leading slash, no query."""
    path = re.sub(r"(?i)^https?://[^/]+/(api/v3/)?", "", endpoint.strip())
    return path.lstrip("/").split("?", 1)[0].split("#", 1)[0]


def check(argv: list[str], Block: type) -> None:  # noqa: N803
    args = [str(a) for a in argv[1:]]
    if not args or args[0] != "api":
        return
    method, endpoint, fields, body = read_api(args[1:])
    if not method or method in READS:
        return
    if UNKNOWN.search(method + endpoint):
        raise Block(
            "a gh api write whose endpoint or method is known only at run time "
            "cannot be checked",
            "parse.unparsable",
            step=STEP_UNKNOWN,
        )
    path = path_of(endpoint)
    if path.lower() == "graphql":
        query = " ".join(fields)
        if body or any(v.partition("=")[2].startswith("@") for v in fields):
            raise Block(
                "a GraphQL query read from a file cannot be checked",
                "parse.unparsable",
                step=STEP_UNKNOWN,
            )
        found = MUTATION.search(query)
        if not found:
            return
        target = found.group(1).lower()
        path = {"ref": "git/refs", "refs": "git/refs"}.get(target, target)
    if REFS.search(path):
        raise Block(
            "gh api may not change a branch or tag ref on GitHub",
            "gh.refs-write",
            step=STEP_REFS,
        )
    if RULESETS.search(path) or path == "repositoryruleset":
        raise Block(
            "gh api may not change a ruleset on GitHub",
            "gh.ruleset-write",
            step=STEP_RULES,
        )
    if PROTECTION.search(path) or path == "branchprotectionrule":
        raise Block(
            "gh api may not change branch protection on GitHub",
            "gh.protection-write",
            step=STEP_RULES,
        )
