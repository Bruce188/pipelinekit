"""The judges of each round: the full panel in round 1, three combined judges
in the rounds after round 1 (the full panel again in a final round only with
--full-final or a Final round: full line), one judge for a small change."""

# ruff: noqa: F403, F405
from __future__ import annotations

from loop_text import *

# The rounds after round 1 of a full-panel loop: each combined judge covers two
# roles.
PAIRS = (
    ("correctness", "tests"),
    ("security", "operations"),
    ("user-experience", "scope"),
)
COMBINED = tuple("+".join(pair) for pair in PAIRS)
JUDGES = ROLES + COMBINED
# What judged a round: the six roles, the combined judges, the one general judge,
# or the judges a Judges: line chose.
PANELS = ("full", "combined", "single", "chosen")


def covers(judge):
    """The roles a judge covers: its own one, or the two of a combined judge."""
    return tuple(judge.split("+"))


def is_combined(judge):
    return judge in COMBINED


def core(judges):
    """The judges a panel kind is told by: all but codex and the T3 judge."""
    return [judge for judge in judges if judge not in EXTRA_ROLES]


def extras(st):
    """Codex and the T3 judge: on the loop's panel, they judge every round."""
    return [judge for judge in st["panel"] if judge in EXTRA_ROLES]


def combines(st):
    """True for a loop of the full panel, chosen by size or by --panel full: its
    rounds after round 1 run combined judges. The six roles a Judges: line chose keep
    their judges every round."""
    return (
        set(core(st.get("panel", ()))) == set(FULL_PANEL)
        and st.get("panel_reason") != JUDGES_LINE
    )


def panel_kind(judges):
    judges = core(judges)
    if judges == list(COMBINED):
        return "combined"
    if set(judges) == set(FULL_PANEL):
        return "full"
    if judges == ["general"]:
        return "single"
    return "chosen"


def judges_of(st, kind):
    """The judges of a panel kind in this loop; the loop's panel by default."""
    if kind == "combined":
        return list(COMBINED) + extras(st)
    return list(st["panel"])


def wants_full_final(st):
    """True when the full panel judges the final round: chosen by --full-final,
    a "Final round: full" line or a "Judge rules off:" line; a loop started
    before the choice existed has no such field and keeps its full final round."""
    return st.get("full_final", True)


def next_judges(st):
    """The judges of the next round: the loop's panel in round 1; the combined
    judges after it in a full-panel loop, and the full panel again in the final
    round when the loop was started with --full-final or a Final round: full
    line. Codex and the T3 judge on the loop's panel judge every round."""
    final = st.get("final") and wants_full_final(st)
    if combines(st) and st["rounds"] and not final:
        return list(COMBINED) + extras(st)
    return list(st["panel"])


def round_judges(st):
    """The judges of the pending round, else of the next one."""
    if st["pending"]:
        return judges_of(st, st["pending"].get("panel"))
    return next_judges(st)


def panel_of(st, rnd):
    """The panel kind of a counted round or of the pending one."""
    return rnd.get("panel") or panel_kind(st.get("panel", ()))


def readers(rnd):
    """The judges of a counted round that read; a skipped judge did not."""
    modes = rnd.get("modes", {})
    return [judge for judge in rnd["scores"] if modes.get(judge) != "skipped"]


def seen_by(rnd, judge):
    """The judges of a counted round that read for a role of this judge."""
    mine = set(covers(judge))
    return [other for other in readers(rnd) if mine & set(covers(other))]


def last_seen(st, judge):
    """The latest round in which a judge read for every role of this judge,
    itself or another panel's; 0 if none."""
    mine = set(covers(judge))
    for rnd in reversed(st["rounds"]):
        read = set()
        for other in readers(rnd):
            read |= set(covers(other))
        if mine <= read:
            return rnd["n"]
    return 0
