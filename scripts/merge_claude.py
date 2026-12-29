"""Preserve local Markdown when replacing the user instructions."""

import json
import os
import re
import subprocess
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

LOCAL = "## Local"
TEMPLATE = "claude/CLAUDE.md.template"
ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]+|$)")
MARK = re.compile(r" {0,3}(=+|-+)[ \t]*$")
ITEM = re.compile(r"\s*(?:[-+*]|\d+[.)])(?:[ \t]|$)|\s*>")
FENCE = re.compile(r"\s*(`{3,}(?=[^`]*$)|~{3,})")
CODE = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)")
PRE = re.compile(r"\s*<pre\b", re.I)


def table_start(lines, i):
    return (
        i + 1 < len(lines)
        and "|" in lines[i]
        and "|" in lines[i + 1]
        and re.fullmatch(r"[ |:\t-]*-[ |:\t-]*", lines[i + 1])
    )


def blocks(lines, generated=()):
    """Yield start, exclusive end, rank (None for open blocks), kind."""
    i, n = 0, len(lines)
    while i < n:
        s = lines[i]
        j, rank, kind = i + 1, 0, "text"
        heading = ATX.match(s)
        fence = FENCE.match(s)
        if not s.strip():
            kind = "blank"
        elif fence:
            kind = "fence"
            mark = fence[1]
            while j < n and not (
                len(lines[j].strip()) >= len(mark)
                and set(lines[j].strip()) == set(mark)
            ):
                # A local opener must not absorb installed rules while
                # looking for a closing marker in a later example.
                if j in generated and (i not in generated or FENCE.match(lines[j])):
                    break
                j += 1
            if j < n and set(lines[j].strip()) == set(mark):
                j += 1
            else:
                j, rank = i + 1, None
        elif PRE.match(s):
            kind = "pre"
            while j < n and "</pre>" not in lines[j - 1].lower():
                j += 1
            if "</pre>" not in lines[j - 1].lower():
                j, rank = i + 1, None
        elif s.rstrip() == "---" and j < n and re.match(r"[\w.-]+:\s", lines[j]):
            kind = "front"
            while j < n and lines[j].rstrip() not in ("---", "..."):
                j += 1
            j = j + 1 if j < n else i + 1
        elif table_start(lines, i):
            kind = "table"
            j += 1
            while (
                j < n
                and "|" in lines[j]
                and not ATX.match(lines[j])
                and not table_start(lines, j)
            ):
                j += 1
        elif (
            "<!--" in s
            and not s.startswith(("    ", "\t"))
            and "<!--" in CODE.sub("", s)
        ):
            kind = "comment"
            rank = len(heading[1]) if heading else 0
            rest = CODE.sub("", s)
            while "<!--" in rest:
                rest = rest.split("<!--", 1)[1]
                while "-->" not in rest and j < n:
                    if j in generated and ATX.match(lines[j]):
                        break
                    rest = lines[j]
                    j += 1
                if "-->" not in rest:
                    j, rank = i + 1, None
                    break
                rest = CODE.sub("", rest.split("-->", 1)[1])
        elif heading:
            rank = len(heading[1])
        elif ITEM.match(s):
            kind = "list"
        elif not MARK.match(s) and not s.startswith(("    ", "\t")):
            while j < n and lines[j].strip():
                line = lines[j]
                mark = MARK.match(line)
                if mark:
                    rank = 1 if mark[1][0] == "=" else 2
                    j += 1
                    break
                if (
                    ATX.match(line)
                    or ITEM.match(line)
                    or FENCE.match(line)
                    or PRE.match(line)
                    or "<!--" in line
                    or "|" in line
                    or line.startswith(("    ", "\t"))
                ):
                    break
                j += 1
        yield i, j, rank, kind
        i = j


def is_local(lines, block):
    i, j, rank, _ = block
    return rank == 2 and (
        re.fullmatch(r" {0,3}##[ \t]+Local(?:[ \t]+#+)?[ \t]*", lines[i])
        or (j == i + 2 and lines[i].strip() == "Local")
    )


def matched(old, installed, raw):
    """Match occurrences in order, allowing for generated identity fields."""
    old = [s.rstrip() for s in old]
    raw = [s.rstrip() for s in raw]
    if "# User-Level Instructions" not in old:
        return set()
    normalized = old.copy()
    for i, line in enumerate(old):
        if (
            line == "# User-Level Instructions"
            and old[i + 1 : i + 2] == [""]
            and old[i + 3 : i + 4] == [""]
            and re.fullmatch(r"Identity: [^<>]* <[^<>\s]*>\.", old[i + 2])
        ):
            normalized[i + 2] = "Identity: ${USER_NAME} <${USER_EMAIL}>."
        if (
            line == "## User Identity"
            and i + 3 < len(old)
            and not old[i + 1]
            and re.fullmatch(r"- Name: .+", old[i + 2])
            and re.fullmatch(r"- Email: \S+@\S+", old[i + 3])
        ):
            normalized[i + 2 : i + 4] = [
                "- Name: ${USER_NAME}",
                "- Email: ${USER_EMAIL}",
            ]
    canonical = {line.rstrip(): raw[i] for i, line in enumerate(installed[: len(raw)])}
    indices = [i for i, s in enumerate(old) if s.strip()]
    # Align sections in file order before matching occurrences. Prefer
    # a real heading over a copy in an example or a table.
    titles = [i for i, _, rank, _ in blocks(old) if rank == 2]
    counts = Counter(old[i] for i in titles)
    anchors = {old[i]: i for i in titles if counts[old[i]] == 1}
    sections = {}
    key = -1
    for line in raw:
        if line in anchors:
            key = anchors[line]
        if line:
            sections.setdefault(key, []).append(line)
    expected = [s for key in sorted(sections) for s in sections[key]]
    matcher = SequenceMatcher(
        None,
        expected,
        [canonical.get(normalized[i], normalized[i]) for i in indices],
        autojunk=False,
    )
    return {
        indices[i]
        for _, start, size in matcher.get_matching_blocks()
        for i in range(start, start + size)
    }


def content(lines):
    return Counter(s for s in lines if s)


def merge(old, installed, raw, kit):
    generated = matched(old, installed, raw)
    parts = list(blocks(old, generated))
    locals_ = [b for b in parts if is_local(old, b)]
    if len(locals_) > 1:
        raise ValueError("multiple Local headings")
    start, stop = locals_[0][:2] if locals_ else (len(old), len(old))
    marker = old[start:stop] or [LOCAL]
    # Local normally ends the kit. Only consume a continuation when a
    # matched section follows the marker, never isolated matching rows.
    early = any(i >= stop and i in generated and rank for i, _, rank, _ in parts)
    if not early:
        generated = {i for i in generated if i < start}

    # A line diff can pair a closing delimiter with the next example's
    # closer. Match complete fences instead, consuming each kit block once.
    def example(lines, i, j):
        return tuple(line.rstrip() for line in lines[i:j])

    fences = Counter(
        example(installed, i, j)
        for i, j, rank, kind in blocks(installed)
        if kind == "fence" and rank == 0
    )
    for i, j, rank, kind in parts:
        if kind == "fence" and rank == 0:
            key = example(old, i, j)
            if fences[key] and generated.intersection(range(i, j)):
                generated.update(range(i, j))
                fences[key] -= 1
            else:
                generated.difference_update(range(i, j))

    # Keep whole examples, including any lines identical to kit lines.
    for i, j, rank, kind in parts:
        if kind in ("table", "pre", "front", "comment") or (rank and j > i + 1):
            hits = generated.intersection(range(i, j))
            if hits and len(hits) != sum(bool(s.strip()) for s in old[i:j]):
                if kind == "table" and i in hits and i + 1 in hits:
                    continue  # additions to the installed table
                if i in hits or any(ATX.match(old[k]) for k in hits):
                    raise ValueError("a block overlaps kit instructions near " + old[i])
                generated.difference_update(hits)

    # Collect independent trees. Roots of greater numeric rank must come
    # first, otherwise Markdown would make them children of earlier roots.
    plain, kept, opened, roots, named = [], [], [], [], []
    front = []
    group, root, local = plain, 7, False
    headings = {}
    unfinished = set()
    for i, j, rank, kind in parts:
        if i == start:
            group, root, local = kept, 7, True
            continue
        if rank and i in generated:
            group, root, local = plain, 7, False
        if kind == "blank" and not old[i]:
            continue
        # Keep a complete example beyond the intervening kit rules
        # separate from the unfinished example that must go last.
        if (
            group is opened
            and kind == "fence"
            and rank == 0
            and opened
            and generated.intersection(range(opened[-1] + 1, i))
        ):
            group = plain
        if rank is None:
            if group is kept or group is plain:
                group = opened
            elif group is not opened:
                unfinished.add(group[0])
        if rank and i not in generated:
            headings[i] = (rank, old[i])
            # Heading-like text after an unclosed fence belongs to that
            # example until the next installed section or Local boundary.
            if (
                group is not opened
                and (not group or group[0] not in unfinished)
                and rank <= root
            ):
                group, root = [], rank
                roots.append((rank, local, group))
        for k in range(i, j):
            if k in generated:
                continue
            dest = group
            if kind == "front" and (group is plain or group is kept):
                dest = front
            dest.append(k)
            delimiter = kind == "fence" and j - i > 2 and k in (i, j - 1)
            if not local and old[k].strip() and not delimiter:
                named.append(old[k])

    # Move a section with an unfinished example as a unit. The parent
    # check below rejects an order that would silently reparent a heading.
    ordered = sorted(roots, key=lambda x: (x[2][0] in unfinished, -x[0], x[1]))
    indices = kept + plain + front
    for _, _, group in ordered:
        indices.extend(group)
    indices.extend(opened)
    body = []
    last = -1
    for k in indices:
        if body and last + 1 != k:
            gap = old[last + 1 : k]
            body.extend(gap if gap and not any(s.strip() for s in gap) else [""])
        body.append(old[k])
        last = k
    result = kit + [""] + marker
    if locals_ and not early and not named and not plain:
        result.extend(old[stop:])
    elif body:
        result.extend([""] + body)
    own = [s for i, s in enumerate(old) if i not in generated and not start <= i < stop]
    if result[: len(kit)] != kit or content(result[len(kit) :]) != content(
        marker
    ) + content(own):
        raise ValueError("line counts changed")
    parsed = list(blocks(result))
    if sum(bool(is_local(result, b)) for b in parsed) != 1:
        raise ValueError("Local heading is ambiguous")
    # Each independent tree must close the preceding root. Within each
    # tree the same sequence of titles and ranks gives the same parents.
    for i in range(1, len(ordered)):
        rank, _, first = ordered[i - 1]
        following, _, second = ordered[i]
        if rank < following:
            raise ValueError(f"check heading parents {old[first[0]]}, {old[second[0]]}")
    expected = [headings[k] for k in indices if k in headings]
    actual = [
        (rank, result[i]) for i, _, rank, _ in parsed if i > len(kit) + 1 and rank
    ]
    if actual != expected:
        names = dict.fromkeys(s for _, s in expected + actual)
        raise ValueError("check heading parents " + ", ".join(names))
    return result, named, any(not local for _, local, _ in roots), early


def render(text, home):
    text = text.replace("${CLAUDE_HOME}", home)
    for key in ("USER_NAME", "USER_EMAIL"):
        # A Git identity occupies one line, even with a multiline override.
        text = text.replace("${" + key + "}", " ".join(os.environ[key].splitlines()))
    return text


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    old_path, new_path, repo, bak = sys.argv[1:]
    home = os.environ["CLAUDE_HOME"]
    template = Path(repo, TEMPLATE).read_text(encoding="utf-8")
    rendered = render(template, home)
    try:
        data = Path(old_path).read_bytes() if os.path.isfile(old_path) else b""
    except OSError as exc:
        sys.exit(
            f"[install][error] cannot read {old_path} ({exc.strerror}); it is untouched"
        )
    newline = "\r\n" if data.partition(b"\n")[0].endswith(b"\r") else "\n"
    text = data.decode("utf-8-sig", "surrogateescape").replace("\r\n", "\n")
    old = (text[:-1] if text.endswith("\n") else text).split("\n") if text else []

    def git(*args, data=None):
        return subprocess.run(
            ["git", "-C", repo, *args],
            input=data,
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout

    guessed = False  # no older template to compare with: kept lines may be the kit's

    def previous_template():
        nonlocal guessed

        # Compare unchanged instructions, ignoring generated fields.
        # Count both missing and extra lines. With fewer matches than missing
        # lines, a file of the user's own (the empty template) fits better.
        def fixed(lines):
            return {s.rstrip() for s in lines if s.strip() and "${" not in s}

        content = fixed(old)
        if "# User-Level Instructions" not in content:
            return template

        def differences(text):
            lines = text.replace("${CLAUDE_HOME}", installed_home(text)).splitlines()
            return len(fixed(lines) ^ content)

        # Prefer the recorded base on ties. A restored backup can have a
        # different base, even with an intact installation manifest.
        candidates = []
        try:
            with open(
                os.path.join(home, "pipelinekit", "manifest.json"), encoding="utf-8"
            ) as f:
                manifest = json.load(f)
            if not isinstance(manifest, dict):
                manifest = {}
            commit = manifest.get("claude_commit", manifest.get("commit"))
            if re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", str(commit)):
                installed = git("cat-file", "blob", f"{commit}:{TEMPLATE}").decode()
                if differences(installed) < len(content):
                    # Only skip history for an intact prefix. Older kits
                    # can contain every current line plus retired rules.
                    prefix = render(installed, installed_home(installed)).splitlines()
                    end = len(prefix)
                    if old[:end] == prefix and (
                        len(old) == end or old[end : end + 2] == ["", LOCAL]
                    ):
                        return installed
                    candidates.append(installed)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

        # No usable manifest (an early install or a restored file). Look for
        # one matching version, never the union of every historical rule.
        try:
            objs = git("rev-list", "--all", "--objects", "--", TEMPLATE).splitlines()
            blobs = [o.split()[0] for o in objs if o.endswith(b" " + TEMPLATE.encode())]
            data = git("cat-file", "--batch", data=b"\n".join(blobs) + b"\n")
        except (OSError, subprocess.SubprocessError):
            guessed = not candidates
            return candidates[0] if candidates else template
        guessed = not candidates
        candidates.extend(["", template])
        at = 0
        while at < len(data):
            nl = data.find(b"\n", at)
            head = data[at:nl].split() if nl >= 0 else []
            if len(head) != 3 or head[1] != b"blob":
                break
            size = int(head[2])
            candidates.append(data[nl + 1 : nl + 1 + size].decode("utf-8", "replace"))
            at = nl + 1 + size + 1
        guessed = guessed and all(c == template for c in candidates[2:])
        return min(candidates, key=differences)

    def installed_home(text):
        # A moved install can still name its original directory. Recover it
        # only from a field in place between the same two template lines, not
        # from a standalone import with a familiar suffix.
        lines = text.splitlines()
        token = "${CLAUDE_HOME}"
        for i in range(1, len(lines) - 1):
            if lines[i].count(token) != 1:
                continue
            prefix, suffix = lines[i].split(token)
            for j in range(1, len(old) - 1):
                line = old[j]
                if line.startswith(prefix) and line.endswith(suffix):
                    path = line[len(prefix) : len(line) - len(suffix)]
                    if path and old[j - 1 : j + 2] == [
                        s.replace(token, path) for s in lines[i - 1 : i + 2]
                    ]:
                        return path
        return home

    previous = previous_template()
    installed = render(previous, installed_home(previous)).split("\n")
    current = rendered.rstrip("\n").split("\n")
    output = Path(new_path)

    def encode(lines):
        return (newline.join(lines) + newline).encode("utf-8", "surrogateescape")

    try:
        result, named, headed, early = merge(
            old, installed, previous.split("\n"), current
        )
        second, *_ = merge(result, current, template.split("\n"), current)
        if encode(result) != encode(second):
            raise ValueError("a second install would change the file")
    except ValueError as exc:
        output.write_bytes(encode(current))
        reason = "".join(c if c.isprintable() else "?" for c in str(exc))
        print(
            f"CLAUDE.md: {reason}. Kept the original untouched "
            f"and wrote the new kit to {old_path}.new"
        )
        return 2
    output.write_bytes(encode(result))
    if early:
        print("CLAUDE.md: moved Local after the kit sections.")
    if b"\r\n" in data and b"\n" in data.replace(b"\r\n", b""):
        print("CLAUDE.md: mixed line endings now match the first line.")
    have = {line.rstrip() for line in old}
    kit = "# User-Level Instructions" in have
    # Kit lines of the replaced template that the old file lacks: edited or deleted.
    edited = kit and any(
        line.strip() and "${" not in line and line.rstrip() not in have
        for line in previous.splitlines()
    )
    if named:

        def shown(line):
            line = "".join(ch if ch.isprintable() else "?" for ch in line.strip())
            return "'" + (line if len(line) <= 80 else line[:77] + "...") + "'"

        names = ", ".join(shown(line) for line in named[:5])
        more = f" and {len(named) - 5} more" if len(named) > 5 else ""
        many = len(named) != 1
        back = (
            (
                " The kit lines your file lacked are back in their sections; "
                "where a kept line "
                "is your edit of one, delete the version you do not want."
            )
            if edited
            else ""
        )
        under = (
            (
                " Lines that were under a heading of your own moved with it "
                "and are still "
                "under it."
            )
            if headed
            else ""
        )
        older = (
            (
                " Some may be rules of an older kit release: "
                "this checkout has no history "
                "to tell them apart."
            )
            if guessed
            else ""
        )
        print(
            f"CLAUDE.md: kept {len(named)} line{'s' * many} of yours that "
            "the kit's template "
            f"does not have; {'they are' if many else 'it is'} now under '{LOCAL}' "
            "at the end of "
            f"the file (the old file is in {bak}): {names}{more}.{under}{back}{older}"
        )


if __name__ == "__main__":
    minimum = (3, 9)
    if sys.version_info < minimum:
        sys.exit("Python 3.9 or newer is required (python3 on PATH)")
    sys.exit(main())
