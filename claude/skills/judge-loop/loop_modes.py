"""Judge modes, areas, the change log and the scorecard."""

# ruff: noqa: F403, F405
from __future__ import annotations

import difflib
import json
import os
import re
from fractions import Fraction

from loop_hunks import unmoved
from loop_results import *

ROW = re.compile(
    r"- r([0-9]{1,4}) \[([a-z-]+) ([A-Z][A-Za-z0-9_-]{0,19})\] "
    r"(fixed|answered|owner): \S.*"
)
NOT_PLAIN = (
    "Refused: {path} is not a plain file of at most "
    f"{size_text(MAX_AREA_FILE)}. "
    "Next: shorten it, then loop.py brief."
)
PATTERN = re.compile(r"[*?\[]")
ROW_FORM = " (a row reads: - r{n} [{key}] fixed|answered|owner: <text>)"
HOLD_NOTE = (
    "note: [{key}] holds the round (a row reads: - r{n} [{key}] answered|owner: <text>)"
)
AREA_NOTE = (
    "note: area {name} in map.md has no notes file ({path}); write it before the "
    "next round"
)
NAME_NOTE = (
    "note: area {name} in map.md cannot be a file name (only letters, digits, '.', "
    "'_', '-' and single spaces, at most 80 characters); rename it in map.md, then "
    "write areas/<new name>.md"
)
AREA_NAME = re.compile(r"[A-Za-z0-9._-]+( [A-Za-z0-9._-]+)*")
WAIT_NOTE = (
    "note: {items} {verb} for the user. Ask in one batch and record the answers "
    "(questions.md, loop.py settle) before the judges run."
)


def work_id(pending):
    return pending.get("commit") or pending.get("sha256", "")


def read_meta(loop, n, role):
    data = loop.read(f"judge/r{n}_{role}.meta", MAX_TEXT_FILE)
    if not data:
        return None
    try:
        meta = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {}
    return meta if isinstance(meta, dict) else {}


def briefed_roles(st):
    """The judges of the pending round that read: every judge not skipped."""
    modes = st["pending"].get("modes", {})
    return [judge for judge in round_judges(st) if modes.get(judge) != "skipped"]


def saved_roles(loop):
    """The roles whose result for the pending round is saved."""
    st = loop.st
    pending = st["pending"]
    if not pending:
        return []
    n, briefed = pending["round"], work_id(pending)
    out = []
    for role in briefed_roles(st):
        meta = read_meta(loop, n, role)
        ok = (
            meta
            and meta.get("round") == n
            and meta.get("briefed") == briefed
            and meta.get("read") in READS
        )
        if ok and os.path.lexists(loop.path(f"judge/r{n}_{role}.json")):
            out.append(role)
    return out


# Modes ------------------------------------------------------------------------


def last_counted(st, role):
    """The latest round in which the role read (full or changes); 0 if none."""
    for rnd in reversed(st["rounds"]):
        if role in rnd["scores"] and rnd.get("modes", {}).get(role) != "skipped":
            return rnd["n"]
    return 0


def same_work(kind, rnd, work):
    """True when a counted round judged this work."""
    if kind == "plan":
        return rnd["plan_sha256"] == work.get("sha256")
    return rnd["commit"] == work.get("commit") and rnd["base_sha"] == work.get(
        "base_sha"
    )


def loop_file(loop, sub):
    """The text of map.md or changes.md, '' without the file."""
    data = read_plain(loop.path(sub), MAX_AREA_FILE)
    if data is False:
        raise Exit(2, NOT_PLAIN.format(path=show_path(f"{loop.rel}/{sub}")))
    return data.decode("utf-8", "replace") if data else ""


def area_path(entry):
    """(path, folder) of one path of an area line, or None."""
    folder = entry.endswith("/")
    path = entry[:-1] if folder else entry
    if not path or len(path) > MAX_AREA_PATH or not SAFE_REL.fullmatch(path):
        return None
    if any(part in (".", "..") for part in path.split("/")):
        return None
    return path, folder


def read_areas(loop):
    """[(paths, roles)] of map.md; None without the file."""
    if not os.path.lexists(loop.path("map.md")):
        return None
    areas = []
    for number, line in enumerate(loop_file(loop, "map.md").split("\n"), 1):
        line = line.removesuffix("\r")
        if not line.strip() or line.lstrip().startswith("#") or line.count("|") != 2:
            continue
        name, paths, roles = (part.strip() for part in line.split("|"))
        entries = [p.strip() for p in paths.split(",")]
        pattern = next((p for p in entries if PATTERN.search(p)), None)
        if pattern is not None:
            shown = re.sub(r"[^A-Za-z0-9._/*?\[\]@+-]", "?", pattern[:MAX_AREA_PATH])
            raise Exit(
                2,
                f"Refused: map.md line {number} has a pattern ({shown}); paths are "
                "files or folders ending in /. Next: write each path as a file or a "
                "folder ending in /, then loop.py brief.",
            )
        paths = [area_path(p) for p in entries]
        roles = [r.strip() for r in roles.split(",")]
        if (
            not name
            or None in paths
            or not all(r in ALL_ROLES or r == "all" for r in roles)
        ):
            raise Exit(
                2,
                f"Refused: map.md line {number} is not an area line. "
                "Next: write it as name | paths | roles, then loop.py brief.",
            )
        areas.append((paths, set(ALL_ROLES) if "all" in roles else set(roles)))
    return areas


def area_names(loop):
    """The names of the area lines of map.md, once each; [] without a readable map."""
    try:
        if not os.path.lexists(loop.path("map.md")):
            return []
        text = loop_file(loop, "map.md")
    except (Exit, OSError):
        return []
    names = []
    for line in text.split("\n"):
        line = line.removesuffix("\r")
        if not line.strip() or line.lstrip().startswith("#") or line.count("|") != 2:
            continue
        name = line.split("|")[0].strip()
        if name and name not in names:
            names.append(name)
    return names


def missing_area_notes(loop):
    """One note per area of map.md without its areas/<name>.md, while unfinished.

    An area whose name is not plain (AREA_NAME, at most 80 characters) gets a
    note to rename it instead, the name shown with every odd character a '?'.
    A warning only: it never refuses and changes no exit code.
    """
    if loop.st["outcome"] not in UNFINISHED:
        return []
    notes = []
    for name in area_names(loop):
        if len(name) > 80 or not AREA_NAME.fullmatch(name):
            notes.append(NAME_NOTE.format(name=shown_value(name)))
            continue
        shown = name
        rel = f"areas/{name}.md"
        try:
            found = os.path.isfile(loop.path(rel))
        except (Exit, OSError):
            found = False
        if not found:
            path = f"{loop.rel}/areas/{shown}.md"
            notes.append(AREA_NOTE.format(name=shown, path=path))
    return notes


def roles_of(path, areas):
    """The roles a changed file belongs to. codex and strongest judge the whole
    work, so every file belongs to them."""
    if areas is None:
        return set(ALL_ROLES)
    found, covered = set(), False
    for paths, roles in areas:
        if any(
            path == p or (folder and path.startswith(p + "/")) for p, folder in paths
        ):
            covered = True
            found |= roles
    return found | set(EXTRA_ROLES) if covered else set(ALL_ROLES)


def changed_names(ctx, commit):
    out = ctx.git.run("diff", "--name-only", "-z", "--no-renames", commit, "HEAD")
    return [os.fsdecode(name) for name in out.stdout.split(b"\0") if name]


def decide_modes(loop, n, moved, work, areas, judges):
    """{judge: mode} of a new round.

    A judge starts from the last round that read every role it covers, by itself
    or by another panel's judges; only a judge that gave that 10 itself is
    skipped. Once the list is closed, a judge at 10 is skipped in every round,
    the last one too, unless the change touched its area or a new blocking item
    was raised."""
    st = loop.st
    if n == 1 or moved:
        return {judge: "full" for judge in judges}
    last = n >= st["budget"]
    closed = bool(st.get("closed"))
    prev = st["rounds"][-1]["n"] if st["rounds"] else 0
    raised = closed and any(
        item["kind"] == "blocking" and item["first"] == prev and effective_open(item)
        for item in st["items"].values()
    )
    changed = {}
    modes = {}
    for judge in judges:
        m = last_seen(st, judge)
        if not m:
            modes[judge] = "full"
            continue
        rnd = st["rounds"][m - 1]
        seen = seen_by(rnd, judge)
        own = judge in seen
        ten = all(rnd["scores"][other] == 10 for other in seen)
        full = all(rnd.get("read", {}).get(other, "full") == "full" for other in seen)
        if any(rnd.get("read", {}).get(other) == "part" for other in seen):
            modes[judge] = "full"
        elif own and ten and full and same_work(loop.kind, rnd, work):
            modes[judge] = "skipped"
        elif st.get("final"):
            modes[judge] = "full"
        elif own and ten and loop.kind == "build" and (closed or not last):
            if rnd["commit"] not in changed:
                changed[rnd["commit"]] = changed_names(loop.ctx, rnd["commit"])
            mine = set(covers(judge))
            hit = any(mine & roles_of(p, areas) for p in changed[rnd["commit"]])
            modes[judge] = "changes" if hit or raised else "skipped"
        else:
            modes[judge] = "changes"
    if all(mode == "skipped" for mode in modes.values()):
        raise Exit(
            2,
            "Refused: no judge has anything to read. "
            "Next: tell the user; loop.py abandon, then loop.py start again.",
        )
    return modes


def skip_line(loop, role, work):
    m = last_counted(loop.st, role)
    rnd = loop.st["rounds"][m - 1]
    why = (
        "the work is unchanged"
        if same_work(loop.kind, rnd, work)
        else "nothing in its area changed"
    )
    return f"{role}: skipped, 10 in round {m}, {why}"


# The change log ----------------------------------------------------------------


def change_rows(loop):
    """[(round, role, id, kind)] of the rows of changes.md that have the form."""
    rows = []
    for line in loop_file(loop, "changes.md").split("\n"):
        hit = ROW.fullmatch(line.removesuffix("\r"))
        if hit and hit.group(2) in ALL_ROLES:
            rows.append((int(hit.group(1)), hit.group(2), hit.group(3), hit.group(4)))
    return rows


def counting_rows(st, rows, role):
    """The rows that count for a role: marked with its last counted round or a
    later one, up to the last round counted. A row of a round not counted yet
    does not count."""
    m = last_seen(st, role)
    top = st["rounds"][-1]["n"] if st["rounds"] else 0
    mine = covers(role)
    return [r for r in rows if r[1] in mine and m and m <= r[0] <= top]


def print_notes(st, rows):
    """The notes before the first brief of a round: missing rows, waiting items.
    True when items wait for the user."""
    waiting = set()
    form = ROW_FORM
    for key, item in st["items"].items():
        if not effective_open(item):
            continue
        role, _, item_id = key.partition(":")
        mine = [r for r in counting_rows(st, rows, role) if r[2] == item_id]
        if not mine:
            key_text = f"{role} {item_id}"
            row = form.format(n=len(st["rounds"]), key=key_text)
            say(f"note: no changes.md row for [{key_text}]{row}")
            form = ""
        if any(r[3] == "owner" for r in mine):
            waiting.add(key)
    if waiting:
        k = len(waiting)
        say(
            WAIT_NOTE.format(items=count(k, "item"), verb="waits" if k == 1 else "wait")
        )
    return bool(waiting)


# Diffs ------------------------------------------------------------------------


DIFF_CUT = f"----- the diff is cut here at {size_text(MAX_DIFF)} -----\n".encode()


def cut_diff(body):
    if len(body) > MAX_DIFF:
        return body[:MAX_DIFF] + b"\n" + DIFF_CUT
    return body


def diff_text(ctx, base, head):
    """The changed files, then the diff of base..head, cut at 2 MB."""
    rows, _ = changed_rows(ctx, base, head, sep="..")
    out = ["Changed files (added deleted path):"]
    for path, added, deleted in rows:
        shown = clean(path, 4096)
        mark = " (name cleaned)" if shown != path else ""
        counts = f"{added} {deleted}" if added is not None else "- -"
        out.append(f"{counts} {shown}{mark}")
    out.append("")
    body = ctx.git.capped("diff", *DIFF_FLAGS, base, head, limit=MAX_DIFF)
    return "\n".join(out).encode() + b"\n" + cut_diff(body)


HUNKS_HEAD = (
    "# Moved lines are left out: {kept} of {total} changed lines kept. "
    "The full diff: {full}"
)


def hunks_text(ctx, base, head, full):
    """hunks.patch: the diff of base..head with five lines of context, without
    the lines that only moved; its first line names the full diff."""
    body = ctx.git.capped("diff", *DIFF_FLAGS, "-U5", base, head, limit=MAX_DIFF)
    patch, kept, total = unmoved(body[:MAX_DIFF])
    first = HUNKS_HEAD.format(kept=kept, total=total, full=full)
    out = first.encode() + b"\n" + patch
    if len(body) > MAX_DIFF:
        out += DIFF_CUT
    return out


def write_delta(loop, role, n):
    """The delta of a changes judge: since the last round that read its roles."""
    st = loop.st
    m = last_seen(st, role)
    if loop.kind == "build":
        data = diff_text(loop.ctx, st["rounds"][m - 1]["commit"], "HEAD")
    else:
        old = loop.text(f"plan.r{m}.md").splitlines(keepends=True)
        new = loop.text("plan.md").splitlines(keepends=True)
        data = cut_diff(
            "".join(difflib.unified_diff(old, new, f"plan.r{m}.md", "plan.md")).encode(
                "utf-8"
            )
        )
    loop.write(f"judge/r{n}_{role}.delta.diff", data)


# Tokens and the scorecard -----------------------------------------------------


def whole(value, flag):
    """A token number of the command line, or None without the flag."""
    if value is None:
        return None
    if re.fullmatch(r"[0-9]{1,10}", value) and int(value) <= MAX_TOKENS:
        return int(value)
    raise Exit(
        2,
        f"Refused: {flag} takes a whole number from 0 to 1000000000. "
        "Next: the same command with the number, or without the flag.",
    )


def doubled(rnd):
    """The sum of a round's scores times 2: a whole number, as steps are 0.5."""
    return round(sum(rnd["scores"].values()) * 2)


def doubled_mean(rnd):
    """A round's average times 2, exact: rounds of different panel sizes (six
    roles, three combined judges, a T3 judge added) compare by their means."""
    return Fraction(doubled(rnd), len(rnd["scores"]))


def low_gain(now, before, panel_size):
    """True when the average rose by less than 0.2 (a fall counts)."""
    return (now - before) * 5 < 2 * panel_size


def stall_base(st, kind, build):
    """The doubled mean a new round of this panel is held against for the stall
    count (low_gain with a panel size of 1), or None: in a build loop the best
    earlier round of the same panel, so scores that swing up and down still
    stall; in a plan loop the round before when it had the same panel."""
    if not build:
        last = st["rounds"][-1] if st["rounds"] else None
        return doubled_mean(last) if last and panel_of(st, last) == kind else None
    mine = (doubled_mean(r) for r in st["rounds"] if panel_of(st, r) == kind)
    return max(mine, default=None)


def gain_text(now, before, panel_size):
    diff = now - before
    hundredths = abs(diff) * 50 // panel_size
    sign = "-" if diff < 0 else "+"
    return f"{sign}{hundredths // 100}.{hundredths % 100:02d}"


def tokens_text(rnd):
    modes = rnd.get("modes", {})
    read = [r for r in rnd["scores"] if modes.get(r) != "skipped"]
    have = [rnd.get("tokens", {})[r] for r in read if r in rnd.get("tokens", {})]
    if not have:
        return "not given"
    if len(have) < len(read):
        return f"{sum(have)} ({len(have)} of {len(read)} judges)"
    return str(sum(have))


def scorecard_line(st, rnd):
    """One round of the scorecard; the gain is against the round before when the
    same panel judged it. A full-panel loop names the panel of each round."""
    kind = panel_of(st, rnd)
    name = f"r{rnd['n']} ({kind} panel)" if combines(st) else f"r{rnd['n']}"
    head = f"{name}: average {average_text(rnd['average'])}"
    before = st["rounds"][rnd["n"] - 2] if rnd["n"] > 1 else None
    if before is not None and panel_of(st, before) == kind:
        gain = gain_text(doubled_mean(rnd), doubled_mean(before), 1)
        head += f" (gain {gain})"
    scores = rnd["scores"]
    judges = ", ".join(
        f"{role} {score_text(scores[role])} {judge_mode(rnd, role)}"
        for role in in_order(st, scores)
    )
    counts = rnd.get("items", {"open": 0, "closed": 0, "new": 0})
    fix = rnd.get("fix_tokens")
    return (
        f"{head} | {judges} | items: {counts['open']} open, {counts['closed']} "
        f"closed, {counts['new']} new | judge tokens: {tokens_text(rnd)} | "
        f"fix tokens: {'not given' if fix is None else fix}"
    )


def write_scorecard(loop):
    lines = [scorecard_line(loop.st, rnd) for rnd in loop.st["rounds"]]
    loop.write("scorecard.md", "\n".join(lines) + "\n")


def pending_line(st):
    pending = st["pending"]
    modes = pending.get("modes", {})
    models = pending.get("models", {})
    judges = round_judges(st)
    roles = ", ".join(
        f"{judge} {modes.get(judge, 'full')}"
        + (f" on {models[judge]['model']}" if judge in models else "")
        for judge in judges
    )
    name = f"Pending round {pending['round']}"
    if combines(st):
        name += f" ({panel_kind(judges)} panel)"
    return f"{name}: {roles}"


def judged_line(st, rnd):
    """Which model judged a round and why: the judges grouped by model and why."""
    models = rnd.get("models") or {}
    groups = {}
    for role in [r for r in judges_of(st, rnd.get("panel")) if r in models]:
        entry = models[role]
        groups.setdefault((entry["model"], clean(entry["why"])), []).append(role)
    text = "; ".join(
        f"{', '.join(roles)} on {model} ({why})"
        for (model, why), roles in groups.items()
    )
    return f"r{rnd['n']} judged by: {text or 'not recorded'}"
