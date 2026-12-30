"""The result check, the items and the closing lines of loop.py."""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import math

from loop_start import *

# The result rules -----------------------------------------------------------


ANSWER_FIELDS = ("win", "risk", "complexity")
ITEM_LISTS = ("blocking", "improvements", "later")
NUMBER = (int, float)
FIELD_TYPES = {
    "result": {
        "judge": (str, NOT_A_STRING),
        "overall": (NUMBER, NOT_A_NUMBER),
        "dimensions": (dict, WRONG_TYPE),
        "answers": (dict, WRONG_TYPE),
        "verdict": (str, NOT_A_VERDICT),
        "read": (str, WRONG_TYPE),
        "unread": (str, NOT_A_STRING),
        "win": (str, WRONG_TYPE),
        "risk": (str, WRONG_TYPE),
        "still_open": (list, WRONG_TYPE),
        **dict.fromkeys(ITEM_LISTS, (list, WRONG_TYPE)),
    },
    "answers": dict.fromkeys(ANSWER_FIELDS, (str, NOT_A_STRING)),
    "item": {
        **dict.fromkeys(
            ("id", "problem", "evidence", "fix", "check"), (str, NOT_A_STRING)
        ),
        "label": (str, NOT_A_LABEL),
        "about": (str, NOT_AN_ABOUT),
        "owner_kind": (str, NOT_AN_OWNER_KIND),
        "needed_for_10": (bool, WRONG_TYPE),
        "pr": (int, WRONG_TYPE),
    },
}


def empty_extra(value):
    return (
        value is None
        or value in ([], {})
        or (isinstance(value, str) and not value.strip())
    )


def field_type_matches(value, kind):
    # JSON booleans are not numbers, despite bool inheriting from int.
    return isinstance(value, kind) and (kind is bool or not isinstance(value, bool))


def check_fields(obj, scope, path=""):
    """Check optional fields too, even when this loop does not use them."""
    for key, value in obj.items():
        spec = FIELD_TYPES[scope].get(key)
        if spec is None:
            if not empty_extra(value):
                raise NoScore(
                    path + (shown_value(key) or '""'),
                    'unknown field; put items in "blocking" or "improvements"',
                )
            continue
        kind, error = spec
        if not field_type_matches(value, kind):
            raise NoScore(path + key, error)


def once(pairs):
    """An object of an answer; one that gives a key twice cannot be read, since only
    the last value would be seen."""
    out = dict(pairs)
    if len(out) < len(pairs):
        raise ValueError("a key given twice")
    return out


def _number(value, field):
    if not field_type_matches(value, NUMBER):
        raise NoScore(field, NOT_A_NUMBER)
    if isinstance(value, float) and not math.isfinite(value):
        raise NoScore(field, NOT_A_NUMBER)
    if not 0 <= value <= 10:
        raise NoScore(field, OUT_OF_RANGE)
    if (value * 2) % 1:
        raise NoScore(field, NOT_HALF_STEP)
    return value


def _text(item, key, field):
    """A string field, not empty and not too long; field is the place of item
    in the answer, empty for the top level."""
    name = f"{field}.{key}" if field else key
    if key not in item:
        raise NoScore(name, MISSING)
    value = item[key]
    if not value.strip():
        raise NoScore(name, EMPTY)
    if len(value) > MAX_FIELD:
        raise NoScore(name, TOO_LONG)
    return value


def _label(item, name, field):
    """The label of one item: blocker in blocking, should or nit elsewhere."""
    if "label" not in item:
        raise NoScore(f"{field}.label", MISSING)
    label = item["label"]
    if label not in LABELS:
        raise NoScore(f"{field}.label", NOT_A_LABEL)
    if (label == "blocker") != (name == "blocking"):
        raise NoScore(f"{field}.label", WRONG_LIST)
    return label


def _owner_kind(item, field, kinds):
    """The owner kind of one item: "none" or a kind of the Owner decides: line."""
    if "owner_kind" not in item:
        raise NoScore(f"{field}.owner_kind", MISSING)
    kind = item["owner_kind"]
    if kind != "none" and kind not in kinds:
        raise NoScore(f"{field}.owner_kind", NOT_AN_OWNER_KIND)
    return kind


def _about(item, field):
    """What one item is about: correctness, security, money or other."""
    if "about" not in item:
        raise NoScore(f"{field}.about", MISSING)
    about = item["about"]
    if about not in ABOUTS:
        raise NoScore(f"{field}.about", NOT_AN_ABOUT)
    return about


def _verdict(data, entries):
    """APPROVE or CHANGES; APPROVE holds no blocker and no should item."""
    if "verdict" not in data:
        raise NoScore("verdict", MISSING)
    verdict = data["verdict"]
    if verdict not in VERDICTS:
        raise NoScore("verdict", NOT_A_VERDICT)
    if verdict == "APPROVE" and any(e.get("label") in REAL_LABELS for e in entries):
        raise NoScore("verdict", APPROVE_WITH_CATCH)
    return verdict


def names_a_place(text):
    """True when evidence names a file:line or a section of the plan."""
    return bool(places(text))


def section_names(text, hit):
    """(kind, names, end) of the section, step or criterion SECTION found."""
    words = hit.group().strip()
    before = text[: hit.start()].rpartition("\n")[2][-300:]
    if words[0] in "\"'`\u2019\u201d":
        opened = re.escape(OPENS.get(words[0], words[0]))
        name = re.search(rf".*(?<!\w){opened}(.+)\Z", before)
        return "section", [name[1] if name else before + words], hit.end()
    if words[0] not in "#\u00a7" and words.casefold().endswith("section"):
        name = words[: -len("section")]
        if capitals := CAPITALS.search(before):
            name = capitals.group() + name
        return "section", [name], hit.end()
    kind = "section"
    if words[0] == "#":
        at = hit.end() - 1
    elif words[0] == "\u00a7":
        at = text.index("\u00a7", hit.start()) + 1
    else:
        first = re.match(r"[^\W\d_]+", words)[0]
        kind = {"st": "step", "cr": "criterion"}.get(first[:2].casefold(), kind)
        at = hit.start() + len(first)
    if words[0] != "#":
        for several, one in NAME_LISTS:
            if listed := several.match(text, at):
                names = [m.group() for m in one.finditer(listed.group())]
                if one is NAME_LISTS[1][1]:
                    names = [name[1:-1] for name in names]
                return kind, [name.lstrip("#") for name in names], listed.end()
    if name := HEADING.match(text, at):
        return kind, [name[1]], name.end()
    # A name of marks alone: the rest of its line.
    end = text.find("\n", hit.end())
    end = len(text) if end < 0 else end
    return kind, [text[at:end]], end


def places(text):
    """The places evidence names, as (kind, name, line): each file with its line,
    and each section or heading, step and criterion. One after the name of its
    document (plan.md step 2) is there with and without it."""

    def plain(name):
        return " ".join(name.replace("\u2013", "-").casefold().split())

    found = {
        ("file", plain(m[1]).removeprefix("./"), plain(m[2]).replace("l", ""))
        for m in FILE_LINE.finditer(text)
        if LETTER.search(m[1])
    }
    at = 0
    while hit := SECTION.search(text, at):
        kind, names, end = section_names(text, hit)
        at = max(end, hit.end())
        document = DOCUMENT.search(text[max(0, hit.start() - 300) : hit.start()])
        for name in map(plain, names):
            found.add((kind, name, ""))
            if document:
                path = plain(document[1]).removeprefix("./")
                found.add((f"document {kind}", f"{path} {name}", ""))
    return frozenset(found)


def check_result(
    raw: bytes,
    role: str,
    open_ids=(),
    mode="full",
    prs=(),
    closed=False,
    legacy=False,
    kinds=(),
    about=None,
) -> dict:
    """The result of one judge as a score, or NoScore with its reason.

    `open_ids` are the ids that were open in this judge's last counted result;
    a `still_open` entry must be one of them. `mode` is the read of the brief,
    which holds when the answer names none. `prs` are the pull requests of a
    stack loop; each item must name one of them. A combined judge names each
    item <role>:<id>, with one of its two roles. `closed` says the list is
    closed: an improvement whose id is not open and each entry of "later" is a
    later item, which does not lower the counted score; "given" keeps the score
    the judge wrote. Each item carries a label and the result a verdict;
    `legacy` reads a result stored before labels, which may lack both. With
    `kinds`, the project's Owner decides: line, each item carries "owner_kind".
    `about` is {open id: what the item is about}, None for a loop of schema 1:
    with it each item says what it is about. An open item stays about correctness,
    security or money, and an item about one of them is needed for the 10, stays
    in a closed list and is never a later item.
    """
    if len(raw) > MAX_RESULT:
        raise NoScore("size", OVER_SIZE)
    if raw.startswith(BOM):
        raise NoScore("json", NOT_ONE_OBJECT)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise NoScore("encoding", NOT_UTF8) from None
    try:
        data = json.loads(text, object_pairs_hook=once)
    except (ValueError, RecursionError):
        raise NoScore("json", NOT_ONE_OBJECT) from None
    if not isinstance(data, dict):
        raise NoScore("json", NOT_ONE_OBJECT)

    check_fields(data, "result")

    if "overall" not in data:
        raise NoScore("overall", MISSING)
    overall = _number(data["overall"], "overall")

    if "dimensions" not in data:
        raise NoScore("dimensions", MISSING)
    dimensions = data["dimensions"]
    if len(dimensions) > MAX_DIMENSIONS:
        raise NoScore("dimensions", TOO_MANY)
    for i, (name, value) in enumerate(dimensions.items(), 1):
        shown = f".{name}" if DIMENSION.fullmatch(name) else f"[{i}]"
        _number(value, f"dimensions{shown}")

    lists = {}
    for name in ("blocking", "improvements"):
        if name not in data:
            raise NoScore(name, MISSING)
        lists[name] = data[name]
    if "later" in data:
        lists["later"] = data["later"]
    if sum(len(entries) for entries in lists.values()) > MAX_ITEMS:
        raise NoScore("improvements", TOO_MANY)

    seen = {}
    items = {"blocking": [], "improvements": [], "later": []}
    for name, entries in lists.items():
        for i, item in enumerate(entries, 1):
            field = f"{name}[{i}]"
            if not isinstance(item, dict):
                raise NoScore(field, WRONG_TYPE)
            for optional, required in (("pr", prs), ("owner_kind", kinds)):
                if not required and item.get(optional) is None:
                    item.pop(optional, None)
            check_fields(item, "item", field + ".")
            if "id" not in item:
                raise NoScore(f"{field}.id", MISSING)
            item_id = item["id"]
            if is_combined(role):
                owner, _, bare = item_id.partition(":")
                if owner not in covers(role) or not ITEM_ID.fullmatch(bare):
                    raise NoScore(f"{field}.id", NOT_ROLE_ID)
            elif not ITEM_ID.fullmatch(item_id):
                raise NoScore(f"{field}.id", NOT_AN_ID)
            if item_id in seen:
                raise NoScore(f"{field}.id", NOT_UNIQUE)
            entry = {
                "id": item_id,
                "kind": "blocking" if name == "blocking" else "improvement",
                "problem": _text(item, "problem", field),
                "evidence": _text(item, "evidence", field),
                "fix": _text(item, "fix", field),
                "check": _text(item, "check", field),
            }
            if not names_a_place(entry["evidence"]):
                raise NoScore(f"{field}.evidence", NO_PLACE)
            if not legacy or "label" in item:
                entry["label"] = _label(item, name, field)
            if kinds and _owner_kind(item, field, kinds) != "none":
                entry["owner_kind"] = item["owner_kind"]
            if "needed_for_10" in item:
                entry["needed_for_10"] = item["needed_for_10"]
            if about is not None:
                entry["about"] = _about(item, field)
                if entry["about"] == "other":
                    entry["about"] = about.get(item_id, "other")
                if entry["about"] in SERIOUS:
                    entry["needed_for_10"] = True
                    if name == "later":
                        raise NoScore(f"{field} {item_id}", SERIOUS_LATER)
            if prs:
                entry["pr"] = item_pr(item, f"{field}.pr", prs)
            seen[item_id] = entry
            items[name].append(entry)

    verdict = None
    if not legacy or "verdict" in data:
        verdict = _verdict(data, seen.values())

    later = items["later"]
    if closed:
        kept = [
            e
            for e in items["improvements"]
            if e["id"] in open_ids or e.get("about") in SERIOUS
        ]
        later = [e for e in items["improvements"] if e not in kept] + later
        items["improvements"] = kept
    raised = {e["id"] for e in items["blocking"] + items["improvements"]}

    still_open = []
    if "still_open" in data:
        entries = data["still_open"]
        for i, item_id in enumerate(entries, 1):
            if not isinstance(item_id, str):
                raise NoScore(f"still_open[{i}]", WRONG_TYPE)
            if item_id not in open_ids or item_id not in raised:
                raise NoScore(f"still_open[{i}]", NOT_OPEN_ID)
            still_open.append(item_id)

    levels = {}
    for key in ("win", "risk"):
        if key not in data:
            raise NoScore(key, MISSING)
        if data[key] not in LEVELS:
            raise NoScore(key, NOT_A_LEVEL)
        levels[key] = data[key]
    if "answers" not in data:
        raise NoScore("answers", MISSING)
    check_fields(data["answers"], "answers", "answers.")
    answers = {key: _text(data["answers"], key, "answers") for key in ANSWER_FIELDS}

    read = mode if mode in READS else "full"
    if "read" in data:
        if data["read"] not in READS:
            raise NoScore("read", WRONG_TYPE)
        read = data["read"]
    if "unread" in data:
        _text(data, "unread", "")

    if "judge" in data and data["judge"] != role:
        raise NoScore("judge", NOT_THE_ROLE)

    named = items["blocking"] + [
        e for e in items["improvements"] if e.get("needed_for_10") is not False
    ]
    given = overall
    if closed and later and not named:
        overall = 10
    if overall < 10 and not named:
        raise NoScore("overall", BELOW_NO_ITEM)

    if overall == 10:
        if items["blocking"]:
            raise NoScore("overall", TEN_WITH_BLOCKING)
        for e in items["improvements"]:
            if e.get("about") in SERIOUS:
                raise NoScore(f"item {e['id']}", TEN_WITH_SERIOUS)
        if any(e.get("needed_for_10") is not False for e in items["improvements"]):
            raise NoScore("overall", TEN_WITH_OPEN)
        part = read == "part" or (mode == "full" and read != "full")
        if read != "full" and (part or not closed):
            raise NoScore("overall", TEN_NOT_FULL)

    out = {
        "overall": overall,
        "blocking": items["blocking"],
        "improvements": items["improvements"],
        "still_open": still_open,
        "read": read,
        "win": levels["win"],
        "risk": levels["risk"],
        "answers": answers,
    }
    if closed or later:
        out["later"] = later
    if closed:
        out["given"] = given
    if verdict:
        out["verdict"] = verdict
    return out


def open_ids(st, judge):
    """The open ids of a judge's roles: bare for a one-role judge, <role>:<id>
    for a combined one."""
    mine = covers(judge)
    return {
        key if is_combined(judge) else key.partition(":")[2]
        for key, item in st["items"].items()
        if key.partition(":")[0] in mine and item["open"]
    }


def open_abouts(st, judge):
    """{open id of this judge: what the item is about}; None in an old loop."""
    if not new_loop(st):
        return None
    out = {}
    for key, item in st["items"].items():
        role, _, bare = key.partition(":")
        if role in covers(judge) and item["open"]:
            out[key if is_combined(judge) else bare] = item["about"]
    return out


# Items and the Fix list -------------------------------------------------------


def effective_open(item):
    return item["open"] and (
        not item["settled"] or bool(item["settled"]["raised_again"])
    )


def settled_counts(st):
    settled = [
        it
        for it in st["items"].values()
        if it["settled"] and not it["settled"]["raised_again"]
    ]
    return len(settled), sum(1 for it in settled if it["kind"] == "blocking")


def settled_suffix(st):
    n, b = settled_counts(st)
    return f", {n} settled ({b} blocking)" if n else ""


def ordered_open(st):
    """The open items: blocking, carried, new; each as (key, item).

    Carried items were first raised before the last round; an item of a skipped
    judge carries over unchanged, so it is listed as carried though no judge
    raised it again.

    Within a group the order is the panel's, then the round an item was first
    raised, then its id, so the list does not depend on how the state was saved.
    """
    last = len(st["rounds"])
    panel = list(st["panel"])

    def place(entry):
        role, _, item_id = entry[0].partition(":")
        where = panel.index(role) if role in panel else len(panel)
        return where, entry[1]["first"], item_id

    items = sorted(
        ((k, it) for k, it in st["items"].items() if effective_open(it)), key=place
    )
    blocking = [x for x in items if x[1]["kind"] == "blocking"]
    carried = [x for x in items if x[1]["kind"] != "blocking" and x[1]["first"] < last]
    new = [x for x in items if x[1]["kind"] != "blocking" and x[1]["first"] >= last]
    return blocking + carried + new


def item_tag(key):
    role, _, item_id = key.partition(":")
    return f"[{role} {item_id}]"


def owner_waits(st):
    """The open items, and the later items not settled, of a kind the project's
    Owner decides: line names, as (key, item): the pull request waits for the
    owner while there is one."""
    kinds = owner_kinds(st["switches"])
    if not kinds or st.get("kind") == "plan":
        return []
    out = [(k, it) for k, it in ordered_open(st) if it.get("owner_kind") in kinds]
    for entry in st.get("later") or []:
        if entry.get("done") or entry.get("decided"):
            continue
        if entry.get("owner_kind") in kinds:
            out.append((f"{entry['role']}:{entry['id']}", entry))
    return out


def owner_text(st):
    """What the stop report says about the Owner decides: line; '' without it."""
    kinds = owner_kinds(st["switches"])
    if not kinds or st.get("kind") == "plan":
        return ""
    waits = owner_waits(st)
    if not waits:
        if not (open_counts(st)[0] or st.get("later")):
            return ""
        return f" No open item waits for the owner (Owner decides: {', '.join(kinds)})."
    tags = ", ".join(f"{item_tag(k)} ({it['owner_kind']})" for k, it in waits)
    return (
        f" Waits for the owner: {tags}, a kind the Owner decides: line names; the "
        "pull request stays open."
    )


OWNER_NEXT = (
    "ask the owner (the question tool) before anything is filed and record the "
    "answer with loop.py settle <role> <id> --note <why> and --done (fixed) or "
    "--issue N (an issue opened for it, in private if it must not be public), then "
)
OWNER_AFTER = (
    "ask the owner (the question tool) and record the answer with loop.py settle "
    "<role> <id> --note <why> and --issue N (its issue above) or --done (fixed), "
    "then "
)


def owner_next(st):
    """The first step of Next: while an item waits for the owner; else ''."""
    return OWNER_NEXT if owner_waits(st) else ""


def field_text(text):
    """One field of a Fix line: cut at LIMIT characters with a mark."""
    shown = clean(text, MAX_FIELD)
    if len(shown) > LIMIT:
        return shown[: LIMIT - len(CUT_MARK)] + CUT_MARK
    return shown


def is_cut(item):
    fields = ("problem", "evidence", "fix", "check")
    return any(len(clean(item.get(f, ""), MAX_FIELD)) > LIMIT for f in fields)


def item_pr(item, field, prs):
    if "pr" not in item:
        raise NoScore(field, MISSING)
    if item["pr"] not in prs:
        raise NoScore(field, NOT_IN_STACK)
    return item["pr"]


def item_texts(item):
    return (item, *item.get("held_texts", {}).get("others", ()))


def item_line(key, item, accepted=False):
    """The Fix line of an item; accepted: the user took the work with it."""
    role, _, item_id = key.partition(":")
    on = f" on #{item['pr']}" if "pr" in item else ""
    if item.get("about") in SERIOUS:
        on += f", {item['about']}"
    if item.get("refused"):
        on += ", from a refused answer"
    if accepted:
        on += ", accepted"
    line = (
        f"  [{role} {item_id}{on}] {field_text(item['problem'])} | evidence: "
        f"{field_text(item['evidence'])} | fix: {field_text(item['fix'])}"
    )
    if item.get("check"):
        line += f" | check: {field_text(item['check'])}"
    for text in item.get("held_texts", {}).get("others", ()):
        line += "\n    " + " | ".join(
            f"{field}: {field_text(text[field])}"
            for field in ("problem", "evidence", "fix", "check")
            if text.get(field)
        )
    if item["settled"] and item["settled"]["raised_again"]:
        line += (
            " (raised again after being settled: fix it only if the judge gives new "
            "evidence, else ask the user)"
        )
    return line


def questions_sha(loop):
    data = loop.read("questions.md")
    return sha256(data) if data else ""


def fix_before_final(st):
    return open_counts(st)[0] and any(
        score != 10 for score in st["rounds"][-1]["scores"].values()
    )


def print_items(loop, questions_since=None):
    """The Fix list, under its helper line; returns (items, blocking)."""
    st = loop.st
    items = ordered_open(st)
    lines = []
    if questions_since:
        lines.append(
            f"  New answers: questions.md changed since round {questions_since}; read "
            "it first"
        )
    lines += [item_line(k, it, is_accepted(st, k)) for k, it in items]
    if lines:
        final = st.get("final") and not st["pending"]
        finished = st["outcome"] not in UNFINISHED or (
            final and not fix_before_final(st)
        )
        say("Items left:" if finished else "Items to fix:")
        for line in lines:
            say(line)
    files = []
    for key, item in items:
        for it in item_texts(item):
            judge = it.get("judge") or key.partition(":")[0]
            end = f"refused{it['refused']}.txt" if it.get("refused") else "json"
            source = it.get("text_round", item["last"])
            path = f"{loop.rel}/judge/r{source}_{judge}.{end}"
            if is_cut(it) and path not in files:
                files.append(path)
    for path in files:
        say(f"  [cut] fields in full: {path}")
    return len(items), sum(1 for _, it in items if it["kind"] == "blocking")


def fix_next(st):
    agents = st.get("agents", "kit")
    if st["kind"] == "plan":
        who = agent_word(agents, "kit-planner")
        return f"have {who} fix these items, then {BRIEF_WAVE}."
    who = agent_word(agents, "kit-builder")
    if st.get("stack"):
        return stack_fix_next(who, "fix only its items (on #N) and commit")
    return f"have {who} fix these items and commit, then {BRIEF_WAVE}."


def stack_fix_next(who, work):
    """The Next words of a stack fix pass: one fixer per pull request."""
    return (
        f"one fixer per pull request, bottom first: check out its branch, have "
        f"{who} {work}, then merge that branch into the next pull request up "
        f"(python3 ~/.claude/skills/ship/ship_stack.py update <the branch above>; "
        f"never rebase) before the next fixer starts; then {BRIEF_WAVE}."
    )


def plan_handover(st):
    n = len(st["rounds"])
    who = agent_word(st.get("agents", "kit"), "kit-builder")
    return (
        f"check out a work branch, have {who} build docs/loops/{st['name']}/plan/"
        f"plan.r{n}.md and commit, then loop.py start build --plan-loop {st['name']}."
    )


def averages_line(st):
    return "Averages: " + ", ".join(
        f"round {r['n']} {average_text(r['average'])}" for r in st["rounds"]
    )


def below_ten(st):
    last = st["rounds"][-1]["scores"] if st["rounds"] else {}
    low = [f"{role} {score_text(s)}" for role, s in last.items() if s != 10]
    return "Judges below 10: " + (", ".join(low) if low else "none")


def brief_name(mode):
    """A brief's mode as status shows it: "changes" next to a score reads like
    the verdict CHANGES, so it shows as "delta"."""
    return mode.replace("changes", "delta")


def judge_mode(rnd, role):
    """A judge's mode in a round; a judge whose read differs from it says so,
    and a judge that read gives its win and risk."""
    mode = rnd.get("modes", {}).get(role, "full")
    read = rnd.get("read", {}).get(role)
    if read and read != mode:
        mode = f"{mode}, read {read}"
    mode = brief_name(mode)
    win, risk = rnd.get("win", {}).get(role), rnd.get("risk", {}).get(role)
    if win and risk:
        mode += f" win {win} risk {risk}"
    return mode


def in_order(st, scores):
    """The judges of a round: the panel's order, then the rest as saved."""
    judges = [role for role in st.get("panel", ()) if role in scores]
    return judges + [judge for judge in scores if judge not in judges]


def progress_line(st):
    r = st["rounds"][-1]
    text = f"Round {r['n']} of {st['budget']}: average {average_text(r['average'])}"
    if len(st["rounds"]) > 1 and panel_of(st, st["rounds"][-2]) == panel_of(st, r):
        text += f" (round before: {average_text(st['rounds'][-2]['average'])})"
    scores = ", ".join(
        f"{role} {score_text(r['scores'][role])} {judge_mode(r, role)}"
        for role in in_order(st, r["scores"])
    )
    return f"{text}; {scores}"


# Closing lines ----------------------------------------------------------------

STALLED_WAIT = (
    "STOP: the loop is stalled. Next: find the cause; when it needs the user, ask "
    "(the skill's options for a stalled build); then loop.py diagnosed --note."
)
USER_WAIT = (
    "STOP: waiting for the user's answer. "
    "Next: ask the user, then loop.py resume, accept or abandon."
)
STALLED = (
    "STOP: stalled, less than 0.2 above the best average in two rounds. Next: read "
    "the judge items and find the cause (judges disagree, a fix trades one gap for "
    "another, or a decision of the user is missing); when it needs the user, ask (the "
    "skill's options for a stalled build); then loop.py diagnosed --note."
)
ASK = (
    "STOP: ask the user, less than 0.2 gain in two rounds. Next: explain what holds "
    "the score back and ask how to go on (the skill's options for ask); then loop.py "
    "resume, accept or abandon."
)
BLOCKED = (
    "STOP: blocking items left after the last round. Next: ask the user (the skill's "
    "options for blocked); then loop.py resume --rounds N, accept or abandon."
)
ABANDONED = (
    "Abandoned: nothing counts as judged. Next: loop.py leftovers lists the "
    "follow-up issues for the closing report; loop.py start when the work is to "
    "be judged again."
)


ACCEPT_WAY = "accept or abandon"


def accept_asks(st):
    """True when accept needs --user-ok: in an `ask`, `blocked` or `spent` loop, while a
    serious item is open and while T3 was called and has not read."""
    stopped = st["outcome"] in ("ask", "blocked", "spent")
    return new_loop(st) and bool(stopped or t3_unread(st) or serious_open(st))


def name_ok(st, text):
    """A text that offers "accept or abandon", with the --user-ok accept needs."""
    if not accept_asks(st):
        return text
    return text.replace(ACCEPT_WAY, "accept --user-ok or abandon")


def t3_left(st):
    """True when the loop stopped before T3, first called after the last round,
    could read."""
    return st["outcome"] in ("blocked", "spent") and t3_unread(st)


def serious_count(n):
    verb = "is" if n == 1 else "are"
    return f"{count(n, 'item')} that {verb} blocking or {SERIOUS_WORDS}"


def waiting_words(st):
    """(the reason, the ways on) of a new loop that waits for the user
    (references/last-round.md)."""
    n, held = len(st["rounds"]), len(serious_open(st))
    stop = stop_now(st)
    unread = "T3 has a case and no round is left"
    note = '--note "..."'
    take = f"accept --user-ok {note}"
    abandon = f"abandon {note}"
    choices = f"{take} or {abandon}"
    if stop:
        reason = (
            f"stopped early by {stop['rule']} after round {n}; the fixes since are "
            "not judged"
        )
        ways = f"resume {note} to go on with the rounds left, {choices}"
        unread = T3_WAITS
    elif held:
        reason = (
            f"{serious_count(held)} "
            f"{'is' if held == 1 else 'are'} left "
            "after the last round"
        )
        ways = f"resume --rounds N {note}, {choices}"
    elif t3_left(st):
        return unread, f"resume --rounds 1 {note} to let it read, {choices}"
    elif st.get("held"):
        reason = f"plan.md changed since round {n} and no round is left"
        ways = f"resume --rounds 1 {note} to judge the change, {choices}"
    else:
        rest = open_counts(st)[0]
        reason = "every item is settled"
        if rest:
            reason = (
                "every blocking, correctness, security and money item is settled; "
                f"{count(rest, 'other item')} {'is' if rest == 1 else 'are'} left"
            )
        ways = f"{take}, resume --rounds N {note} or {abandon}"
    if t3_left(st):
        reason += f"; {unread}"
    return reason, ways


def accept_reason(st):
    """All reasons why accept needs the user's yes."""
    if st["outcome"] == "blocked":
        return waiting_words(st)[0]
    held = len(serious_open(st))
    reasons = []
    if st["outcome"] == "ask":
        reasons.append("the plan is waiting for the user")
    if held:
        reasons.append(f"{serious_count(held)} {'remains' if held == 1 else 'remain'}")
    if st["outcome"] == "spent":
        reasons.append("the token budget is reached")
    return "; ".join(reasons + [T3_WAITS] * t3_unread(st))


def blocked_line(st):
    if new_loop(st):
        reason, ways = waiting_words(st)
        return (
            f"STOP: {reason}. Next: ask the user (the skill's options for blocked); "
            f"then loop.py {ways}."
        )
    stop = stop_now(st)
    if not stop:
        return BLOCKED
    return (
        f"STOP: stopped early by {stop['rule']} after round {stop['round']}; the "
        "fixes since that round are not judged. Next: ask the user (the skill's "
        "options for blocked); then loop.py resume --note to judge them, accept, or "
        "abandon to split the work."
    )


def open_counts(st):
    items = [it for it in st["items"].values() if effective_open(it)]
    return len(items), sum(1 for it in items if it["kind"] == "blocking")


def is_accepted(st, key):
    """True while an open item is what the user took with the work: raised again
    as blocking, or about another serious thing, it is open again."""
    took, item = (st.get("accepted_open") or {}).get(key), st["items"].get(key)
    if not took or not item or not effective_open(item):
        return False
    if item["kind"] == "blocking" and took["kind"] != "blocking":
        return False
    return item["about"] == "other" or item["about"] == took["about"]


def serious_items(st):
    """The keys of the open items that are blocking or about correctness, security
    or money; in a loop of schema 1 the blocking ones."""
    return [
        key
        for key, item in ordered_open(st)
        if item["kind"] == "blocking" or item.get("about") in SERIOUS
    ]


def serious_open(st):
    """The serious items that wait for the user: open and not accepted."""
    return [key for key in serious_items(st) if not is_accepted(st, key)]


def open_words(st, blocking):
    """The words after a count of open items; only a loop that stopped for the user
    says that they wait."""
    text = f"{blocking} blocking"
    if new_loop(st):
        held = serious_open(st)
        n = len(held)
        if st["outcome"] in ("open", "stalled", "abandoned"):
            if not n:
                return "none serious"
            b = sum(1 for key in held if st["items"][key]["kind"] == "blocking")
            if n == 1 and b:
                return "1 serious item, blocking"
            return f"{n} serious, {f'{b} of them' if b else 'none'} blocking"
        if n or st["outcome"] != "accepted":
            text += f", {n} {'waits' if n == 1 else 'wait'} for the user"
    return text


def after_next(st):
    """What comes after a finished loop: the build, or the acceptance test."""
    return plan_handover(st) if st["kind"] == "plan" else "the acceptance test."


def finish_step(st, left):
    """The steps that end a finished loop: file what is left, push, finish."""
    step = "loop.py leftovers --file, " if left else ""
    if st["kind"] == "plan":
        return f"{step}loop.py finish, then "
    return f"{step}push the branch, open its pull request, loop.py finish, then "


def done_line(st):
    n = len(st["rounds"])
    k, _ = open_counts(st)
    head = f"Done: 10 from every judge in {count(n, 'round')}"
    if k:
        head += f", {count(k, 'improvement')} left"
    head += settled_suffix(st)
    left = bool(k or st.get("later"))
    owner = owner_text(st)
    steps = f"{owner_next(st)}{finish_step(st, left)}{after_next(st)}"
    return f"{head}.{owner} Next: {steps}"


def leftovers_next(st):
    return f"{owner_next(st)}{finish_step(st, True)}{after_next(st)}"


def budget_line(st):
    k, _ = open_counts(st)
    avg = average_text(st["rounds"][-1]["average"])
    head = "Budget used: "
    stop = stop_now(st)
    if stop:
        head = f"Stopped early by {stop['rule']} after round {stop['round']}: "
    return (
        f"{head}{count(len(st['rounds']), 'round')}, average {avg}, "
        f"{count(k, 'item')} left{settled_suffix(st)}.{owner_text(st)} "
        f"Next: {leftovers_next(st)}"
    )


def accepted_line(st):
    k, b = open_counts(st)
    return (
        f"Accepted: by the user in round {len(st['rounds'])} of {st['budget']} with "
        f"{count(k, 'item')} left ({open_words(st, b)}). Next: {leftovers_next(st)}"
    )


def skipped_line(st):
    skip = st["skip"]
    return (
        f"Skipped: {short(st['commit'])} ({count(skip.get('files', 0), 'file')}, "
        f"{count(skip.get('lines', 0), 'line')}) is recorded as not judged. "
        "Next: the acceptance test."
    )


def state_exit(loop):
    """The line `round` gives for a loop that is not open."""
    outcome = loop.st["outcome"]
    if outcome == "blocked" and new_loop(loop.st):
        return Exit(3, closing_line(loop))
    if outcome == "blocked" and stop_now(loop.st):
        return Exit(3, blocked_line(loop.st))
    if outcome == "stalled":
        return Exit(3, STALLED_WAIT)
    if outcome in ("ask", "blocked"):
        return Exit(3, name_ok(loop.st, USER_WAIT))
    if outcome == "spent":
        return Exit(3, name_ok(loop.st, spent_line(loop.st)))
    return Exit(
        2,
        f"Refused: this loop ended ({outcome_text(loop.st)}). Next: loop.py status.",
    )


def closing_line(loop):
    st = loop.st
    lines = {
        "done": done_line,
        "budget": budget_line,
        "accepted": accepted_line,
        "skip": skipped_line,
        "spent": spent_line,
        "blocked": blocked_line,
    }
    if st["outcome"] in lines:
        line = lines[st["outcome"]](st)
    else:
        line = {
            "abandoned": ABANDONED,
            "stalled": STALLED,
            "ask": ASK,
        }[st["outcome"]]
    line = name_ok(st, line)
    if st["outcome"] in ("blocked", "spent", "stalled", "ask") and owner_waits(st):
        # The owner's items still wait behind whatever else stopped the loop.
        head, sep, tail = line.partition(" Next: ")
        line = f"{head}{owner_text(st)}{sep}{tail}"
    return line
