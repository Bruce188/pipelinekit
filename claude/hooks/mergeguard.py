"""bash-guard.py's merge rule: a pull request merges only through ship.py merge.

`ship.py merge <pr>` checks the gates first (the acceptance test recorded for
the head commit, CI, the issue links, that it is no release) and then merges
with a gh call of its own. That call runs as a subprocess of ship.py, so this
hook never sees it. A merge typed into the Bash tool skips the gates, so it is
refused:

- `gh pr merge` in any form, `--auto` and `--admin` included; only
  `gh pr merge --help` and `gh pr merge -h`, with nothing else, pass;
- any `gh api` call to `pulls/<n>/merge`, a write to `merges` (one branch
  merged straight into another), and a GraphQL call that names `mergePullRequest`,
  `enablePullRequestAutoMerge`, `enqueuePullRequest` or `mergeBranch`;
- a gh alias that merges, whether set now or earlier (read from gh's
  config.yml), one that leaves its subcommand open (`pr`, `api $1`), and
  `gh alias import`, whose file the guard cannot read;
- such a command in code a shell or interpreter reads from stdin (a pipe,
  heredoc, here-string or /dev/fd/N), from <(...) or from -c or -e, and code
  fed to a shell that is made at run time (printf '%s', $(...), base64);
- curl or wget sent to those endpoints or naming those mutations.

bash-guard.py finds the command inside `bash -c`, `eval` and `$(...)`, and
after `&&`, `;` or `|`. settings.json runs it for every Bash command, as a
merge can hide its words from any `if` pattern; a command with no word of any
group and nothing filled in at run time passes at once (checked at the top of
bash-guard.py). name_shown() reads a command name for all groups.
Stdlib only.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
from urllib.parse import unquote

import ghguard  # beside this file; reads gh api's flags the same way
from shellwords import SHELLS, SU, WRAPPERS, Glob, runtime

REASON = (
    "a pull request merges only through ship.py merge, which runs the merge "
    "checks first"
)
STEP = (
    "run `python3 ~/.claude/skills/ship/ship.py merge <pr>`: it checks the "
    "gates and CI, then merges. Release pull requests stay with the owner: "
    "leave those to the user."
)
STEP_UNKNOWN = (
    "write the gh command out in full, without $, backticks, globs (* ? [) or xargs."
)
STEP_ALIAS = "define the alias with gh alias set, written out in full."
STEP_OPEN = "give the alias its whole subcommand, such as `pr checkout`."
STEP_FETCH = (
    "write the URL and the body out in full, or use gh api with the query written out."
)
STEP_FED = (
    "write the code out in full: no printf formats, $(...) or decoders, and "
    "quote the heredoc delimiter (<<'EOF')."
)

# Match the whole API path. A file under contents/ can have the same suffix.
PULL_MERGE = re.compile(
    r"(?i)^(?:api/v3/)?(?:repos/[^/]+/[^/]+/|repositories/\d+/)?pulls/[^/]+/merge$"
)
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
INTERP = re.compile(r"^(python3?(\.\d+)?|perl|ruby|node)$")
CODE_FLAG = re.compile(r"^(-[A-Za-z]*[ceE]|-p|--eval|--print)$")
# A shell or interpreter in command position (after a wrapper or two) that
# runs <(...); `jq . <(...)` is no such command.
PROC_CODE = re.compile(
    r"(?:^|[;&|(\n])\s*(?:(?:sudo|env|command|exec|nohup|time)\s+(?:-\S+\s+)*)*"
    r"(?:\S*/)?(?:source|\.|eval|(?:ba|z|da|k)?sh|python3?|perl|ruby|node)"
    r"\s+(?:-\S+\s+)*<\((?P<code>[^)]*)\)"
)
HERE_STRING = re.compile(r"<<<\s*('[^']*'|\"(?:[^\"\\]|\\.)*\"|\S+)")
HEREDOC = re.compile(r"<<-?\s*(\\?)(['\"]?)(\w+)\2")
LITERAL = re.compile(r"\s*(echo|printf|cat)\b[^$`\\%*?\[]*$")
VALUE_FLAGS = {"-R", "--repo"}  # gh pr's flag that takes the next word
# Commands whose arguments are text, not a command: a later `gh` is a word.
TEXT_COMMANDS = {
    *("echo", "printf", "grep", "egrep", "fgrep", "rg", "git", "man", "help"),
    *("which", "type", "whereis", "cat", "less", "tee", "jq", "alias"),
}
AWK = {"awk", "gawk", "mawk", "nawk"}
SED_EXEC = re.compile(
    r"(^|[;\n{}$]|\d)\s*e(\s|$)|/[A-Za-z0-9]*e[A-Za-z0-9]*\s*($|[;}\n])"
)
# Settings that git or a program runs as a command.
ENV_CODE = re.compile(
    r"(?:^|\s)(GIT_(?:SEQUENCE_)?EDITOR|GIT_SSH_COMMAND|GIT_PAGER|EDITOR|VISUAL"
    r"|PAGER)=('[^']*'|\"(?:[^\"\\]|\\.)*\"|\S+)"
)
GH_CONFIG = re.compile(
    r"(?i)(>|\btee\b|\b(cp|mv|install|ln|sed|perl|dd|truncate|rsync)\b)"
    r"[^;&|\n]*gh/+(\./+)*config\.yml"
)
# The commands above that also read it. Only a call written out in full, with
# plain words, counts as a read: see reads_config().
REDIRECT = re.compile(r"\d?>>?\s*([\w./~+-]+)(?=\s|$)")
HOME_DIR = re.compile(r"\$HOME(?=/)|\$\{HOME\}(?=/)")
NOT_PLAIN = re.compile(r"[$`\\(){}*?\[\]<>#!]")
SED_PLACE = r"(\d+|\$|/[^/\\]*/)"
SED_READ = re.compile(rf"({SED_PLACE}(,{SED_PLACE})?)?[pdq=]|s/[^/\\]*/[^/\\]*/[gp\d]*")
PERL_READ = re.compile(r"print( (if|unless) /[^/\\{@$]*/)?|s/[^/\\{@$]*/[^/\\{@$]*/g?")
OWN_CONFIG = "~/.config/gh/config.yml"
RUN_TARGET = re.compile(
    r">>?\s*(['\"]?)([^\s'\";&|<>()]+)\1|\btee\s+(?:-a\s+)?(['\"]?)([^\s'\";&|<>()]+)\3"
)
RUNS_FILE = re.compile(
    r"^((ba|z|da|k)?sh|fish|source|\.|python3?(\.\d+)?|perl|ruby|node)$"
)
# A curl or wget call to GitHub's API, and a body it reads from a file.
GITHUB = re.compile(
    r"(?i)api\.github\.com|/api/v3/|gh auth token"
    r"|\$\{?(GH|GITHUB)_(ENTERPRISE_)?TOKEN"
)
# A URL written out in full, the hosts of GitHub's cloud, and the start of a
# GitHub token or of the name of a variable that holds one.
PLAIN_URL = re.compile(
    r"(?ai)(?:--url=)?(?:https?://)?([a-z0-9.-]+)(?::\d+)?/[\w./~%?#=&:,+-]*"
)
GITHUB_HOST = re.compile(r"(?i)(^|\.)(github\.com|ghe\.com)\.?$")
GITHUB_TOKEN = re.compile(r"(?i)(?<![a-z])(gh[a-z]?|github)_\w")
FILE_BODY = re.compile(
    r"(?:^|\s)(?:-d|--data(?:-binary|-raw|-urlencode|-ascii)?|--json|-F|--form)"
    r"(?:=|\s*)@|--(?:post|body)-file|--upload-file|(?:^|\s)-[TK](?:\s|$)|--config"
)
HEADER_FLAGS = {"-H", "--header", "-u", "--user", "--oauth2-bearer", "-A", "-e", "-b"}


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


def merges(text: str) -> bool:
    """Does a curl or wget command line reach a merge endpoint or mutation?"""
    text = "/" + unquote(text)
    return bool(IN_TEXT.search(text) or MUTATIONS.search(text))


def says_merge(text: str) -> bool:
    plain = re.sub(r"['\"\\]", "", text)
    return bool(GH_PR_MERGE.search(plain) or merges(plain))


def github_call(args: list[str]) -> bool:
    """Does a curl or wget command line go to GitHub's API? Every server can
    have a /graphql: one counts on GitHub's hosts, as /api/graphql, beside a
    GitHub token, and when its URL is not written out in full."""
    text = " ".join(args)
    if GITHUB.search(text):
        return True
    for a in args:
        plain = a
        while (once := unquote(plain)) != plain:
            plain = once
        if not re.search(r"(?i)/graphql\b", plain):
            continue
        url = PLAIN_URL.fullmatch(a)
        if (
            not url
            or GITHUB_HOST.search(url.group(1))
            or re.search(r"(?i)(^|/)api/graphql$", ghguard.path_of(a))
            or GITHUB_TOKEN.search(text)
        ):
            return True
    return False


def reads_config(part: str) -> bool:
    """Is `part`, one command of a line, a sed, perl, cp, mv, install or rsync
    that only reads gh's config.yml? In doubt it is not. The first two must
    run a simple script without -i; the others must copy gh's own file, and
    nothing else, to a place outside a gh folder."""
    if any(">" in q for q in re.findall(r"'[^']*'|\"[^\"]*\"", part)):
        return False
    places = [m.group(1) for m in REDIRECT.finditer(part)]
    if any(os.path.basename(p).lower() == "config.yml" for p in places):
        return False
    part = HOME_DIR.sub("~", REDIRECT.sub(" ", part))
    if NOT_PLAIN.search(re.sub(r"'[^']*'", "", part)):
        return False
    try:
        name, *words = shlex.split(part)
    except ValueError:  # an open quote, or no word at all
        return False
    if name in ("sed", "perl"):
        if name == "sed":
            flag, script, ends = r"-[nErsuz]+", SED_READ, r"-[nErsuz]*e"
        else:
            flag, script, ends = r"-[nlp]+", PERL_READ, r"-[nlp]*e"
        code, files, i = [], [], 0
        while i < len(words):
            if re.fullmatch(ends, words[i]):
                i += 1
                code += words[i : i + 1]
            elif not re.fullmatch(flag, words[i]):
                files.append(words[i])
            i += 1
        if name == "sed" and not code:
            code, files = files[:1], files[1:]
        if not code or not all(script.fullmatch(c.strip()) for c in code):
            return False
    elif name in ("cp", "mv", "install", "rsync"):
        flags = r"-[abdinpruvxzhHPLR]+|--(archive|verbose|force|no-clobber)|-f"
        flags = flags.replace("|-f", "") if name == "rsync" else flags
        files = [w for w in words if not re.fullmatch(flags, w)]
        if name == "install" and files[:1] == ["-m"]:
            files = files[2:]
        own = {OWN_CONFIG, os.path.expanduser(OWN_CONFIG)}
        if len(files) != 2 or files[0] not in own:
            return False
        places.append(files[1])
    else:
        return False
    return not any(f.startswith("-") for f in files) and not any(
        "gh" in p.lower().split("/") or re.fullmatch(r"[./]*", p) for p in places
    )


def writes_config(raw: str) -> bool:
    """Does the line `raw` write to gh's config.yml? Quotes, a doubled slash
    and upper case change nothing."""
    parts = re.split(r"[;&|\n]", re.sub(r"2>&1(?=\s|$)", "", raw))
    # An alias or a function can make sed something else.
    renamed = re.search(r"\balias\b|\bfunction\b|\(\s*\)", raw)
    return any(
        GH_CONFIG.search(re.sub(r"['\"\\]", "", p)) and (renamed or not reads_config(p))
        for p in parts
    )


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
    procs = [m.group("code") for m in PROC_CODE.finditer(raw)]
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


def git_code(words: list[str]) -> list[str]:
    """Text git runs as a command: `-c` values (an editor, a `!` alias),
    `git config` values, `rebase --exec`, `bisect run`, `submodule foreach`."""
    out: list[str] = []
    i = 1
    while i < len(words) and words[i].startswith("-"):
        w = words[i]
        if w == "-c" and i + 1 < len(words):
            out.append(words[i + 1])
            i += 1
        elif w.startswith("-c"):
            out.append(w[2:])
        elif w in ("-C", "--git-dir", "--work-tree", "--namespace"):
            i += 1
        i += 1
    sub = words[i:]
    if sub[:1] == ["config"]:
        out += sub[1:]
    elif sub[:1] == ["rebase"]:
        for j, w in enumerate(sub):
            if w in ("-x", "--exec") and j + 1 < len(sub):
                out.append(sub[j + 1])
            elif w.startswith("--exec="):
                out.append(w[7:])
            elif w.startswith("-x") and len(w) > 2:
                out.append(w[2:])
    elif sub[:2] == ["bisect", "run"]:
        out.append(" ".join(sub[2:]))
    elif sub[:1] == ["submodule"] and "foreach" in sub:
        out.append(" ".join(sub[sub.index("foreach") + 1 :]))
    return out


def check_text(raw: str, argvs: list[list[str]], Block: type) -> None:  # noqa: N803
    """Refuse a merge in text a command runs: git's command settings, a shell
    alias, awk or sed code that runs commands, gh after a wrapper the guard
    does not know, an editor setting, a file this command writes and then
    runs. A write to gh's config.yml is refused: gh alias set is the way."""
    targets = {m.group(2) or m.group(4) for m in RUN_TARGET.finditer(raw)}
    for argv in argvs:
        words = [str(a) for a in argv]
        if not words:
            continue
        name = os.path.basename(words[0])
        code: list[str] = []
        if name == "git":
            code = git_code(words)
        elif name == "alias":
            code = words[1:]
        elif name in AWK:
            code = [w for w in words[1:] if "system" in w or "|" in w]
        elif name in ("sed", "gsed"):
            code = [w for w in words[1:] if SED_EXEC.search(w)]
        runs = words[0] in targets or (
            bool(RUNS_FILE.match(name)) and any(w in targets for w in words[1:])
        )
        if any(says_merge(c) for c in code) or (runs and says_merge(raw)):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if name not in TEXT_COMMANDS:
            for i in range(1, len(words)):
                if os.path.basename(words[i]) in ("gh", "gh.exe"):
                    check("gh", words[i:], Block, ["unknown"])
                    break
    if any(says_merge(m.group(2)) for m in ENV_CODE.finditer(raw)):
        raise Block(REASON, "gh.pr-merge", step=STEP)
    if writes_config(raw):
        raise Block(
            "a write to gh's config.yml can add an alias the guard has not seen",
            "parse.unparsable",
            step=STEP_ALIAS,
        )


def unheaded(args: list[str]) -> list[str]:
    """curl's or wget's words without header and login values."""
    out: list[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in HEADER_FLAGS:
            skip = True
        elif not a.startswith(("-H", "--header=", "--user=")):
            out.append(a)
    return out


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
    path = ghguard.path_of(names[1])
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


MERGE_WORDS = re.compile(r"(?i)merge|graphql|enqueue|^(pr|api)$")


def name_checked(argv: list[str]) -> bool:
    """Under group merge alone, is a command name known only at run time
    refused? Only when the arguments could make up a merge, or name a gh
    alias saved earlier (`$GH m 5`)."""
    if any(
        runtime(a) >= 0 or isinstance(a, Glob) or MERGE_WORDS.search(str(a))
        for a in argv[1:]
    ):
        return True
    return len(argv) > 1 and bool(alias(str(argv[1])))


# What bash-guard.py checks by its name, and what runs a command given to it.
GUARDED = {"git", "gh", "docker", "podman", "curl", "wget", "psql", "mysql"}
GUARDED |= {"mariadb", "sqlite3"}
RUNNERS = SHELLS | SU | WRAPPERS
RUNNERS |= {"eval", "source", ".", "find", "parallel", "script"}
MENTION = re.compile(rf"(?i)\b({'|'.join(GUARDED)})\b|merge|graphql|enqueue")
AT_PLACE = re.compile(r"(\$HOME|\$\{HOME\}|\$PWD|\$\{PWD\}|\$\(pwd\))/[\w./+-]+")
VARIABLE = re.compile(r"\$(?:(\w+)|\{(\w+)\})(/[\w./+-]+)?")


def name_shown(name: str, raw: str, variables: dict) -> bool:
    """Does the line `raw` itself show what a command name known only at run
    time is? Yes for $HOME/bin/tool, whose last part is checked as any name;
    for a wildcard that cannot become a program the guard knows (./*.sh); and
    for $X where `raw` sets X once, to a plain word that is no such program.
    The last two only in a line that names no guarded program."""
    if AT_PLACE.fullmatch(name):
        return not {"HOME", "PWD"} & set(variables) and not re.search(
            r"(?<!\$)(?<!\$\{)\b(HOME|PWD)\b", raw
        )
    if MENTION.search(re.sub(r"['\"\\]", "", raw)):
        return False
    known = GUARDED | RUNNERS
    if isinstance(name, Glob) and runtime(name) < 0:
        last = os.path.basename(name)
        return not any(fnmatch.fnmatchcase(k, last) for k in known)
    var = VARIABLE.fullmatch(name)
    if not var:
        return False
    x = var.group(1) or var.group(2)
    named = re.findall(rf"(?<!\$)(?<!\$\{{)\b{x}\b", raw)
    given = re.search(
        rf"(?:^|[;&\n]|\bexport)\s*{x}=((?:\$HOME/|~/)?[\w./+-]+)\s*(?:[;\n]|&&)", raw
    )
    if len(named) != 1 or not given:
        return False
    # In $X/bin/tool the last part shows and is checked as any name.
    return bool(var.group(3)) or not known & set(re.split(r"[/-]", given.group(1)))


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
        text = " ".join(args)
        if merges(text):
            raise Block(REASON, "fetch.pr-merge", step=STEP)
        if github_call(args) and (
            FILE_BODY.search(text) or any(re.search(r"[$`]", a) for a in unheaded(args))
        ):
            raise Block(
                "a call to GitHub's API whose URL or body is known only at run "
                "time cannot be checked for a merge",
                "parse.unparsable",
                step=STEP_FETCH,
            )
        return
    words = command_words(args)
    names = [w.lower() for _, w in words]
    first = names[0] if names else ""
    # An api endpoint may hold {owner}; only the command words must be known.
    known = names[:1] if first == "api" else names
    if names[:2] == ["pr", "merge"]:
        # Its help merges nothing. Under a wrapper, -h may be replaced.
        if args in (["pr", "merge", "--help"], ["pr", "merge", "-h"]) and not (
            wrappers or any(runtime(a) >= 0 for a in argv)
        ):
            return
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
        path = ghguard.path_of(endpoint)
        graphql = path.lower() in ghguard.GRAPHQL
        pull_merge = PULL_MERGE.search(path)
        branch_merge = BRANCH_MERGE.search(path)
        write = bool(method) and method not in ghguard.READS
        # As ghguard.py, which group merge alone does not run.
        unknown = (
            xargs and (write or not endpoint or graphql or pull_merge or branch_merge)
        ) or (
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
            step = STEP_UNKNOWN
            if graphql and body:
                # --input can carry a merge in a heredoc. Its contents are
                # absent from argv, so keep the refusal and cover both cases.
                step = f"To merge, {STEP} Otherwise, {ghguard.STEP_UNKNOWN}"
            raise Block(
                "a gh api call known only at run time cannot be checked for a merge",
                "parse.unparsable",
                step=step,
            )
        # gh sends fields other than query as variables, not GraphQL code.
        mutation = graphql and any(
            v.startswith("query=") and MUTATIONS.search(v) for v in fields
        )
        if pull_merge or (write and branch_merge) or mutation:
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
