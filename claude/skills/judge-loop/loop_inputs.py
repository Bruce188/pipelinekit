"""The hunks the judges read, built at every brief from the work of the round:
generated files left out and, past a cap, the test files' hunks only for the
judges of the tests; and the check of the branch heads they were built for."""

# ruff: noqa: F403, F405
from __future__ import annotations

import ast
import difflib
import os
import re

from loop_hunks import unmoved
from loop_modes import *

# docs-writer renders documentation/ from docs-source/: a judge reads the source,
# not the pages. Left out only in a repository that has docs-source/.
DOCS_SOURCE = "docs-source"
RENDERED = ("documentation/**/*.html", "documentation/search.json")
# Written by a package manager, not by hand: kept in the hunks (a dependency
# change is the security judge's to read), but not counted as growth.
LOCKFILES = frozenset(
    (
        "Cargo.lock",
        "Gemfile.lock",
        "Pipfile.lock",
        "Podfile.lock",
        "bun.lockb",
        "composer.lock",
        "flake.lock",
        "go.sum",
        "gradle.lockfile",
        "mix.lock",
        "npm-shrinkwrap.json",
        "package-lock.json",
        "packages.lock.json",
        "pdm.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pubspec.lock",
        "uv.lock",
        "yarn.lock",
    )
)
GENERATED_ATTRS = frozenset(
    (("linguist-generated", "set"), ("linguist-generated", "true"), ("diff", "unset"))
)
ATTR_BATCH = 200
# Outside the final round each judge's hunks stay under this; past it the test
# files' hunks go only to the judges of the tests.
HUNKS_CAP = 240 * KB
CUT_ROOM = 4 * KB
# The file of each kind past the cap: "code" for the judges whose role does not
# cover tests, "tests" (test files first) for the judge of the tests alone,
# "mixed" (test files after the rest) for the other judges of tests.
KIND_SUFFIX = {"code": "", "tests": "-tests", "mixed": "-with-tests"}
TESTS_HUNKS = "hunks-tests.patch"
WITH_TESTS_HUNKS = "hunks-with-tests.patch"
TEST_FOLDERS = frozenset(("test", "tests", "__tests__", "spec", "specs"))
CODE_EXT = (
    r"(?:c|cc|cjs|cpp|cs|dart|ex|exs|go|h|java|js|jsx|kt|lua|mjs|php|py|rb|rs|"
    r"scala|sh|swift|ts|tsx|vue)"
)
TEST_NAME = re.compile(
    r"(?:test_.+|tests?|.+_tests?|conftest|.+[a-z0-9]Tests?)\.[A-Za-z0-9]+"
    rf"|.+[._](?:test|spec)\.{CODE_EXT}"
)
FILE_START = re.compile(rb"^diff --git ", re.M)
NAMES_SHOWN = 20
HUNKS_HEAD = (
    "# Moved lines are left out: {kept} of {total} changed lines kept. {status}"
    "The full diff: {full}"
)
GENERATED_LINE = "# Generated files left out (rendered from {source}/): {names}"
MARKED_LINE = "# Files marked generated left out: {names}"
TESTS_APART = "# Test files left out: the hunks are over {cap}; {where}"
TESTS_WHERE = (
    "the judge of the tests reads them in {tests}, the other judges whose role "
    "covers tests in {mixed}"
)
DELTA_WHERE = "your role does not cover them"
TESTS_FIRST = "# The test files' hunks first, then the rest of the change"
CODE_FIRST = "# The rest of the change first, then the test files' hunks"
HUNKS_CUT = (
    "----- cut here at {cap}: the hunks of {names} are not all here. Read them "
    'in {full}, or answer "read": "part" and name them in "unread" -----\n'
)
MOVED_LINE = "moved since round {n} was briefed: {branch} {old} -> {new}"


def is_test(path):
    """True for a test file: under a test folder, or named as a test."""
    parts = path.split("/")
    if any(part.lower() in TEST_FOLDERS for part in parts[:-1]):
        return True
    return bool(TEST_NAME.fullmatch(parts[-1]))


def python_tests(ctx, blob, path):
    """Qualified names, source including decorators, and skip markers."""
    data = ctx.git.capped("cat-file", "blob", blob, limit=MAX_DIFF)
    if len(data) > MAX_DIFF:
        raise ValueError(f"file too large (over {size_text(MAX_DIFF)})")
    source = data.decode("utf-8-sig")
    tree = ast.parse(source)
    lines = source.split("\n")
    found = {}

    def has_skip(node):
        for part in ast.walk(node):
            if isinstance(part, (ast.Name, ast.Attribute)):
                name = part.id if isinstance(part, ast.Name) else part.attr
                if name in {
                    "skip",
                    "skipif",
                    "skipIf",
                    "skipUnless",
                    "skipTest",
                    "SkipTest",
                }:
                    return True
        return False

    def collect(nodes, prefix, marks):
        marks = marks + [
            stmt
            for stmt in nodes
            if (
                isinstance(stmt, ast.Assign)
                and any(
                    isinstance(t, ast.Name) and t.id == "pytestmark"
                    for t in stmt.targets
                )
            )
            or (
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id == "pytestmark"
            )
            or (isinstance(stmt, (ast.Expr, ast.Raise)) and has_skip(stmt))
        ]
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                collect(
                    node.body, prefix + node.name + "::", marks + node.decorator_list
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("test"):
                    continue
                key = prefix + node.name
                if key in found:
                    raise ValueError(f"duplicate test name {node.name}")
                skipped = has_skip(node) or any(map(has_skip, marks))
                start = (node.decorator_list or [node])[0].lineno
                body = "\n".join(lines[start - 1 : node.end_lineno])
                found[key] = (body, tuple(map(ast.dump, marks)), skipped)

    collect(tree.body, path + "::", [])
    return found


def changed_tests(ctx, base, head):
    """Compare complete blobs before generated files or moved lines are removed."""
    raw = ctx.git.run(
        "diff", "--raw", "--no-abbrev", "-z", *MEASURE_FLAGS, base, head, "--"
    ).stdout
    fields = iter(os.fsdecode(raw).split("\0")[:-1])
    files = []
    for record in fields:
        path = next(fields)
        if is_test(path):
            _, _, before, after, status = record.split()
            files.append((ascii(path)[1:-1], before, after, status))
    if all(status == "A" for _, _, _, status in files):
        return []

    changes = []
    old, new = {}, {}
    for path, before, after, status in files:
        if not path.endswith(".py"):
            key = path + " (whole file)"
            if status != "A":
                old[key] = (before, (), False)
            if status != "D":
                new[key] = (after, (), False)
            continue

        # Keep neither side's individual tests if either side fails to parse.
        try:
            left = {} if status == "A" else python_tests(ctx, before, path)
            right = {} if status == "D" else python_tests(ctx, after, path)
        except (ValueError, SyntaxError, RecursionError, OverflowError) as exc:
            if status != "A":
                action = "deleted" if status == "D" else "edited"
                reason = clean(f"{type(exc).__name__}: {exc}", 120)
                changes.append(
                    f"{action} {path} (whole file; "
                    f"cannot be compared per test: {reason})"
                )
            continue
        old.update(left)
        new.update(right)

    # Compare relative positions only among tests present on both sides.
    common = old.keys() & new.keys()
    before = [key for key in old if key in common]
    after = [key for key in new if key in common]
    reordered = {key for i, key in enumerate(before) if key != after[i]}
    added = {key: value for key, value in new.items() if key not in old}
    for key, value in old.items():
        name = key.split("::")[-1]
        if key in new:
            if value != new[key]:
                action = "skipped" if new[key][2] and not value[2] else "edited"
                changes.append(f"{action} {key}")
            elif key in reordered:
                changes.append(f"moved {key}")
            continue
        for other, candidate in added.items():
            if value == candidate:
                action = "moved"
            elif (
                "::" in key
                and key.rpartition("::")[0] == other.rpartition("::")[0]
                and value[1:] == candidate[1:]
                and (
                    value[0].replace("def " + name, "def " + other.split("::")[-1], 1)
                    == candidate[0]
                )
            ):
                action = "renamed"
            else:
                continue
            changes.append(f"{action} {key} -> {other}")
            del added[other]
            break
        else:
            changes.append(f"deleted {key}")
    return changes


def covers_tests(judge):
    """True for a judge whose role covers the tests (the general judge too)."""
    return judge == "general" or "tests" in covers(judge)


def hunks_kind(judge):
    """The kind of hunks file a judge reads past the cap (KIND_SUFFIX)."""
    if not covers_tests(judge):
        return "code"
    return "tests" if covers(judge) == ("tests",) else "mixed"


def kind_name(name, kind):
    """The file of a kind beside name: hunks.patch -> hunks-tests.patch."""
    return f"{name.removesuffix('.patch')}{KIND_SUFFIX[kind]}.patch"


def names_text(names):
    shown = ", ".join(clean(name, MAX_PATH_SHOWN) for name in names[:NAMES_SHOWN])
    more = len(names) - NAMES_SHOWN
    return f"{shown} and {more} more" if more > 0 else shown


def diff_names(ctx, base, head, specs):
    out = ctx.git.run(
        "diff", "--name-only", "-z", *MEASURE_FLAGS, base, head, "--", *specs
    ).stdout
    return [os.fsdecode(name) for name in out.split(b"\0") if name]


def rendered(ctx, head):
    """True when the judged commit has docs-source/, so its pages are generated."""
    return ctx.git.code("cat-file", "-e", f"{head}:{DOCS_SOURCE}") == 0


def marked_generated(ctx, base, names):
    """The names .gitattributes marks linguist-generated or -diff, read from the
    judged base, so the work cannot hide its own lines; none with a git older
    than 2.40. A sensitive path is never hidden."""
    out = set()
    names = [n for n in names if not is_sensitive(n)]
    for i in range(0, len(names), ATTR_BATCH):
        args = ("-z", "linguist-generated", "diff", "--", *names[i : i + ATTR_BATCH])
        proc = ctx.git.run("check-attr", "--source", base, *args, ok=None)
        if proc.returncode:
            return out
        fields = os.fsdecode(proc.stdout).split("\0")
        if fields[-1] or (len(fields) - 1) % 3:
            raise Exit(2, "Refused: incomplete output from git check-attr.")
        for offset in range(0, len(fields) - 1, 3):
            path, attr, value = fields[offset : offset + 3]
            if (attr, value) in GENERATED_ATTRS:
                out.add(path)
    return out


def generated_names(ctx, base, head, attrs=None):
    """(the rendered pages, the marked files) of base..head; the marks are read
    from attrs, the judged base, when given, else from base. A lockfile is never
    one of the marked files."""
    pages = []
    if rendered(ctx, head):
        globs = [f":(glob){glob}" for glob in RENDERED]
        pages = diff_names(ctx, base, head, globs)
    shown = set(pages)
    rest = [n for n in diff_names(ctx, base, head, (".",)) if n not in shown]
    marked = marked_generated(ctx, attrs or base, rest)
    return pages, [n for n in rest if n in marked and not is_lockfile(n)]


def is_lockfile(name):
    return name.rsplit("/", 1)[-1] in LOCKFILES


def kept_specs(ctx, base, head, left=None):
    """The pathspecs of the hunks: everything but the generated files."""
    pages, others = left if left is not None else generated_names(ctx, base, head)
    return (".", *(f":(exclude,literal){name}" for name in (*pages, *others)))


class Hunks:
    """The diff of base..head with five lines of context, without generated
    files and the lines that only moved, as one block per file. attrs is the
    judged base the generated-file marks are read from (generated_names)."""

    def __init__(self, ctx, base, head, full, attrs=None):
        self.full = full
        self.tests = changed_tests(ctx, base, head)
        self.pages, self.marked = generated_names(ctx, base, head, attrs)
        specs = kept_specs(ctx, base, head, (self.pages, self.marked))
        body = ctx.git.capped(
            "diff", *DIFF_FLAGS, "-U5", base, head, "--", *specs, limit=MAX_DIFF
        )
        self.over = len(body) > MAX_DIFF
        names = diff_names(ctx, base, head, specs)

        def sources(index):
            path = names[index]
            if self.over:
                raise ValueError("diff exceeds size limit")
            blobs = tuple(
                ctx.git.capped("cat-file", "blob", f"{rev}:{path}", limit=MAX_DIFF)
                for rev in (base, head)
            )
            if any(len(blob) > MAX_DIFF for blob in blobs):
                raise ValueError("source exceeds size limit")
            return blobs

        patch, self.kept, self.total = unmoved(body[:MAX_DIFF], names, sources)
        starts = [m.start() for m in FILE_START.finditer(patch)] or [0]
        starts.append(len(patch))
        self.blocks = [
            (names[i] if i < len(names) else "", patch[start : starts[i + 1]])
            for i, start in enumerate(starts[:-1])
            if starts[i + 1] > start
        ]

    def head(self, *notes):
        status = (
            "Existing tests changed. " if self.tests else "no existing tests changed. "
        )
        lines = [
            HUNKS_HEAD.format(
                kept=self.kept, total=self.total, full=self.full, status=status
            )
        ]
        lines.extend("# " + change for change in self.tests)
        if self.pages:
            names = names_text(self.pages)
            lines.append(GENERATED_LINE.format(source=DOCS_SOURCE, names=names))
        if self.marked:
            lines.append(MARKED_LINE.format(names=names_text(self.marked)))
        return ("\n".join([*lines, *notes]) + "\n").encode()

    def whole(self):
        out = self.head() + b"".join(data for _, data in self.blocks)
        return out + DIFF_CUT if self.over else out

    def capped(self, blocks, *notes, then=()):
        """The head and the blocks that fit under the cap, in their order: a block
        that does not fit is passed over for the ones after it, and the first one
        passed over fills the room left, cut at a line. The blocks of then come
        after: only when every block of blocks fits, laid out the same way. The cut
        line names every file passed over."""
        out, left = bytearray(self.head(*notes)), []
        room = HUNKS_CAP - CUT_ROOM
        if len(out) > room:
            raise Exit(2, "Refused: the hunks header exceeds the judge input limit")
        for group in (blocks, then):
            if left:
                left += group
                continue
            for path, data in group:
                if len(out) + len(data) <= room:
                    out += data
                else:
                    left.append((path, data))
            if left:
                part = left[0][1][: max(room - len(out), 0)]
                out += part[: part.rfind(b"\n") + 1]
        if not left:
            return bytes(out)
        names = names_text([path for path, _ in left])
        cut = HUNKS_CUT.format(cap=size_text(HUNKS_CAP), names=names, full=self.full)
        return bytes(out + cut.encode())


def cut_kinds(hunks, final, where):
    """{kind: bytes}: "code" alone, the hunks whole, in the final round or under
    the cap; past it each kind of KIND_SUFFIX, cut at the cap. where tells the
    readers of the code file where the test files' hunks are."""
    whole = hunks.whole()
    if final or len(whole) <= HUNKS_CAP:
        return {"code": whole}
    tests = [block for block in hunks.blocks if is_test(block[0])]
    code = [block for block in hunks.blocks if not is_test(block[0])]
    if not tests:
        return {"code": hunks.capped(code)}
    apart = TESTS_APART.format(cap=size_text(HUNKS_CAP), where=where)
    return {
        "code": hunks.capped(code, apart),
        "tests": hunks.capped(tests, TESTS_FIRST, then=code),
        "mixed": hunks.capped(code, CODE_FIRST, then=tests),
    }


def write_hunks(loop, name, hunks, final):
    """Writes name (in the loop folder) and, past the cap, its kinds beside it.
    True when the kinds were written."""
    tests, mixed = kind_name(name, "tests"), kind_name(name, "mixed")
    rel = loop.rel
    where = TESTS_WHERE.format(tests=f"{rel}/{tests}", mixed=f"{rel}/{mixed}")
    return write_kinds(loop, name, cut_kinds(hunks, final, where))


def write_kinds(loop, name, kinds):
    """Writes the kinds of name that are given and removes the others, so no
    file of an earlier brief stays. True when more than the code file is given."""
    for kind in KIND_SUFFIX:
        sub = kind_name(name, kind)
        if kind in kinds:
            loop.write(sub, kinds[kind])
        else:
            loop.remove(sub)
    return len(kinds) > 1


def hunks_size(ctx, base, head, full):
    """The bytes of hunks one judge reads in a round before the final one."""
    return min(len(Hunks(ctx, base, head, full).whole()), HUNKS_CAP)


def hunks_text(ctx, base, head, full):
    """hunks.patch whole: its first line names the full diff, the next ones the
    generated files left out."""
    return Hunks(ctx, base, head, full).whole()


def hunks_file(st, judge):
    """The hunks file of a build brief for this judge."""
    if not st["pending"].get("tests_apart"):
        return "hunks.patch"
    return kind_name("hunks.patch", hunks_kind(judge))


def hunks_line(st, rel, judge):
    """The line of a build brief that names the judge's hunks."""
    name = hunks_file(st, judge)
    order = {
        TESTS_HUNKS: ", the test files first",
        WITH_TESTS_HUNKS: ", the test files after the rest",
    }
    note = order.get(name, "")
    return f"The changed hunks, moved lines left out: {rel}/{name}{note}"


def write_delta(loop, role, n, base=None):
    """The delta of a changes judge: since the last round that read its roles;
    for a build, its hunks, cut and split as the round's are, with the marks of
    base, the round's merge base."""
    st = loop.st
    m = last_seen(st, role)
    if loop.kind == "build":
        full = f"{loop.rel}/judge/r{n}.diff"
        since = st["rounds"][m - 1]["commit"]
        hunks = Hunks(loop.ctx, since, "HEAD", full, base)
        kinds = cut_kinds(hunks, bool(st.get("final")), DELTA_WHERE)
        data = kinds.get(hunks_kind(role), kinds["code"])
    else:
        before, after = loop.work_file(m), loop.work_file()
        old = loop.text(before).splitlines(keepends=True)
        new = loop.text(after).splitlines(keepends=True)
        data = cut_diff(
            "".join(difflib.unified_diff(old, new, before, after)).encode("utf-8")
        )
    loop.write(f"judge/r{n}_{role}.delta.diff", data)


# The heads the input was built for -----------------------------------------------


def moved_branches(st, before, now):
    """[(branch, old head, new head)] of the branches whose head is not the one
    the input of the pending round was built for."""
    stack = st.get("stack")
    if not stack:
        if before.get("commit") == now.get("commit"):
            return []
        return [(st["branch"], before.get("commit", ""), now.get("commit", ""))]
    old, new = before.get("heads", {}), now.get("heads", {})
    out = []
    for entry in stack["prs"]:
        key = str(entry["pr"])
        if old.get(key) and old[key] != new.get(key):
            out.append((entry["branch"], old[key], new.get(key) or ""))
    return out


def moved_lines(st, before, now):
    return [
        MOVED_LINE.format(
            n=before["round"],
            branch=show_branch(branch),
            old=short(old),
            new=short(new) if new else "gone",
        )
        for branch, old, new in moved_branches(st, before, now)
    ]


def heads_now(ctx, st):
    """{"commit", "heads"} of the checkout and of each branch of a stack, now."""
    now = {"commit": ctx.head()}
    stack = st.get("stack")
    if stack:
        now["heads"] = {
            str(entry["pr"]): ctx.resolve(f"refs/heads/{entry['branch']}") or ""
            for entry in stack["prs"]
        }
    return now


def heads_text(st, heads):
    """The heads of a stack's branches, as stack.md lists them."""
    return ", ".join(
        f"{entry['branch']} {short(heads[str(entry['pr'])])}"
        for entry in st["stack"]["prs"]
    )
