"""bash-guard.py's gh group: what `gh api` may change on GitHub.

A write (`POST`, `PUT`, `PATCH`, `DELETE`) to a branch or tag ref, a ruleset
or branch protection is refused: those keep a force push or a deletion off the
default branch, and they are the user's to change. A path counts as GitHub
reads it, %-encoded or with doubled slashes too. Reads pass. A GraphQL
mutation that changes the same things is refused too. A call the guard cannot
read in full is refused as unparsable: a flag before `api`, a write whose
endpoint or method is known only at run time, a GraphQL query known only at
run time, and words xargs adds.

mergeguard.py calls check() for gh commands and their alias expansions. Stdlib only.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
from urllib.parse import unquote

from shellwords import DYN, Expands, runtime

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


def splits(word: str) -> bool:
    """An unquoted expansion can supply another option."""
    raw = getattr(word, "raw", "")
    return DYN + "$" in raw or DYN + "`" in raw


def unknown_argument(word: str, field: bool = False) -> bool:
    if runtime(word) >= 0 and re.search(r"\$(?:@|\{(?:@|\w+\[@\]))", word):
        return True
    # gh treats the value of a named field as data.
    key, eq, _ = word.partition("=")
    if field and eq and key and not UNKNOWN.search(key):
        return False
    return splits(word)


def read_api(args: list[str], Block: type) -> tuple[str, str, list[str], str | None]:
    """(method, endpoint, field values, input source) of `gh api ARGS`.
    The method is "" when gh would pick it: GET, or POST with fields."""
    method, endpoint, fields, body = "", "", [], None
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if unknown_argument(
            a, bool(re.match(r"^(--(?:raw-)?field=|-[i]*[fF]=?)[\w.-]+=", a))
        ):
            raise Block(
                "a gh api argument can expand to options",
                "parse.unparsable",
                step=(
                    'quote the endpoint for a read, as in gh api "repos/$REPO/pulls".'
                    if not endpoint and not method and a.startswith("repos/")
                    else STEP_UNKNOWN
                ),
            )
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
        if unknown_argument(value, name in FIELDS):
            raise Block(
                "a gh api value can expand to options",
                "parse.unparsable",
                step=STEP_UNKNOWN,
            )
        if name in ("--method", "-X"):
            method = value.upper()
        elif name in FIELDS:
            # --field converts these to JSON values that cannot name a branch.
            if name in ("-F", "--field") and re.fullmatch(
                r"branch=(?:null|true|false|-?\d+)", value
            ):
                value = "branch="
            # Slicing an attached flag strips the expansion marker.
            if runtime(a) >= 0 and runtime(value) < 0:
                value = Expands(value)
                value.at = runtime(a) - (len(a) - len(value))
            fields.append(value)
        elif name == "--input":
            body = value
    if not method and (fields or body is not None):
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


def input_text(source: str, cwd: str, stdin: str) -> str:
    """Read only bounded, regular files or stdin supplied on this line."""
    if source == "-":
        return stdin
    path = os.path.join(cwd, source)
    if UNKNOWN.search(source) or not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8") as stream:
            text = stream.read((2 << 20) + 1)
            return text if len(text) <= 2 << 20 else ""
    except (OSError, UnicodeError):
        return ""


def body_branch(text: str) -> object:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return data.get("branch") if isinstance(data, dict) else None


def check_contents(branch: object, Block: type) -> None:  # noqa: N803
    """GitHub uses the default branch when a contents write omits it."""
    if (
        not isinstance(branch, str)
        or not branch.strip()
        or branch in ("main", "master")
        or branch.startswith("@")
        or UNKNOWN.search(branch)
    ):
        check_path("git/refs", Block)


def check(
    argv: list[str],
    Block: type,
    wrappers: list[str] | None = None,
    merge_step: str = "",
    protect: bool = True,
    cwd: str = ".",
) -> tuple[str, bool, list[str]] | None:  # noqa: N803
    """Refuse a gh api write to a ref, a ruleset or branch protection, and a
    call that cannot be read. `wrappers`: what gh runs under, such as xargs."""
    args = argv[1:]
    if (
        protect
        and args[:2] == ["repo", "sync"]
        and any(a in ("--force", "--force=true") for a in args[2:])
    ):
        raise Block(
            "gh repo sync --force can overwrite a branch",
            "gh.refs-write",
            step=STEP_REFS,
        )
    if args[:1] != ["api"]:
        # cobra looks past leading flags for the command: `gh --help=false api`
        if args[:1] and args[0].startswith("-") and "api" in args:
            raise Block(
                "a gh command with a flag before api cannot be checked",
                "parse.unparsable",
                step=STEP_FLAGS,
            )
        return None
    method, endpoint, fields, body = read_api(args[1:], Block)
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
    if write and (
        not endpoint or UNKNOWN.search(method + endpoint) or "{}" in method + endpoint
    ):
        raise Block(
            "a gh api write whose endpoint or method is known only at run time "
            "cannot be checked",
            "parse.unparsable",
            step=STEP_UNKNOWN,
        )
    queries = [v for v in fields if v.startswith("query=")] if graphql else []
    if graphql and (
        body
        or any(UNKNOWN.search(v.partition("=")[0]) for v in fields)
        or any(
            v.startswith("query=@") or unresolved(v) or runtime(v) >= 0 for v in queries
        )
    ):
        step = STEP_UNKNOWN
        if body and merge_step:
            step = f"To merge, {merge_step} Otherwise, {step}"
        raise Block(
            "a GraphQL query read from a file or known only at run time "
            "cannot be checked",
            "parse.unparsable",
            step=step,
        )
    result = path, write, queries
    if not write or not protect:
        return result
    if graphql:
        query = " ".join(queries)
        if re.search(r"\bcreateCommitOnBranch\s*\(", query):
            for branch in re.findall(
                r'\bbranchName\s*:\s*("(?:main|master)"|\$\w+)', query
            ):
                if branch.startswith('"') or any(
                    f"{branch[1:]}={target}" in fields for target in ("main", "master")
                ):
                    check_path("git/refs", Block)
        found = MUTATION.search(query)
        if not found:
            return result
        target = found.group(1).lower()
        path = {"ref": "git/refs", "refs": "git/refs"}.get(target, target)
    if CONTENTS.search(path):
        # With --input, gh puts fields in the query string, not the body.
        if body is not None:
            text = input_text(body, cwd, getattr(argv, "fed", ""))
            check_contents(body_branch(text), Block)
        else:
            branches = [
                v.removeprefix("branch=") for v in fields if v.startswith("branch=")
            ]
            check_contents(branches[0] if len(branches) == 1 else None, Block)
    check_path(path, Block)
    return result


def check_path(path: str, Block: type) -> None:  # noqa: N803
    """Apply the same rules to a normalized API write from any client."""
    if CONTENTS.search(path):
        return
    if REFS.search(path):
        raise Block(
            "an API call may not change a branch or tag ref on GitHub",
            "gh.refs-write",
            step=STEP_REFS,
        )
    if RULESETS.search(path) or path == "repositoryruleset":
        raise Block(
            "an API call may not change a ruleset on GitHub",
            "gh.ruleset-write",
            step=STEP_RULES,
        )
    if PROTECTION.search(path) or path == "branchprotectionrule":
        raise Block(
            "an API call may not change branch protection on GitHub",
            "gh.protection-write",
            step=STEP_RULES,
        )
