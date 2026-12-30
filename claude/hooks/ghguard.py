"""bash-guard.py's gh group: what `gh api` may change on GitHub.

A write (`POST`, `PUT`, `PATCH`, `DELETE`) to a branch or tag ref, a ruleset
or branch protection is refused: those keep a force push or a deletion off the
default branch, and they are the user's to change. A path counts as GitHub
reads it, %-encoded or with doubled slashes too. Reads pass. A GraphQL
mutation that changes the same things is refused too. A call the guard cannot
read in full is refused as unparsable: a flag before `api`, a write whose
endpoint or method is known only at run time, a GraphQL query known only at
run time, and words xargs adds.

bash-guard.py calls check() for a `gh` command and hands it its Block class.
mergeguard.py imports this file for every command it checks. Stdlib only.
"""

from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote

# gh api flags that take a value: the next word, `--flag=value` or `-Xvalue`.
VALUE_LONG = {
    "--method", "--field", "--raw-field", "--header", "--input", "--jq",
    "--template", "--hostname", "--cache", "--preview",
}  # fmt: skip
VALUE_SHORT = set("XFfHqtp")
FIELDS = {"--field", "--raw-field", "-F", "-f"}
READS = {"GET", "HEAD", "OPTIONS"}
GRAPHQL = {"graphql", "api/graphql"}  # api/graphql: GitHub Enterprise Server
REFS = re.compile(r"(?i)(^|/)git/refs?(/|$)")
RULESETS = re.compile(r"(?i)(^|/)rulesets(/|$)")
PROTECTION = re.compile(r"(?i)(^|/)branches/.+/protection(/|$)")
# A file in a repository, whose own path can read like one of these.
CONTENTS = re.compile(r"(?i)^(repos/[^/]+/[^/]+|repositories/\d+)/contents(/|$)")
MUTATION = re.compile(
    r"(?i)\b(?:create|update|delete)(refs?|branchprotectionrule|repositoryruleset)\b"
)
UNKNOWN = re.compile(r"[$`]")
# What the shell still replaces in a field: $(...), ${...}, `...`, or a field
# or value that starts with $NAME. GraphQL's own $variables sit inside a query.
EXPANSION = re.compile(r"\$[({]|`")
VARIABLE = re.compile(r"\$(\w|[@*#?!$-])")

STEP_REFS = (
    "push the work to a branch of your own with git push and merge it "
    "through a pull request."
)
STEP_RULES = (
    "leave branch protection and rulesets as they are; the user changes them "
    "on GitHub (/kit protect only adds the default-branch ruleset, after asking)."
)
STEP_UNKNOWN = "write the endpoint, the method and the GraphQL query out in full."
STEP_FLAGS = "write `gh api ...` with no flag between gh and api."
STEP_XARGS = "run gh api itself, with every argument written out, not through xargs."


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
                    if value:  # pflag reads -X=PATCH as -X PATCH
                        value = value[1:] if value[0] == "=" else value
                    else:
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
    """The API path of an endpoint as GitHub reads it: no host, no query, %XX
    decoded (also when encoded twice), and no `//`, `/./` or `/../`.
    mergeguard.py reads its endpoints through this too."""
    path = re.sub(r"(?i)^https?://[^/]+", "", endpoint.strip())
    path = re.split(r"[?#]", path, maxsplit=1)[0]
    while (plain := unquote(path)) != path:
        path = plain
    path = posixpath.normpath("/" + path).strip("/")
    return re.sub(r"(?i)^api/v3(/|$)", "", path)


def guarded(path: str) -> bool:
    """Is it a ref, a ruleset or branch protection?"""
    return not CONTENTS.search(path) and any(
        p.search(path) for p in (REFS, RULESETS, PROTECTION)
    )


def unresolved(field: str) -> bool:
    """Does a field hold a shell expansion the guard could not read?"""
    value = field.partition("=")[2]
    return bool(
        EXPANSION.search(field) or VARIABLE.match(field) or VARIABLE.match(value)
    )


def check(argv: list[str], Block: type, wrappers: list[str] | None = None) -> None:  # noqa: N803
    """Refuse a gh api write to a ref, a ruleset or branch protection, and a
    call that cannot be read. `wrappers`: what gh runs under, such as xargs."""
    args = [str(a) for a in argv[1:]]
    if args[:1] != ["api"]:
        # cobra looks past leading flags for the command: `gh --help=false api`
        if args[:1] and args[0].startswith("-") and "api" in args:
            raise Block(
                "a gh command with a flag before api cannot be checked",
                "parse.unparsable",
                step=STEP_FLAGS,
            )
        return
    method, endpoint, fields, body = read_api(args[1:])
    path = path_of(endpoint)
    graphql = path.lower().rstrip("/") in GRAPHQL
    write = bool(method) and method not in READS
    if "xargs" in (wrappers or []) and (
        write or not endpoint or "{}" in endpoint or graphql or guarded(path)
    ):
        raise Block(
            "xargs adds words to gh api at run time, so the call cannot be checked",
            "parse.unparsable",
            step=STEP_XARGS,
        )
    if not write:
        return
    if not endpoint or UNKNOWN.search(method + endpoint) or "{}" in method + endpoint:
        raise Block(
            "a gh api write whose endpoint or method is known only at run time "
            "cannot be checked",
            "parse.unparsable",
            step=STEP_UNKNOWN,
        )
    if graphql:
        if (
            body
            or any(v.partition("=")[2].startswith("@") for v in fields)
            or any(unresolved(v) for v in fields)
        ):
            raise Block(
                "a GraphQL query read from a file or known only at run time "
                "cannot be checked",
                "parse.unparsable",
                step=STEP_UNKNOWN,
            )
        found = MUTATION.search(" ".join(fields))
        if not found:
            return
        target = found.group(1).lower()
        path = {"ref": "git/refs", "refs": "git/refs"}.get(target, target)
    if CONTENTS.search(path):
        return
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
