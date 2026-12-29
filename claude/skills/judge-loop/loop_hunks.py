"""Omit unchanged plain Python functions and methods moved within a file tail."""

from __future__ import annotations

import ast
import builtins
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from io import BytesIO

from loop_text import MAX_PATH_SHOWN, clean

CONTEXT = 5
HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)")


class Hunk:
    """One hunk: its start lines, the text after its header, its lines. A line
    holds the "\\ No newline" note under it."""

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
            if tag != b"\\":
                hunk.lines.append(body)
            elif hunk.lines:
                hunk.lines[-1] += b"\n" + body
            i += 1
        while i < len(lines) and lines[i].startswith(b"\\") and hunk.lines:
            hunk.lines[-1] += b"\n" + lines[i]
            i += 1
        hunk.moved = [False] * len(hunk.lines)
        files[-1][1].append(hunk)
    return files


FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITION = (*FUNCTION, ast.ClassDef)
MODULE_NAMES = {"__all__", "__version__", "__author__"}
EXCEPTIONS = {
    name
    for name, value in vars(builtins).items()
    if isinstance(value, type) and issubclass(value, BaseException)
}


def literal(value):
    if any(isinstance(node, ast.Call) for node in ast.walk(value)):
        return False
    try:
        ast.literal_eval(value)
    except (ValueError, TypeError):
        return False
    return True


def mentions(tree):
    """Every name, keyword and string of the file, except plain reads."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            continue
        for _, value in ast.iter_fields(node):
            for text in value if isinstance(value, list) else [value]:
                if isinstance(text, str):
                    found.add(text)
                    if isinstance(node, (ast.alias, ast.ImportFrom)):
                        found.update(text.split("."))
    return found


def listed(node, postponed, used, in_class=False):
    if isinstance(node, ast.Pass):
        return True
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if isinstance(node, ast.AnnAssign) and (
            not postponed or node.value is None or "__annotations__" in used
        ):
            return False
        return all(
            isinstance(t, ast.Name)
            and (not t.id.startswith("__") or (not in_class and t.id in MODULE_NAMES))
            for t in targets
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
        plain = not node.bases or (
            len(node.bases) == 1
            and isinstance(node.bases[0], ast.Name)
            and node.bases[0].id in EXCEPTIONS - used
        )
        return (
            plain
            and not node.keywords
            and all(listed(child, postponed, used, True) for child in node.body[start:])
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


def bound_names(body, scope=()):
    """The qualified names bound in a scope and in every class below it."""
    yield from ((*scope, name) for name in bindings(body))
    for node in (node for statement in body for node in scope_nodes(statement)):
        if isinstance(node, ast.ClassDef):
            yield from bound_names(node.body, (*scope, node.name))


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
    used = mentions(tree)
    tail = len(tree.body)
    for statement in reversed(tree.body):
        if not listed(statement, postponed, used):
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


def parsed(path, blob):
    if not path.endswith(".py"):
        return ast.Module([], [])
    if re.search(rb"\r(?!\n)", blob):
        raise ValueError("unpaired carriage return")
    return ast.parse(blob)


def class_scopes(body, scope=()):
    """(qualified name, statement) of each class outside other blocks."""
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield (*scope, node.name), node
            yield from class_scopes(node.body, (*scope, node.name))


class Source:
    """Full file with one-based coordinates into the original patch."""

    def __init__(self, path, blob, hunks, side):
        self.lines = [b"", *BytesIO(blob)]
        # The number of a last line without a newline.
        self.open_end = len(self.lines) - 1 if blob[-1:] not in (b"", b"\n") else None
        self.changes = {}
        self.spots = {}
        for hunk in hunks:
            number = (hunk.old, hunk.new)[side]
            block = hunk, -1, number
            for j, row in enumerate(hunk.lines):
                if row.startswith((b"-", b"+")[side]):
                    self.changes[number] = hunk, j
                    # The place of the line in its block of changed rows.
                    self.spots[number] = *block[:2], number - block[2]
                    number += 1
                elif row.startswith(b" "):
                    number += 1
                    block = hunk, j, number
        self.used = set()
        tree = parsed(path, blob)
        self.defs = list(python_definitions(tree))
        self.plain = {
            name: range(lo, hi + 1)
            for name, lo, hi, signature in self.defs
            if signature is not None
        }
        self.names = set(bound_names(tree.body))
        self.classes = dict(class_scopes(tree.body))
        self.scopes = {(): self.free_lines(tree.body, len(self.lines))}
        for name, node in self.classes.items():
            self.scopes[name] = self.free_lines(node.body, node.end_lineno + 1)

    @staticmethod
    def free_lines(body, end):
        """The statement ranges of a scope, and the line after its last one."""
        starts = [
            min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])
            for node in body
        ]
        return starts, [node.end_lineno for node in body], end

    def next_start(self, scope, line):
        """The first line from here on where a statement of the scope can start."""
        starts, ends, end = self.scopes[scope]
        if scope and starts and line < starts[0]:
            line = starts[0]
        # The last statement above the line may still hold it.
        i = bisect_right(starts, line - 1) - 1
        if i >= 0 and line <= ends[i]:
            line = ends[i] + 1
        return line if line <= end else None

    def class_rows(self, scope):
        """The lines that open the classes around a scope, where they changed."""
        numbers = (self.classes[scope[:n]].lineno for n in range(1, len(scope) + 1))
        return {self.lines[n] for n in numbers if n in self.changes}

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


def split_context(hunk, used, plain):
    """Show a context row that is hidden on one side only as a change. Return
    the {(side, line)} hidden where the other side is no line of a function that
    is plain in each version that has its name. A row hidden on both sides reads
    the same either way. used and plain hold the hidden lines and the lines of
    such functions, by side."""
    rows, a, b, refused = [], hunk.old, hunk.new, set()
    for row, moved in zip(hunk.lines, hunk.moved, strict=True):
        if row.startswith(b" ") and (a in used[0] or b in used[1]):
            hidden = a in used[0], b in used[1]
            if not all(hidden) and (a, b)[hidden[0]] not in plain[hidden[0]]:
                refused.add((hidden.index(True), (a, b)[hidden[1]]))
            rows.append((b"-" + row[1:], hidden[0]))
            rows.append((b"+" + row[1:], hidden[1]))
        else:
            rows.append((row, moved))
        a += row.startswith((b" ", b"-"))
        b += row.startswith((b" ", b"+"))
    hunk.lines = [row for row, _ in rows]
    hunk.moved = [moved for _, moved in rows]
    return refused


def reorder(hunk, spans, new, end_line):
    """Git puts the removed rows of a block before its added rows. Place each
    hidden old function where a statement of its scope can start. spans is
    {first old line: (number of lines, scope)}. Nothing can follow the old line
    end_line, which has no newline, so its function goes after the added rows."""
    order, a, b = [], hunk.old, hunk.new
    start = 0
    while start < len(hunk.lines):
        end = start
        while end < len(hunk.lines) and hunk.lines[end][:1] in (b"-", b"+"):
            end += 1
        rows = range(start, end)
        removed = [j for j in rows if hunk.lines[j].startswith(b"-")]
        added = [j for j in rows if hunk.lines[j].startswith(b"+")]
        i = k = 0
        for j in rows:
            if hunk.lines[j].startswith(b"+"):
                if k < len(added) and added[k] == j:
                    order.append(j)
                    k += 1
                continue
            if i == len(removed) or removed[i] != j:
                continue
            size, scope = spans.get(a + i, (1, None))
            if scope is not None and i + size <= len(removed):
                last = a + i + size - 1 == end_line
                line = new.next_start(scope, b + (len(added) if last else k))
                if line is not None and line <= b + len(added):
                    order.extend(added[k : line - b])
                    k = line - b
            else:
                size = 1
            order.extend(removed[i : i + size])
            i += size
        a, b = a + len(removed), b + len(added)
        if end < len(hunk.lines):
            order.append(end)
            context = hunk.lines[end].startswith(b" ")
            a, b = a + context, b + context
        start = end + 1
    hunk.lines = [hunk.lines[j] for j in order]
    hunk.moved = [hunk.moved[j] for j in order]
    # The last new line needs a newline where a hidden function follows it.
    for j, row in enumerate(hunk.lines):
        if row.startswith(b"+") and b"\n" in row and any(hunk.moved[j + 1 :]):
            hunk.lines[j] = row.split(b"\n")[0]


def judge_file(hunks, old, new):
    """The lines after the visible changes, with the line endings of both blobs."""
    lines = []
    cursor = 1
    for hunk in hunks:
        lines.extend(old.lines[cursor : hunk.old])
        cursor, added = hunk.old, hunk.new
        for row, moved in zip(hunk.lines, hunk.moved, strict=True):
            if row.startswith(b"+"):
                if not moved:
                    line = new.lines[added]
                    lines.append(line if b"\n" in line + row else line + b"\n")
                added += 1
            elif row.startswith((b" ", b"-")):
                if moved or row.startswith(b" "):
                    lines.append(old.lines[cursor])
                cursor += 1
                added += row.startswith(b" ")
    return lines + old.lines[cursor:]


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


def change_count(lines, moved=()):
    """The changed rows, without those that only moved."""
    return sum(row[:1] in (b"+", b"-") for row in lines) - sum(moved)


def mark_moved(files, blobs, skip=frozenset()):
    """Match unique qualified names, exact bytes, syntax and future imports. Only
    a missing newline at the end of the file is no difference. The functions named
    in skip are shown. Return the moves and {file index: the last line end that
    the visible changes do not show}."""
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
                text = b"".join(source.lines[lo : hi + 1])
                key = i, name, text + b"\n" * (hi == source.open_end)
                groups[key][side].append(((i, lo, hi), signature))

    moves = []
    hidden = defaultdict(set)
    placed = defaultdict(dict)
    for (_, name, _), (left, right) in groups.items():
        if len(left) != 1 or len(right) != 1 or name in skip:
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
        # A function that only got or lost the last newline did not move.
        if any(src.open_end == span[-1] for src, span in spans):
            left, right = (src.spots.get(span[-1]) for src, span in spans)
            if left and left == right:
                continue
        # A class that moved is shown whole, with its methods.
        if set.intersection(*(src.class_rows(name[:-1]) for src, _ in spans)):
            continue
        for src, span in spans:
            for n in span:
                src.mark(n)
        i = old[0]
        hidden[i].add(name)
        (a, old), (b, new) = spans

        before = padding(a, b, old.start - 1, new.start - 1, -1)
        after = padding(a, b, old.stop, new.stop, 1)
        moves.append(tuple((i, lo - before, hi + after) for i, lo, hi in move))
        first, size = old.start - before, len(old) + before + after
        placed[i][first] = size, name[:-1]

    rejected, retried, ends = set(), [], {}
    for i, names in hidden.items():
        hunks = files[i][1]
        raw = [hunk.lines for hunk in hunks]
        pair = sources[i, 0], sources[i, 1]
        used = [src.used for src in pair]
        plain = [
            {
                n
                for name, span in src.plain.items()
                if name in other.plain or name not in other.names
                for n in span
            }
            for src, other in (pair, pair[::-1])
        ]
        refused = set().union(*(split_context(hunk, used, plain) for hunk in hunks))
        for hunk in hunks:
            reorder(hunk, placed[i], pair[1], pair[0].open_end)
        rows = judge_file(hunks, *pair)
        shown, actual = b"".join(rows), blobs[i][1][1]
        # Rows split from context must not cost more than the hiding saves.
        kept = sum(change_count(hunk.lines, hunk.moved) for hunk in hunks)
        if (
            refused
            or kept >= sum(map(change_count, raw))
            or not all(row.endswith(b"\n") for row in rows[:-1])
            or not same_program(shown, actual, names)
        ):
            rejected.add(i)
            for hunk, lines in zip(hunks, raw, strict=True):
                hunk.lines, hunk.moved = lines, [False] * len(lines)
            # Try once more without the functions that hold a refused line or the
            # old end without a newline: rows after it can be in the way.
            refused.add((0, pair[0].open_end))
            again = {n for n in names for s, k in refused if k in pair[s].plain[n]}
            if again and not skip:
                found, end = mark_moved([files[i]], [blobs[i]], again)
                retried += [tuple((i, *place[1:]) for place in move) for move in found]
                ends.update((i, note) for note in end.values())
        elif shown.endswith(b"\n") != actual.endswith(b"\n"):
            ends[i] = "Newline" if actual.endswith(b"\n") else "No newline"
    return [move for move in moves if move[0][0] not in rejected] + retried, ends


def location(blobs, side, place):
    i, lo, hi = place
    return f"{clean(blobs[i][side][0], MAX_PATH_SHOWN)}:{lo}-{hi}"


def kept_lines(hunk):
    """[bool] per line: a change that did not only move, its context within
    CONTEXT lines (up to a moved line)."""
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
                keep[k] = True
                seen += 1
                k += step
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
            current[2] += tag != b"+"
            current[3] += tag != b"-"
        else:
            current = None
        old += tag != b"+"
        new += tag != b"-"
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
    for line, moved in zip(hunk.lines, hunk.moved, strict=True):
        if moved and line.startswith(b"+"):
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
    total = sum(change_count(hunk.lines) for _, hunks in files for hunk in hunks)
    moves, ends = mark_moved(files, blobs) if blobs is not None else ([], {})
    notes = defaultdict(list)
    for old, new in moves:
        notes[new[0]].append(
            (
                f"# Moved unchanged, not shown: {location(blobs, 0, old)}"
                f" -> {location(blobs, 1, new)}"
            ).encode()
        )
    out, kept = [], 0
    for i, (header, found) in enumerate(files):
        out.extend(notes[i])
        body = []
        moved = False
        offset = 0
        for hunk in found:
            moved |= any(hunk.moved)
            kept += change_count(hunk.lines, hunk.moved)
            if moved:
                hunk, offset = projected(hunk, offset)
            body += chunks(hunk)
        if moved and not body:
            # Git rejects an ordinary file header with no changes. Retain
            # metadata changes, or just identify the file in a comment.
            if not any(
                row.startswith((b"rename from ", b"old mode ")) for row in header
            ):
                header = [b"# " + header[0] + b" (moved lines only)"]
            header = [row for row in header if not row.startswith((b"--- ", b"+++ "))]
        out += header + body
        if i in ends:
            path = clean(blobs[i][1][0], MAX_PATH_SHOWN)
            out.append(f"# {ends[i]} at the end of the new file: {path}".encode())
    return (b"\n".join(out) + b"\n" if out else b""), kept, total, moves
