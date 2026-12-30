"""Marks and field names for lines left out of an export."""

from __future__ import annotations

MAX_PLACES = 100  # named in one line of the report


def withheld(text):
    return "[withheld]" if len(text) >= 10 else "***"[: len(text)]


def report(lines, names):
    """One line for each file of `names` with what was withheld from it."""
    for name in names:
        fields, count = {}, 0
        for field, line, reason in lines:
            if field == name or field.startswith((name + ".", name + "[")):
                where = fields.setdefault(reason, {}).setdefault(field, [])
                if where and where[-1][1] == line - 1:
                    where[-1][1] = line
                else:
                    where.append([line, line])
                count += 1
        if not count:
            continue
        said = []
        for reason, found in fields.items():
            places = [
                f"{field[len(name) :].lstrip('.')} "
                f"{f'line {a}' if a == b else f'lines {a}-{b}'}".strip()
                for field, where in found.items()
                for a, b in where
            ]
            more = len(places) - MAX_PLACES
            tail = f" and {more} more places" if more > 0 else ""
            said.append(f"{reason} in {', '.join(places[:MAX_PLACES])}{tail}")
        noun = "line" if count == 1 else "lines"
        yield f"Withheld from {name}: {count} {noun}, {'; '.join(said)}"


def field_name(key, i):
    # Only schema fields belong in a diagnostic, never arbitrary keys.
    safe = {
        "rounds",
        "criteria",
        "notes",
        "items",
        "problem",
        "text",
        "extra",
        "open",
        "title",
        "detail",
        "tester",
        "summary",
    }
    return key if key in safe else f"value[{i}]"


def fields(value, path="text"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from fields(item, f"{path}[{i}]")
    elif isinstance(value, dict):
        for i, (key, item) in enumerate(value.items()):
            yield f"{path}.key[{i}]", key
            field = field_name(key, i)
            yield from fields(item, f"{path}.{field}")
