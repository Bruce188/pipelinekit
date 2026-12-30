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
import stat
from urllib.parse import unquote

import ghguard
from ghguard import check as check_gh
from shellwords import (
    SHELLS,
    SU,
    WRAPPERS,
    Command,
    Glob,
    ParseError,
    runtime,
    shown_by,
    written,
)

REASON = (
    "a pull request merges only through ship.py merge, which runs the merge "
    "checks first"
)


def ship_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    home = os.path.expanduser("~") + os.sep
    path = os.path.join(root, "skills", "ship", "ship.py")
    if path.startswith(home):
        return "~/" + shlex.quote(path[len(home) :])
    return shlex.quote(path)


STEP = (
    f"run `python3 {ship_path()} merge <pr>`: it checks the "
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
GH_WORD = re.compile(r"(?i)\b(?:gh|pr|merge)\b|[\n;&|]")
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
RUNS_FILE = re.compile(
    r"^((a|ba|z|da|k)?sh|fish|source|\.|python3?(\.\d+)?|perl|ruby|node)$"
)
# Signs of GitHub in a curl or wget command.
GITHUB = re.compile(
    r"(?i)(?:^|[=/.\s])(?:github|ghe)\.com\.?(?=[:/\s]|$)|/api/v3/|gh auth token"
    r"|\bgh[pousr]_\w|\bgithub_pat_\w|/(?:repos/[^/\s]+/[^/\s]+|repositories/\d+)/"
    r"|\$\{?(GH|GITHUB)_(ENTERPRISE_)?(TOKEN|PAT)\b"
)
# A URL written out in full, the hosts of GitHub's cloud, and the start of a
# GitHub token or of the name of a variable that holds one.
PLAIN_URL = re.compile(
    r"(?ai)(?:--url=)?(?:https?://)?([a-z0-9.-]+)(?::\d+)?/[\w./~%?#=&:,+-]*"
)
GITHUB_HOST = re.compile(r"(?i)(^|\.)(github\.com|ghe\.com)\.?$")
GITHUB_TOKEN = re.compile(r"(?i)(?<![a-z])(gh[a-z]?|github)_\w")
CONFIG = re.compile(r"(?:^|\s)-[A-Za-z]*K|--config")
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
            continue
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
    # Scan each segment once, even when it repeats the first two words.
    sequence = ("gh", "pr", "merge")
    index = 0
    for token in GH_WORD.finditer(plain):
        if len(token[0]) == 1:
            index = 0
        elif token[0].lower() == sequence[index]:
            index += 1
            if index == len(sequence):
                return True
    return merges(plain)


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


def literal(argv: list[str]) -> bool:
    """Is it echo, printf or cat with every word written out in full?"""
    words = [str(a) for a in argv]
    return bool(words) and bool(LITERAL.match(" ".join(words)))


def python_print(name: str, code: str) -> bool:
    """Only a standalone print of a literal string, with no interpolation."""
    return bool(
        name.startswith("python")
        and runtime(code) < 0
        and re.fullmatch(r"""\s*print\(\s*(?:'[^'\\\n]*'|"[^"\\\n]*")\s*\)\s*""", code)
    )


def reads_merge(argv: list[str], targets: set[str], descriptors: set[str]) -> bool:
    """Does a reader take code from a file or descriptor written on this line?"""
    reads = getattr(argv, "reads", ())
    paths = [r[1:] for r in reads if not r.startswith("<&")]
    if os.path.basename(argv[0]) == "cat":
        paths.extend(argv[1:])
    if any(os.path.normpath(p) in targets for p in paths):
        return True
    if descriptors:
        if any(r.startswith("<&") and r[2:] in descriptors for r in reads):
            return True
        return any(
            m[1] in descriptors
            for p in [*paths, *argv[1:]]
            if (m := re.fullmatch(r"/(?:dev|proc/self)/fd/(\d+)", p))
        )
    return False


def check_fed(  # noqa: N803
    argvs: list[list[str]],
    fed: list[int],
    Block: type,
    targets: set[str] | None = None,
    descriptors: set[str] | None = None,
) -> None:
    """Inspect only the input attached to each interpreter by the parser."""
    # An update copies this helper before replacing the previous entry.
    targets = targets or set()
    descriptors = descriptors or set()
    for words in argvs:
        if not words:
            continue
        name = os.path.basename(words[0])
        if RUNS_FILE.match(name) or name == "eval":
            for word in words[1:]:
                if word.startswith("-"):
                    continue
                if runtime(word) == 0 and word.startswith("<("):
                    source = word[2:-1]
                    if says_merge(source) or says_merge(shown_by(source)):
                        raise Block(REASON, "gh.pr-merge", step=STEP)
                    if not LITERAL.match(source):
                        raise Block(
                            "code made at run time cannot be checked",
                            "parse.unparsable",
                            step=STEP_FED,
                        )
                break
        flag = {"php": "-r", "lua": "-e"}.get(name)
        if flag and any(
            a == flag and says_merge(words[i + 1]) for i, a in enumerate(words[:-1])
        ):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if INTERP.match(name):
            code = [
                words[i] for i in range(1, len(words)) if CODE_FLAG.match(words[i - 1])
            ]
            if any(says_merge(c) and not python_print(name, c) for c in code):
                raise Block(REASON, "gh.pr-merge", step=STEP)
    made = False
    for i in fed:
        reader = argvs[i]
        inputs = [getattr(reader, "fed", ""), *getattr(reader, "inputs", ())]
        # Follow the pipe backwards only as far as the last stdin redirect.
        # A numbered here-string leaves the pipe connected.
        if reads_merge(reader, targets, descriptors):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        for j in range(i - 1, -1, -1):
            downstream = argvs[j + 1]
            if len(getattr(downstream, "inputs", ())) > len(
                getattr(downstream, "numbered", ())
            ):
                break
            source = argvs[j]
            if (
                source
                and os.path.basename(source[0]) == "cat"
                and reads_merge(source, targets, descriptors)
            ):
                raise Block(REASON, "gh.pr-merge", step=STEP)
            inputs.extend(getattr(source, "inputs", ()))
            if says_merge(" ".join(source)):
                raise Block(REASON, "gh.pr-merge", step=STEP)
            made |= not literal(source)
        if any(
            says_merge(code) and not python_print(os.path.basename(reader[0]), code)
            for code in inputs
        ):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        made |= any(runtime(code) >= 0 for code in inputs)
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


def check_config_write(seg: list[str], argv: list[str], cwd: str, Block: type) -> None:  # noqa: N803
    """Compare writes in the directory in effect at this segment."""
    paths = list(getattr(seg, "outputs", ()))
    name = os.path.basename(argv[0]) if argv else ""
    if name == "tee":
        paths.extend(argv[1:])
    if name in ("mv", "cp", "install"):
        paths.extend(argv[-1:])
    if not paths:
        return
    default = os.path.expanduser("~/.config/gh/config.yml")
    configs = {os.path.realpath(p) for p in (gh_config(), default)}
    roots = {
        "HOME": "~",
        "XDG_CONFIG_HOME": "~/.config",
        "GH_CONFIG_DIR": "~/.config/gh",
    }
    for path in paths:
        path = re.sub(
            r"^\$\{?(HOME|XDG_CONFIG_HOME|GH_CONFIG_DIR)\}?/",
            lambda m: roots[m[1]] + "/",
            path,
        )
        dest = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
        if dest in configs:
            raise Block(
                "writing gh config can change aliases",
                "parse.unparsable",
                step=STEP_ALIAS,
            )


def check_text(  # noqa: N803
    segments: list[list[str]], Block: type
) -> tuple[set[str], set[str]]:
    """Refuse a merge in text a command runs: git's command settings, a shell
    alias, awk or sed code that runs commands, gh after a wrapper the guard
    does not know, an editor setting, a file this command writes and then
    runs."""
    # Match the text to the file actually run. Unrelated arguments and
    # heredocs on the same line may quote a merge as ordinary text.
    targets = set()
    descriptors = set()
    for seg in segments:
        argv = Command(seg).argv
        if seg[:1] == ["exec"]:
            descriptors.update(
                fd for fd, text in getattr(seg, "numbered", ()) if says_merge(text)
            )
        paths = list(getattr(seg, "outputs", ()))
        if argv and os.path.basename(argv[0]) == "tee":
            paths.extend(argv[1:])
        if any(paths) and (
            says_merge(written(seg))
            or (
                argv
                and os.path.basename(argv[0]).startswith("python")
                and any(says_merge(w) for w in [*argv[1:], argv.fed])
            )
        ):
            targets.update(os.path.normpath(p) for p in paths if p)
    for seg in segments:
        cmd = Command(seg)
        words = cmd.argv
        if any(ENV_CODE.match(w) and says_merge(w) for w in cmd.prefix):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if not words:
            continue
        name = os.path.basename(words[0])
        code: list[str] = []
        if name in ("export", "env", "declare"):
            code = [w for w in words[1:] if ENV_CODE.match(w)]
        elif name == "git":
            code = git_code(words)
        elif name == "alias":
            code = words[1:]
        elif name in AWK:
            code = [w for w in words[1:] if "system" in w or "|" in w]
        elif name in ("sed", "gsed"):
            code = [w for w in words[1:] if SED_EXEC.search(w)]
        runs = os.path.normpath(words[0]) in targets or (
            bool(RUNS_FILE.match(name))
            and any(os.path.normpath(w) in targets for w in words[1:])
        )
        if any(says_merge(c) for c in code) or runs:
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if name not in TEXT_COMMANDS:
            for i in range(1, len(words)):
                if os.path.basename(words[i]) in ("gh", "gh.exe"):
                    check("gh", words[i:], Block, ["unknown"])
                    break

    return targets, descriptors


METHOD = re.compile(r"^(?:-[a-zA-Z]*X|--(?:request|method)(?:=|$))(.*)")
BODY = re.compile(r"^(-[a-zA-Z]*[dFT]|--(?:data|json|form|upload-file|post-|body-))")
API_URL = re.compile(r"(?i)^(?:https?://)?(?:api\.github\.com(?::\d+)?/|[^/]+/api/v3/)")


def fetch_word(word: str, values: dict) -> str:
    """Fill a URL from a literal assignment, keeping unknown shell words intact."""
    start = runtime(word)
    if start < 0:
        return word
    match = VARIABLE.match(word, start)
    if not match:
        return word
    value = values.get(match[1] or match[2])
    if value is None or runtime(value) >= 0:
        return word
    return word[:start] + value + (match[3] or "") + word[match.end() :]


def check_fetch(name: str, args: list[str], Block: type, cwd: str, stdin: str) -> None:
    """Check methods and bodies separately from download destinations."""
    visible = unheaded(name, args)
    method = ""
    payloads = []
    urls = []
    options = False
    skip = False
    for i, a in enumerate(visible):
        if skip:
            skip = False
            continue
        if m := METHOD.match(a):
            skip = not m[1]
            method = (m[1] or (visible[i + 1] if i + 1 < len(visible) else "")).upper()
        elif name == "wget" and re.match(r"^-[^-]", a):
            continue
        elif body_flag := BODY.match(a):
            flag = a.partition("=")[0] if a.startswith("--") else body_flag[0]
            skip = a == flag
            value = (
                (visible[i + 1] if i + 1 < len(visible) else "")
                if skip
                else a[len(flag) :].lstrip("=")
            )
            if flag.endswith(("T", "-file")):
                value = "@" + value
            payloads.append(value)
        elif API_URL.match(url := a.removeprefix("--url=")):
            urls.append(url)
        elif ghguard.UNKNOWN.match(url):
            options |= ghguard.splits(a)
    write = method not in ghguard.READS if method else bool(payloads)
    checked_body = False
    if write:
        for url in urls:
            path = ghguard.path_of(url if "://" in url else "https://" + url)
            if ghguard.CONTENTS.search(path):
                checked_body = len(urls) == 1
                text = payloads[0] if len(payloads) == 1 else ""
                if text.startswith("@"):
                    text = ghguard.input_text(text[1:], cwd, stdin)
                ghguard.check_contents(ghguard.body_branch(text), Block)
            elif ghguard.guarded(path):
                ghguard.check_path(path, Block)
    unknown = any(ghguard.UNKNOWN.search(a) for a in visible)
    if github_call(args) and (
        CONFIG.search(" ".join(visible))
        or (not checked_body and any(p.startswith("@") for p in payloads))
        or options
        or (
            unknown
            and (
                write
                or any(a.startswith("-") and ghguard.UNKNOWN.search(a) for a in visible)
            )
        )
    ):
        raise Block(
            "a GitHub API URL or body known only at run time cannot be checked",
            "parse.unparsable",
            step=STEP_FETCH,
        )


def unheaded(name: str, args: list[str]) -> list[str]:
    """curl's or wget's words without header and login values."""
    # curl -O uses the remote name. wget -O consumes a destination.
    output = r"^-[fsSLOkIv]*o" if name == "curl" else r"^-[qvd]*[OoT]"
    out: list[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif flag := re.match(output, a):
            skip = flag.end() == len(a)
        elif a in HEADER_FLAGS or a in ("--output", "--output-document"):
            skip = True
        elif not a.startswith(
            ("-H", "--header=", "--user=", "--output=", "--output-document=", "-o")
        ):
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
        fd = os.open(gh_config(), os.O_RDONLY | os.O_NONBLOCK)
        with open(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ParseError("gh config.yml is not a regular file")
            data = f.read((1 << 20) + 1)
            if len(data) > 1 << 20:
                raise ParseError("gh config.yml is too large to check for aliases")
            text = data.decode("utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError):
        raise ParseError("cannot read gh config.yml to check aliases") from None
    lines = text.splitlines()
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
    if re.fullmatch(r"\$(?:\w+|\{\w+\})/bin/python", name):
        from shellwords import DYN, MASK

        if getattr(name, "raw", "").count(DYN + MASK["$"]) == 1:
            return True
    if AT_PLACE.fullmatch(name):
        return not {"HOME", "PWD"} & set(variables) and not re.search(
            r"(?<!\$)(?<!\$\{)\b(HOME|PWD)\b", raw
        )
    # A single document path is data even when its name contains "merge".
    if name in ("$EDITOR", "${EDITOR}") and re.fullmatch(
        rf'"?{re.escape(name)}"?[ \t]+[\w./-]+\.(?:md|txt|rst)', raw.strip()
    ):
        return True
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
    if not named and x not in variables and var.group(3):
        return True
    if len(named) != 1 or not given:
        return False
    # In $X/bin/tool the last part shows and is checked as any name.
    return bool(var.group(3)) or not known & set(re.split(r"[/-]", given.group(1)))


def alias_merges(expansion: str) -> bool:
    """Does a gh alias expansion merge?"""
    names = [w.lower() for _, w in command_words(split(expansion))]
    if names == ["issue", "list"] or (
        len(names) == 2 and names[0] == "pr" and names[1] in PR_COMMANDS
    ):
        return False
    plain = re.sub(r"['\"\\]|\$\{?(\d+|[@*])\}?", "", unquote(expansion))
    return bool(re.search(r"(?i)\bmerges?\b", plain) or MUTATIONS.search(plain))


def check(  # noqa: N803
    name: str,
    argv: list[str],
    Block: type,
    wrappers: list[str],
    depth: int = 0,
    config_changed: bool = False,
    gh: bool = True,
    cwd: str = ".",
    values: dict | None = None,
) -> None:
    """Refuse a gh, curl or wget command that merges a pull request.
    `wrappers`: what the command runs under, such as xargs."""
    args = argv[1:]
    if name != "gh":
        if values:
            args = [fetch_word(a, values) for a in args]
        text = " ".join(args)
        decoded = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text)
        if (
            merges(text)
            or merges(decoded)
            or any(merges(ghguard.path_of(a)) for a in args if "/" in a)
        ):
            raise Block(REASON, "fetch.pr-merge", step=STEP)
        if name == "curl" and any(
            re.match(r"^(--config(?:=|$)|-[fsSLkvq]*K)", a) for a in args
        ):
            raise Block(
                "curl config files can supply a URL or body the guard cannot check",
                "parse.unparsable",
                step=STEP_FETCH,
            )
        check_fetch(name, args, Block, cwd, getattr(argv, "fed", ""))
        return
    words = command_words(args)
    names = [w.lower() for _, w in words]
    first = names[0] if names else ""
    # An api endpoint may hold {owner}; only the command words must be known.
    if first and first not in GH_COMMANDS - {"co"} and config_changed:
        raise Block(
            "an alternate gh configuration can change aliases",
            "parse.unparsable",
            step="omit GH_CONFIG_DIR and XDG_CONFIG_HOME and spell out the gh command.",
        )
    expansion = alias(words[0][1]) if words and not depth else ""
    known = (
        names[:1] if expansion or first in ("api", "co", "browse", "status") else names
    )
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
    if expansion:  # an alias set earlier: check what it runs
        rest = args[words[0][0] + 1 :]
        shell = expansion.startswith("!")
        if alias_merges(fill(expansion, rest) if shell else expansion):
            raise Block(REASON, "gh.pr-merge", step=STEP)
        if shell:
            if gh:
                check_shell_alias(fill(expansion, rest), Block, cwd)
        else:
            check(
                name,
                ["gh", *expand(expansion, rest)],
                Block,
                wrappers,
                1,
                gh=gh,
                cwd=cwd,
            )
        return
    if gh:
        check_attribution(args, words, cwd, Block)
    api = check_gh(argv, Block, wrappers, STEP, protect=gh, cwd=cwd)
    if api:
        path, write, queries = api
        pull_merge = PULL_MERGE.search(path)
        branch_merge = BRANCH_MERGE.search(path)
        if xargs and (pull_merge or branch_merge):
            raise Block(
                "xargs adds words to gh api",
                "parse.unparsable",
                step=ghguard.STEP_XARGS,
            )
        # gh sends fields other than query as variables, not GraphQL code.
        mutation = any(MUTATIONS.search(v) for v in queries)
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
        if any(runtime(a) >= 0 for a in args[words[1][0] + 1 :]) or re.search(
            r"\$[({]|`", expansion
        ):
            raise Block(
                "a gh alias with a run-time value cannot be checked for a merge",
                "parse.unparsable",
                step=STEP_ALIAS,
            )
        given = [a for a in args[words[1][0] + 1 :] if not a.startswith("-")]
        shell = {"-s", "--shell"} & set(args)
        if alias_merges(given[1] if len(given) == 2 else expansion):
            raise Block(REASON, "gh.pr-merge", step=STEP)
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

        if gh and len(given) > 1:
            if shell or given[1].startswith("!"):
                check_shell_alias(given[1], Block)
            else:
                check_gh(["gh", *split(given[1])], Block)


def check_shell_alias(  # noqa: N803
    text: str, Block: type, cwd: str | None = None
) -> None:
    for part in re.split(r"[;&|\n]", text.lstrip("!")):
        words = split(part)
        for i, w in enumerate(words):
            if os.path.basename(w) == "gh":
                if cwd is not None:  # invocation, not an alias definition
                    args = words[i + 1 :]
                    check_attribution(args, command_words(args), cwd, Block)
                check_gh(words[i:], Block)
                break


def check_attribution(  # noqa: N803
    args: list[str], words: list[tuple[int, str]], cwd: str, Block: type
) -> None:
    names = [word.lower() for _, word in words]
    if names in (["pr", "create"], ["pr", "edit"], ["issue", "create"]):
        import prattribution

        prattribution.check(args[words[1][0] + 1 :], cwd, Block)
