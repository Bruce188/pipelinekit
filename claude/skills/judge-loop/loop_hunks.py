"""List unchanged plain Python definitions moved within their own scope."""

from __future__ import annotations

import ast
import builtins
import difflib
import re
from collections import Counter
from io import BytesIO

from loop_text import MAX_PATH_SHOWN, clean

CONTEXT = 5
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
            elif isinstance(node, ast.ExceptHandler) or type(node).__name__ in (
                "MatchAs",
                "MatchStar",
            ):
                counts[node.name] += 1
            elif type(node).__name__ == "MatchMapping":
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


def class_scopes(body, scope=()):
    """(qualified name, statement) of each class outside other blocks."""
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield (*scope, node.name), node
            yield from class_scopes(node.body, (*scope, node.name))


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


def candidates(old, new):
    """Match definitions by qualified name, signature and exact source.
    A method must stay in the same class. Only commute it within that class."""
    left, right = ast.parse(old), ast.parse(new)
    before = {name: sig for name, _, _, sig in python_definitions(left) if sig}
    after = {name: sig for name, _, _, sig in python_definitions(right) if sig}
    other = {(): right, **dict(class_scopes(right.body))}
    for scope, parent in [((), left), *class_scopes(left.body)]:
        if scope not in other:
            continue
        dest = other[scope]
        positions = {ast.dump(n): i for i, n in enumerate(dest.body)}
        original = [positions.get(ast.dump(n)) for n in parent.body]
        for i, node in enumerate(parent.body):
            j = original[i]
            if j is None or not isinstance(node, FUNCTION):
                continue
            name = (*scope, node.name)
            if name not in before or before[name] != after.get(name):
                continue
            previous = next((k for k in reversed(original[:i]) if k is not None), None)
            following = next((k for k in original[i + 1 :] if k is not None), None)
            moved = dest.body[j]
            if previous is not None and j < previous:
                target = dest.body[previous].end_lineno
            elif following is not None and following < j:
                target = dest.body[following].lineno - 1
            else:
                continue
            if not scope and any(
                isinstance(n, ast.Name) and n.id == node.name
                for stmt in dest.body[:j]
                for n in ast.walk(stmt)
            ):
                continue
            yield name, node, moved, target


def python_move(old, new, path, total):
    """Rebuild the new file with the definition at its old neighbour.
    Keep executable additions ahead of it and compare both programs."""
    a, b = list(BytesIO(old)), list(BytesIO(new))
    hidden, notes, shown = set(), [], []
    cursor = 0
    for name, node, moved, target in candidates(old, new):
        if target > moved.lineno and node.end_lineno == len(a) and len(name) == 1:
            target = len(b)
        lines = a[node.lineno - 1 : node.end_lineno]
        actual = b[moved.lineno - 1 : moved.end_lineno]
        if b"".join(lines).removesuffix(b"\n") != b"".join(actual).removesuffix(b"\n"):
            continue
        start = moved.lineno - 1
        end = moved.end_lineno
        if min(start, target) < cursor:
            continue
        if target > start:
            # Keep matching separators with the function so identical body
            # lines in its neighbour do not become the diff's anchor.
            gap = 0
            while (
                gap < min(start - cursor, node.lineno - 1)
                and b[start - gap - 1] == a[node.lineno - gap - 2] == b"\n"
            ):
                gap += 1
            start -= gap
            lines = b[start : start + gap] + lines
            # The new last statement may need a terminator before the old def.
            prefix = b[cursor:start] + b[end:target]
            if not prefix[-1].endswith(b"\n"):
                prefix[-1] += b"\n"
            shown.extend(prefix + lines)
            cursor = target
        else:
            # Pair the surrounding blank unless it carries the only visible
            # change at EOF. The old definition keeps its own terminator.
            if (
                (not old.endswith(b"\n") or new.endswith(b"\n"))
                and start > target
                and b[start - 1] == b"\n"
                and a[node.end_lineno : node.end_lineno + 1] == [b"\n"]
            ):
                start -= 1
                lines.append(b"\n")
            shown.extend(b[cursor:target] + lines + b[target:start])
            cursor = end

        hidden.add(name)
        note = (
            f"# Moved unchanged, not shown: {'.'.join(name)} "
            f"{clean(path, MAX_PATH_SHOWN)}:{node.lineno}-{node.end_lineno} "
            f"to lines {moved.lineno}-{moved.end_lineno}"
        )
        if moved.lineno > 1:
            note += f" (after new lines 1-{moved.lineno - 1})"
        notes.append(note.encode())
    if not notes:
        return None
    shown.extend(b[cursor:])
    if not same_program(b"".join(shown), new, hidden):
        return None
    missing = not old.endswith(b"\n") or not new.endswith(b"\n")
    if missing:
        ending = "Newline" if new.endswith(b"\n") else "No newline"
        notes[-1] += f" ({ending} at end of new file)".encode()
    # Limit context at a moved end so its definition stays out of the patch.
    diff = difflib.diff_bytes(
        difflib.unified_diff, a, shown, n=1 if missing else CONTEXT
    )
    body = []
    for line in list(diff)[2:]:
        body.append(line.removesuffix(b"\n"))
        if not line.endswith(b"\n"):
            body.append(b"\\ No newline at end of file")
    changes = changed(body)
    if len(changes) < len(total) or (
        missing
        and len(changes) == len(total)
        and sum(map(len, changes)) < sum(map(len, total))
    ):
        return notes, body
    return None


def changed(body):
    return [row for row in body if row.startswith((b"+", b"-"))]


def unmoved(patch, names=(), sources=None):
    """Keep the original Git patch unless a verified move saves changed lines."""
    out, kept, total = [], 0, 0
    blocks = re.split(rb"(?m)^(?=diff --git )", patch)
    for i, block in enumerate(filter(None, blocks)):
        if not block:
            continue
        header, marker, rest = block.partition(b"\n@@ ")
        header = header.rstrip(b"\n").split(b"\n")
        body = (marker[1:] + rest).removesuffix(b"\n").split(b"\n") if marker else []
        changes = changed(body)
        total += len(changes)
        path = names[i] if i < len(names) else ""
        if (
            path.endswith(".py")
            and not any(line.endswith(b" /dev/null") for line in header)
            and any(row.startswith(b"-") for row in changes)
            and any(row.startswith(b"+") for row in changes)
        ):
            try:
                move = python_move(*sources(i), path, changes)
            except (
                SyntaxError,
                ValueError,
                UnicodeError,
                RecursionError,
                MemoryError,
            ) as exc:
                header.insert(1, f"# Showing full diff ({type(exc).__name__})".encode())
            else:
                if move:
                    notes, body = move
                    header[1:1] = notes
                    if not body:
                        header = [
                            r for r in header if not r.startswith((b"--- ", b"+++ "))
                        ]
        kept += len(changed(body))
        out += header + body
    return (b"\n".join(out) + b"\n" if out else b""), kept, total
