"""Omit unchanged plain Python functions and methods moved within a file tail."""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from io import BytesIO

from loop_text import MAX_PATH_SHOWN, clean

CONTEXT = 5
HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)")


class Hunk:
    """One hunk: its start lines, the text after its header, its lines."""

    def __init__(self, old, new, section):
        self.old, self.new, self.section = old, new, section
        self.lines: list[bytes] = []
        self.moved: list[bool] = []


def parse(patch):
    """[(header lines, [Hunk])] of a git diff. A hunk takes as many lines as its
    header counts, so a removed line that starts with "--" stays a line."""
    files = []
    lines = patch.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        hit = HUNK.match(line) if files else None
        if line.startswith(b"diff --git ") or not files:
            files.append(([line], []))
            continue
        if not hit:
            files[-1][0].append(line)
            continue
        old_left = int(hit[2]) if hit[2] is not None else 1
        new_left = int(hit[4]) if hit[4] is not None else 1
        # An empty range names the preceding line. Track the next line
        # internally so chunks converts back to patch coordinates only once.
        old = int(hit[1]) + (old_left == 0)
        new = int(hit[3]) + (new_left == 0)
        hunk = Hunk(old, new, hit[5])
        while i < len(lines) and (old_left > 0 or new_left > 0):
            body = lines[i]
            tag = body[:1]
            if tag == b"-":
                old_left -= 1
            elif tag == b"+":
                new_left -= 1
            elif tag != b"\\":
                old_left -= 1
                new_left -= 1
            hunk.lines.append(body)
            i += 1
        while i < len(lines) and lines[i].startswith(b"\\"):
            hunk.lines.append(lines[i])
            i += 1
        hunk.moved = [False] * len(hunk.lines)
        files[-1][1].append(hunk)
    return files


FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITION = (*FUNCTION, ast.ClassDef)


def literal(value):
    if any(isinstance(node, ast.Call) for node in ast.walk(value)):
        return False
    try:
        ast.literal_eval(value)
    except (ValueError, TypeError):
        return False
    return True


def listed(node, postponed, in_class=False):
    if isinstance(node, ast.Pass):
        return True
    if isinstance(node, ast.Assign):
        return all(
            isinstance(t, ast.Name) and not t.id.startswith("__") for t in node.targets
        ) and literal(node.value)
    if (
        not isinstance(node, DEFINITION)
        or node.decorator_list
        or getattr(node, "type_params", ())
    ):
        return False
    if node.name.startswith("__") and not (
        in_class and isinstance(node, FUNCTION) and node.name.endswith("__")
    ):
        return False
    if isinstance(node, ast.ClassDef):
        start = int(ast.get_docstring(node, clean=False) is not None)
        return not (node.bases or node.keywords) and all(
            listed(child, postponed, True) for child in node.body[start:]
        )
    args = node.args
    if not postponed and (
        node.returns
        or any(arg.annotation for arg in ast.walk(args) if isinstance(arg, ast.arg))
    ):
        return False
    return all(
        value is None or literal(value) for value in (*args.defaults, *args.kw_defaults)
    )


def scope_nodes(node):
    """Include control-flow blocks but stop at nested namespaces."""
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(node, DEFINITION) and isinstance(child, ast.stmt):
            continue
        yield from scope_nodes(child)


def bindings(body):
    counts = Counter()
    for statement in body:
        for node in scope_nodes(statement):
            if isinstance(node, DEFINITION):
                counts[node.name] += 1
            elif isinstance(node, ast.Name) and isinstance(
                node.ctx, (ast.Store, ast.Del)
            ):
                counts[node.id] += 1
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
                counts[node.name] += 1
            elif isinstance(node, ast.MatchMapping):
                counts[node.rest] += 1
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    counts[alias.asname or alias.name.split(".")[0]] += 1
    return counts


def python_definitions(tree):
    postponed = any(
        isinstance(node, ast.ImportFrom)
        and node.level == 0
        and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in tree.body
    )
    globals_ = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.alias) and node.name == "*":
            raise ValueError("star import")
        if isinstance(node, ast.Global):
            globals_.update(node.names)
    tail = len(tree.body)
    for statement in reversed(tree.body):
        if not listed(statement, postponed):
            break
        tail -= 1

    def visit(body, start, scope=()):
        # Count even ineligible definitions toward diff-wide ambiguity.
        counts = bindings(body)
        for index, node in enumerate(body):
            if not isinstance(node, DEFINITION):
                continue
            name = (*scope, node.name)
            safe = index >= start and counts[node.name] == 1
            if isinstance(node, ast.ClassDef):
                yield from visit(node.body, 0 if safe else len(node.body), name)
            else:
                signature = (
                    (postponed, ast.dump(node))
                    if safe and node.name not in globals_
                    else None
                )
                yield name, node.lineno, node.end_lineno, signature

    yield from visit(tree.body, tail)


def definitions(path, lines):
    if not path.endswith(".py"):
        return ()
    blob = b"".join(lines)
    if re.search(rb"\r(?!\n)", blob):
        raise ValueError("unpaired carriage return")
    return python_definitions(ast.parse(blob))


class Source:
    """Full file with one-based coordinates into the original patch."""

    def __init__(self, path, blob, hunks, side):
        self.lines = [b"", *BytesIO(blob)]
        self.changes = {}
        for hunk in hunks:
            number = (hunk.old, hunk.new)[side]
            for j, row in enumerate(hunk.lines):
                if row.startswith((b"-", b"+")[side]):
                    self.changes[number] = hunk, j
                    number += 1
                elif row.startswith(b" "):
                    number += 1
        self.used = set()
        self.defs = list(definitions(path, self.lines))

    def mark(self, number):
        self.used.add(number)
        if number in self.changes:
            hunk, j = self.changes[number]
            hunk.moved[j] = True


def padding(a, b, x, y, step):
    count = 0
    while (
        x in a.changes
        and y in b.changes
        and x not in a.used
        and y not in b.used
        and not a.lines[x].strip()
        and a.lines[x] == b.lines[y]
    ):
        a.mark(x)
        b.mark(y)
        count += 1
        x += step
        y += step
    return count


def judge_file(hunks, old, new):
    """Apply visible changes, retaining the original line endings from both blobs."""
    lines = []
    cursor = 1
    for hunk in hunks:
        lines.extend(old.lines[cursor : hunk.old])
        cursor, added = hunk.old, hunk.new
        for row, moved in zip(hunk.lines, hunk.moved, strict=True):
            if row.startswith(b"+"):
                if not moved:
                    lines.append(new.lines[added])
                added += 1
            elif row.startswith((b" ", b"-")):
                if moved or row.startswith(b" "):
                    lines.append(old.lines[cursor])
                cursor += 1
                added += row.startswith(b" ")
    return b"".join(lines + old.lines[cursor:])


def normalized(blob, hidden):
    """Move eligible hidden definitions to the end of their own scopes."""
    tree = ast.parse(blob)
    eligible = {
        name: lo
        for name, lo, _, signature in python_definitions(tree)
        if signature is not None
    }
    if not hidden <= eligible.keys():
        raise ValueError("ineligible hidden definition")
    starts = {eligible[name] for name in hidden}

    def order(node):
        return node.name if isinstance(node, FUNCTION) and node.lineno in starts else ""

    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef)):
            node.body.sort(key=order)
    return ast.dump(tree)


def same_program(shown, actual, hidden):
    try:
        return shown.startswith(b"#!") == actual.startswith(b"#!") and normalized(
            shown, hidden
        ) == normalized(actual, hidden)
    except (SyntaxError, ValueError, UnicodeError, RecursionError, MemoryError):
        return False


def mark_moved(files, blobs):
    """Match unique qualified names, exact bytes, syntax and future imports."""
    sources = {}
    groups = defaultdict(lambda: ([], []))
    for i, ((_, hunks), pair) in enumerate(zip(files, blobs, strict=True)):
        for side, (path, blob) in enumerate(pair):
            try:
                source = Source(path, blob, hunks, side)
            except (SyntaxError, ValueError, UnicodeError, RecursionError, MemoryError):
                continue
            sources[i, side] = source
            for name, lo, hi, signature in source.defs:
                key = i, name, b"".join(source.lines[lo : hi + 1])
                groups[key][side].append(((i, lo, hi), signature))

    moves = []
    hidden = defaultdict(set)
    for (_, name, _), (left, right) in groups.items():
        if len(left) != 1 or len(right) != 1:
            continue
        (old, a_signature), (new, b_signature) = left[0], right[0]
        if a_signature is None or a_signature != b_signature:
            continue
        move = old, new
        spans = [
            (sources[i, side], range(lo, hi + 1))
            for side, (i, lo, hi) in enumerate(move)
        ]
        if any(src.used.intersection(span) for src, span in spans):
            continue
        if not any(n in src.changes for src, span in spans for n in span):
            continue
        for src, span in spans:
            for n in span:
                src.mark(n)
        hidden[old[0]].add(name)
        (a, old), (b, new) = spans

        before = padding(a, b, old.start - 1, new.start - 1, -1)
        after = padding(a, b, old.stop, new.stop, 1)
        moves.append(tuple((i, lo - before, hi + after) for i, lo, hi in move))

    rejected = set()
    for i, names in hidden.items():
        hunks = files[i][1]
        shown = judge_file(hunks, sources[i, 0], sources[i, 1])
        if not same_program(shown, blobs[i][1][1], names):
            rejected.add(i)
            for hunk in hunks:
                hunk.moved = [False] * len(hunk.lines)
    return [move for move in moves if move[0][0] not in rejected]


def location(blobs, side, place):
    i, lo, hi = place
    return f"{clean(blobs[i][side][0], MAX_PATH_SHOWN)}:{lo}-{hi}"


def kept_lines(hunk):
    """[bool] per line: a change that did not only move, its context within
    CONTEXT lines (up to a moved line), and the "\\ No newline" note after a
    kept line."""
    lines, keep = hunk.lines, [False] * len(hunk.lines)
    changes = [
        j
        for j, line in enumerate(lines)
        if line[:1] in (b"+", b"-") and not hunk.moved[j]
    ]
    for j in changes:
        keep[j] = True
        for step in (-1, 1):
            k, seen = j + step, 0
            while 0 <= k < len(lines) and seen < CONTEXT:
                tag = lines[k][:1]
                if tag in (b"+", b"-"):
                    break
                if tag != b"\\":
                    keep[k] = True
                    seen += 1
                k += step
    for j, line in enumerate(lines):
        if line[:1] == b"\\" and j and keep[j - 1]:
            keep[j] = True
    return keep


def chunks(hunk):
    """The kept lines of a hunk as hunks of their own, each with a header that
    counts its lines."""
    out = []
    keep = kept_lines(hunk)
    old, new = hunk.old, hunk.new
    current = None
    for j, line in enumerate(hunk.lines):
        tag = line[:1]
        if keep[j]:
            if current is None:
                current = [old, new, 0, 0, []]
                out.append(current)
            current[4].append(line)
            if tag != b"+" and tag != b"\\":
                current[2] += 1
            if tag != b"-" and tag != b"\\":
                current[3] += 1
        else:
            current = None
        if tag != b"+" and tag != b"\\":
            old += 1
        if tag != b"-" and tag != b"\\":
            new += 1
    text = []
    for o, n, oc, nc, body in out:
        o -= 1 if oc == 0 else 0
        n -= 1 if nc == 0 else 0
        head = f"@@ -{o},{oc} +{n},{nc} @@".encode() + hunk.section
        text += [head, *body]
    return text


def projected(hunk, offset):
    """For a patch against retained files, omitted removals are still
    present in the base. Use them as context and skip omitted additions."""
    result = Hunk(hunk.old, hunk.new + offset, hunk.section)
    skip_note = False
    for line, moved in zip(hunk.lines, hunk.moved, strict=True):
        if line.startswith(b"\\") and skip_note:
            continue
        skip_note = moved and line.startswith(b"+")
        if skip_note:
            offset -= 1
            continue
        if moved:
            line = b" " + line[1:]
            offset += 1
        result.lines.append(line)
    result.moved = [False] * len(result.lines)
    return result, offset


def unmoved(patch, blobs=None):
    """Return the patch, kept and original counts, and pairs of inclusive
    ranges (file index, first line, last line) for independent verification."""
    files = parse(patch)
    moves = mark_moved(files, blobs) if blobs is not None else []
    notes = defaultdict(list)
    for old, new in moves:
        notes[new[0]].append(
            (
                f"# Moved unchanged, not shown: {location(blobs, 0, old)}"
                f" -> {location(blobs, 1, new)}"
            ).encode()
        )
    out, kept, total = [], 0, 0
    for i, (header, found) in enumerate(files):
        out.extend(notes[i])
        body = []
        moved = False
        offset = 0
        for hunk in found:
            moved |= any(hunk.moved)
            for j, line in enumerate(hunk.lines):
                if line[:1] in (b"+", b"-"):
                    total += 1
                    kept += not hunk.moved[j]
            if moved:
                hunk, offset = projected(hunk, offset)
            body += chunks(hunk)
        if moved and not body:
            # Git rejects an ordinary file header with no changes. Retain
            # metadata changes, or just identify the file in a comment.
            if not any(
                row.startswith((b"rename from ", b"old mode ")) for row in header
            ):
                out.append(b"# " + header[0] + b" (moved lines only)")
                continue
            header = [row for row in header if not row.startswith((b"--- ", b"+++ "))]
        out += header + body
    return (b"\n".join(out) + b"\n" if out else b""), kept, total, moves
