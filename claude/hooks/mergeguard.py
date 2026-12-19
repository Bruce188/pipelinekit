"""bash-guard.py's merge rule: a pull request merges only through ship.py merge.

`ship.py merge <pr>` checks the gates first (the acceptance test recorded for
the head commit, CI, the issue links, that it is no release) and then merges
with a gh call of its own. That call runs as a subprocess of ship.py, so this
hook never sees it. A merge typed into the Bash tool skips the gates, so it is
refused:

- `gh pr merge` in any form, `--auto` and `--admin` included;
- a `gh api` write to `pulls/<n>/merge` or to `merges` (one branch merged
  straight into another), and a GraphQL call that names `mergePullRequest`,
  `enablePullRequestAutoMerge`, `enqueuePullRequest` or `mergeBranch`;
- a gh alias that merges, whether set now or earlier (read from gh's
  config.yml), one that leaves its subcommand open (`pr`, `api $1`), and
  `gh alias import`, whose file the guard cannot read;
- such a command in code a shell reads from stdin (a pipe, heredoc or
  here-string) or from <(...);
- curl or wget sent to those endpoints or naming those mutations.

bash-guard.py finds the command inside `bash -c`, `eval` and `$(...)`, and
after `&&`, `;` or `|`. settings.json runs it with group `merge` for every
Bash command, as a merge can hide its words from any `if` pattern.
Stdlib only.
"""

from __future__ import annotations

import os
import posixpath
import re
import shlex
from urllib.parse import unquote

import ghguard  # beside this file; reads gh api's flags the same way

REASON = (
    "a pull request merges only through ship.py merge, which runs the merge "
    "checks first"
)
STEP = (
    "run `python3 ~/.claude/skills/ship/ship.py merge <pr>`: it checks the "
    "gates and CI, then merges. Release pull requests stay with the owner: "
    "leave those to the user."
)
STEP_UNKNOWN = "write the gh command out in full, without $, backticks or xargs."
STEP_ALIAS = "define the alias with gh alias set, written out in full."
STEP_OPEN = "give the alias its whole subcommand, such as `pr checkout`."

PULL_MERGE = re.compile(r"(?i)(^|/)pulls/[^/]+/merge$")
BRANCH_MERGE = re.compile(r"(?i)(^|/)repos/[^/]+/[^/]+/merges$")
# The same endpoints anywhere in a curl or wget command line.
IN_TEXT = re.compile(
    r"(?i)/pulls/[^/\s]+/+merge(?![\w-])|/repos/[^/\s]+/[^/\s]+/+merges(?![\w-])"
)
MUTATIONS = re.compile(
    r"(?i)\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest"
    r"|mergeBranch)\b"
)
# A merge in code a shell reads from stdin or <(...).
GH_PR_MERGE = re.compile(r"(?i)\bgh\b[^\n;&|]*\bpr\b[^\n;&|]*\bmerge\b")
RUNTIME = re.compile(r"[$`]|\{\}")
VALUE_FLAGS = {"-R", "--repo"}  # gh pr's flag that takes the next word


def command_words(args: list[str]) -> list[tuple[int, str]]:
    """(index, word) of the first two command words of `gh ARGS`, such as
    `pr merge` or `api <endpoint>`, past any flags between them."""
    words: list[tuple[int, str]] = []
    i = 0
    while i < len(args) and len(words) < 2:
        a = args[i]
        i += 1
        if a == "--":
            break
        if a in VALUE_FLAGS:
            i += 1
        elif not (a.startswith("-") and len(a) > 1):
            words.append((i - 1, a))
    return words


def api_path(endpoint: str) -> str:
    """The API path of an endpoint, decoded and without `//` or `/./`."""
    path = ghguard.path_of(unquote(endpoint))
    return posixpath.normpath("/" + path).lstrip("/")


def merges(text: str) -> bool:
    """Does a curl or wget command line reach a merge endpoint or mutation?"""
    text = "/" + unquote(text)
    return bool(IN_TEXT.search(text) or MUTATIONS.search(text))


def check_fed(raw: str, Block: type) -> None:  # noqa: N803
    """Refuse a merge in code a shell or interpreter reads from stdin (a pipe,
    heredoc or here-string) or from <(...); bash-guard.py calls this only for
    such a command line, `raw`."""
    plain = re.sub(r"['\"\\]", "", raw)
    if GH_PR_MERGE.search(plain) or merges(plain):
        raise Block(REASON, "gh.pr-merge", step=STEP)


def split(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def expand(expansion: str, rest: list[str]) -> list[str]:
    """gh's words for a call to an alias: $1, $2 ... filled in from `rest`,
    and the arguments not used appended."""
    used: set[int] = set()

    def arg(m: re.Match) -> str:
        n = int(m.group(1))
        used.add(n)
        return rest[n - 1] if n <= len(rest) else ""

    words = [re.sub(r"\$(\d+)", arg, w) for w in split(expansion)]
    return words + [a for i, a in enumerate(rest, 1) if i not in used]


def left_open(words: list[str]) -> bool:
    """Can this alias expansion end in a merge with the arguments given to it,
    such as `pr`, `pr $1` or `api $1`?"""
    names = [w.lower() for _, w in command_words(words)]
    if not names or names[0] not in ("pr", "api"):
        return False
    if len(names) < 2 or "$" in names[1]:
        return True
    path = api_path(names[1])
    return names[0] == "api" and bool(
        PULL_MERGE.search(path) or BRANCH_MERGE.search(path) or path in ghguard.GRAPHQL
    )


def gh_config() -> str:
    """gh's config.yml, where `gh alias set` keeps the aliases."""
    if os.environ.get("GH_CONFIG_DIR"):
        return os.path.join(os.environ["GH_CONFIG_DIR"], "config.yml")
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(xdg, "gh", "config.yml")


def alias(name: str) -> str:
    """The expansion of a gh alias set earlier, or ""."""
    try:
        with open(gh_config(), encoding="utf-8", errors="replace") as f:
            lines = f.read(1 << 20).splitlines()
    except OSError:
        return ""
    inside = False
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            inside = line.split("#", 1)[0].strip() == "aliases:"
            continue
        key, sep, value = line.strip().partition(":")
        if inside and sep and key.strip("'\"") == name:
            value = value.strip()
            if len(value) > 1 and value[0] in "'\"" and value[-1] == value[0]:
                value = value[1:-1]  # a quoted YAML scalar
            return "merge" if not value or value[0] in "|>" else value
    return ""


def alias_merges(expansion: str) -> bool:
    """Does a gh alias expansion merge?"""
    plain = re.sub(r"['\"\\]", "", unquote(expansion))
    return bool(re.search(r"(?i)\bmerges?\b", plain) or MUTATIONS.search(plain))


def check(  # noqa: N803
    name: str, argv: list[str], Block: type, wrappers: list[str], depth: int = 0
) -> None:
    """Refuse a gh, curl or wget command that merges a pull request.
    `wrappers`: what the command runs under, such as xargs."""
    args = [str(a) for a in argv[1:]]
    if name != "gh":
        if merges(" ".join(args)):
            raise Block(REASON, "fetch.pr-merge", step=STEP)
        return
    words = command_words(args)
    names = [w.lower() for _, w in words]
    first = names[0] if names else ""
    # An api endpoint may hold {owner}; only the command words must be known.
    known = names[:1] if first == "api" else names
    if any(RUNTIME.search(w) for w in known) or (
        "xargs" in wrappers and len(names) < 2 and first != "api"
    ):
        raise Block(
            "a gh command known only at run time cannot be checked for a merge",
            "parse.unparsable",
            step=STEP_UNKNOWN,
        )
    if names[:2] == ["pr", "merge"]:
        raise Block(REASON, "gh.pr-merge", step=STEP)
    expansion = alias(words[0][1]) if words and not depth else ""
    if expansion:  # an alias set earlier: check what it runs
        rest = args[words[0][0] + 1 :]
        shell = expansion.startswith("!")
        if alias_merges(" ".join([expansion, *rest]) if shell else expansion):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if not shell:
            check(name, ["gh", *expand(expansion, rest)], Block, wrappers, 1)
        return
    if first == "api":
        method, endpoint, fields, _ = ghguard.read_api(args[words[0][0] + 1 :])
        if not method or method in ghguard.READS:
            return  # a read, such as asking whether a pull request is merged
        path = api_path(endpoint)
        if (
            PULL_MERGE.search(path)
            or BRANCH_MERGE.search(path)
            or (path.lower() in ghguard.GRAPHQL and MUTATIONS.search(" ".join(fields)))
        ):
            raise Block(REASON, "gh.pr-merge", step=STEP)
    elif names[:2] == ["alias", "import"]:
        raise Block(
            "gh alias import reads aliases from a file the guard cannot check",
            "parse.unparsable",
            step=STEP_ALIAS,
        )
    elif names[:2] == ["alias", "set"]:
        expansion = " ".join(args[words[1][0] + 1 :])
        if re.search(r"\$[({]|`", expansion):
            raise Block(
                "a gh alias with a substitution cannot be checked for a merge",
                "parse.unparsable",
                step=STEP_ALIAS,
            )
        if alias_merges(expansion):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        given = [a for a in args[words[1][0] + 1 :] if not a.startswith("-")]
        shell = {"-s", "--shell"} & set(args)
        if (
            len(given) > 1
            and not shell
            and not given[1].startswith("!")
            and left_open(split(given[1]))
        ):
            raise Block(
                "a gh alias that leaves its subcommand open can end in a merge",
                "gh.pr-merge",
                step=STEP_OPEN,
            )
