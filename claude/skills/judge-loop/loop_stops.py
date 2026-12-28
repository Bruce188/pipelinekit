"""The rules that stop a judge loop early: a round that leaves nothing serious
open, a round of nits alone, two dry rounds in a row, fixes that change only
docs, comments or formatting, and fixes that grow the change too much. A "Judge
rules off:" line turns a rule off; references/stopping.md explains them."""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import os

from loop_sweep import *

ROUND_LOG = "rounds.jsonl"
UNLABELLED = "unlabelled"


def _words(text):
    """The words of a text, as a tuple."""
    return tuple(text.split())


# The comment marks of a line, by file extension; a file of no known kind
# compares without its blank lines and spacing alone.
HASH_COMMENTS = _words(
    ".py .sh .bash .zsh .rb .pl .yml .yaml .toml .cfg .ini .conf .r .ps1 .tf "
    ".mk .cmake .dockerfile"
)
HASH_NAMES = ("makefile", "dockerfile", "gemfile", "rakefile")
SLASH_COMMENTS = _words(
    ".js .jsx .ts .tsx .mjs .cjs .go .rs .c .h .cc .cpp .hpp .java .kt .kts "
    ".swift .cs .scala .dart .php .css .scss .less"
)
DASH_COMMENTS = (".sql", ".lua", ".hs")
# Where leading whitespace is code: indentation there changes what runs.
INDENTED = (".py", ".yml", ".yaml", ".mk", ".sh")
INDENTED_NAMES = ("makefile",)


# Labels and the round log -------------------------------------------------------


def label_counts(st):
    """{label: count} of the items open after a round; an item a judge raised
    before labels counts as unlabelled, a real catch."""
    counts = dict.fromkeys(LABELS, 0)
    for item in st["items"].values():
        if effective_open(item):
            label = item.get("label", UNLABELLED)
            counts[label] = counts.get(label, 0) + 1
    return counts


def real_catches(labels):
    return sum(v for k, v in labels.items() if k != "nit")


def judge_tokens(rnd):
    """The tokens of a round's judges, or "unknown" when one that read gave
    none."""
    tokens = rnd.get("tokens") or {}
    readers = rnd.get("read") or {}
    if all(judge in tokens for judge in readers):
        return sum(tokens.values())
    return "unknown"


def round_record(rnd):
    return {
        "round": rnd["n"],
        "labels": rnd["labels"],
        "judge_tokens": judge_tokens(rnd),
        "fix_tokens": rnd.get("fix_tokens", "unknown"),
    }


def labels_line(rnd):
    """The labels of a counted round and its cost, or '' for a round counted
    before labels."""
    labels = rnd.get("labels")
    if not isinstance(labels, dict):
        return ""
    parts = [f"{labels.get(k, 0)} {k}" for k in LABELS]
    if labels.get(UNLABELLED):
        parts.append(f"{labels[UNLABELLED]} {UNLABELLED}")
    rec = round_record(rnd)
    return (
        f"Labels r{rnd['n']}: {', '.join(parts)}; cost: judge tokens "
        f"{rec['judge_tokens']}, fix tokens {rec['fix_tokens']}"
    )


def log_line(loop, record):
    old = loop.read(ROUND_LOG) or b""
    line = json.dumps(record, sort_keys=True) + "\n"
    loop.write(ROUND_LOG, old + line.encode("utf-8"))


def log_round(loop, rnd):
    """Add the round's line to rounds.jsonl in the loop folder."""
    log_line(loop, round_record(rnd))


def log_stop(loop):
    """Add the line of a stop before a brief to rounds.jsonl: the fix tokens it
    was given are in no round."""
    stop = loop.st["stop"]
    log_line(
        loop,
        {
            "stop": stop["rule"],
            "round": stop["round"],
            "fix_tokens": stop.get("fix_tokens", "unknown"),
        },
    )


# The stops ----------------------------------------------------------------------


def growth_limit(st):
    for entry in st.get("switches") or []:
        if entry.get("key") == "Judge growth" and is_type(entry.get("value"), int):
            return entry["value"]
    return DEFAULT_GROWTH


def stop_loop(st, rule, why, ask=False, fix_tokens=None):
    """End the loop by a stop rule: done with the rounds, or the user's call when
    ask is set or an item still waits for the user."""
    st["outcome"] = "blocked" if ask or serious_open(st) else "budget"
    st["stop"] = {"rule": rule, "round": len(st["rounds"]), "why": why}
    if fix_tokens is not None:
        st["stop"]["fix_tokens"] = fix_tokens
    return why


def stop_line(st):
    """The line that names the rule that stopped the loop and how to turn it
    off."""
    stop = st["stop"]
    rule = stop["rule"]
    return (
        f"Stopped early ({rule}): {stop['why']}. Turn it off with "
        f"'Judge rules off: {rule}' (references/stopping.md)."
    )


def may_stop(st):
    if st["outcome"] != "open" or st.get("final") or not st["rounds"]:
        return False
    stop = st.get("stop")
    if stop and stop.get("round") == len(st["rounds"]):
        return False  # the user went on after this stop
    return not scope_ten(st)


def rescope(loop):
    """A build whose diff has come to touch a Judge to 10 path since start is
    judged to 10 from then on, so no stop rule can end it."""
    st = loop.st
    if loop.kind == "build" and not scope_ten(st) and st.get("base_sha"):
        scope = loop_scope(loop.ctx, st["base"], "build", st["base_sha"])
        if scope["to"] == "ten":
            st["scope"] = scope


def rule_on(st, rule):
    """A rule the project did not turn off and the user did not go past."""
    return rule not in rules_off(st["switches"]) and rule not in (
        st.get("passed_stops") or ()
    )


def needs_full_read(st):
    """A partial read gets its full brief before a stop without a user decision."""
    return (
        new_loop(st)
        and len(st["rounds"]) < st["budget"]
        and "part" in st["rounds"][-1].get("read", {}).values()
    )


def stop_after_round(st, final=False):
    """Stop after a round that leaves nothing serious open (not in a loop of
    schema 1), or one with no real catch: of nits alone, or the second dry round
    in a row since the last stop the user went past. After a final round only
    the first holds. The reason, or ''."""
    if not may_stop(st):
        return ""
    rnd = st["rounds"][-1]
    if new_loop(st):
        if serious_open(st) or needs_full_read(st):
            return ""
        if rule_on(st, "no-serious"):
            why = f"round {rnd['n']} left no open item that is blocking or "
            return stop_loop(st, "no-serious", why + SERIOUS_WORDS)
    if final:
        return ""
    labels = rnd.get("labels")
    if not isinstance(labels, dict) or real_catches(labels):
        return ""
    n = rnd["n"]
    if rule_on(st, "all-nits") and labels.get("nit"):
        return stop_loop(st, "all-nits", f"round {n} raised only nits")
    since = (st.get("stop") or {}).get("round", 0)
    if rule_on(st, "two-dry") and n > 1 and st["rounds"][-2]["n"] > since:
        before = st["rounds"][-2].get("labels")
        if isinstance(before, dict) and not real_catches(before):
            return stop_loop(
                st,
                "two-dry",
                f"two rounds in a row (rounds {n - 1} and {n}) raised no blocker "
                "and no should",
            )
    return ""


def drop_block_comments(lines):
    """The lines without the /* */ comments that start a line; a comment in the
    middle of a line stays, so a glob like "src/**/*.ts" is not cut."""
    kept, inside = [], False
    for line in lines:
        while True:
            if inside:
                end = line.find("*/")
                if end < 0:
                    line = ""
                    break
                line, inside = line[end + 2 :], False
            elif line.lstrip().startswith("/*"):
                line, inside = line[line.find("/*") + 2 :], True
            else:
                break
        kept.append(line)
    return kept


def code_of(path, text):
    """The lines of a file that hold code, without trailing whitespace: blank
    lines and comment-only lines are left out ("#!" is code), and so are /* */
    comments that start a line. Where indentation is code (Python, YAML,
    Makefiles, shell) a line keeps its leading whitespace; elsewhere it loses it
    and each run of whitespace in it becomes one space."""
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    lines = text.splitlines()
    marks = ()
    if ext in HASH_COMMENTS or name in HASH_NAMES:
        marks = ("#",)
    elif ext in SLASH_COMMENTS:
        lines = drop_block_comments(lines)
        marks = ("//",)
    elif ext in DASH_COMMENTS:
        marks = ("--",)
    indented = ext in INDENTED or name in INDENTED_NAMES
    out = []
    for line in lines:
        bare = line.strip()
        if not bare or (bare.startswith(marks) and not bare.startswith("#!")):
            continue
        out.append(line.rstrip() if indented else " ".join(bare.split()))
    return out


def blob(ctx, rev, path):
    """The text of a file at a commit, '' when it is not there, None when it
    is not text."""
    proc = ctx.git.run("cat-file", "blob", f"{rev}:{path}", ok=(0, 128))
    if proc.returncode:
        return ""
    data = proc.stdout
    if len(data) > MAX_TEXT_FILE or b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def cosmetic(ctx, left, right, path):
    """True when a file changed in its docs, comments or whitespace alone."""
    if is_doc(path):
        return True
    old, new = blob(ctx, left, path), blob(ctx, right, path)
    if old is None or new is None:
        return False
    return code_of(path, old) == code_of(path, new)


def stop_before_brief(loop, work, moved, fix_tokens=None):
    """Stop a build loop whose fixes since the last round changed only docs,
    comments or formatting, or added more lines than the growth limit. Rendered
    pages and the files the judged base's .gitattributes marks generated count
    for neither; a lockfile is never cosmetic but its lines are not growth.
    Fixes the judges have not seen end the loop for the user's call: always for
    growth, and for docs-only while a blocker, a should or a serious item is
    open. The reason, or ''."""
    st = loop.st
    if loop.kind == "build" and not st["pending"]:
        rescope(loop)
    if loop.kind != "build" or st["pending"] or moved or not may_stop(st):
        return ""
    growth, docs = rule_on(st, "growth"), rule_on(st, "docs-only")
    if not growth and not docs:
        return ""
    last, head = st["rounds"][-1]["commit"], work["commit"]
    if last == head:
        return ""
    if by_cap(st) and (st.get("tier3") or {}).get("round") == len(st["rounds"]):
        docs = False  # T3 was called and has not read yet: its round comes first
    try:
        rows, subs = changed_rows(loop.ctx, last, head, sep="..")
        pages, marked = generated_names(loop.ctx, last, head, work["base_sha"])
        made = {*pages, *marked}
        rows = [row for row in rows if row[0] not in made]
        n = len(st["rounds"])
        added = sum(a or 0 for path, a, _ in rows if not is_lockfile(path))
        limit = growth_limit(st)
        if growth and added > limit:
            return stop_loop(
                st,
                "growth",
                f"the fixes after round {n} added {count(added, 'line')}, over the "
                f"limit of {limit}",
                ask=True,
                fix_tokens=fix_tokens,
            )
        if (
            docs
            and rows
            and not subs
            and all(cosmetic(loop.ctx, last, head, path) for path, _, _ in rows)
        ):
            ask = bool(real_catches(label_counts(st)))
            if not ask and not serious_open(st) and needs_full_read(st):
                return ""
            return stop_loop(
                st,
                "docs-only",
                f"the fixes after round {n} changed only docs, comments or formatting",
                ask=ask,
                fix_tokens=fix_tokens,
            )
    except GitFailed:
        return ""
    return ""


def stopped_exit(loop):
    """The closing of a loop a stop rule ended before a brief."""
    st = loop.st
    say(stop_line(st))
    if st["outcome"] == "budget":
        return Exit(0, closing_line(loop))
    say(averages_line(st))
    say(below_ten(st))
    print_items(loop)
    return Exit(3, closing_line(loop))
