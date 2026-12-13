"""The hunks the judges read, built at every brief from the work of the round:
generated files left out and, past a cap, the test files' hunks only for the
judges of the tests; and the check of the branch heads they were built for."""

# ruff: noqa: F403, F405
from __future__ import annotations

import os
import re

from loop_hunks import unmoved
from loop_modes import *

# docs-writer renders documentation/ from docs-source/: a judge reads the source,
# not the pages. Left out only in a repository that has docs-source/.
DOCS_SOURCE = "docs-source"
RENDERED = ("documentation/**/*.html", "documentation/search.json")
# Outside the final round each judge's hunks stay under this; past it the test
# files' hunks go only to the judges of the tests (TESTS_HUNKS).
HUNKS_CAP = 240 * KB
CUT_ROOM = 4 * KB
TESTS_HUNKS = "hunks-tests.patch"
TEST_FOLDERS = frozenset(("test", "tests", "__tests__", "spec", "specs"))
TEST_NAME = re.compile(
    r"(test_.+|.+_test|.+\.test|.+_spec|.+\.spec|conftest|.+[a-z0-9]Tests?)"
    r"\.[A-Za-z0-9]+"
)
FILE_START = re.compile(rb"^diff --git ", re.M)
NAMES_SHOWN = 20
HUNKS_HEAD = (
    "# Moved lines are left out: {kept} of {total} changed lines kept. "
    "The full diff: {full}"
)
GENERATED_LINE = "# Generated files left out (rendered from {source}/): {names}"
TESTS_APART = (
    "# Test files left out: the hunks are over {cap}; the judges of the tests "
    "read them in {path}"
)
TESTS_FIRST = "# The test files' hunks first, then the rest of the change"
HUNKS_CUT = "----- cut here at {cap}: the hunks of {names} are only in {full} -----\n"
MOVED_LINE = "moved since round {n} was briefed: {branch} {old} -> {new}"


def is_test(path):
    """True for a test file: under a test folder, or named as a test."""
    parts = path.split("/")
    if any(part.lower() in TEST_FOLDERS for part in parts[:-1]):
        return True
    return bool(TEST_NAME.fullmatch(parts[-1]))


def covers_tests(judge):
    """True for a judge whose role covers the tests (the general judge too)."""
    return judge == "general" or "tests" in covers(judge)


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


def kept_specs(ctx, head):
    """The pathspecs of the hunks: everything but the generated files."""
    if not rendered(ctx, head):
        return (".",)
    return (".", *(f":(exclude,glob){glob}" for glob in RENDERED))


class Hunks:
    """The diff of base..head with five lines of context, without generated
    files and the lines that only moved, as one block per file."""

    def __init__(self, ctx, base, head, full):
        self.full = full
        specs = kept_specs(ctx, head)
        self.generated = []
        if len(specs) > 1:
            globs = [f":(glob){glob}" for glob in RENDERED]
            self.generated = diff_names(ctx, base, head, globs)
        body = ctx.git.capped(
            "diff", *DIFF_FLAGS, "-U5", base, head, "--", *specs, limit=MAX_DIFF
        )
        self.over = len(body) > MAX_DIFF
        patch, self.kept, self.total = unmoved(body[:MAX_DIFF])
        names = diff_names(ctx, base, head, specs)
        starts = [m.start() for m in FILE_START.finditer(patch)] or [0]
        ends = [*starts[1:], len(patch)]
        self.blocks = [
            (names[i] if i < len(names) else "", patch[start:end])
            for i, (start, end) in enumerate(zip(starts, ends, strict=True))
            if end > start
        ]

    def head(self, *notes):
        lines = [HUNKS_HEAD.format(kept=self.kept, total=self.total, full=self.full)]
        if self.generated:
            names = names_text(self.generated)
            lines.append(GENERATED_LINE.format(source=DOCS_SOURCE, names=names))
        return ("\n".join([*lines, *notes]) + "\n").encode()

    def whole(self):
        out = self.head() + b"".join(data for _, data in self.blocks)
        return out + DIFF_CUT if self.over else out

    def capped(self, blocks, *notes):
        """The head and these blocks, cut at a line under the cap; the cut names
        the files whose hunks are left out."""
        out, left = bytearray(self.head(*notes)), []
        room = HUNKS_CAP - CUT_ROOM
        for path, data in blocks:
            if not left and len(out) + len(data) <= room:
                out += data
                continue
            if not left:
                part = data[: max(room - len(out), 0)]
                out += part[: part.rfind(b"\n") + 1]
            left.append(path)
        if left:
            cap = size_text(HUNKS_CAP)
            cut = HUNKS_CUT.format(cap=cap, names=names_text(left), full=self.full)
            out += cut.encode()
        return bytes(out)


def hunks_text(ctx, base, head, full):
    """hunks.patch: the hunks of base..head whole; its first line names the full
    diff, the next one the generated files left out."""
    return Hunks(ctx, base, head, full).whole()


def round_hunks(ctx, base, head, full, final):
    """{file: bytes} of a build round: hunks.patch, and past the cap outside the
    final round TESTS_HUNKS for the judges of the tests, each under the cap."""
    hunks = Hunks(ctx, base, head, full)
    whole = hunks.whole()
    if final or len(whole) <= HUNKS_CAP:
        return {"hunks.patch": whole}
    tests = [block for block in hunks.blocks if is_test(block[0])]
    code = [block for block in hunks.blocks if not is_test(block[0])]
    if not tests:
        return {"hunks.patch": hunks.capped(code)}
    apart = TESTS_APART.format(cap=size_text(HUNKS_CAP), path=TESTS_HUNKS)
    return {
        "hunks.patch": hunks.capped(code, apart),
        TESTS_HUNKS: hunks.capped(tests + code, TESTS_FIRST),
    }


def hunks_line(st, rel, judge):
    """The line of a build brief that names the judge's hunks."""
    if st["pending"].get("tests_apart") and covers_tests(judge):
        return (
            f"The changed hunks, moved lines left out: {rel}/{TESTS_HUNKS}, the test "
            "files first; read it in place of hunks.patch"
        )
    return f"The changed hunks, moved lines left out: {rel}/hunks.patch"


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
