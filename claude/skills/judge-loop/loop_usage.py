"""The plan usage before a judge wave: what the wave is expected to use, taken
from the last round judged by the same panel, against what the plan has left
until its reset. A wave that does not fit under the usage guard leaves the loop
waiting until the reset, and no judge starts. Only `brief` checks, before it
starts a wave, so the guard never stops an agent that is running."""

# ruff: noqa: F403, F405
from __future__ import annotations

import time

from loop_stack import *

# The usage guard: the usage left must cover the wave and a quarter more, for
# the spread between rounds of the same panel.
GUARD_SHARE = 25
RESET_LIMIT = 60
USAGE_FLAGS = "--usage-left N --usage-reset <time>"
USAGE_AGAIN = f"read the plan usage again, then loop.py brief {USAGE_FLAGS}"


def usage_amount(text) -> int:
    """The weighted tokens of --usage-left, 0 included, else the refusal."""
    m = TOKENS.fullmatch(text or "")
    value = None
    if m:
        whole, part, unit = m.groups()
        if not part or unit:
            scale = UNITS[unit.lower()]
            value = int(whole) * scale
            if part:
                value += int(part.ljust(3, "0")) * scale // 1000
    if value is None or value > MAX_TOKENS:
        raise Exit(
            2,
            f"Refused: --usage-left {shown_value(text)} is not an amount of weighted "
            "tokens (0 to 1000M, as 2.5M or 800k). Next: the same command with "
            "--usage-left N, read from the plan usage.",
        )
    return value


def guarded(need) -> int:
    """What the usage left must cover for a wave that needs `need`."""
    return need + -(-need * GUARD_SHARE // 100)


def round_used(st, rnd) -> int:
    """The weighted tokens the judges of a counted round used: what save
    --tokens gave, the estimate where none was given."""
    given = rnd.get("tokens") or {}
    tokens_in = (st.get("token_budget") or {}).get("input")
    first = round_first(st, rnd)
    total = 0
    for judge in readers(rnd):
        if judge in given:
            total += given[judge]
        elif tokens_in is not None:
            total += run_cost(tokens_in, is_combined(judge), first)
    return total


def comparable_round(st, kind):
    """The last counted round judged by this panel kind, or None."""
    for rnd in reversed(st["rounds"]):
        if panel_of(st, rnd) == kind:
            return rnd
    return None


def wave_need(st, kind, judges):
    """(the weighted tokens a wave of these judges is expected to use, where the
    number comes from): the last round of the same panel, per judge started."""
    if not judges:
        return 0, "no judge to start"
    rnd = comparable_round(st, kind)
    if rnd:
        used, ran = round_used(st, rnd), max(1, len(readers(rnd)))
        need = -(-used * len(judges) // ran)
        return need, f"round {rnd['n']}, the last of the {kind} panel"
    budget = st.get("token_budget")
    if budget:
        first = not st["rounds"] or bool(st.get("final"))
        return round_cost(judges, budget["input"], first), (
            "the estimate, no round of this panel yet"
        )
    return 0, "no round of this panel yet and no token budget"


def waits_for_usage(st):
    """The reset a loop waits for, '' when it does not wait for the usage."""
    return clean((st.get("waiting") or {}).get("until") or "", RESET_LIMIT)


def usage_next(st) -> str:
    """The text after "Next: " of a loop that waits for its plan usage."""
    return f"go on with other work; after {waits_for_usage(st)}, {USAGE_AGAIN}."


def usage_gate(loop, kind, judges, args):
    """Before the judges of a wave start: with the plan usage given, refuse the
    wave that does not fit under the usage guard and leave the loop waiting
    until the reset. A loop that waits for its usage needs it read again."""
    st = loop.st
    left_text, reset_text = args.usage_left, args.usage_reset
    if left_text is None and reset_text is None:
        if waits_for_usage(st):
            raise Exit(
                2,
                "Refused: the loop waits for the plan usage to reset "
                f"({waits_for_usage(st)}). Next: {USAGE_AGAIN}; or loop.py resume "
                "--note <summary> when the user says to go on.",
            )
        return
    if left_text is None or reset_text is None:
        raise Exit(
            2,
            "Refused: --usage-left and --usage-reset go together. Next: the same "
            "command with both, read from the plan usage.",
        )
    left = usage_amount(left_text)
    reset = clean(reset_text, RESET_LIMIT)
    if not reset:
        raise Exit(
            2,
            "Refused: --usage-reset is empty. Next: the same command with the time "
            "the plan usage resets.",
        )
    need, source = wave_need(st, kind, judges)
    want = guarded(need)
    say(
        f"Usage: the wave needs about {amount_text(need)} ({source}), "
        f"{amount_text(want)} with the usage guard; {amount_text(left)} left until "
        f"{reset}"
    )
    if want <= left:
        return
    st["waiting"] = {
        "since": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "note": (
            f"the plan usage: {amount_text(left)} left, the wave needs "
            f"{amount_text(want)}"
        ),
        "until": reset,
    }
    loop.save()
    raise Exit(
        3,
        f"STOP: the plan usage left ({amount_text(left)}) does not cover this wave "
        f"({amount_text(want)} with the usage guard); the loop waits until {reset} "
        f"and no judge starts. Next: {usage_next(st)}",
    )


def lift_wait(loop, args, note):
    """resume on a loop that waits: the wait is lifted, the note kept."""
    st = loop.st
    if args.rounds is not None or args.tokens is not None:
        raise Exit(
            2,
            "Refused: a waiting loop takes resume with --note alone. Next: the same "
            "command without --rounds and --tokens.",
        )
    st.pop("waiting", None)
    st["notes"].append({"round": len(st["rounds"]), "action": "resume", "text": note})
    loop.save()


def add_usage_flags(sub):
    sub.add_argument(
        "--usage-left",
        dest="usage_left",
        help="weighted tokens the plan has left until its reset",
    )
    sub.add_argument(
        "--usage-reset", dest="usage_reset", help="when the plan usage resets"
    )
