"""Answers save refuses for their form: what was missing, which judge is asked
next, what they cost and what of them stays open.

save keeps each one in the judge's .meta file. Fresh briefs (including one
printed by save), round, accept and abandon copy them into the state.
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
    "These items of your roles are open. "
    "Check each in the work and raise it again under its id while it is still wrong:"
)
HELD_NOW = "Held open from this answer, whatever a later one says:"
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


def is_serious(entry, about):
    return isinstance(entry, dict) and (
        entry.get("label") == "blocker" or (about and entry.get("about") in SERIOUS)
    )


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


def recover_items(data, about, rel, scope="result", known=None):
    """Walk even malformed fields. Only trust ids in item lists or named extras."""
    found, clean = [], True
    filename = rel.rpartition("/")[2]
    raised, still_open = set(), []

    def hold_text(text):
        found.append(
            (
                "blocking",
                {
                    "problem": f"{filename} cannot be read as clean: {text}",
                    "evidence": f"{rel}:1",
                },
            )
        )

    stack = [(data, scope, False)]
    while stack:
        value, scope, blocking = stack.pop()
        if isinstance(value, list):
            stack.extend((v, scope, blocking) for v in reversed(value))
            continue
        if not isinstance(value, dict):
            if isinstance(value, str) and value.strip():
                hold_text(value)
            elif not empty_extra(value):
                clean = False
            continue

        if (
            known
            and scope == "item"
            and value.get("about") == "other"
            and isinstance(value.get("id"), str)
        ):
            value = dict(value, about=known.get(value["id"], "other"))
        if blocking or is_serious(value, about):
            kind = (
                "blocking"
                if blocking or value.get("label") == "blocker"
                else "improvement"
            )
            entry = value if scope in ("item", "extra") else dict(value, id="")
            found.append((kind, entry))
            scope = "item"
        elif scope == "item" and not is_sorted(value, about):
            clean = False
        if scope == "item" and isinstance(value.get("id"), str):
            raised.add(value["id"])
        for key, child in reversed(value.items()):
            if empty_extra(child):
                continue
            spec = FIELD_TYPES.get(scope, {}).get(key)
            if field_type_matches(child, NUMBER) and (scope == "dimensions" or spec):
                # A misplaced number invalidates a score but names no finding.
                continue
            if not spec or not field_type_matches(child, spec[0]):
                nested = "misplaced" if spec or scope == "misplaced" else "extra"
                stack.append((child, nested, key.casefold() == "blocking"))
            elif scope == "result":
                if key in ITEM_LISTS:
                    stack.append((child, "item", key == "blocking"))
                elif key in ("answers", "dimensions"):
                    stack.append((child, key, False))
                elif key == "still_open":
                    for item in child:
                        if isinstance(item, str):
                            still_open.append(item)
                        else:
                            stack.append((item, "misplaced", False))
                elif (
                    key in WORDS_OF
                    and child not in WORDS_OF[key]
                    and not is_clean_text(child)
                ):
                    hold_text(child)
    for text in still_open:
        if text not in raised:
            hold_text(text)
    return found, clean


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


def salvage(text, about, rel, known=None):
    """([(kind, entry)], clean): the serious items of an answer that is not one JSON
    object, and whether all the rest of it can be read as clean."""
    out, parts, last, clean_items = [], [], 0, True
    text = SCORES.sub('"dimensions": ', text)
    blocking = False
    for start, end, value in objects_in(text):
        gap = text[last:start]
        parts.append(gap)
        # A cut outer object leaves its list members as standalone objects.
        # Keep the list's severity even if a member carries the wrong label.
        if gap.strip() != ",":
            blocking = bool(re.search(r'"blocking"\s*:\s*\[\s*\Z', gap))
        last = end
        scope = "result"
        if blocking:
            value = {"blocking": [value]}
        elif is_serious(value, about) or is_sorted(value, about):
            scope = "item"
        elif set(value) == ANSWERS:
            scope = "answers"
        items, clean = recover_items(value, about, rel, scope, known)
        out.extend(items)
        clean_items = clean_items and clean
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


def serious_of(raw, judge, about, prs, rel, known=None):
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
    if isinstance(data, (dict, list)):
        found, is_clean = recover_items(data, about, rel, known=known)
    else:
        found, is_clean = salvage(text, about, rel, known)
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


def refusal_record(loop, role, meta, raw, err, tokens, mode):
    """Prepare the file name and record before checking the size of the state."""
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
    entry = {
        "round": n,
        "judge": role,
        "briefed": work_id(pending),
        "answer": k,
        "reason": err.reason,
        "missing": what_missed(loop, err, mode),
        "items": serious_of(
            raw,
            role,
            new_loop(st),
            stack_prs(st),
            f"{loop.rel}/{sub}",
            open_abouts(st, role),
        ),
    }
    if tokens is not None:
        entry["tokens"] = tokens
    return sub, entry


def gather(loop, incoming=None):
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
    # save can brief the next judge before the latest refusal is on disk.
    if incoming is not None and name(incoming) not in have:
        new.append(incoming)
    if new:
        st["refused"] = listed + new
    return bool(new)


def free_id(items, role, item_id, reserved=()):
    """item_id, or its next free `<id>-N` when an item has it."""
    shown, k = item_id, 1
    while f"{role}:{shown}" in items or f"{role}:{shown}" in reserved:
        k += 1
        suffix = f"-{k}"
        shown = item_id[: 20 - len(suffix)] + suffix
    return shown


HELD_FIELDS = ("problem", "evidence", "fix", "check", "kind", "label", "about", "pr")


def problem_identity(role, item):
    words = " ".join(item["problem"].casefold().split())
    return role, item.get("pr"), words, places(item.get("evidence", ""))


def same_steps(named):
    # Ignore the plan qualifier for equality, but keep it in apart() so
    # plan.md step 1 and deploy.md step 1 still conflict.
    return frozenset(
        spot
        for spot in named
        if not (spot[0] == "document step" and spot[1].startswith("plan.md "))
    )


def spots(named):
    """The places without the line of a file, which moves with the work."""
    return frozenset(place[:2] for place in named)


def apart(one, two):
    """A shared file cannot cancel conflicting steps, or vice versa."""
    one, two = spots(one), spots(two)
    common = {k for k, _ in one} & {k for k, _ in two}
    return bool(common - {k for k, _ in one & two})


def match_of(role, entry, item, same_id, exact):
    """2 for the same words at the same place, 1 when only the line moved, else 0.

    Under another id a moved line is another item on a part read (exact) or next
    to a refused finding, and texts without a place are two items."""
    identity = problem_identity(role, entry)
    best = 0
    exact = exact or "refused" in item
    for text in item_texts(item):
        prior = problem_identity(role, text)
        if prior[:3] != identity[:3]:
            continue
        if same_steps(prior[3]) == same_steps(identity[3]):
            if prior[3] or same_id:
                return 2
        elif spots(same_steps(prior[3])) == spots(same_steps(identity[3])) and (
            same_id
            or not (exact or (text is item and "primary" in item.get("held_texts", {})))
        ):
            best = 1
    return best


def problem_key(
    items,
    role,
    entry,
    shown,
    claimed,
    *,
    given=(),
    correcting=False,
    still=False,
    exact=False,
):
    """Match one finding, using each destination at most once per answer.

    given: (key, the id a refused answer gave it) of each held item."""
    if "key" in entry:
        return entry["key"]
    name = entry["id"].rpartition(":")[-1]
    preferred = f"{role}:{name}"
    identity = problem_identity(role, entry)
    matches = {}
    for key, item in items.items():
        if key in claimed or key.partition(":")[0] != role:
            continue
        # A closed item that no brief named keeps its id only at its own line.
        same_id = (key == preferred or (key, preferred) in given) and (
            key in shown or effective_open(item) or bool(item.get("settled"))
        )
        if rank := match_of(role, entry, item, same_id, exact):
            matches[key] = rank
    live = [key for key in matches if effective_open(items[key])]
    best = preferred if preferred in live else max(live, key=matches.get, default=None)
    old = items.get(preferred) if preferred not in claimed else None
    prior = problem_identity(role, old) if old else None
    # The place a refused report lacked comes before a moved line of another id.
    placed = (
        correcting
        and old
        and "refused" in old
        and not prior[3]
        and prior[:3] == identity[:3]
    )
    if best and (matches[best] == 2 or not placed):
        return best
    if old:
        improvement = old if old.get("kind") == "improvement" else entry
        separate = (
            old.get("kind") != entry["kind"]
            and improvement["kind"] == "improvement"
            and improvement.get("about") in SERIOUS
            and prior[2] != identity[2]
        )
        different = apart(prior[3], identity[3]) or any(
            text[:3] == identity[:3] and apart(text[3], identity[3])
            for text in (problem_identity(role, t) for t in item_texts(old))
        )
        named = preferred in shown or old.get("settled")
        if not separate and (still or (named and not different)):
            return preferred
        if placed:
            return preferred
    if matches:
        return max(matches, key=matches.get)
    return f"{role}:{free_id(items, role, name)}"


def remember(item, text):
    """Keep distinct wording with the answer that contains it."""
    identity, named = problem_identity("", text)[:3], places(text["evidence"])
    for known in item_texts(item):
        prior = problem_identity("", known)
        if named and not prior[3] and prior[:3] == identity:
            # Keep the place for the next comparison and cite its answer.
            known["evidence"] = text["evidence"]
            if "refused" in known and "refused" in text:
                known["refused"] = text["refused"]
                if known.get("text_round", item.get("last")) != text["text_round"]:
                    known["text_round"] = text["text_round"]
    if identity == problem_identity("", item)[:3]:
        # A counted primary can itself be a held text. Store only its
        # provenance and fields that differ, so a later partial read can
        # replace the primary without losing the refusal.
        if "refused" not in item and "refused" in text:
            details = {
                k: v for k, v in text.items() if k not in LATER_TEXT or item.get(k) != v
            }
            item.setdefault("held_texts", {}).setdefault("primary", details)
        return
    held = item.setdefault("held_texts", {})
    others = held.setdefault("others", [])
    if not any(problem_identity("", t)[:3] == identity for t in others):
        others.append(text)


def refused_text(item, n, answer, judge):
    text = {
        k: item[k] for k in ("problem", "evidence", "fix", "check", "pr") if k in item
    }
    return dict(text, text_round=n, refused=answer, judge=judge)


def move_item(st, key, dest):
    """Move the history and every reference to it together."""
    items = st["items"]
    if key in items:
        # Keep the matched item as the source of wording and strength.
        source = items.get(dest)
        target = items[dest] = items.pop(key)
        if source:
            for text in source.get("held_texts", {}).get("others", ()):
                if "refused" in text or effective_open(source):
                    remember(target, text)
            target["first"] = min(target["first"], source["first"])
            if not target["settled"]:
                target["settled"] = source["settled"]
            for field in ("issue", "owner_kind"):
                if field in source:
                    target.setdefault(field, source[field])
    accepted = st.get("accepted_open", {})
    if key in accepted:
        accepted.setdefault(dest, accepted.pop(key))
    for refusal in st.get("refused", []):
        for held in refusal["items"]:
            if held.get("key") == key:
                held["key"] = dest

    def replace(record, field):
        if key in record.get(field, ()):
            record[field] = list(
                dict.fromkeys(dest if k == key else k for k in record[field])
            )

    for rnd in st.get("rounds", []):
        replace(rnd, "serious")
    replace(st.get("finished", {}), "waits")


def strengthen(item, finding):
    if finding["kind"] == "blocking":
        item.update(kind="blocking", label="blocker")
    if item.get("about") not in SERIOUS and finding.get("about") in SERIOUS:
        item["about"] = finding["about"]
    item["needed"] = True


def hold(st, entry, held, key):
    """Keep counted history and a settlement made after this refusal."""
    n = entry["round"]
    item = st["items"].get(key)
    if item is None or "kind" not in item:
        item = st["items"][key] = {"first": n, "settled": {}}
        item.update({name: held[name] for name in HELD_FIELDS if name in held})
        item["refused"] = entry["answer"]
        if is_combined(entry["judge"]):
            item["judge"] = entry["judge"]
    elif item["settled"] and "key" not in held:
        item["settled"]["raised_again"] = item["settled"]["raised_again"] or n
    remember(item, refused_text(held, n, entry["answer"], entry["judge"]))
    # A repeat advances last without replacing the original text.
    if item.get("last", n) != n:
        item.setdefault("text_round", item["last"])
    strengthen(item, held)
    item.update(last=n, open=True)
    held["key"] = key


def retained_texts(key, item, partial):
    live = effective_open(item)
    held = item.get("held_texts", {})
    if "refused" in item:
        yield refused_text(
            item,
            item.get("text_round", item["last"]),
            item["refused"],
            item.get("judge", key.partition(":")[0]),
        )
    elif "primary" in held:
        yield {**{k: item.get(k, "") for k in LATER_TEXT}, **held["primary"]}
    elif partial and live:
        # A part read can replace the counted wording without checking it.
        # Keep its original answer path just as for a refused finding.
        yield {
            **{k: item.get(k, "") for k in LATER_TEXT},
            **({"pr": item["pr"]} if "pr" in item else {}),
            "text_round": item.get("text_round", item["last"]),
            "judge": item.get("judge", key.partition(":")[0]),
        }
    for text in held.get("others", ()):
        if live or "refused" in text:
            yield text


def record_counted(st, role, key, entry, n):
    item = st["items"].get(key)
    if item is None:
        item = st["items"][key] = {"first": n, "settled": {}}
    elif item["settled"] and not item["settled"]["raised_again"]:
        item["settled"]["raised_again"] = n
    item.update(
        kind=entry["kind"],
        problem=entry["problem"],
        evidence=entry["evidence"],
        fix=entry["fix"],
        check=entry["check"],
        last=n,
        open=True,
        needed=entry["kind"] == "blocking" or entry.get("needed_for_10") is not False,
    )
    if "label" in entry:
        item["label"] = entry["label"]
    else:
        item.pop("label", None)
    if "owner_kind" in entry:
        # Kept once given: a later round's "none" does not clear it.
        item["owner_kind"] = entry["owner_kind"]
    item.pop("refused", None)
    item.pop("text_round", None)
    if "about" in entry:
        item["about"] = entry["about"]
    if "pr" in entry:
        item["pr"] = entry["pr"]
    if is_combined(role):
        item["judge"] = role
    else:
        item.pop("judge", None)


def ambiguous_holds(items, groups, shown, n, entries):
    """New holds first shown together after refusals reused an id. A third wording
    under it needs a place that is apart from all but one to pick that one."""
    by_id = {}
    for key, reports in groups.items():
        if (
            key not in shown
            or items[key]["first"] != n
            or not effective_open(items[key])
        ):
            continue
        for _, held in reports:
            owner = held["role"]
            original = f"{owner}:{held['id']}"
            if original in entries:
                named = by_id.setdefault(original, {}).setdefault(key, set())
                named.update(places(held["evidence"]))
    near = {
        original: {
            key
            for key, named in keys.items()
            if not apart(named, places(entries[original]["evidence"]))
        }
        for original, keys in by_id.items()
    }
    return {
        original: keys - {original}
        for original, keys in near.items()
        if original in keys and len(keys) > 1
    }


def refusal_key(items, groups, held, shown, claimed, given):
    """Follow this round's assigned keys, even when the original id was taken."""
    if "key" in held:
        return held["key"]
    owner = held["role"]
    identity = problem_identity(owner, held)
    # The matches at the same place, where one report has none, and for a named id
    # where the places are not apart; the others are other items.
    same, compatible, near, conflicts = {}, set(), set(), set()
    for key, reports in groups.items():
        if key in claimed or not any(
            old["role"] == owner and old["id"] == held["id"] for _, old in reports
        ):
            continue
        for text in item_texts(items[key]):
            prior = problem_identity(owner, text)
            if prior[:3] != identity[:3]:
                continue
            if spots(same_steps(prior[3])) == spots(same_steps(identity[3])):
                same[key] = same_steps(prior[3]) == same_steps(identity[3])
            elif not (prior[3] and identity[3]):
                compatible.add(key)
            elif key == f"{owner}:{held['id']}" and key in shown:
                (conflicts if apart(prior[3], identity[3]) else near).add(key)
            else:
                conflicts.add(key)
    if same:
        return max(same, key=same.get)
    for found in (compatible, near):
        if len(found) == 1:
            return next(iter(found))
    unavailable = claimed | conflicts | compatible
    return problem_key(items, owner, held, shown, unavailable, given=given, exact=True)


def update_items(st, role, result, n):
    """Merge a judge's round, returning the final destination of each moved key."""
    items = st["items"]
    entries = {
        (v["id"] if is_combined(role) else f"{role}:{v['id']}"): v
        for v in (result["blocking"] + result["improvements"] if result else ())
    }
    partial = result and new_loop(st) and result["read"] == "part"
    named = st.get("pending", {}).get("named")
    shown = (
        set(named.get(role, ()))
        if named is not None
        else {
            k
            for k, v in items.items()
            if v["first"] < n and (v["open"] or v["settled"])
        }
    )
    # Install each refusal before matching the next answer. Previously gathered
    # findings already have a key, possibly settled since their arrival.
    groups = {}
    given = {
        (held["key"], f"{held['role']}:{held['id']}")
        for refusal in st.get("refused", [])
        for held in refusal["items"]
        if "key" in held
    }
    for refusal in st.get("refused", []):
        if refusal["round"] != n or refusal["judge"] != role:
            continue
        claimed = set()
        for held in refusal["items"]:
            owner = held["role"]
            key = refusal_key(items, groups, held, shown, claimed, given)
            # New holds take suffixes in report order around counted ids.
            if key not in items and key in entries:
                candidate = dict(held, open=True, settled={}, refused=refusal["answer"])
                if (
                    problem_key(
                        {key: candidate},
                        owner,
                        entries[key],
                        shown,
                        set(),
                        correcting=True,
                    )
                    != key
                ):
                    key = f"{owner}:{free_id(items, owner, held['id'], entries)}"
            claimed.add(key)
            groups.setdefault(key, []).append((refusal, held))
            hold(st, refusal, held, key)
            given.add((key, f"{owner}:{held['id']}"))
    if not result:
        return {}

    keep = set(serious_items(st)) if partial else set()
    keep.update(groups)
    for key, item in items.items():
        if effective_open(item) and (
            (named is not None and key not in shown)
            or (
                result["read"] != "full"
                and ("refused" in item or item.get("held_texts"))
            )
        ):
            keep.add(key)

    ambiguous = ambiguous_holds(items, groups, shown, n, entries)
    unambiguous = shown - ambiguous.keys()
    # Resolve against one snapshot, before reserving counted ids (including swaps).
    matches = {}
    claimed = set()
    for key, entry in entries.items():
        owner = key.partition(":")[0]
        source = problem_key(
            items,
            owner,
            entry,
            unambiguous,
            claimed,
            given=given,
            correcting=True,
            still=entry["id"] in result.get("still_open", ()),
            exact=partial,
        )
        if source in items:
            matches[key] = source
            claimed.add(source)

    moves = {}
    origins = {}
    survivors = keep | {
        k
        for k, v in items.items()
        if "primary" in v.get("held_texts", {})
        or any("refused" in text for text in item_texts(v))
    }
    for key in entries:
        if key not in survivors or matches.get(key) == key:
            continue
        owner, _, name = key.partition(":")
        # Without a brief record, reserve counted suffixes before assigning
        # provisional holds. Recorded ids always occupy their slots.
        occupied = items
        if named is None and "refused" not in items[key]:
            occupied = {k for k, v in items.items() if "refused" not in v}
        elif key in ambiguous and key not in matches:
            # Keep conflicting holds in refusal order around the counted id.
            occupied = items.keys() - ambiguous[key]
        dest = f"{owner}:{free_id(occupied, owner, name, entries)}"
        if dest in items:
            spare = f"{owner}:{free_id(items, owner, name, entries)}"
            move_item(st, dest, spare)
            moves[dest] = spare
            if dest in groups:
                groups[spare] = groups.pop(dest)
            if dest in keep:
                keep.add(spare)

        move_item(st, key, dest)
        moves[key] = dest
        origins[dest] = key
        if key in groups:
            groups[dest] = groups.pop(key)
        keep.add(dest)

    for dest in entries:
        source = matches.get(dest)
        key = moves.get(source, source)
        if source not in survivors or key == dest:
            continue
        if any(
            {key, dest} <= {h.get("key") for h in r["items"]}
            for r in st.get("refused", [])
        ):
            continue
        move_item(st, key, dest)
        if key in groups:
            groups.setdefault(dest, []).extend(groups.pop(key))
        moves[source] = dest
        origins[dest] = source

    # A part read can give separate ids to problems that used to share one.
    # Carry over only counted texts that the answer did not repeat elsewhere.
    def counted_identity(key, text):
        owner, pr, words, named = problem_identity(key.partition(":")[0], text)
        return owner, pr, words, same_steps(named)

    repeated = (
        {counted_identity(k, v) for k, v in entries.items()}
        if partial and len(entries) > 1
        else set()
    )
    for key, entry in entries.items():
        old = items.get(key, {}).copy()
        origin = origins.get(key, key)
        retained = ()
        if old and (result["read"] != "full" or origin not in shown):
            retained = list(retained_texts(key, old, partial))
        if old:
            items[key].pop("held_texts", None)
        record_counted(st, role, key, entry, n)
        for text in retained:
            if (
                repeated
                and "refused" not in text
                and counted_identity(key, text) in repeated
            ):
                continue
            remember(items[key], text)
        if (
            "refused" in old
            or key in groups
            or origin != key
            or items[key].get("held_texts")
        ):
            strengthen(items[key], old)
        for refusal, held in groups.get(key, ()):
            hold(st, refusal, held, key)

    for key, item in items.items():
        if (
            key.partition(":")[0] in covers(role)
            and key not in keep
            and key not in entries
        ):
            item["open"] = False
            (st.get("accepted_open") or {}).pop(key, None)
    return moves


def hold_items(st, n, _before=None):
    for role in {r["judge"] for r in st.get("refused", []) if r["round"] == n}:
        update_items(st, role, None, n)


def gather_now(loop, *, save=True, incoming=None):
    """Include pending refusals, even those gathered before the work changed."""
    st = loop.st
    if not st["pending"]:
        return
    changed = gather(loop, incoming)
    n = st["pending"]["round"]
    if changed or any(
        "key" not in item
        for entry in st.get("refused", [])
        if entry["round"] == n
        for item in entry["items"]
    ):
        hold_items(st, n)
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
    for entry in refused_data(st):
        used = (
            f"{entry['tokens']} tokens"
            if entry["tokens"] is not None
            else "tokens estimated"
        )
        held = "".join(f", holds {item_tag(key)}" for key in entry["items"])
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
