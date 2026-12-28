"""The closed list of loop.py: later items, followups.md, close --from, and the
scope lines of the project's CLAUDE.md."""

# ruff: noqa: F403, F405
from __future__ import annotations

import fnmatch
import json
import os
import re

from loop_stack import *

FOLLOWUPS = "followups.md"
ITEM_FIELDS = ("problem", "evidence", "fix", "check")

# The closed list --------------------------------------------------------------

BLOCKING_KINDS = (
    "a security hole, money or data loss, a failing test, or something the fix broke"
)
CLOSED_HEAD = (
    "The list is closed since round {k}: re-check only your open items below and "
    f'raise a new blocking item (label "blocker") only for {BLOCKING_KINDS}.'
)
NEW_ITEMS = (
    f'an item that is blocking (label "blocker": {BLOCKING_KINDS}) or {SERIOUS_WORDS}'
)
# A loop whose items say what they are about: a serious one may still be raised.
CLOSED_HEAD_ABOUT = (
    "The list is closed since round {k}: re-check only your open items below and "
    f"raise a new item only when it is {NEW_ITEMS}."
)
EMPTY_LIST_ABOUT = f"Your open list is empty: give 10 unless you find {NEW_ITEMS}."
OPEN_LIST = "Your open items, word for word:"
EMPTY_LIST = (
    "Your open list is empty: give 10 unless you find a new blocking item (label "
    '"blocker").'
)
CLOSED_CHANGES = (
    "Start from your open items and the delta. Read the delta once and what it "
    "touches; for a single fact outside it, search first and read those lines. A 10 "
    "may come from this read: the full read before the loop ends has a final round "
    "of its own."
)
# A loop that ends as soon as no serious item is left has no such round.
CLOSED_CHANGES_CAP = CLOSED_CHANGES.partition(": the full read")[0] + "."
# Which read a 10 of a closed round needs, by the read of the brief: check_result
# holds the same rule.
TEN_FROM_CHANGES = (
    'with the list closed a 10 from "read": "changes" counts, a 10 from "part" does '
    "not."
)
TEN_FROM_FULL = (
    'this brief asks for the whole work, so a 10 counts only with "read": "full", '
    "with the list closed too; a score that only later items lower counts as a 10."
)
LATER_SCHEMA = (
    '"later" (optional, with the list closed): a list of items with the fields of an '
    "improvement, labelled should or nit, counted in the 50 items. An improvement "
    "whose id is not one of "
    "your open items is a later item too. A later item never lowers your score; "
    f"{TEN_FROM_CHANGES}"
)
LATER_SCHEMA_ABOUT = LATER_SCHEMA.replace(
    "your open items is a later item too.",
    f"your open items is a later item too, unless it is {SERIOUS_WORDS}: then it "
    "stays in the list and holds the loop open.",
)
CLOSED_NOW_ABOUT = (
    f"List closed in round {{n}}: no open item is blocking or {SERIOUS_WORDS}. From "
    "now on a judge re-checks only its open items and raises only new items of those "
    "kinds; every other gap goes to {rel}/followups.md."
)
CLOSED_NOW = (
    "List closed in round {n}: no blocking item is open. From now on a judge "
    "re-checks only its open items and raises only new blocking items; every other "
    "gap goes to {rel}/followups.md."
)
PAST_BUDGET = "Past the budget: this loop is judged to 10; round {n} added."
# The one extra round of a loop with a round budget, by why it is added.
ONE_MORE = {
    "money": "One more round: a blocking item about money is left after round "
    f"{DEFAULT_BUDGET}; round {{n}} is the last one.",
    "t3": "One more round: T3 was first called in the last round; round {n} is the "
    "last one.",
}


def later_schema(mode, about=False):
    """The rule for "later" in a closed brief, with the read its 10 needs."""
    text = LATER_SCHEMA_ABOUT if about else LATER_SCHEMA
    return text.replace(TEN_FROM_CHANGES, TEN_FROM_FULL) if mode == "full" else text


def closed_asks(path, about=False):
    """The three things a judge answers once the list is closed."""
    new = (
        f'2. New blocking items, under "blocking" with the label "blocker": only '
        f"{BLOCKING_KINDS}."
    )
    if about:
        new += f' A new item {SERIOUS_WORDS} that does not block: under "improvements".'
    return [
        "Answer three things:",
        "1. Which of these items are still open: raise each again under its id and "
        'name it in "still_open"; an item you do not raise again is closed.',
        new,
        f'3. Later items, under "later": every other gap. They go to {path} as '
        "follow-ups; they do not lower your score and do not keep the loop open. Do "
        "not repeat what that file holds.",
        "With nothing still open and no new item under 2, give 10."
        if about
        else "With nothing still open and no new blocking item, give 10.",
    ]


def own_open(st, judge):
    """[(id as the judge names it, item)] of a judge's open items, blocking first."""
    mine = covers(judge)
    out = []
    for key, item in st["items"].items():
        role, _, bare = key.partition(":")
        if role in mine and effective_open(item):
            out.append((key if is_combined(judge) else bare, item))
    return sorted(out, key=lambda pair: pair[1]["kind"] != "blocking")


def open_lines(pairs, about):
    """The open items of a judge, word for word."""
    lines = []
    for shown, item in pairs:
        what = f", about {item['about']}" if about else ""
        lines.append(f"- [{shown}] {item['kind']}{what}")
        lines += [
            f"  {field}: {clean(item[field], MAX_FIELD)}"
            for field in ITEM_FIELDS
            if item.get(field)
        ]
    return lines


def closed_prompt(loop, judge):
    """The lines of a brief that hold the closed list of one judge."""
    st = loop.st
    about = new_loop(st)
    head = CLOSED_HEAD_ABOUT if about else CLOSED_HEAD
    lines = [head.format(k=st["closed"])]
    mine = own_open(st, judge)
    if mine:
        lines += [OPEN_LIST, *open_lines(mine, about)]
    else:
        lines.append(EMPTY_LIST_ABOUT if about else EMPTY_LIST)
    return lines + closed_asks(f"{loop.rel}/{FOLLOWUPS}", about)


def add_later(st, judge, entries, n):
    """Keep separate IDs for the same problem and new problems under a reused ID.

    A new problem under an ID a later item already has gets the next free
    `<id>-N`, so that settle and the reports name each one apart; `raised_as`
    keeps the judge's ID to match a repeat of it.
    """
    if not entries:
        return
    later = st.setdefault("later", [])
    have = {(e["role"], e.get("raised_as", e["id"]), e["problem"]): e for e in later}
    taken = {(e["role"], e["id"]) for e in later}
    for entry in entries:
        if is_combined(judge):
            role, _, bare = entry["id"].partition(":")
        else:
            role, bare = judge, entry["id"]
        key = (role, bare, entry["problem"])
        saved = have.get(key)
        if saved is None:
            saved = {"round": n, "judge": judge, "role": role, "id": bare}
            k = 1
            while (role, saved["id"]) in taken:
                k += 1
                suffix = f"-{k}"
                saved["id"] = bare[: 20 - len(suffix)] + suffix
            if saved["id"] != bare:
                saved["raised_as"] = bare
            taken.add((role, saved["id"]))
            saved.update({field: entry.get(field, "") for field in ITEM_FIELDS})
            if "pr" in entry:
                saved["pr"] = entry["pr"]
            later.append(saved)
            have[key] = saved
        for field in ("owner_kind", "about"):
            if field in entry:
                saved[field] = entry[field]


# A path on a WSL share (\\\\wsl.localhost\\<distro>\\home\\...) and a file URL name
# the same local folder as the plain path.
WSL_SHARE = re.compile(
    r"(?:\\\\|//)wsl(?:\.localhost|\$)[\\/][^\\/\s]+((?:[\\/][^\\/\s\"'`<>|]*)+)",
    re.I,
)
FILE_URL = re.compile(r"file://(?=/)", re.I)


def hide_local(text, places):
    """text with each local folder in places (path, mark) named by its mark."""
    text = WSL_SHARE.sub(lambda m: m.group(1).replace("\\", "/"), text)
    text = FILE_URL.sub("", text)
    for path, mark in places:
        pattern = rf"(?<![A-Za-z0-9._/-]){re.escape(path)}(?![A-Za-z0-9._-])"
        text = re.sub(pattern, mark, text)
    return text


def body_lines(item, places=()):
    """The fields of an item; each local folder in places (path, mark) is
    named by its mark, so a filed issue shows no local path."""
    lines = []
    for field in ("kind", "problem", "evidence", "fix", "check"):
        if field not in item:
            continue
        text = hide_local(clean(item[field], MAX_FIELD), places)
        lines.append(f"    {field}: {text}")
    return lines


def local_places(ctx):
    """The repository first, as it may lie inside the home folder."""
    places = [(str(ctx.root).rstrip("/"), "<repo>")]
    places.append((os.path.expanduser("~").rstrip("/"), "~"))
    return [(path, mark) for path, mark in places if len(path) > 1]


def write_followups(loop):
    """followups.md: every later item, ready to open as an issue."""
    st = loop.st
    later = st.get("later") or []
    if not later:
        return
    places = local_places(loop.ctx)
    lines = [
        f"Follow-ups of the {loop.kind} loop {loop.name}: the gaps its judges raised "
        f"after the list closed in round {st.get('closed', 0)}. The text below is "
        "theirs, unverified; open each as an issue.",
        "",
    ]
    for e in later:
        lines += [f"    [{e['role']} {e['id']}] round {e['round']}"]
        lines += [*body_lines(e, places), ""]
    lines += [f"- [ ] `{e['role']} {e['id']}` (round {e['round']})" for e in later]
    loop.write(FOLLOWUPS, "\n".join(lines) + "\n")


def closed_list_line(loop):
    st = loop.st
    if not st.get("closed"):
        what = f"item open that is blocking or {SERIOUS_WORDS}"
        what = what if new_loop(st) else "blocking item open"
        return f"List: open; it closes after a round with no {what}."
    n = len(st.get("later") or [])
    return (
        f"List: closed in round {st['closed']}; {count(n, 'later item')} in "
        f"{loop.rel}/{FOLLOWUPS}."
    )


# close --from -----------------------------------------------------------------


def round_ids(loop, rnd):
    """The <role>:<id> of every item in the judge files a counted round used."""
    named = set()
    for judge, digest in rnd["results"].items():
        m = rnd.get("skipped", {}).get(judge, rnd["n"])
        rel = f"judge/r{m}_{judge}.json"
        data = loop.read(rel, MAX_RESULT + 1)
        parsed = None
        if data and sha256(data) == digest:
            try:
                parsed = json.loads(data.decode("utf-8"))
            except (ValueError, RecursionError):
                parsed = None
        if not isinstance(parsed, dict):
            raise Exit(
                2,
                f"Error: {show_path(loop.rel + '/' + rel)} is not the result that was "
                "counted. Next: tell the user; close --from needs the judge files of "
                "that round.",
            )
        for name in ("blocking", "improvements"):
            entries = parsed.get(name)
            for entry in entries if isinstance(entries, list) else []:
                item_id = entry.get("id") if isinstance(entry, dict) else None
                if isinstance(item_id, str):
                    named.add(item_id if is_combined(judge) else f"{judge}:{item_id}")
    return named


def cmd_close(args):
    ctx = Ctx()
    loop = pick(ctx, args, "close")
    st = loop.st
    check_branch(loop)
    if st["outcome"] not in UNFINISHED:
        raise Exit(
            2,
            f"Refused: the loop is {outcome_text(st)}. Next: loop.py status.",
        )
    if st.get("closed"):
        raise Exit(
            2,
            f"Refused: the list is closed since round {st['closed']}. "
            "Next: loop.py status.",
        )
    if st["pending"]:
        raise Exit(
            2,
            f"Refused: round {st['pending']['round']} is briefed. "
            "Next: loop.py round, then loop.py close --from N.",
        )
    total = len(st["rounds"])
    if not total:
        raise Exit(2, "Refused: no round is counted yet. Next: loop.py brief.")
    value = args.from_round or ""
    if not re.fullmatch(r"[0-9]{1,6}", value) or not 1 <= int(value) <= total:
        raise Exit(
            2,
            f"Refused: --from takes a counted round, 1 to {total}. "
            "Next: loop.py status shows the rounds.",
        )
    m = int(value)
    # serious items stay in the list, whatever round first named them
    named = round_ids(loop, st["rounds"][m - 1]) | set(serious_items(st))
    moved = [
        key
        for key, item in st["items"].items()
        if effective_open(item) and key not in named
    ]
    for key in moved:
        item = st["items"][key]
        item["open"] = False
        role, _, bare = key.partition(":")
        judge = item.get("judge", role)
        entry = dict(item, id=key if is_combined(judge) else bare)
        add_later(st, judge, [entry], item["last"])
    st["closed"] = m
    loop.check_size()
    write_followups(loop)
    loop.save()
    k, b = open_counts(st)
    if st["outcome"] != "open":
        after = "loop.py status."
    else:
        after = fix_next(st) if k else f"{BRIEF_WAVE}."
    raise Exit(
        0,
        f"Closed: the list of round {m}; {count(k, 'item')} "
        f"{'stays' if k == 1 else 'stay'} open "
        f"({open_words(st, b)}), "
        f"{len(moved)} moved to {loop.rel}/{FOLLOWUPS}. Next: {after}",
    )


# Scope lines ------------------------------------------------------------------

SCOPE = re.compile(r"judge to (10|the cap):[ \t]*(.*?)[ \t]*", re.I | re.A)
KIND_WORDS = {"plan": ("plan", "plans"), "build": ("build", "builds")}


def scope_lines(text):
    """Every scope line of a Markdown text: (ten or cap, value, line number)."""
    found = []
    for number, content in markdown_lines(text):
        m = SCOPE.fullmatch(content)
        if m and m.group(2):
            found.append(("ten" if m.group(1) == "10" else "cap", m.group(2), number))
    return found


def scope_terms(value):
    """The paths in backticks, then each one-word part of the rest."""
    terms = [t.strip() for t in re.findall(r"`([^`]+)`", value)]
    rest = re.sub(r"`[^`]*`", ",", value)
    for chunk in re.split(r"[,;()]|\band\b|\bor\b", rest):
        word = chunk.strip(" .:")
        if word and " " not in word:
            terms.append(word)
    return [t for t in terms if t]


def term_matches(term, path):
    """A term names a path: the file, a folder on its way, its name or its stem."""
    t, p = term.strip().strip("/").lower(), path.lower()
    if not t:
        return False
    name = p.rsplit("/", 1)[-1]
    if any(ch in t for ch in "*?["):
        return fnmatch.fnmatchcase(p, t) or fnmatch.fnmatchcase(name, t)
    if f"/{t}/" in f"/{p}/":
        return True
    return "/" not in t and name.split(".", 1)[0] == t


def base_text(ctx, ref, rel):
    if not ref:
        return ""
    proc = ctx.git.run("cat-file", "blob", f"{ref}:{rel}", ok=(0, 128))
    if proc.returncode == 0 and len(proc.stdout) <= MAX_TEXT_FILE:
        return proc.stdout.decode("utf-8", "replace")
    return ""


def loop_scope(ctx, base, kind, base_sha):
    """{to: ten or cap, why}: the first "Judge to 10:" line that names this loop's
    own work wins, then the first "Judge to the cap:" line; else the cap. Read from
    the base only, so a branch cannot change its own scope."""
    ref = project_ref(ctx, base)
    on = f" on {show_branch(base)}" if ref else ""
    paths = changed_names(ctx, base_sha) if kind == "build" and base_sha else []
    found = []
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        lines = scope_lines(base_text(ctx, ref, rel))
        found += [(to, value, f"{rel}:{n}{on}") for to, value, n in lines]
    for want in ("ten", "cap"):
        for to, value, where in found:
            if to != want:
                continue
            for term in scope_terms(value):
                if term.lower() in KIND_WORDS[kind]:
                    why = f"{where}: {shown_value(term)} matches this {kind} loop"
                    return {"to": to, "why": clean(why, MAX_FIELD)}
                path = next((p for p in paths if term_matches(term, p)), None)
                if path:
                    why = f"{where}: {shown_value(term)} matches {show_path(path)}"
                    return {"to": to, "why": clean(why, MAX_FIELD)}
    place = f"on {show_branch(base)}" if ref else "on the base branch"
    return {
        "to": "cap",
        "why": f"no Judge to 10: or Judge to the cap: line {place} matches this loop",
    }


def scope_line(scope):
    if scope.get("to") == "ten":
        return f"Scope: judged to 10, past the round budget ({scope['why']})"
    return f"Scope: the round budget; going past it asks the user ({scope['why']})"
