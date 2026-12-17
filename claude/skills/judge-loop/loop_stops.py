"""The rules that stop a judge loop early: a round of nits alone, two dry
rounds in a row, fixes that change only docs, comments or formatting, and
fixes that grow the change too much. A "Judge rules off:" line turns a rule
off; references/stopping.md explains them."""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import os
import re

from loop_sweep import *

ROUND_LOG = "rounds.jsonl"
UNLABELLED = "unlabelled"


def _words(text):
    """The words of a text, as a tuple."""
    return tuple(text.split())


# The comment marks of a line, by file extension; a file of no known kind
# compares without its whitespace alone.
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
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)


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


def log_round(loop, rnd):
    """Add the round's line to rounds.jsonl in the loop folder."""
    old = loop.read(ROUND_LOG) or b""
    line = json.dumps(round_record(rnd), sort_keys=True) + "\n"
    loop.write(ROUND_LOG, old + line.encode("utf-8"))


# The stops ----------------------------------------------------------------------


def growth_limit(st):
    for entry in st.get("switches") or []:
        if entry.get("key") == "Judge growth" and is_type(entry.get("value"), int):
            return entry["value"]
    return DEFAULT_GROWTH


def stop_loop(st, rule, why):
    """End the loop by a stop rule: out of rounds, or the user's call when a
    blocking item is still open."""
    _, open_blocking = open_counts(st)
    st["outcome"] = "blocked" if open_blocking else "budget"
    st["stop"] = {"rule": rule, "round": len(st["rounds"]), "why": why}
    return why


def may_stop(st):
    if st["outcome"] != "open" or st.get("final") or not st["rounds"]:
        return False
    stop = st.get("stop")
    if stop and stop.get("round") == len(st["rounds"]):
        return False  # the user went on after this stop
    return not scope_ten(st)


def stop_after_round(st):
    """Stop after a round with no real catch: one of nits alone, or the second
    dry round in a row. The reason, or ''."""
    if not may_stop(st):
        return ""
    off = rules_off(st["switches"])
    rnd = st["rounds"][-1]
    labels = rnd.get("labels")
    if not isinstance(labels, dict) or real_catches(labels):
        return ""
    n = rnd["n"]
    if "all-nits" not in off and labels.get("nit"):
        return stop_loop(st, "all-nits", f"round {n} raised only nits")
    if "two-dry" not in off and n > 1:
        before = st["rounds"][-2].get("labels")
        if isinstance(before, dict) and not real_catches(before):
            return stop_loop(
                st,
                "two-dry",
                f"two rounds in a row (rounds {n - 1} and {n}) raised no blocker "
                "and no should",
            )
    return ""


def code_of(path, text):
    """The text of a file without its comments and its whitespace."""
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    marks = ()
    if ext in HASH_COMMENTS or name in HASH_NAMES:
        marks = ("#",)
    elif ext in SLASH_COMMENTS:
        text = BLOCK_COMMENT.sub("", text)
        marks = ("//",)
    elif ext in DASH_COMMENTS:
        marks = ("--",)
    kept = [
        line
        for line in text.splitlines()
        if not (marks and line.strip().startswith(marks))
    ]
    return "".join("".join(kept).split())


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


def stop_before_brief(loop, work, moved):
    """Stop a build loop whose fixes since the last round changed only docs,
    comments or formatting, or added more lines than the growth limit. The
    reason, or ''."""
    st = loop.st
    if loop.kind != "build" or st["pending"] or moved or not may_stop(st):
        return ""
    off = rules_off(st["switches"])
    if "docs-only" in off and "growth" in off:
        return ""
    last, head = st["rounds"][-1]["commit"], work["commit"]
    if last == head:
        return ""
    try:
        rows, subs = changed_rows(loop.ctx, last, head, sep="..")
        n = len(st["rounds"])
        added = sum(a or 0 for _, a, _ in rows)
        limit = growth_limit(st)
        if "growth" not in off and added > limit:
            return stop_loop(
                st,
                "growth",
                f"the fixes after round {n} added {count(added, 'line')}, over the "
                f"limit of {limit}",
            )
        if (
            "docs-only" not in off
            and rows
            and not subs
            and all(cosmetic(loop.ctx, last, head, path) for path, _, _ in rows)
        ):
            return stop_loop(
                st,
                "docs-only",
                f"the fixes after round {n} changed only docs, comments or formatting",
            )
    except GitFailed:
        return ""
    return ""


def stopped_exit(loop):
    """The closing of a loop a stop rule ended."""
    st = loop.st
    if st["outcome"] == "budget":
        return Exit(0, closing_line(loop))
    say(f"Stopped early: {st['stop']['why']}.")
    say(averages_line(st))
    say(below_ten(st))
    print_items(loop)
    return Exit(3, closing_line(loop))
