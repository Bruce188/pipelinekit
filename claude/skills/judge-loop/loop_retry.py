"""Answers save refuses for their form: what was missing, which judge is asked
next, what they cost and the serious items they name.

save keeps each one in the judge's .meta file, so that two saves at the same time
do not write one file; brief, round, accept and abandon copy them into the state.
See references/refused-answers.md.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re

from loop_stack import *

# What was missing, for the judge: never which score is wanted.
READ_REST = (
    "the rest of the read: every hand-written file the change touches, read whole "
    '(not the generated files the hunks name), and then "read": "full"'
)
READ_PLAN = 'the rest of the read: the whole plan, and then "read": "full"'
READ_DELTA = (
    "the rest of the read: the whole delta and what it touches, and then "
    '"read": "changes"'
)
MISSED = {
    BELOW_NO_ITEM: (
        "the items the score rests on: each gap behind it as an item that is not "
        'marked "needed_for_10": false'
    ),
    TEN_WITH_OPEN: (
        "a score that follows from the items: an improvement counts against it "
        'without the mark "needed_for_10": false'
    ),
    TEN_WITH_BLOCKING: (
        "a score that follows from the items: a blocking item was listed and not "
        "counted"
    ),
    TEN_WITH_SERIOUS: (
        f"a score that follows from the items: an item {SERIOUS_WORDS} was listed "
        "and not counted"
    ),
    SERIOUS_LATER: (
        f'the right list for an item {SERIOUS_WORDS}: "blocking" or "improvements", '
        'never "later"'
    ),
    NO_PLACE: (
        "a place in the evidence of each item: a file:line such as app.py:42, a plan "
        "section such as plan.md ## Steps, or a criterion such as criterion 2"
    ),
    NOT_A_VERDICT: 'a "verdict" of "APPROVE" or "CHANGES"',
    APPROVE_WITH_CATCH: (
        'a verdict that follows from the items: "CHANGES" with a blocker or a should '
        'item, else "APPROVE"'
    ),
    NOT_AN_OWNER_KIND: '"owner_kind" on each item: "none" or a kind the brief names',
    NOT_AN_ABOUT: (
        '"about" on each item: "correctness", "security", "money" or "other"'
    ),
    NOT_A_LABEL: 'a "label" on each item: "blocker", "should" or "nit"',
    WRONG_LIST: (
        'the right list for each item: a blocker in "blocking", a should or a nit in '
        '"improvements"'
    ),
    NOT_ONE_OBJECT: (
        "one JSON object as the whole answer, with no code fence and no text around it"
    ),
    NOT_UTF8: "an answer in UTF-8",
}
NO_WANTED_SCORE = "Score what you found: no score is expected of you."
SAME_JUDGE = (
    "Your answer as the {role} judge of round {n} does not count yet. What was "
    "missing: {what}.\n"
    "{read}\n"
    "Keep every item you named, under its id: an item left out is not dropped.\n"
    "Then answer with the whole JSON object of your brief again and nothing else. "
    f"{NO_WANTED_SCORE}"
)
FRESH_JUDGE = (
    "An earlier answer for this role in this round did not count, for its form "
    "alone. It is not yours: judge the work from this brief, and see that your "
    "answer has what was missing there:"
)
HELD_OPEN = (
    "These items of your roles are open: an answer that did not count named them. "
    "Check each in the work and raise it again under its id while it is still wrong:"
)
HELD_NOW = "Held open from this answer, whatever a later one says:"
HELPER_ID = re.compile(r"Refused[0-9]+")
NOT_GIVEN = "(not given in the refused answer)"


def what_missed(loop, err, mode):
    """What a refused answer lacked, in the helper's own words."""
    if err.why != TEN_NOT_FULL:
        return MISSED.get(err.why) or (
            f"{err.field} in the form the brief gives ({err.why})"
        )
    if loop.st.get("closed") and mode == "changes":
        return READ_DELTA
    return READ_PLAN if loop.kind == "plan" else READ_REST


# The serious items of a refused answer ------------------------------------------

# One field of an item in an answer that is not JSON, and an open blocking list.
FIELD = re.compile(
    r"[\"']?\b(label|about)[\"']?\s*[:=]\s*[\"']?"
    r"(blocker|correctness|security|money)\b"
)
BLOCKING_LIST = re.compile(r"[\"']blocking[\"']\s*:\s*\[\s*[^\]\s]")


def entries_of(value):
    """The entries of a list of the answer; a single one outside a list too."""
    if isinstance(value, list):
        return value
    return [value] if value else []


def is_serious(entry, about):
    return isinstance(entry, dict) and (
        entry.get("label") == "blocker" or (about and entry.get("about") in SERIOUS)
    )


def named_serious(data, about):
    """[(kind, entry)] of the serious items in one parsed answer."""
    out = [("blocking", entry) for entry in entries_of(data.get("blocking"))]
    for name in ("improvements", "later"):
        for entry in entries_of(data.get(name)):
            if is_serious(entry, about):
                blocks = entry.get("label") == "blocker"
                out.append(("blocking" if blocks else "improvement", entry))
    return out


# The words of a serious item in free text. A text that has one is held whole: no
# item is read out of it. GAP is what may stand between two words.
GAP = r"[\W_]{1,3}"
WORDS = {
    "blocker": r"blockers?|blocking",
    "correctness": r"correctness|incorrect(?:ly)?",
    "security": r"security|insecure|vulnerab(?:le|ility|ilities)",
    "data loss": (
        rf"data{GAP}(?:[a-z]+{GAP}){{0,2}}(?:loss|lost)|loss{GAP}of{GAP}data"
        rf"|(?:lose|loses|losing|lost){GAP}(?:[a-z]+{GAP}){{0,2}}data"
    ),
    "money": r"money",
}
FIND_WORDS = {
    name: re.compile(rf"(?<![a-z])(?:{words})(?![a-z])", re.I)
    for name, words in WORDS.items()
}
# The negations that are plainly one: a whole sentence such as "No blocking issues.",
# or a heading and "none". Any word of EXCEPT in the text, and none of them counts.
TOPIC = r"(?:blocking|blockers?|correctness|security|data[ -]loss|money)"
TOPICS = rf"{TOPIC}(?:(?:, (?:or |and )?| or | and |/){TOPIC})*"
NOUN = r"(?: (?:items?|issues?|findings?|problems?|concerns?))"
ENDS = r"(?=[ \t*_]*(?:[.;!](?:\s|\Z)|\n|\Z))"
NEGATED = re.compile(
    r"(?:^[ \t#>*_-]*|(?<=[.;!] ))"
    rf"(?:(?:there are |i found )?no (?:{TOPICS}{NOUN}|blockers)(?: found| left)?{ENDS}"
    rf"|{TOPICS}{NOUN}?[*_]*:?[*_]*\s*(?:none|0){ENDS})",
    re.I | re.M,
)
EXCEPT = re.compile(
    r"\b(?:but|except|excluding|however|although|though|unless|only|apart|aside"
    r"|besides|other than|yet|still)\b",
    re.I,
)
NON_BLOCKING = re.compile(rf"(?<!not )(?<![a-z])non{GAP}?blocking(?![a-z])", re.I)
WRAPPED = re.compile(r"\n[ \t]*(?=[a-z])")

# Parts of a cut-off answer that name nothing: its scores and an empty list.
SCORES = re.compile(
    r"[\"']dimensions[\"']\s*:\s*\{\s*(?:\"[^\"]*\"\s*:\s*[\d.]+[\s,]*)*\}"
)
NO_ITEMS = re.compile(r"[\"']blocking[\"']\s*:\s*\[[\s,]*(?:\]|\Z)")
ITEM_LISTS = ("blocking", "improvements", "later")


def words_in(text):
    """The names in WORDS of what a free text speaks of, plain negations aside."""
    text = WRAPPED.sub(" ", text.replace("\0", "").replace("\r\n", "\n"))
    if not EXCEPT.search(text):
        text = NEGATED.sub(" ", text)
    text = NON_BLOCKING.sub(" ", text)
    return [name for name, words in FIND_WORDS.items() if words.search(text)]


def is_sorted(value, about):
    """True for an item its judge gave a label and, where asked, what it is about:
    then those say whether it is serious, not its words."""
    return value.get("label") in LABELS and (not about or value.get("about") in ABOUTS)


def is_plain_field(key, value):
    """True for a field of the form that holds no item."""
    if key == "dimensions":
        return isinstance(value, dict) and not any(
            isinstance(score, (str, list, dict)) for score in value.values()
        )
    if key == "answers":
        return isinstance(value, dict) and set(value) <= {"win", "risk", "complexity"}
    return key in ("judge", "unread") and isinstance(value, str)


def loose_text(value, about):
    """The text of a parsed value outside the items and the fields of the form."""
    if isinstance(value, list):
        return "\n".join(loose_text(entry, about) for entry in value)
    if not isinstance(value, dict):
        return str(value)
    if is_sorted(value, about) and not is_serious(value, about):
        return ""
    return "\n".join(
        f"{key}: {loose_text(entry, about)}"
        for key, entry in value.items()
        if entry and not is_plain_field(key, entry)
    )


def beside_items(data, about):
    """The loose text of an answer, without the items named_serious gives."""
    rest = {key: value for key, value in data.items() if key != "blocking"}
    for name in ITEM_LISTS[1:]:
        if name in rest:
            entries = entries_of(rest[name])
            rest[name] = [e for e in entries if not is_serious(e, about)]
    return loose_text(rest, about)


def loose_words(text, data, about):
    """The serious words of a refused answer that stand in none of its items."""
    try:
        if isinstance(data, dict):
            return words_in(beside_items(data, about))
        text, parts, last = SCORES.sub('"dimensions": {}', text), [], 0
        for start, end, value in objects_in(text):
            parts.append(text[last:start])
            last = end
            if any(name in value for name in ITEM_LISTS):
                parts.append(beside_items(value, about))
            elif not is_serious(value, about):
                parts.append(loose_text(value, about))
        return words_in(NO_ITEMS.sub(" ", "".join([*parts, text[last:]])))
    except RecursionError:
        return words_in(text)


def objects_in(text):
    """(start, end, value) of every JSON object that can be read in a text that is
    not one, outermost first."""
    decoder = json.JSONDecoder()
    at = text.find("{")
    while at >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
            yield at, end, value
        except (ValueError, RecursionError):
            end = at + 1
        at = text.find("{", end)


def salvage(text, about):
    """([(kind, entry)], unread): the serious items of an answer that is not one
    JSON object, and whether it names one that cannot be read."""
    out = []
    for _, _, value in objects_in(text):
        if any(name in value for name in ITEM_LISTS):
            out += named_serious(value, about)
        elif is_serious(value, about):
            blocks = value.get("label") == "blocker"
            out.append(("blocking" if blocks else "improvement", value))
    marks = FIELD.findall(text)
    blockers = sum(1 for _, word in marks if word == "blocker")
    abouts = sum(1 for name, _ in marks if name == "about") if about else 0
    read = [entry for _, entry in out if isinstance(entry, dict)]
    unread = blockers > sum(1 for e in read if e.get("label") == "blocker")
    unread = unread or abouts > sum(1 for e in read if e.get("about") in SERIOUS)
    listed = BLOCKING_LIST.search(text) and not any(k == "blocking" for k, _ in out)
    return out, bool(unread or listed)


def held_item(kind, entry, judge, at, about, prs):
    """One serious item of a refused answer, with every field an item needs."""
    entry = entry if isinstance(entry, dict) else {"problem": entry}

    def words(name):
        value = entry.get(name)
        given = isinstance(value, str) and value.strip()
        return value[:MAX_FIELD] if given else NOT_GIVEN

    named = entry.get("id") if isinstance(entry.get("id"), str) else ""
    role, item_id = judge, named
    if is_combined(judge):
        role, _, item_id = named.partition(":")
        if role not in covers(judge):
            role, item_id = covers(judge)[0], item_id or role
    if not ITEM_ID.fullmatch(item_id):
        item_id = f"Refused{at}"
    label = entry.get("label") if entry.get("label") in LABELS else "should"
    out = {
        "role": role,
        "id": item_id,
        "kind": kind,
        "label": "blocker" if kind == "blocking" else label,
        **{name: words(name) for name in ("problem", "evidence", "fix", "check")},
    }
    if about:
        out["about"] = entry.get("about") if entry.get("about") in ABOUTS else "other"
    if is_type(entry.get("pr"), int) and entry["pr"] in prs:
        out["pr"] = entry["pr"]
    return out


def serious_of(raw, judge, about, prs, rel):
    """The serious items a refused answer names: blocking, or in a loop of schema 2
    about correctness, security or money. One that cannot be read, or words of one
    outside the items, become one item that points at the kept answer, rel."""
    text = raw.decode("utf-8", "replace")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        found, unread = named_serious(data, about), False
    else:
        found, unread = salvage(text, about)
    if len(found) > MAX_ITEMS:
        found, unread = found[:MAX_ITEMS], True
    out = [
        held_item(kind, entry, judge, at, about, prs)
        for at, (kind, entry) in enumerate(found, 1)
    ]
    words = loose_words(text, data, about)
    if unread or words:
        # The name of the file keeps the items of two answers apart (see hold).
        problem = f"{rel.rpartition('/')[2]} names a serious item that cannot be read"
        if words:
            problem += f"; it has the words: {', '.join(words)}"
        lost = {
            "problem": problem,
            "evidence": f"{rel}:1",
            "fix": "read the kept answer as data and deal with what it names",
            "check": "the item is fixed, or settled by the user",
        }
        out.append(held_item("blocking", lost, judge, len(out) + 1, about, prs))
    return out


# The record ---------------------------------------------------------------------


def judge_meta(loop, role):
    """A judge's .meta of the pending work; {} when it is of other work."""
    pending = loop.st["pending"]
    meta = read_meta(loop, pending["round"], role) or {}
    same = meta.get("briefed") == work_id(pending)
    return meta if same and meta.get("round") == pending["round"] else {}


def miss_count(meta):
    misses = meta.get("misses", 0)
    return misses if is_type(misses, int) and misses > 0 else 0


def refused_answers(meta):
    """The refused answers a .meta records, those of the right form."""
    listed = meta.get("refused")
    listed = listed if isinstance(listed, list) else []
    return [entry for entry in listed if refused_entry_ok(entry)]


def keep_refused(loop, role, meta, raw, err, tokens, mode):
    """Keep a refused answer in a file of its own; its record."""
    st, pending = loop.st, loop.st["pending"]
    n = pending["round"]
    # An answer about older work in this round keeps its file.
    earlier = [
        entry["answer"]
        for entry in st.get("refused", []) + refused_answers(meta)
        if (entry["round"], entry["judge"]) == (n, role)
    ]
    k = max(earlier, default=0) + 1
    sub = f"judge/r{n}_{role}.refused{k}.txt"
    loop.write(sub, raw)
    entry = {
        "round": n,
        "judge": role,
        "briefed": work_id(pending),
        "answer": k,
        "reason": err.reason,
        "missing": what_missed(loop, err, mode),
        "items": serious_of(
            raw, role, new_loop(st), stack_prs(st), f"{loop.rel}/{sub}"
        ),
    }
    if tokens is not None:
        entry["tokens"] = tokens
    return entry


def gather(loop):
    """Copy the refused answers of the pending round into the state, each once."""
    st = loop.st
    if not st["pending"]:
        return False
    listed = st.get("refused", [])

    def name(entry):
        return tuple(entry[key] for key in ("round", "judge", "briefed", "answer"))

    have = {name(entry) for entry in listed}
    new = [
        entry
        for role in round_judges(st)
        for entry in refused_answers(judge_meta(loop, role))
        if name(entry) not in have
    ]
    if new:
        st["refused"] = listed + new
    return bool(new)


def free_id(st, role, item_id):
    """item_id, or its next free `<id>-N` when an item has it."""
    shown, k = item_id, 1
    while f"{role}:{shown}" in st["items"]:
        k += 1
        suffix = f"-{k}"
        shown = item_id[: 20 - len(suffix)] + suffix
    return shown


def hold(st, entry, held, before):
    """Keep one serious item of a refused answer open, next to what the counted
    answer says; `before` are the keys open before the round."""
    n = entry["round"]
    key = held.get("key") or f"{held['role']}:{held['id']}"
    item = st["items"].get(key)
    # An id the helper gave is no judge's: another problem is another item.
    ours = "key" not in held and HELPER_ID.fullmatch(held["id"])
    known = item and item["first"] < n and (key in before or item["settled"])
    known = known and not (ours and item["problem"] != held["problem"])
    if item and not known and item["problem"] != held["problem"]:
        key = f"{held['role']}:{free_id(st, held['role'], held['id'])}"
        item = None
    raised = item and item["open"] and item["last"] == n
    if item is None:
        item = st["items"][key] = {"first": n, "settled": {}}
    elif item["settled"] and not raised and "key" not in held:
        item["settled"]["raised_again"] = item["settled"]["raised_again"] or n
    kind, about = item.get("kind"), item.get("about")
    if not raised:
        fields = ("problem", "evidence", "fix", "check", "kind", "label", "about", "pr")
        item.update({name: held[name] for name in fields if name in held})
        item["refused"] = entry["answer"]
        if is_combined(entry["judge"]):
            item["judge"] = entry["judge"]
        else:
            item.pop("judge", None)
    if "blocking" in (kind, held["kind"]):
        item.update(kind="blocking", label="blocker")
    if "about" in held:
        serious = [x for x in (held["about"], about) if x in SERIOUS]
        item["about"] = (serious or ["other"])[0]
    item.update(last=n, open=True, needed=True)
    held["key"] = key


def hold_items(st, n, before):
    """Every serious item a refused answer of round n named is open."""
    for entry in st.get("refused", []):
        if entry["round"] == n:
            for held in entry["items"]:
                hold(st, entry, held, before)


def gather_now(loop):
    """Before accept or abandon drops the pending round: its refused answers and
    their serious items go into the saved state."""
    st = loop.st
    if gather(loop):
        before = {key for key, item in st["items"].items() if effective_open(item)}
        hold_items(st, st["pending"]["round"], before)
        loop.save()


# Who is asked next --------------------------------------------------------------


def step_of(role, meta):
    """What a judge without a counted answer gets: "first" (its brief), "same" (the
    judge that answered, asked for what was missing), "fresh" (one fresh judge) or
    "ask" (the user). A codex run, or a judge that is gone, cannot be asked again."""
    asked = miss_count(meta)
    if asked and (role == "codex" or meta.get("gone")):
        asked += 1
    return ("first", "same", "fresh", "ask")[min(asked, 3)]


def waiting_steps(loop):
    """{role: step} of the judges of the pending round with a refused answer and no
    counted one."""
    if not loop.st["pending"]:
        return {}
    done = saved_roles(loop)
    steps = {
        role: step_of(role, judge_meta(loop, role))
        for role in briefed_roles(loop.st)
        if role not in done
    }
    return {role: step for role, step in steps.items() if step != "first"}


def say_same_judge(loop, role, entry):
    """The message for the judge whose answer was refused."""
    n = loop.st["pending"]["round"]
    rest = entry["missing"] in (READ_REST, READ_PLAN, READ_DELTA)
    read = (
        "Read only what you have not read yet, and nothing twice."
        if rest
        else "Read nothing again: what you read still holds."
    )
    say(f"Start: the {role} judge that gave this answer, continued")
    say(f"Answer file: {loop.rel}/judge/in/r{n}_{role}.txt")
    say(f"----- retry {role} r{n} -----")
    say(SAME_JUDGE.format(role=role, n=n, what=entry["missing"], read=read))
    say("----- end -----")


def fresh_lines(entries):
    """What a fresh judge's brief says about the refused answers before it."""
    if not entries:
        return []
    listed = [f"- answer {e['answer']}: {e['missing']}" for e in entries]
    return [FRESH_JUDGE, *listed, NO_WANTED_SCORE]


def say_held(entry):
    if entry["items"]:
        say(HELD_NOW)
    for held in entry["items"]:
        say(item_line(f"{held['role']}:{held['id']}", {**held, "settled": {}}))


def miss_exit(role, reason, misses, step, answer):
    which = {1: "not a score", 2: "second miss"}.get(misses, f"miss {misses}")
    head = f"STOP: {which} from {role} ({reason}). Next: "
    write = f"write its answer to {answer}, loop.py save {role}"
    if step == "same":
        head += (
            "send the text above to that same judge as the whole message; "
            f"{write} (when that judge is gone: loop.py brief --fresh {role})."
        )
    elif step == "fresh":
        head += f"start one fresh judge on the brief above; {write}."
    else:
        head += (
            "ask the user (the skill's options for a last miss); a fresh judge for "
            "this role needs their yes."
        )
    return Exit(3, head)


def refused_lines(st):
    """The lines of status about the refused answers."""
    listed = st.get("refused", [])
    if not listed:
        return []
    lines = [
        f"Refused answers: {len(listed)}, each a judge run in the cost so far "
        "(references/refused-answers.md)"
    ]
    for entry in listed:
        used = f"{entry['tokens']} tokens" if "tokens" in entry else "tokens estimated"
        held = "".join(f", holds [{x['role']} {x['id']}]" for x in entry["items"])
        lines.append(
            f"  r{entry['round']} {entry['judge']}, answer {entry['answer']}: "
            f"{clean(entry['reason'])}; {used}{held}"
        )
    return lines


def refused_data(st):
    """The refused answers for status --json."""
    keys = ("round", "judge", "answer", "reason")
    return [
        {
            **{key: entry[key] for key in keys},
            "tokens": entry.get("tokens"),
            "items": [x.get("key") or f"{x['role']}:{x['id']}" for x in entry["items"]],
        }
        for entry in st.get("refused", [])
    ]
