"""Answers save refuses for their form: what was missing, which judge is asked
next, what they cost and what of them stays open.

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


def entries_of(value):
    """The entries of a list of the answer; a single one outside a list too."""
    if isinstance(value, list):
        return value
    return [value] if value else []


def is_serious(entry, about):
    return isinstance(entry, dict) and (
        entry.get("label") == "blocker" or (about and entry.get("about") in SERIOUS)
    )


def recover_items(data, about):
    """Move recognizable findings to their lists. Flag any unclear remainder
    so the kept answer itself stays open for review."""
    clean = True
    for _, obj, key, value in list(unexpected_fields(data)):
        del obj[key]
        entries = value if isinstance(value, list) else [value]
        for entry in entries:
            if key.casefold() == "blocking":
                name = "blocking"
            elif is_serious(entry, about):
                name = "improvements"
            else:
                clean = False
                continue
            data[name] = entries_of(data.get(name))
            data[name].append(entry)
    return clean


def named_serious(data, about):
    """[(kind, entry)] of the serious items in one parsed answer."""
    out = [("blocking", entry) for entry in entries_of(data.get("blocking"))]
    for name in ("improvements", "later"):
        for entry in entries_of(data.get(name)):
            if is_serious(entry, about):
                blocks = entry.get("label") == "blocker"
                out.append(("blocking" if blocks else "improvement", entry))
    return out


# A refused answer is held unless it can be read as clean. The rule names what is
# clean, never what is serious: a wording nobody thought of is held. Each statement
# of the text must be one of these, whole, or a part of the brief's form.
NOUN = r"(?:items?|issues?|findings?|problems?|concerns?)"
TOPIC = r"(?:blocking|blockers?|correctness|security|data[ -]loss|money)"
TOPICS = rf"{TOPIC}(?:(?:, (?:or |and )?| or | and |/){TOPIC})*"
CLEAN = re.compile(
    r"\s*(?:"
    rf"{TOPICS}(?: {NOUN})?:?\s*(?:none|0)"
    rf"|(?:there are |i found )?no (?:(?:{TOPICS} )?{NOUN}|blockers)(?: found| left)?"
    r"|(?:(?:overall|overall score|score|verdict)\b:?[ \t]*)?"
    r"(?:10(?:\.0)?(?:[ ]?/[ ]?10)?|approve)"
    r"|(?:(?:the (?:work|change|plan)|it|everything) (?:is|looks) )?(?:fine|good|clean)"
    r"|here (?:it is|is (?:my|the) (?:answer|review|verdict|json))"
    r"|verdict|review"
    r")[ \t]*(?:[.;!:](?=\s|\Z)|(?=\n)|\Z)",
    re.I,
)
# Marks of markdown that change no word: a code fence, a heading, a list, bold,
# and the braces left of a form.
MARKUP = re.compile(
    r"^[ \t]*```(?:json)?[ \t]*$|^[ \t]*(?:#{1,6}|[->*])[ \t]+|[*_]{1,2}|[{}]",
    re.I | re.M,
)
WORDS_OF = {
    "verdict": VERDICTS,
    "read": READS,
    "win": LEVELS,
    "risk": LEVELS,
    "judge": ALL_ROLES + COMBINED,
}
ANSWERS = set(ANSWER_FIELDS)
MAX_TRIES = 1000  # a failed try reads the text up to its place
# The same form in a text that is not one object, its items and scores taken out.
SCORES = re.compile(
    r"[\"']dimensions[\"']\s*:\s*\{\s*(?:\"[^\"]*\"\s*:\s*[\d.]+[\s,]*)*\}"
)
FORM_PART = re.compile(
    "(?:"
    + "|".join(
        [
            r'"overall"\s*:\s*[\d.]+(?=[\s,}]|\Z)',
            r'"unread"\s*:\s*"(?:[^"\\]|\\.)*"',
            r'(?:"(?:blocking|improvements|later|still_open)"\s*:\s*)?\[[\s,]*\]',
            r'"(?:dimensions|answers)"\s*:\s*(?=[,}]|\Z)',
            *(
                rf'"{key}"\s*:\s*"(?:{"|".join(map(re.escape, words))})"'
                for key, words in WORDS_OF.items()
            ),
        ]
    )
    + r")\s*,?"
)


def is_clean_text(text):
    """True when every statement of a free text is one of CLEAN."""
    text, at = MARKUP.sub("", text.replace("\r\n", "\n")).strip("\ufeff \t\n"), 0
    while at < len(text):
        hit = CLEAN.match(text, at)
        if not hit:
            return False
        at = hit.end()
    return True


def is_sorted(value, about):
    """True for an item its judge gave a label and, where asked, what it is about:
    then those say whether it is serious, not its words."""
    return (
        isinstance(value, dict)
        and value.get("label") in LABELS
        and (not about or value.get("about") in ABOUTS)
    )


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_plain_field(key, value, raised):
    """True for a field of an answer, beside its items, that holds what the form asks
    there; `raised` are the ids of its items."""
    if value is None or value in ("", [], {}):
        return True
    if key == "dimensions":
        return isinstance(value, dict) and all(map(is_number, value.values()))
    if key == "answers":
        return (
            isinstance(value, dict)
            and set(value) <= ANSWERS
            and all(isinstance(answer, str) for answer in value.values())
        )
    if key == "still_open":
        return isinstance(value, list) and all(x in raised for x in value)
    if key == "unread":
        return isinstance(value, str)
    if key != "overall" and key not in WORDS_OF:
        return False
    if isinstance(value, str):
        return value in WORDS_OF.get(key, ()) or is_clean_text(value)
    return is_number(value)


def is_clean_answer(data, about):
    """True when a parsed answer says nothing outside its sorted items and the fields
    of the form. Its serious items are held one by one (named_serious)."""
    listed = [e for name in ITEM_LISTS for e in entries_of(data.get(name))]
    raised = [e.get("id") for e in listed if isinstance(e, dict)]
    return all(
        is_sorted(entry, about) or is_serious(entry, about)
        for name in ITEM_LISTS[1:]
        for entry in entries_of(data.get(name))
    ) and all(
        is_plain_field(key, value, raised)
        for key, value in data.items()
        if key not in ITEM_LISTS
    )


def objects_in(text):
    """(start, end, value) of every JSON object that can be read in a text that is
    not one, outermost first; after MAX_TRIES the rest is left as text."""
    decoder = json.JSONDecoder(object_pairs_hook=once)
    at, tries = text.find("{"), 0
    while at >= 0 and tries < MAX_TRIES:
        tries += 1
        try:
            value, end = decoder.raw_decode(text, at)
            yield at, end, value
        except (ValueError, RecursionError):
            end = at + 1
        at = text.find("{", end)


def salvage(text, about):
    """([(kind, entry)], clean): the serious items of an answer that is not one JSON
    object, and whether all the rest of it can be read as clean."""
    out, parts, last, clean_items = [], [], 0, True
    text = SCORES.sub('"dimensions": ', text)
    for start, end, value in objects_in(text):
        parts.append(text[last:start])
        last = end
        if any(name in value for name in ITEM_LISTS):
            out += named_serious(value, about)
            clean_items = clean_items and is_clean_answer(value, about)
        elif is_serious(value, about):
            blocks = value.get("label") == "blocker"
            out.append(("blocking" if blocks else "improvement", value))
        elif not is_sorted(value, about) and set(value) != ANSWERS:
            clean_items = False
    rest = FORM_PART.sub(" ", "".join([*parts, text[last:]]))
    return out, clean_items and is_clean_text(rest)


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
    """What a refused answer keeps open: its serious items (blocking, or in a loop of
    schema 2 about correctness, security or money), and one item that points at the
    kept answer, rel, unless all the rest of it can be read as clean."""
    text = raw.decode("utf-8", "replace")
    if not text.strip():
        return []
    try:
        data = json.loads(text, object_pairs_hook=once)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        recovered = recover_items(data, about)
        found = named_serious(data, about)
        is_clean = recovered and is_clean_answer(data, about)
    else:
        found, is_clean = salvage(text, about)
    if len(found) > MAX_ITEMS:
        found, is_clean = found[:MAX_ITEMS], False
    out = [
        held_item(kind, entry, judge, at, about, prs)
        for at, (kind, entry) in enumerate(found, 1)
    ]
    if not is_clean:
        lost = {
            # The name of the file keeps the items of two answers apart (see hold).
            "problem": f"{rel.rpartition('/')[2]} cannot be read as clean: it may name "
            "a serious item",
            "evidence": f"{rel}:1",
            "fix": "read the kept answer as data and deal with what it names",
            "check": "what it names is fixed, or settled by the user",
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


def gather_now(loop, *, save=True):
    """Include pending refusals, even those gathered before the work changed."""
    st = loop.st
    if not st["pending"]:
        return
    changed = gather(loop)
    n = st["pending"]["round"]
    if changed or any(
        "key" not in item
        for entry in st.get("refused", [])
        if entry["round"] == n
        for item in entry["items"]
    ):
        before = {key for key, item in st["items"].items() if effective_open(item)}
        hold_items(st, n, before)
        if save:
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
