"""Workflows: what the files under .github/workflows say about CI time.

Three things are looked for: a job without a time limit, a pull request
workflow that does not cancel superseded runs, and a job that installs
dependencies after a setup action without a cache. The files are read, never
run, by a small reader of the plain YAML that workflows are written in. A file
in any other form (anchors, tabs, a job in braces) is counted as not read. A
reusable workflow gives no finding, and a job with a composite action of the
project or a runner of its own gives none about the cache.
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

# Setup actions that cache nothing unless told to, and the commands that
# install what a cache would keep. setup-go caches by itself. A `pip install`
# of a named tool is left out: it has no lock file to key a cache on.
FLAGS_ONLY = r"(?:\s+-[^\s;&|]*)*\s*(?:$|[\n;&|#])"
INSTALLS = {
    "actions/setup-node": r"\bnpm\s+ci\b|\b(?:npm|pnpm)\s+(?:install|i)"
    + FLAGS_ONLY
    + r"|\byarn\s+(?:install\b|--frozen-lockfile\b|--immutable\b)",
    "actions/setup-python": r"\bpip3?\s+install\b[^\n;&|]{0,200}?\s(?:-r|--requirement|"
    r"-e|--editable|[\"']?\.(?=[\s\[\"']|$))|\b(?:poetry\s+install|pipenv\s+(?:install|"
    r"sync)|uv\s+sync)\b",
    "actions/setup-dotnet": r"\bdotnet\s+(?:restore|build|test|publish)\b",
    "actions/setup-java": r"\b(?:mvnw?|gradlew?)\s+(?!-v|--version)\S",
    "ruby/setup-ruby": r"\bbundle\s+install\b",
}
INSTALLS = {action: re.compile(rx) for action, rx in INSTALLS.items()}
# Actions that keep a cache; setup-uv and setup-gradle do so without being told.
CACHING = re.compile(r"cache|setup-uv|setup-gradle|gradle-build-action")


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

    def deeper(self, indent):
        """The text of the lines that stand further in than this column."""
        out = []
        while self.peek()[0] > indent:
            out.append(self.lines[self.i][2])
            self.i += 1
        return "\n".join(out)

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
        more = self.deeper(indent)
        if BLOCK_TEXT.fullmatch(rest):
            return more
        if more:
            return f"{rest}\n{more}"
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


def names_cancel(owner):
    """`cancel-in-progress` is set, whatever it says: off is a choice too."""
    return "cancel-in-progress" in words(owner.get("concurrency"))


def uncached_setup(job, steps):
    """The line of a setup action whose installs nothing caches, or None."""
    if "self-hosted" in json.dumps([job.get("runs-on"), job.get("strategy")]):
        return None
    commands, setups = [], []
    for step in steps:
        uses = words(step.get("uses")).split("@")[0].lower()
        inputs = step.get("with")
        if inputs is not None and not isinstance(inputs, Table):
            return None
        named = " ".join([uses, *(inputs or ())]).lower()
        if uses.startswith(".") or CACHING.search(named):
            return None
        commands.append(words(step.get("run")))
        if uses in INSTALLS:
            setups.append((step.at["uses"], INSTALLS[uses]))
    text = "\n".join(commands)
    return next((line for line, rx in setups if rx.search(text)), None)


def read_workflow(text, npm_caches):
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
    cancels = names_cancel(top)
    for name, (job, steps) in own.items():
        if "timeout-minutes" not in job:
            found["no_timeout"].append(jobs.at[name])
        if names_cancel(job) or any("cancel" in words(s.get("uses")) for s in steps):
            cancels = True
        line = uncached_setup(job, steps)
        if line and not (npm_caches and "setup-node" in text.splitlines()[line - 1]):
            found["no_cache"].append(line)
    if own and not cancels and reruns_on_push(top.get("on")):
        found["no_cancel"].append(top.at["on"])
    return len(own), found


def scan_workflows(project):
    """The facts for the report, or None when the files cannot be listed."""
    files = [f for f in project.files() if WORKFLOW.fullmatch(f)]
    if project.files_unavailable:
        return None
    # setup-node caches by itself when package.json names npm as its manager.
    npm_caches = bool(
        re.search(
            r'"(?:packageManager|devEngines)"', project.read("package.json") or ""
        )
    )
    out = {"files": len(files), "unread": 0, "jobs": 0}
    places = {"no_timeout": [], "no_cancel": [], "no_cache": []}
    for rel in files:
        try:
            jobs, found = read_workflow(project.read(rel) or "", npm_caches)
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
