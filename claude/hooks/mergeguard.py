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
- such a command in code a shell or interpreter reads from stdin (a pipe,
  heredoc, here-string or /dev/fd/N), from <(...) or from -c or -e, and code
  fed to a shell that is made at run time (printf '%s', $(...), base64);
- curl or wget sent to those endpoints or naming those mutations.

bash-guard.py finds the command inside `bash -c`, `eval` and `$(...)`, and
after `&&`, `;` or `|`. settings.json runs it with group `merge` for every
Bash command, as a merge can hide its words from any `if` pattern; a command
with no word of a merge and nothing filled in at run time passes at once
(checked at the top of bash-guard.py).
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
STEP_FED = (
    "write the code out in full: no printf formats, $(...) or decoders, and "
    "quote the heredoc delimiter (<<'EOF')."
)

PULL_MERGE = re.compile(r"(?i)(^|/)pulls/[^/]+/merge$")
BRANCH_MERGE = re.compile(r"(?i)(^|/)(repos/[^/]+/[^/]+|repositories/\d+)/merges$")
# The same endpoints anywhere in a curl or wget command line.
IN_TEXT = re.compile(
    r"(?i)/pulls/[^/\s]+/+merge(?![\w-])"
    r"|/(repos/[^/\s]+/[^/\s]+|repositories/\d+)/+merges(?![\w-])"
)
MUTATIONS = re.compile(
    r"(?i)\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest"
    r"|mergeBranch)\b"
)
# A merge in code a shell reads from stdin or <(...).
GH_PR_MERGE = re.compile(r"(?i)\bgh\b[^\n;&|]*\bpr\b[^\n;&|]*\bmerge\b")
RUNTIME = re.compile(r"[$`*?\[]|\{\}")  # also a glob: merg? can be merge
# gh's commands and gh pr's: under xargs any other word may be one xargs adds.
GH_COMMANDS = {
    *("alias", "api", "attestation", "auth", "browse", "cache", "co"),
    *("codespace", "completion", "config", "extension", "gist", "gpg-key"),
    *("issue", "label", "org", "pr", "project", "release", "repo", "ruleset"),
    *("run", "search", "secret", "ssh-key", "status", "variable", "workflow"),
}
PR_COMMANDS = {
    *("checkout", "checks", "close", "comment", "create", "diff", "edit"),
    *("list", "lock", "ready", "reopen", "review", "revert", "status"),
    *("unlock", "update-branch", "view"),
}
# bash-guard.py's quick look: a merge needs one of these words, or text the
# shell fills in at run time.
INTERP = re.compile(r"^(python3?(\.\d+)?|perl|ruby|node)$")
CODE_FLAG = re.compile(r"^(-[A-Za-z]*[ceE]|-p|--eval|--print)$")
PROC_CODE = re.compile(
    r"(^|[;&|(\s])(source|\.|eval|(ba|z|da|k)?sh|python3?|perl|ruby|node)"
    r"\s+(-\S+\s+)*<\(([^)]*)\)"
)
HERE_STRING = re.compile(r"<<<\s*('[^']*'|\"(?:[^\"\\]|\\.)*\"|\S+)")
HEREDOC = re.compile(r"<<-?\s*(\\?)(['\"]?)(\w+)\2")
LITERAL = re.compile(r"\s*(echo|printf|cat)\b[^$`\\%*?\[]*$")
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


def says_merge(text: str) -> bool:
    plain = re.sub(r"['\"\\]", "", text)
    return bool(GH_PR_MERGE.search(plain) or merges(plain))


def literal(argv: list[str]) -> bool:
    """Is it echo, printf or cat with every word written out in full?"""
    words = [str(a) for a in argv]
    return bool(words) and bool(LITERAL.match(" ".join(words)))


def heredoc(raw: str, m: re.Match) -> str:
    """The body of the heredoc that `m` starts."""
    start = raw.find("\n", m.end())
    if start < 0:
        return ""
    end = re.compile(rf"^\s*{re.escape(m.group(3))}\s*$", re.M).search(raw, start + 1)
    return raw[start + 1 : end.start() if end else len(raw)]


def check_fed(raw: str, argvs: list[list[str]], fed: int, Block: type) -> None:  # noqa: N803
    """Refuse a merge in code a shell or interpreter runs from text: given
    with -c or -e, read from <(...), or read from stdin by argvs[fed], one
    command of the pipe `argvs` (-1: none). Code fed to a shell that is made
    at run time is refused too, as the guard cannot read it."""
    for argv in argvs:
        words = [str(a) for a in argv]
        if words and INTERP.match(os.path.basename(words[0])):
            code = [
                words[i] for i in range(1, len(words)) if CODE_FLAG.match(words[i - 1])
            ]
            if any(says_merge(c) for c in code):
                raise Block(REASON, "gh.pr-merge", step=STEP)
    procs = [m.group(5) for m in PROC_CODE.finditer(raw)]
    if fed < 0 and not procs:
        return
    if says_merge(raw):
        raise Block(REASON, "gh.pr-merge", step=STEP)
    made = any(not LITERAL.match(p) for p in procs)
    if fed >= 0:
        made = (
            made
            or not all(literal(a) for a in argvs[:fed])
            or any(
                w[:1] != "'" and re.search(r"[$`]", w) for w in HERE_STRING.findall(raw)
            )
            or any(
                not (m.group(1) or m.group(2)) and re.search(r"[$`]", heredoc(raw, m))
                for m in HEREDOC.finditer(raw)
            )
        )
    if made:
        raise Block(
            "code fed to a shell that is made at run time cannot be checked "
            "for a merge",
            "parse.unparsable",
            step=STEP_FED,
        )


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
    if names and "$" in names[0]:
        return True
    if not names or names[0] not in ("pr", "api"):
        return False
    if len(names) < 2 or "$" in names[1]:
        return True
    path = api_path(names[1])
    return names[0] == "api" and bool(
        PULL_MERGE.search(path) or BRANCH_MERGE.search(path) or path in ghguard.GRAPHQL
    )


def shell_open(text: str) -> bool:
    """Does a shell alias (`!...`) run gh with its subcommand left open?"""
    for part in re.split(r"[;&|\n]", text.lstrip("!")):
        words = split(part)
        for i, w in enumerate(words):
            if os.path.basename(w) == "gh" and left_open(words[i + 1 :]):
                return True
    return False


def fill(text: str, rest: list[str]) -> str:
    """A shell alias with $1, $2 ..., $@ and $* filled in from `rest`."""

    def arg(m: re.Match) -> str:
        if m.group(1) in ("@", "*"):
            return " ".join(rest)
        n = int(m.group(1))
        return rest[n - 1] if 0 < n <= len(rest) else ""

    return re.sub(r"\$\{?(\d+|[@*])\}?", arg, text) + " " + " ".join(rest)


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
    plain = re.sub(r"['\"\\]|\$\{?(\d+|[@*])\}?", "", unquote(expansion))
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
    if names[:2] == ["pr", "merge"]:
        raise Block(REASON, "gh.pr-merge", step=STEP)
    xargs = "xargs" in wrappers
    if any(RUNTIME.search(w) for w in known) or (
        xargs
        and (
            (len(names) < 2 and first != "api")
            or first not in GH_COMMANDS
            or (first == "pr" and names[1] not in PR_COMMANDS)
        )
    ):
        raise Block(
            "a gh command known only at run time cannot be checked for a merge",
            "parse.unparsable",
            step=STEP_UNKNOWN,
        )
    expansion = alias(words[0][1]) if words and not depth else ""
    if expansion:  # an alias set earlier: check what it runs
        rest = args[words[0][0] + 1 :]
        shell = expansion.startswith("!")
        if alias_merges(fill(expansion, rest) if shell else expansion):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if not shell:
            check(name, ["gh", *expand(expansion, rest)], Block, wrappers, 1)
        return
    if first == "api":
        method, endpoint, fields, body = ghguard.read_api(args[words[0][0] + 1 :])
        path = api_path(endpoint)
        graphql = path.lower() in ghguard.GRAPHQL
        target = PULL_MERGE.search(path) or BRANCH_MERGE.search(path)
        write = bool(method) and method not in ghguard.READS
        # As ghguard.py, which runs only when settings.json's `if` matches.
        unknown = (xargs and (write or not endpoint or graphql or target)) or (
            write
            and (
                not endpoint
                or ghguard.UNKNOWN.search(method + endpoint)
                or "{}" in method + endpoint
                or (
                    graphql
                    and (
                        body
                        or any(v.partition("=")[2].startswith("@") for v in fields)
                        or any(ghguard.unresolved(v) for v in fields)
                    )
                )
            )
        )
        if unknown:
            raise Block(
                "a gh api call known only at run time cannot be checked for a merge",
                "parse.unparsable",
                step=STEP_UNKNOWN,
            )
        if write and (target or (graphql and MUTATIONS.search(" ".join(fields)))):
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
        if len(given) > 1 and (
            shell_open(given[1])
            if shell or given[1].startswith("!")
            else left_open(split(given[1]))
        ):
            raise Block(
                "a gh alias that leaves its subcommand open can end in a merge",
                "gh.pr-merge",
                step=STEP_OPEN,
            )
