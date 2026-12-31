"""Workflows: what the files under .github/workflows say about CI time.

Three things are looked for: a job without a time limit, a pull request
workflow that does not cancel superseded runs, and a job that installs
dependencies after a setup action without a cache. The files are read, never
run, by a small reader of the plain YAML that workflows are written in. A file
in any other form (anchors, tabs, a job in braces) is counted as not read. Jobs
that call another workflow are skipped. A job gives no cache finding when its
runner is not known to be GitHub's, when it uses an action of the project
(`uses: ./...`), or when an action the scan does not know runs before the install.
"""

from __future__ import annotations

import json
import re

from garden_common import plural, shown

WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml")
MAX_LISTED = 5
MAX_DEPTH = 40

KEY = re.compile(
    r"""("[^"]*"|'[^']*'|[A-Za-z0-9_.$/-]+(?: [A-Za-z0-9_.$/-]+)*)\s*:(?:\s+(.*))?"""
)
BLOCK_TEXT = re.compile(r"[|>][-+0-9]{0,2}(?:\s+#.*)?")
QUOTED = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')\s*(?:#.*)?""")
PLAIN = re.compile(r"[A-Za-z0-9_./$]")  # the start of a text without quotes
PULL_REQUEST = re.compile(r"(?<![\w-])pull_request(?:_target)?(?![\w-])")


# An Actions string can contain "}}" and two adjoining quotes stand for one.
EXPRESSION = re.compile(r"(?:[^'}]|}(?!})|'[^']*')*}}")
DYNAMIC = "\0"
UNREADABLE = "\x01"
VARIABLE = re.compile(r"\$(?:\{[^}]*\}|[\w@:*#?!-]+)|%[\w:]+%|!\w+!")
IO_NUMBER = re.compile(r"[0-9]+(?=[<>])")
REDIRECT = re.compile(r"&>>?|>[>&|]?|<[&>]?")
HEREDOC = re.compile(r"""<<-?[ \t]*(['"]?)([\w.-]+)\1(?=\s|[;&|)]|$)""")


def mask_expressions(run):
    """Replace each expression before interpreting any shell syntax."""
    parts = []
    start = 0
    while (at := run.find("${{", start)) >= 0:
        parts.append(run[start:at])
        end = EXPRESSION.match(run, at + 3)
        if not end:
            parts.append(UNREADABLE)
            return "".join(parts)
        parts.append(DYNAMIC)
        start = end.end()
    parts.append(run[start:])
    return "".join(parts)


def readable_target(operator, target):
    if not target or DYNAMIC in target:
        return False
    if operator in (">&", "<&"):
        return bool(re.fullmatch(r"[0-9]+|-", target))
    return True


def commands(run):
    """Yield the words of each readable command. Never expand or run anything."""
    run = mask_expressions(run) + "\n"
    command, word, documents = [], [], []
    redirect = ""
    quote = ""
    outer_quotes = []
    uncertain = False
    i = 0
    while i < len(run):
        char = run[i]
        if char == UNREADABLE:
            return
        if quote and char == quote:
            quote = ""
        elif quote == "'":
            word.append(char)
        elif char in "\\`^" and run.startswith("\n", i + 1):
            i += 1
        elif char == "\\" and i + 1 < len(run):
            i += 1
            word.append(run[i])
        elif char == "`":
            end = run.find("`", i + 1)
            if end < 0:
                return
            uncertain = True
            i = end
        elif (
            run.startswith("$(", i)
            or (not quote and run.startswith(("<(", ">("), i))
            or (outer_quotes and not quote and char == "(")
        ):
            # A substitution invalidates its command. Balance its own quotes
            # and groups so a later command can still be checked.
            outer_quotes.append(quote)
            quote = ""
            uncertain = True
            word = []
            if char != "(":
                i += 1
        elif char in "$%!" and (variable := VARIABLE.match(run, i)):
            word.append(DYNAMIC)
            i = variable.end()
            continue
        elif run.startswith("${", i):
            # VARIABLE found no closing brace. Retrying at each nested
            # opener would scan the same unreadable suffix repeatedly.
            return
        elif quote:
            word.append(char)
        elif char in "'\"":
            quote = char
            word.append("")  # even empty quotes start a word
        elif char == "#" and not word:
            i = run.index("\n", i)
            continue
        elif run.startswith("<<<", i):
            # A here-string has no document body to skip after this command.
            uncertain = True
            i += 2
        elif run.startswith("<<", i):
            marker = HEREDOC.match(run, i)
            if not marker or outer_quotes:
                return
            documents.append(marker.group(2))
            uncertain = True
            i = marker.end()
            continue
        elif outer_quotes:
            if char == ")":
                quote = outer_quotes.pop()
            word = [] if char in " \t\n;&|" else [char]
        elif not word and not redirect and (fd := IO_NUMBER.match(run, i)):
            # Only unquoted digits touching < or > name a file descriptor.
            i = fd.end()
            continue
        elif char in " \t\n;&|()<>":
            if word:
                arg = "".join(word)
                if redirect:
                    # Read the target with the usual quoting rules, but keep
                    # it out of the arguments even when it looks like a flag.
                    if not readable_target(redirect, arg):
                        uncertain = True
                    redirect = ""
                else:
                    command.append(arg)
                word = []
            if operator := REDIRECT.match(run, i):
                if redirect:  # the previous operator had no target
                    uncertain = True
                redirect = operator.group()
                i = operator.end()
                continue
            if char not in " \t":
                if command and not uncertain and not redirect:
                    yield command
                command = []
                redirect = ""
                uncertain = False
                if run.startswith("&&", i):
                    i += 1
            if char == "\n" and documents:
                for marker in documents:
                    end = run.find("\n" + marker + "\n", i)
                    if end < 0:
                        return
                    i = end + len(marker) + 1
                documents.clear()
        else:
            word.append(char)
        i += 1


ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
HELP = {"--help", "-h", "--version"}
PREFIXES = {"then", "do", "if", "elif", "else", "while", "until", "!", "{"}
WRAPPERS = {
    "sudo": {"-u", "-g", "--user", "--group"},
    "nice": {"-n", "--adjustment"},
    "time": {"-f", "-o"},
    "env": {"-u", "--unset", "-C", "--chdir"},
    "exec": {"-a"},
}


def executable(command):
    """Step over assignments, shell keywords and common command wrappers."""
    i = 0
    while i < len(command):
        name = command[i]
        if name in PREFIXES or ASSIGNMENT.match(name):
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(command) and command[i].startswith("-"):
                flag = command[i]
                i += 1
                if flag == "--":
                    break
                if flag in HELP or DYNAMIC in flag:
                    return []
                if flag in WRAPPERS[name]:
                    i += 1
        else:
            return command[i:]
    return []


NODE_VALUES = {
    "--prefix",
    "--dir",
    "--cwd",
    "--filter",
    "--omit",
    "--registry",
    "--network-timeout",
    "-C",
    "-F",
}
NPM_VALUES = {"--loglevel", "--workspace"}
PIP_VALUES = {"-r", "--requirement", "-e", "--editable"}
VALUE_OPTIONS = {
    "dotnet": {
        "-c",
        "--configuration",
        "--filter",
        "--logger",
        "--project",
        "-f",
        "--framework",
        "-r",
        "--runtime",
        "-o",
        "--output",
    },
    "npm": NODE_VALUES | NPM_VALUES,
    "pnpm": NODE_VALUES,
    "yarn": NODE_VALUES,
    "pip": PIP_VALUES,
    "pip3": PIP_VALUES,
}


def before_separator(argv):
    return argv[: argv.index("--")] if "--" in argv else argv


def known_flags(argv):
    """An expansion in a known value slot (e.g. -c CONFIG) is not a flag."""
    values = VALUE_OPTIONS.get(argv[0], ())
    value = False
    for word in argv:
        if word == "--":
            return True
        # A second expansion can append flags after the property value.
        property_value = (
            argv[0] == "dotnet"
            and re.match(r"/p:\w+=", word)
            and word.count(DYNAMIC) == 1
        )
        option = (
            word.partition("=")[0] if word.startswith("-") or property_value else word
        )
        if (
            word in HELP
            or word in {"--dry-run", "--dry-run=true"}
            or (DYNAMIC in option and not value)
        ):
            return False
        value = word in values and not value
    return True


PYTHON = re.compile(r"py|python(?:3(?:\.\d+)?)?")
EXECUTABLES = {"npm.cmd": "npm", "dotnet.exe": "dotnet"}


def npm_skips_install(argv):
    return any(
        arg == "--versions" or arg.startswith("--dry-run=") and arg != "--dry-run=false"
        for arg in before_separator(argv)
    )


def install_commands(run):
    for command in commands(run):
        argv = executable(command)
        if not argv:
            continue
        if (
            argv[0] == "npm.cmd"
            or (
                argv[0] == "npm"
                and ("clean-install" in argv or NPM_VALUES.intersection(argv))
            )
        ) and npm_skips_install(argv):
            continue
        if (
            argv[0] == "dotnet.exe"
            or (
                argv[0] == "dotnet"
                and any(a.startswith("/p:") and DYNAMIC in a for a in argv)
            )
        ) and "-?" in before_separator(argv):
            continue
        argv[0] = EXECUTABLES.get(argv[0], argv[0])
        versioned_python = False
        if PYTHON.fullmatch(argv[0]) and argv[1:3] == ["-m", "pip"]:
            versioned_python = argv[0].startswith("python3.")
            argv = argv[2:]
        if versioned_python or (
            argv[0] in {"pip", "pip3"} and argv[1:2] == ["--quiet"]
        ):
            args = before_separator(argv)
            if args[-1] in PIP_VALUES or {"--requirement=", "--editable="}.intersection(
                args
            ):
                continue
        if known_flags(argv):
            yield argv


def dotnet_restores(argv):
    if argv[0] != "dotnet" or len(argv) < 2:
        return False
    args = before_separator(argv)[1:]
    if not args or "--no-build" in args or "--no-restore" in args:
        return False
    if args[0] == "test" and any(a.lower().endswith(".dll") for a in args):
        return False
    if args[0] == "msbuild":
        if any(re.fullmatch(r"[-/](?:help|h|\?|version)", a, re.I) for a in args[1:]):
            return False
        return any(arg.lower() == "-t:restore" for arg in args[1:])
    if args[0] in {"watch", "format"}:
        return len(argv) == 2
    return args[0] in {"restore", "build", "test", "publish", "pack", "run"} or (
        args[:2] == ["tool", "restore"]
    )


def node_installs(argv):
    tool = argv[0]
    if tool not in {"npm", "pnpm", "yarn"}:
        return False
    # npm/pnpm install with a named package has no lock file to cache.
    args = []
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            args.extend(argv[i + 1 :])
            break
        if arg == "-v":
            return False
        if arg in VALUE_OPTIONS[tool]:
            i += 1
            if i == len(argv):
                return False
        elif not arg.startswith("-"):
            args.append(arg)
        i += 1
    if tool == "yarn":
        return not args or args[0] == "install"
    if tool == "npm" and args[:1] in (["ci"], ["clean-install"]):
        return True
    return args in (["install"], ["i"])


def python_installs(argv):
    if argv[0] in {"pip", "pip3"}:
        args = before_separator(argv)[1:]
        if args[:1] == ["--quiet"]:
            args = args[1:]
        if args[:1] != ["install"]:
            return False
        return any(
            arg == "."
            or arg.startswith((".[", "-r", "-e", "--requirement=", "--editable="))
            or arg in PIP_VALUES
            for arg in args[1:]
        )
    return argv[:2] in (
        ["poetry", "install"],
        ["pipenv", "install"],
        ["pipenv", "sync"],
        ["uv", "sync"],
    )


def java_installs(argv):
    tool = argv[0].removeprefix("./")
    if tool == "gradlew.bat" and {"--status", "-m", "-?"}.intersection(argv):
        return False
    return (
        tool in {"mvn", "mvnw", "gradle", "gradlew", "gradlew.bat"}
        and len(argv) > 1
        and not {"-v", "-version", "--stop"}.intersection(argv)
    )


NODE = "actions/setup-node"
INSTALLS = {
    NODE: ("cache", node_installs),
    "actions/setup-python": ("cache", python_installs),
    "actions/setup-java": ("cache", java_installs),
    "actions/setup-dotnet": ("cache", dotnet_restores),
    "ruby/setup-ruby": (
        "bundler-cache",
        lambda argv: argv == ["bundle"] or argv[:2] == ["bundle", "install"],
    ),
}
# Actions that keep a cache; setup-uv and setup-gradle do so without being told.
CACHING = re.compile(r"cache|setup-uv|setup-gradle|gradle-build-action")
PNPM = "pnpm/action-setup"  # keeps the pnpm store when its `cache` is on
# Actions that cache none of the installs above: setup-go keeps Go modules only,
# the Docker ones image layers. Any other action may cache inside.
NO_CACHE = {
    "actions/checkout",
    "actions/download-artifact",
    "actions/setup-go",
    "actions/upload-artifact",
    "docker/build-push-action",
    "docker/login-action",
    "docker/metadata-action",
    "docker/setup-buildx-action",
    "docker/setup-qemu-action",
}
# The runner names GitHub hosts; any other name may be a runner that keeps files.
# Match the published actions/runner-images labels, not arbitrary versions.
HOSTED = re.compile(
    r"ubuntu-(?:latest|slim|(?:22|24|26)\.04(?:-arm)?)"
    r"|windows-(?:latest|2022|2025(?:-vs2026)?|11(?:-vs2026)?-arm)"
    r"|macos-(?:latest(?:-x?large)?|(?:15|26)(?:-intel|-x?large)?)"
)
MATRIX = re.compile(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}")
CANCEL = re.compile(r"""cancel-in-progress["']?\s*:\s*["']?(\$\{\{|\w*)""")


class Unclear(Exception):
    """The file is not in the plain form this reader knows."""


YAML_ESCAPE = re.compile(r"\\(x[\da-fA-F]{2}|u[\da-fA-F]{4}|U[\da-fA-F]{8}|.)")
YAML_CHAR = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    "\t": "\t",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}


def unquote_run(text):
    """Resolve YAML escapes before looking for shell quotes or separators."""
    if text.startswith("'"):
        return text[1:-1].replace("''", "'")

    def decode(match):
        escape = match[1]
        if len(escape) > 1:
            return chr(int(escape[1:], 16))
        return YAML_CHAR[escape]

    try:
        return YAML_ESCAPE.sub(decode, text[1:-1])
    except (KeyError, ValueError, OverflowError):
        return None


class Table(dict):
    """A mapping that knows the line of each key."""

    def __init__(self):
        super().__init__()
        self.at = {}


class Reader:
    """Block mappings, block lists and scalars; anything else is Unclear.

    A list or mapping written in braces stays the text it is.
    """

    def __init__(self, text):
        self.lines = []
        self.raw = text.lstrip("\ufeff").splitlines()
        for n, raw in enumerate(self.raw, 1):
            body = raw.lstrip(" ")
            if body.strip() and not body.startswith("#"):
                self.lines.append((n, len(raw) - len(body), body.rstrip()))
        if self.lines and self.lines[0][2] == "---":
            del self.lines[0]
        self.i = 0

    def read(self):
        top = self.block(0, 0) if self.lines else None
        if self.i < len(self.lines) or not isinstance(top, Table):
            raise Unclear
        return top

    def peek(self):
        """(indent, whether a list item starts here) of the next line."""
        if self.i >= len(self.lines):
            return -1, False
        _, indent, body = self.lines[self.i]
        return indent, body == "-" or body.startswith("- ")

    def block(self, indent, depth):
        if depth > MAX_DEPTH:
            raise Unclear
        at, item = self.peek()
        if at != indent:
            raise Unclear
        return self.items(indent, depth) if item else self.table(indent, depth)

    def items(self, indent, depth):
        out = []
        while self.peek() == (indent, True):
            n, _, body = self.lines[self.i]
            if "\t" in body:
                raise Unclear
            rest = body[1:].lstrip(" ")
            if KEY.fullmatch(rest):
                # `- key: value`: a mapping whose first key stands after the dash.
                column = indent + len(body) - len(rest)
                self.lines[self.i] = (n, column, rest)
                out.append(self.block(column, depth + 1))
            else:
                self.i += 1
                out.append(self.value(rest, indent, depth, listed=True))
        if self.peek()[0] > indent:
            raise Unclear
        return out

    def table(self, indent, depth):
        out = Table()
        while self.peek() == (indent, False):
            n, _, body = self.lines[self.i]
            if "\t" in body:
                raise Unclear
            m = KEY.fullmatch(body)
            key = m and m.group(1).strip("\"'")
            if not key or key in out:
                raise Unclear
            self.i += 1
            out.at[key] = n
            out[key] = self.value(m.group(2) or "", indent, depth, run=key == "run")
        if self.peek()[0] > indent:
            raise Unclear
        return out

    def deeper(self, indent, glue=" "):
        """The text of the lines that stand further in than this column.

        YAML joins them with spaces, except in a block after `|`.
        """
        out = []
        while self.peek()[0] > indent:
            out.append(self.lines[self.i][2])
            self.i += 1
        return glue.join(out)

    def block_text(self, header, indent):
        """Keep shell comments, blank lines and indentation within a scalar."""
        start = self.lines[self.i - 1][0]
        digit = re.search("[1-9]", header.split("#")[0])
        margin = indent + int(digit[0]) if digit else None
        parts = []
        previous = None
        for n in range(start, len(self.raw)):
            raw = self.raw[n]
            if not raw.strip(" "):
                continue
            column = len(raw) - len(raw.lstrip(" "))
            if column <= indent:
                break
            if margin is None:
                margin = column
            if column < margin:
                if raw.lstrip(" ").startswith("#"):
                    break
                raise Unclear
            line = raw[margin:]
            if previous is not None:
                gap = n - previous
                if header[0] == ">" and not (
                    parts[-1].startswith((" ", "\t")) or line.startswith((" ", "\t"))
                ):
                    parts.append(" " if gap == 1 else "\n" * (gap - 1))
                else:
                    parts.append("\n" * gap)
            parts.append(line)
            previous = n
            if self.i < len(self.lines) and self.lines[self.i][0] == n + 1:
                self.i += 1
        return "".join(parts)

    def value(self, rest, indent, depth, listed=False, run=False):
        if not rest or rest.startswith("#"):
            at, item = self.peek()
            if at > indent:
                text = self.lines[self.i][2]
                if item or KEY.fullmatch(text) or not PLAIN.match(text):
                    return self.block(at, depth + 1)
                return self.deeper(indent)
            if item and at == indent and not listed:
                return self.items(indent, depth + 1)
            return None
        if rest[0] in "&*!%@`" or rest.startswith(("- ", "\t")):
            raise Unclear
        if rest[0] in "[{" and re.search(r"(?:[\s\[{:,])[&*][\w-]+", rest):
            raise Unclear
        if BLOCK_TEXT.fullmatch(rest):
            return self.block_text(rest, indent)
        more = self.deeper(indent)
        if more and run and rest[0] in "\"'":
            rest = f"{rest} {more}"
        elif more:
            return f"{rest} {more}"
        if rest[0] in "\"'":
            m = QUOTED.fullmatch(rest)
            if not m:
                raise Unclear
            return unquote_run(m.group(1)) if run else m.group(1)[1:-1]
        return re.split(r"\s#", rest, maxsplit=1)[0].rstrip()


def mapping(value):
    """A mapping, an empty one for a key without a value; text is Unclear."""
    if value is None:
        return Table()
    if not isinstance(value, Table):
        raise Unclear
    return value


def words(value):
    """A scalar, a list or a mapping's keys as one text to search in."""
    if isinstance(value, (list, Table)):
        return " ".join(v for v in value if isinstance(v, str))
    return value or ""


def event_mapping(value):
    """Split a simple inline event mapping only at its own commas."""
    if not isinstance(value, str) or not value.startswith("{"):
        return value
    if not value.endswith("}"):
        raise Unclear
    out = Table()
    start, depth, quote = 1, 0, ""
    for i, char in enumerate(value[1:-1] + ",", 1):
        if quote:
            if char == quote:
                quote = ""
            elif char == "\\" and quote == '"':
                raise Unclear
        elif char in "'\"":
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif char == "," and not depth:
            entry = value[start:i].strip()
            start = i + 1
            if entry:
                match = KEY.fullmatch(entry)
                if not match:
                    raise Unclear
                out[match[1].strip("\"'")] = match[2]
    if depth or quote:
        raise Unclear
    return out


def reruns_on_push(triggers):
    """Whether a new commit on a pull request starts the workflow again."""
    triggers = event_mapping(triggers)
    if not isinstance(triggers, Table):
        return any(
            isinstance(t, str) and PULL_REQUEST.fullmatch(t) for t in listed(triggers)
        )
    for name, event in triggers.items():
        if PULL_REQUEST.fullmatch(name):
            types = mapping(event_mapping(event)).get("types")
            if not types or "synchronize" in listed(types):
                return True
    return False


def cancels(owner):
    """Whether a workflow or job cancels its older run, or may do so.

    Only `true` cancels; an expression cannot be judged and passes as well.
    """
    rule = owner.get("concurrency")
    if isinstance(rule, Table):
        # No two workflow runs can share this group, even with cancellation on.
        if re.fullmatch(r"\$\{\{\s*github\.run_id\s*\}\}", words(rule.get("group"))):
            return False
        value = words(rule.get("cancel-in-progress"))
    else:
        named = CANCEL.search(words(rule))
        value = named.group(1) if named else ""
    return value.lower() == "true" or "${{" in value


def keeps_superseded(top, own):
    """Whether some job surely goes on after a newer commit."""
    if cancels(top):
        return False
    if any("cancel" in words(s.get("uses")) for _, steps in own for s in steps):
        return False  # an action that cancels the older runs
    left = [job for job, _ in own if not cancels(job)]
    if len(left) < len(own):
        # Beside jobs that cancel, one with a condition may be for pushes only.
        left = [job for job in left if "if" not in job]
    return bool(left)


def listed(value):
    """The entries of a list, also of one in brackets; a scalar is one entry."""
    if isinstance(value, str) and value.startswith("[") and value.endswith("]"):
        return [v.strip(" \"'") for v in value[1:-1].split(",")]
    return value if isinstance(value, list) else [value]


def matrix_values(job, name):
    """The values a matrix gives this name; None among them for an unknown one."""
    strategy = job.get("strategy")
    matrix = strategy.get("matrix") if isinstance(strategy, Table) else None
    if not isinstance(matrix, Table):
        return [None]
    out = listed(matrix[name]) if name in matrix else []
    extra = matrix.get("include") or []
    if not isinstance(extra, list) or not all(isinstance(e, Table) for e in extra):
        return [None]
    return (out + [e[name] for e in extra if name in e]) or [None]


def on_github_runner(job):
    """Whether every runner label is known to be one that GitHub hosts."""
    labels = []
    for label in listed(job.get("runs-on")):
        m = MATRIX.search(label) if isinstance(label, str) else None
        if not m:
            labels.append(label)
            continue
        for value in matrix_values(job, m.group(1)):
            known = isinstance(value, str)
            labels.append(known and label[: m.start()] + value + label[m.end() :])
    return all(isinstance(x, str) and HOSTED.fullmatch(x.lower()) for x in labels)


def turned_on(value):
    """Whether an input is set to something; an expression may be, so it is."""
    return value.lower() not in ("", "false", "null", "~")


def self_caching_node(package_json):
    """Whether setup-node caches by itself for this package.json: (v5, v6 and up).

    From the action's source (`getNameFromPackageManagerField` in src/main.ts):
    v4 never does, v5 does for npm, yarn and pnpm in `packageManager`, and from v6
    on it does for npm only, in `packageManager` or `devEngines.packageManager`.
    """
    try:
        package = json.loads(package_json or "")
    except (ValueError, RecursionError):
        return False, False
    if not isinstance(package, dict):
        return False, False
    engines = package.get("devEngines")
    engines = engines.get("packageManager") if isinstance(engines, dict) else None
    engines = engines if isinstance(engines, list) else [engines]
    named = [e.get("name") for e in engines if isinstance(e, dict)]
    top = package.get("packageManager")
    return (
        isinstance(top, str) and bool(re.match(r"\^?(?:npm|yarn|pnpm)@", top)),
        any(
            isinstance(n, str) and re.fullmatch(r"\^?npm(?:@.*)?", n)
            for n in [*named, top]
        ),
    )


def caches_by_itself(ref, inputs, node_caches):
    """Whether this version of setup-node caches, or may cache, without `cache`."""
    if inputs.get("package-manager-cache", "").lower() == "false":
        return False
    version = re.fullmatch(r"v(\d{1,4})(?:\.\d+)*", ref)
    if not version:  # a commit id or a branch: it may be any version
        return any(node_caches)
    major = int(version.group(1))
    return major >= 5 and node_caches[major > 5]


def default_shell(owner, inherited):
    defaults = owner.get("defaults", {})
    run = defaults.get("run", {}) if isinstance(defaults, dict) else None
    return run.get("shell", inherited) if isinstance(run, dict) else None


def uncached_setup(job, steps, node_caches, workflow_shell):
    """The line of a setup action whose installs nothing caches, or None."""
    if not on_github_runner(job):
        return None
    job_shell = default_shell(job, workflow_shell)
    setups, cached, installs, unknown = {}, set(), {}, False
    for step in steps:
        uses, _, ref = words(step.get("uses")).partition("@")
        uses = uses.lower()
        inputs = step.get("with")
        if inputs is not None and not isinstance(inputs, Table):
            return None
        if uses.startswith(".") or CACHING.search(uses):
            return None
        inputs = {k.lower(): words(v) for k, v in (inputs or {}).items()}
        if uses in INSTALLS:
            if turned_on(inputs.get(INSTALLS[uses][0], "")) or (
                uses == NODE and caches_by_itself(ref, inputs, node_caches)
            ):
                cached.add(uses)
            setups.setdefault(uses, step.at["uses"])
        elif uses == PNPM:
            unknown = unknown or turned_on(inputs.get("cache", ""))
        elif uses and uses not in NO_CACHE:
            unknown = True
        run = step.get("run")
        if setups and not unknown and isinstance(run, str):
            shell = words(step.get("shell", job_shell)).lower().split()
            if not shell or shell[0] not in (
                "bash",
                "sh",
                "pwsh",
                "powershell",
                "cmd",
                "default",
            ):
                continue
            if shell[0] in ("pwsh", "powershell", "default") and "<#" in run:
                continue
            for argv in install_commands(run):
                for action, line in setups.items():
                    if action not in installs and INSTALLS[action][1](argv):
                        installs[action] = line
    return next((line for uses, line in installs.items() if uses not in cached), None)


def read_workflow(text, node_caches):
    """Jobs counted and the lines found in one workflow; Unclear when in doubt."""
    top = Reader(text).read()
    jobs = mapping(top.get("jobs"))
    if not jobs:
        raise Unclear
    own = {}
    for name, job in jobs.items():
        job = mapping(job)
        if not job:
            raise Unclear
        if "uses" not in job:  # a reusable workflow sets its own terms
            steps = job.get("steps") or []
            if not isinstance(steps, list):
                raise Unclear
            own[name] = (job, [mapping(s) for s in steps])
    found = {"no_timeout": [], "no_cancel": [], "no_cache": []}
    for name, (job, steps) in own.items():
        if "timeout-minutes" not in job:
            found["no_timeout"].append(jobs.at[name])
        line = uncached_setup(job, steps, node_caches, default_shell(top, "default"))
        if line:
            found["no_cache"].append(line)
    if reruns_on_push(top.get("on")) and keeps_superseded(top, own.values()):
        found["no_cancel"].append(top.at["on"])
    return len(own), found


def scan_workflows(project):
    """The facts for the report, or None when the files cannot be listed."""
    files = [f for f in project.files() if WORKFLOW.fullmatch(f)]
    if project.files_unavailable:
        return None
    node_caches = self_caching_node(project.read("package.json"))
    out = {"files": len(files), "unread": 0, "jobs": 0}
    places = {"no_timeout": [], "no_cancel": [], "no_cache": []}
    for rel in files:
        try:
            jobs, found = read_workflow(project.read(rel) or "", node_caches)
        except Unclear:
            out["unread"] += 1
            continue
        out["jobs"] += jobs
        for kind, lines in found.items():
            places[kind] += [{"file": shown(rel), "line": n} for n in lines]
    for kind, at in places.items():
        out[f"{kind}_total"] = len(at)
        out[kind] = [p for p in at if p["file"]][:MAX_LISTED]
    return out


# ----- the report ----------------------------------------------------------


def where(facts, kind):
    listed = [f"{p['file']}:{p['line']}" for p in facts[kind]]
    more = facts[f"{kind}_total"] - len(listed)
    if more and listed:
        listed.append(f"{more} more")
    return ": " + ", ".join(listed) if listed else ""


def render_workflows(facts):
    if not facts["files"]:
        return ["- CI workflows: none in .github/workflows"]
    unread = (
        f", {facts['unread']} not read (a form the scan does not know)"
        if facts["unread"]
        else ""
    )
    return [
        f"- CI workflows: {plural(facts['files'], 'file')}, "
        f"{plural(facts['jobs'], 'job')}{unread}; "
        f"{facts['no_timeout_total']} without a time limit, "
        f"{facts['no_cache_total']} installing without a cache, "
        f"{plural(facts['no_cancel_total'], 'pull request workflow')} "
        "not cancelling superseded runs"
    ]


FINDINGS = (
    (
        "no_timeout",
        "friction.ci-no-timeout",
        "CI jobs without a time limit",
        "job",
        "Set timeout-minutes on each job, about twice its usual time, so a "
        "hung job stops early instead of at GitHub's limit of 6 hours",
        48,
    ),
    (
        "no_cache",
        "friction.ci-no-cache",
        "CI installs dependencies without a cache",
        "job",
        "Use the setup action's cache if it supports the package manager, "
        "or use actions/cache with a key based on the lock file",
        46,
    ),
    (
        "no_cancel",
        "friction.ci-no-cancel",
        "CI keeps running for superseded pull request commits",
        "workflow",
        "Add a concurrency group per pull request with cancel-in-progress for "
        "pull requests only, so runs on the default branch still finish",
        44,
    ),
)


def workflow_findings(facts):
    return [
        {
            "key": key,
            "area": "Friction",
            "title": title,
            "evidence": plural(facts[f"{kind}_total"], unit) + where(facts, kind),
            "change": change,
            "size": "S",
            "weight": weight,
        }
        for kind, key, title, unit, change, weight in FINDINGS
        if facts and facts[f"{kind}_total"]
    ]
