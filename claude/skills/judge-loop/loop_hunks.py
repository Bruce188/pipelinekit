"""The move filter of hunks.patch: a diff without the lines that only moved.

For modified Python files with removed definitions, compare both Git blobs
and the program rebuilt without the move. For other changes, a line only moved
when its text, ignoring indentation, was removed in one hunk
and added in another, inside a block of at least MIN_BLOCK letters or digits. A
text removed and added in the same hunk is an edit in place (indentation, line
ends, the newline at the end of a file), never a move.
Short lines (a lone `}` or `pass`) are found in many places, so they count as
moved only inside such a block. Blank lines between, before or after moved
lines go with them. Stdlib only; it works on bytes, as git gives them.
"""

from __future__ import annotations

import ast
import difflib
import re
from collections import Counter

CONTEXT = 5
MIN_BLOCK = 20
HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)")
ALNUM = re.compile(rb"[A-Za-z0-9]")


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
        hunk = Hunk(int(hit[1]), int(hit[3]), hit[5])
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


def key(line):
    return line[1:].strip()


def runs(hunk):
    """The runs of a hunk: [indices] of neighbouring lines with the same sign."""
    out, last = [], None
    for j, line in enumerate(hunk.lines):
        tag = line[:1]
        if tag in (b"+", b"-") and tag == last:
            out[-1].append(j)
        elif tag in (b"+", b"-"):
            out.append([j])
        last = tag
    return out


def mark_moved(files):
    """Mark the lines that only moved."""
    hunks = [hunk for _, found in files for hunk in found]
    seen = {b"-": Counter(), b"+": Counter()}
    in_place = []
    for hunk in hunks:
        sides = {b"-": set(), b"+": set()}
        for line in hunk.lines:
            if line[:1] in sides and key(line):
                sides[line[:1]].add(key(line))
        here = sides[b"-"] & sides[b"+"]
        in_place.append(here)
        for line in hunk.lines:
            k = key(line)
            if line[:1] in seen and k and k not in here:
                seen[line[:1]][k] += 1
    pool = {k: min(n, seen[b"+"][k]) for k, n in seen[b"-"].items() if k in seen[b"+"]}
    left = {b"-": Counter(pool), b"+": Counter(pool)}
    for i, hunk in enumerate(hunks):
        here = in_place[i]
        for j, line in enumerate(hunk.lines):
            tag, k = line[:1], key(line)
            if tag in left and k and k not in here and left[tag][k] > 0:
                left[tag][k] -= 1
                hunk.moved[j] = True
        for run in runs(hunk):
            keep_blocks(hunk, run)


def keep_blocks(hunk, run):
    """Unmark moved lines in blocks of fewer than MIN_BLOCK letters or digits;
    mark blank lines whose non-blank neighbours in the run all moved."""
    filled = [j for j in run if key(hunk.lines[j])]
    block: list[int] = []
    for j in [*filled, None]:
        if j is not None and hunk.moved[j]:
            block.append(j)
            continue
        size = sum(len(ALNUM.findall(hunk.lines[b])) for b in block)
        if size < MIN_BLOCK:
            for b in block:
                hunk.moved[b] = False
        block = []
    near: dict[int, list[int]] = {}
    for order in (run, run[::-1]):
        last = None
        for j in order:
            if key(hunk.lines[j]):
                last = j
            else:
                near.setdefault(j, [])
                if last is not None:
                    near[j].append(last)
    for j, found in near.items():
        hunk.moved[j] = bool(found) and all(hunk.moved[b] for b in found)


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


def plain(node):
    """Statements that can follow an omitted definition without calling code."""
    if isinstance(node, ast.ClassDef):
        return (
            not node.bases
            and not node.keywords
            and not node.decorator_list
            and not getattr(node, "type_params", ())
            and all(isinstance(child, ast.Pass) or plain(child) for child in node.body)
        )
    if isinstance(node, ast.Assign):
        return isinstance(node.value, ast.Constant) and all(
            isinstance(t, ast.Name) and not t.id.startswith("__") for t in node.targets
        )
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    return not (
        node.decorator_list
        or node.returns
        or getattr(node, "type_params", ())
        or node.args.defaults
        or any(node.args.kw_defaults)
        or any(a.annotation for a in ast.walk(node.args) if isinstance(a, ast.arg))
        or node.name.startswith("__")
    )


def tail(blob):
    tree = ast.parse(blob.decode("utf-8"))
    nodes = []
    for node in reversed(tree.body):
        if not plain(node):
            break
        nodes.append(node)
    return tree, nodes[::-1]


def normalized(blob, name):
    """Only commute a unique, unreferenced function within the plain tail."""
    tree, nodes = tail(blob)
    candidates = [n for n in nodes if getattr(n, "name", None) == name]
    if len(candidates) != 1:
        raise ValueError("definition outside the plain tail")
    node = candidates[0]
    for other in ast.walk(tree):
        if other is node:
            continue
        if isinstance(other, ast.alias) and other.name == "*":
            raise ValueError("star import")
        for _, field in ast.iter_fields(other):
            if name in (field if isinstance(field, list) else [field]):
                raise ValueError("function name used elsewhere")
    tree.body.remove(node)
    tree.body.append(node)
    return ast.dump(tree)


def python_move(old, new):
    """Put the unchanged definition back beside its old neighbour, keeping
    added executable statements ahead of it. Verify the resulting program."""
    if b"\r" in old + new or b"coding" in b"".join(new.splitlines(True)[:2]):
        raise ValueError("unsupported line endings or encoding")
    _, before = tail(old)
    _, after = tail(new)
    a, b = old.splitlines(True), new.splitlines(True)
    positions = {ast.dump(n): i for i, n in enumerate(after)}
    for i, node in enumerate(before):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        j = positions.get(ast.dump(node))
        if j is None:
            continue
        previous = positions.get(ast.dump(before[i - 1])) if i else None
        following = (
            positions.get(ast.dump(before[i + 1])) if i + 1 < len(before) else None
        )
        if previous is not None and j < previous:
            # An unterminated old definition must still be last in the patch.
            target = len(b) if node.end_lineno == len(a) else after[previous].end_lineno
        elif following is not None and following < j:
            target = after[following].lineno - 1
        else:
            continue
        moved = after[j]
        lines = a[node.lineno - 1 : node.end_lineno]
        actual = b[moved.lineno - 1 : moved.end_lineno]
        if b"".join(lines).removesuffix(b"\n") != b"".join(actual).removesuffix(b"\n"):
            continue
        start = moved.lineno - 1
        end = moved.end_lineno
        if target > start:
            # Keep matching separators with the function so identical body
            # lines in its neighbour do not become the diff's anchor.
            gap = 0
            while (
                gap < min(start, node.lineno - 1)
                and b[start - gap - 1] == a[node.lineno - gap - 2] == b"\n"
            ):
                gap += 1
            start -= gap
            lines = b[start : start + gap] + lines
            # The new last statement may need a terminator before the old def.
            prefix = b[:start] + b[end:target]
            if not prefix[-1].endswith(b"\n"):
                prefix[-1] += b"\n"
            shown = prefix + lines + b[target:]
        else:
            # Pair the surrounding blank unless it carries the only visible
            # change at EOF. The old definition keeps its own terminator.
            if (
                (not old.endswith(b"\n") or new.endswith(b"\n"))
                and start
                and b[start - 1] == b"\n"
                and a[node.end_lineno : node.end_lineno + 1] == [b"\n"]
            ):
                start -= 1
                lines.append(b"\n")
            shown = b[:target] + lines + b[target:start] + b[end:]
        normalized(old, node.name)
        if normalized(b"".join(shown), node.name) != normalized(new, node.name):
            raise ValueError("rebuilt program differs")
        note = (
            f"# Moved unchanged, not shown: {node.name} from line {node.lineno} "
            f"to line {moved.lineno}"
        )
        if moved.lineno > 1:
            note += f" (after new lines 1-{moved.lineno - 1})"
        if not new.endswith(b"\n") or not shown[-1].endswith(b"\n"):
            ending = "Newline" if new.endswith(b"\n") else "No newline"
            note += f" ({ending} at end of new file)"
        diff = difflib.diff_bytes(difflib.unified_diff, a, shown, n=1)
        body = []
        for line in list(diff)[2:]:
            body.append(line.removesuffix(b"\n"))
            if not line.endswith(b"\n"):
                body.append(b"\\ No newline at end of file")
        return note.encode(), body
    raise ValueError("no matching plain function move")


def unmoved(patch, names=(), sources=None):
    """(patch without the lines that only moved, changed lines kept, changed
    lines in all). Every file keeps its header (a deleted or new file, binary,
    mode); a hunk with nothing left goes."""
    files = parse(patch)
    checked = {
        i
        for i, (header, hunks) in enumerate(files)
        if i < len(names)
        and names[i].endswith(".py")
        and not any(line.endswith(b" /dev/null") for line in header)
        and any(
            line.startswith((b"-def ", b"-async def ", b"-class "))
            for h in hunks
            for line in h.lines
        )
    }
    mark_moved([file for i, file in enumerate(files) if i not in checked])
    out, kept, total = [], 0, 0
    for i, (header, found) in enumerate(files):
        if i in checked:
            try:
                note, body = python_move(*sources(i))
            except (
                SyntaxError,
                ValueError,
                UnicodeError,
                RecursionError,
                MemoryError,
            ) as exc:
                reason = str(exc) if type(exc) is ValueError else type(exc).__name__
                header.insert(1, f"# Showing full diff ({reason})".encode())
            else:
                total += sum(
                    line[:1] in (b"+", b"-") for h in found for line in h.lines
                )
                kept += sum(line[:1] in (b"+", b"-") for line in body)
                if not body:
                    header = [
                        row for row in header if not row.startswith((b"--- ", b"+++ "))
                    ]
                out += [header[0], note, *header[1:], *body]
                continue
        body = []
        for hunk in found:
            for j, line in enumerate(hunk.lines):
                if line[:1] in (b"+", b"-"):
                    total += 1
                    kept += not hunk.moved[j]
            body += chunks(hunk)
        out += header + body
    return (b"\n".join(out) + b"\n" if out else b""), kept, total
