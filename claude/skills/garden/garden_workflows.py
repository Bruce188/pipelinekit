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


def dotnet_restores(run):
    """Check each command once, even on a line full of "dotnet"."""
    run = run.replace("`\n", " ").replace("^\n", " ")
    # Hide quoted separators and flags. An open quote ends at the next newline.
    run = re.sub(r"""'[^'\n]*'?|"(?:[^"\\\n]|\\.)*"?""", '""', run)
    if re.search(r"\bdotnet[ \t]+(?:tool[ \t]+)?restore\b", run):
        return True
    # --no-build also skips the implicit restore.
    return any(
        re.search(r"\bdotnet[ \t]+(?:build|test|publish|pack|run)\b", command)
        and not re.search(r"[ \t]--no-(?:restore|build)(?=\s|$)", command)
        for command in re.split(r"[\n;&|()]", run)
    )


# Flags with or without a value, and an install that names no package: only
# flags up to the end of the command. The limit keeps a long line quick to read.
FLAGS = (
    r"(?:\s+(?:(?:--(?:prefix|dir|cwd|filter|omit|registry|network-timeout)|-C|-F)"
    r"\s+[^\s;&|-][^\s;&|]*|-[^\s;&|]*)){0,20}"
)
FLAGS_ONLY = FLAGS + r"\s*(?:$|[\n;&|#])"
NODE = "actions/setup-node"
# Setup actions that cache nothing unless told to, with the input that turns the
# cache on and the commands that install what it would keep. A `pip install` of a
# named tool is left out: it has no lock file to key a cache on.
INSTALLS = {
    NODE: (
        "cache",
        rf"\bnpm{FLAGS}\s+ci\b|\b(?:npm|pnpm){FLAGS}\s+(?:install|i){FLAGS_ONLY}"
        rf"|\byarn{FLAGS}\s+install\b"
        # A bare `yarn` installs too, but only where a command starts:
        # `npm install -g yarn` does not.
        r"|(?:^|[\n;&|(])[ \t]*(?:\w+=[^\s;&|]*[ \t]+)*yarn"
        rf"(?![^\n;&|]*\s-(?:v|h|-version|-help)\b){FLAGS_ONLY}",
    ),
    "actions/setup-python": (
        "cache",
        r"\bpip3?\s+install\b[^\n;&|]{0,200}?\s(?:-r|--requirement|"
        r"-e|--editable|[\"']?\.(?=[\s\[\"']|$))|\b(?:poetry\s+install|"
        r"pipenv\s+(?:install|sync)|uv\s+sync)\b",
    ),
    "actions/setup-java": (
        "cache",
        r"\b(?:mvnw?|gradlew?)\s+(?!-v|--version)\S",
    ),
    "ruby/setup-ruby": ("bundler-cache", r"\bbundle\s+install\b"),
}
INSTALLS = {
    action: (name, re.compile(rx).search) for action, (name, rx) in INSTALLS.items()
}
INSTALLS["actions/setup-dotnet"] = ("cache", dotnet_restores)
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
HOSTED = re.compile(
    r"(?:ubuntu-(?:latest|slim|\d\d\.\d\d)|windows-(?:latest|\d{4}|11)"
    r"|macos-(?:latest|\d\d(?:\.\d\d)?))(?:-(?:arm|intel|large|xlarge|vs\d{4}))?"
)
MATRIX = re.compile(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}")
CANCEL = re.compile(r"""cancel-in-progress["']?\s*:\s*["']?(\$\{\{|\w*)""")


class Unclear(Exception):
    """The file is not in the plain form this reader knows."""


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
        for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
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
            m = KEY.fullmatch(body)
            key = m and m.group(1).strip("\"'")
            if not key or key in out:
                raise Unclear
            self.i += 1
            out.at[key] = n
            out[key] = self.value(m.group(2) or "", indent, depth)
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

    def value(self, rest, indent, depth, listed=False):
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
        more = self.deeper(indent, "\n" if rest[0] == "|" else " ")
        if BLOCK_TEXT.fullmatch(rest):
            return more
        if more:
            return f"{rest} {more}"
        if rest[0] in "\"'":
            m = QUOTED.fullmatch(rest)
            if not m:
                raise Unclear
            return m.group(1)[1:-1]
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


def reruns_on_push(triggers):
    """Whether a new commit on a pull request starts the workflow again."""
    if not PULL_REQUEST.search(words(triggers)):
        return False
    if not isinstance(triggers, Table):
        return "types" not in words(triggers)
    for name, event in triggers.items():
        if PULL_REQUEST.fullmatch(name):
            in_braces = event if "types" in words(event) else None
            types = event.get("types") if isinstance(event, Table) else in_braces
            if not types or "synchronize" in words(types):
                return True
    return False


def cancels(owner):
    """Whether a workflow or job cancels its older run, or may do so.

    Only `true` cancels; an expression cannot be judged and passes as well.
    """
    rule = owner.get("concurrency")
    if isinstance(rule, Table):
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


def uncached_setup(job, steps, node_caches):
    """The line of a setup action whose installs nothing caches, or None."""
    if not on_github_runner(job):
        return None
    setups, cached, installs, unknown = [], set(), [], False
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
            setups.append((step.at["uses"], uses))
        elif uses == PNPM:
            unknown = unknown or turned_on(inputs.get("cache", ""))
        elif uses and uses not in NO_CACHE:
            unknown = True
        # A line that ends in a backslash goes on in the next one.
        run = words(step.get("run")).replace("\\\n", " ")
        if run and not unknown:
            installs += [s for s in setups if INSTALLS[s[1]][1](run)]
    return next((line for line, uses in installs if uses not in cached), None)


def read_workflow(text, node_caches):
    """Jobs counted and the lines found in one workflow; Unclear when in doubt."""
    top = Reader(text).read()
    jobs = mapping(top.get("jobs"))
    own = {}
    for name, job in jobs.items():
        job = mapping(job)
        if "uses" not in job:  # a reusable workflow sets its own terms
            steps = job.get("steps") or []
            if not isinstance(steps, list):
                raise Unclear
            own[name] = (job, [mapping(s) for s in steps])
    found = {"no_timeout": [], "no_cancel": [], "no_cache": []}
    for name, (job, steps) in own.items():
        if "timeout-minutes" not in job:
            found["no_timeout"].append(jobs.at[name])
        line = uncached_setup(job, steps, node_caches)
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
        "Turn on the setup action's cache, keyed on the lock file",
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
