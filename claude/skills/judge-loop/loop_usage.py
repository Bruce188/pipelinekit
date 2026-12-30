"""The plan usage before a wave of agents: what the wave is expected to use,
taken from the last round judged by the same panel, against what the plan has
left until its reset. A wave that does not fit under the usage guard leaves the
loop waiting until the reset, and no agent of the wave starts. Only `brief`
checks, before it starts a wave, so the guard never stops an agent that is
running."""

# ruff: noqa: F403, F405
from __future__ import annotations

import datetime
import time

from loop_stack import *

# The usage guard: the usage left must cover the wave and a quarter more, for
# the spread between rounds of the same panel.
GUARD_SHARE = 25
RESET_LIMIT = 60
USAGE_AGAIN = f"read the plan usage again, then {BRIEF_WAVE}"
RESET_FORM = "an ISO 8601 time with its zone, as 2026-12-13T18:00Z"
UNCHECKED = (
    f"Usage: not checked; read the plan usage before each wave and add {USAGE_FLAGS} "
    "to brief"
)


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


def reset_time(text) -> str:
    """--usage-reset in UTC, written like `since`; else the refusal. The time
    needs its zone and must lie ahead."""
    raw = (text or "").strip()
    if raw[-1:] in ("Z", "z"):
        raw = raw[:-1] + "+00:00"
    try:
        when = datetime.datetime.fromisoformat(raw)
        utc = when.astimezone(datetime.timezone.utc) if when.tzinfo else None
    except (ValueError, OverflowError):
        utc = None
    if utc is None:
        raise Exit(
            2,
            f"Refused: --usage-reset {shown_value(text)} is not {RESET_FORM}. Next: "
            "the same command with the reset in that form.",
        )
    shown = utc.strftime("%Y-%m-%d %H:%M UTC")
    if utc.timestamp() <= time.time():
        raise Exit(
            2,
            f"Refused: --usage-reset {shown} has passed. Next: {USAGE_AGAIN}.",
        )
    return shown


def guarded(need) -> int:
    """What the usage left must cover for a wave that needs `need`."""
    return need + -(-need * GUARD_SHARE // 100)


def round_used(st, rnd) -> int:
    """The weighted tokens the judges of a counted round used: what save
    --tokens gave, the estimate where none was given."""
    given = rnd.get("tokens") or {}
    tokens_in = priced_input(rnd, (st.get("token_budget") or {}).get("input"))
    first = round_first(st, rnd)
    total = 0
    for judge in readers(rnd):
        if judge in given:
            total += given[judge]
        elif tokens_in is not None:
            total += run_cost(tokens_in, is_combined(judge), first)
    return total


def whole_read(rnd) -> bool:
    """True for a round whose judges all read the whole work."""
    modes = rnd.get("modes") or {}
    return all(modes.get(judge, "full") == "full" for judge in readers(rnd))


def comparable_round(st, kind, whole=False):
    """The last counted round judged by this panel kind, or None; for a wave
    that reads the whole work, the last such round that did too."""
    for rnd in reversed(st["rounds"]):
        if panel_of(st, rnd) == kind and (not whole or whole_read(rnd)):
            return rnd
    return None


def sweep_need(st):
    """(weighted tokens, source) of a sweep: the last one saved, else the
    estimate of one whole read."""
    steps = (st.get("sweep") or {}).get("steps") or []
    done = [step["tokens"] for step in steps if "tokens" in step]
    if done:
        return done[-1], "the last sweep"
    budget = st.get("token_budget")
    if budget:
        return run_cost(budget["input"]), "the estimate of a sweep"
    return 0, "no sweep yet and no token budget"


def wave_need(st, kind, judges, modes=None):
    """(the weighted tokens a wave of these judges is expected to use, where the
    number comes from): the last round of the same panel, per judge started. A
    wave that reads the whole work (round 1, the final round, base moved, after
    a part read) takes the last whole read of that panel, or the estimate of a
    whole read when that is more."""
    if not judges:
        return 0, "no judge to start"
    if kind == "sweep":
        return sweep_need(st)
    whole = any((modes or {}).get(judge) == "full" for judge in judges)
    rnd = comparable_round(st, kind, whole)
    need, source = 0, "no round of this panel yet and no token budget"
    if rnd:
        used, ran = round_used(st, rnd), max(1, len(readers(rnd)))
        how = "the last whole read" if whole else "the last"
        need = -(-used * len(judges) // ran)
        source = f"round {rnd['n']}, {how} of the {kind} panel"
    budget = st.get("token_budget")
    if budget and (
        whole or not rnd or budget["input"] > rnd.get("input", budget["input"])
    ):
        first = whole or not st["rounds"] or bool(st.get("final"))
        guess = round_cost(judges, budget["input"], first)
        if not rnd:
            need, source = guess, "the estimate, no round of this panel yet"
        elif guess > need:
            what = "a whole read" if whole else "the larger input"
            need, source = guess, f"the estimate of {what}, above round {rnd['n']}"
    return need, source


def waits_for_usage(st):
    """The reset a loop waits for, '' when it does not wait for the usage."""
    return clean((st.get("waiting") or {}).get("until") or "", RESET_LIMIT)


def usage_next(st) -> str:
    """The text after "Next: " of a loop that waits for its plan usage."""
    return f"go on with other work; after {waits_for_usage(st)}, {USAGE_AGAIN}."


def usage_gate(loop, kind, judges, args, modes=None, held=None):
    """Before the agents of a wave start: with the plan usage given, refuse the
    wave that does not fit under the usage guard and leave the loop waiting
    until the reset, keeping `held` (the fix tokens) in the wait. A loop that
    waits for its usage needs it read again. Returns the Usage line to print
    with the briefs, '' when no agent starts."""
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
        return UNCHECKED if judges else ""
    if left_text is None or reset_text is None:
        raise Exit(
            2,
            "Refused: --usage-left and --usage-reset go together. Next: the same "
            "command with both, read from the plan usage.",
        )
    left = usage_amount(left_text)
    if not clean(reset_text, RESET_LIMIT):
        raise Exit(
            2,
            "Refused: --usage-reset is empty. Next: the same command with the time "
            f"the plan usage resets, {RESET_FORM}.",
        )
    reset = reset_time(reset_text)
    need, source = wave_need(st, kind, judges, modes)
    want = guarded(need)
    line = (
        f"Usage: the wave needs about {amount_text(need)} ({source}), "
        f"{amount_text(want)} with the usage guard; {amount_text(left)} left until "
        f"{reset}"
    )
    if want <= left:
        return line
    say(line)
    st["waiting"] = {
        "since": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "note": (
            f"the plan usage: {amount_text(left)} left, the wave needs "
            f"{amount_text(want)}"
        ),
        "until": reset,
        **(held or {}),
    }
    loop.save()
    who = "sweep" if kind == "sweep" else "judge"
    raise Exit(
        3,
        f"STOP: the plan usage left ({amount_text(left)}) does not cover this wave "
        f"({amount_text(want)} with the usage guard); the loop waits until {reset} "
        f"and no {who} starts. Next: {usage_next(st)}",
    )


def lift_wait(loop, args, note):
    """resume on a loop that waits: the wait is lifted, the note kept. Returns
    the fix tokens the wait held, or None."""
    st = loop.st
    if args.rounds is not None or args.tokens is not None:
        raise Exit(
            2,
            "Refused: a waiting loop takes resume with --note alone. Next: the same "
            "command without --rounds and --tokens.",
        )
    held = st.pop("waiting", None) or {}
    st["notes"].append({"round": len(st["rounds"]), "action": "resume", "text": note})
    loop.save()
    return held.get("fix_tokens")


def add_usage_flags(sub):
    sub.add_argument(
        "--usage-left",
        dest="usage_left",
        help="weighted tokens left in the tightest plan limit until its reset",
    )
    sub.add_argument(
        "--usage-reset",
        dest="usage_reset",
        help=f"when that limit resets: {RESET_FORM}",
    )
