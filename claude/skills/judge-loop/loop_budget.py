"""The token budget of a loop: what its judges are expected to cost, the round
cap that keeps the estimate within the budget, the cost so far, and the
question before a loop with a judge result is judged again."""

# ruff: noqa: F403, F405
from __future__ import annotations

import re

from loop_state import *

# Weighted tokens are 5 x output + fresh input + 0.1 x cache read, the way the
# judge model is paced. A judge run is estimated from the size of its input:
BYTES_PER_TOKEN = 4
# the role, the brief, the criteria and the tool definitions, read every turn;
RUN_CONTEXT = 15_000
# the answer and the notes a judge writes;
RUN_OUTPUT = 3_000
# the turns of a run, each reading its context again from the cache;
RUN_TURNS = 20
# Count all input. Only the surrounding code is capped.
MAX_SURROUNDING_TOKENS = 75_000
# The size of a plan that is not written yet when its loop starts.
PLAN_BYTES = 16 * KB
FORMULA = "5 x output + fresh input + 0.1 x cache read"
TOKENS = re.compile(r"(\d{1,10})(?:\.(\d{1,3}))?([kKmM]?)", re.A)
UNITS = {"": 1, "k": KB, "m": MB}
TOKENS_SHOWN = "10k to 1000M, as 2.5M or 800k"
JUDGE_RESULTS = ("done", "budget", "accepted")


def weighted(output, fresh, cache_read) -> int:
    return round(5 * output + fresh + cache_read / 10)


def run_cost(tokens_in, combined=False, first=True) -> int:
    """The estimate of one judge run on `tokens_in` tokens of input. A later
    round reads half as much, the change being known from the round before; a
    combined judge covers two roles."""
    read = tokens_in + min(tokens_in, MAX_SURROUNDING_TOKENS)
    if not first:
        read //= 2
    turns = RUN_TURNS * 3 // 2 if combined else RUN_TURNS
    output = RUN_OUTPUT * 2 if combined else RUN_OUTPUT
    return weighted(output, RUN_CONTEXT + read, turns * (RUN_CONTEXT + read // 2))


def round_cost(judges, tokens_in, first) -> int:
    return sum(run_cost(tokens_in, is_combined(j), first) for j in judges)


def plan_rounds(panel, n, full_final=False, reason=""):
    """[(judges, first read)] of a loop of n rounds: a full panel runs the
    combined judges after round 1, and with full_final a final round of all
    six after them."""
    panel = list(panel)
    if n < 1:
        return []
    st = {"panel": panel, "panel_reason": reason}
    if combines(st) and n > 1:
        last = [(panel, True)] if full_final else []
        later = list(COMBINED) + extras(st)
        return [(panel, True)] + [(later, False)] * (n - 1) + last
    return [(panel, True)] + [(panel, False)] * (n - 1)


def estimate(panel, n, tokens_in, full_final=False, reason="") -> int:
    rounds = plan_rounds(panel, n, full_final, reason)
    return sum(round_cost(j, tokens_in, first) for j, first in rounds)


def round_cap(panel, rounds, tokens_in, limit, full_final=False, reason="") -> int:
    """The most rounds, up to `rounds`, whose estimate fits in `limit`; 0: none."""
    cap = 0
    for n in range(1, rounds + 1):
        if estimate(panel, n, tokens_in, full_final, reason) > limit:
            break
        cap = n
    return cap


# Amounts ------------------------------------------------------------------------


def parse_tokens(text):
    """An amount of weighted tokens, as 2.5M, 800k or 3000000; None: not one."""
    m = TOKENS.fullmatch(text or "")
    if not m:
        return None
    whole, part, unit = m.groups()
    if part and not unit:
        return None
    scale = UNITS[unit.lower()]
    value = int(whole) * scale
    if part:
        value += int(part.ljust(3, "0")) * scale // 1000
    return value if MIN_TOKEN_BUDGET <= value <= MAX_TOKENS else None


def token_amount(text):
    """The amount of --tokens, else the refusal."""
    value = parse_tokens(text)
    if value is None:
        raise Exit(
            2,
            f"Refused: --tokens {shown_value(text)} is not an amount of weighted "
            f"tokens ({TOKENS_SHOWN}). Next: the same command with --tokens N, as "
            "2.5M or 800k.",
        )
    return value


def limit_text(n) -> str:
    """A budget as the user writes it: 2.5M, 800k, or the number."""
    if n >= MB and n % KB == 0:
        return f"{n / MB:g}M"
    if n % KB == 0:
        return f"{n // KB}k"
    return str(n)


def amount_text(n) -> str:
    """An estimate, rounded: 2.48M, 61k, or the number below 1000."""
    if n >= MB - KB // 2:
        return f"{n / MB:.2f}".rstrip("0").rstrip(".") + "M"
    if n >= KB:
        return f"{round(n / KB)}k"
    return str(n)


def bytes_text(n) -> str:
    if n >= MB:
        return f"{n / MB:.1f} MB"
    if n >= KB:
        return f"{round(n / KB)} kB"
    return count(n, "byte")


# A new loop ---------------------------------------------------------------------


def token_limit(switches, given):
    """(the token budget of a new loop, where it comes from)."""
    if given is not None:
        return token_amount(given), "--tokens, the user's answer"
    entry = switches.get("Judge budget")
    if entry:
        value = entry["value"]
        return value, f"Judge budget: {limit_text(value)}, {entry['where']}"
    return DEFAULT_TOKEN_BUDGET, "the default"


def rules_off(switches):
    """The rules a project turned off with a "Judge rules off:" line: switch
    entries as a dict by key or as the list a state keeps."""
    entries = switches.values() if isinstance(switches, dict) else switches
    for entry in entries:
        if isinstance(entry, dict) and entry.get("key") == "Judge rules off":
            value = entry.get("value") or []
            return set(STOP_RULES) if "all" in value else set(value)
    return set()


# A kind of item an "Owner decides:" line names: one word, as money or
# public-text; "none" is what a judge tags any other item with.
OWNER_KIND = re.compile(r"[a-z][a-z0-9-]{0,29}")
MAX_OWNER_KINDS = 16


def owner_kinds(switches, loop_kind="build"):
    """The kinds of item an "Owner decides:" line names, in its order: switch
    entries as a dict by key or as the list a state keeps."""
    entries = switches.values() if isinstance(switches, dict) else switches
    for entry in entries:
        if isinstance(entry, dict) and entry.get("key") == "Owner decides":
            value = entry.get("value")
            if (
                not isinstance(value, list)
                or not value
                or not all(
                    isinstance(k, str) and OWNER_KIND.fullmatch(k) and k != "none"
                    for k in value
                )
            ):
                raise Exit(2, "Refused: unreadable Owner decides list in loop state.")
            if len(value) > MAX_OWNER_KINDS:
                raise Exit(
                    2,
                    f"Refused: use at most {MAX_OWNER_KINDS} categories "
                    "on the Owner decides line.",
                )
            return list(value) if loop_kind == "build" else []
    return []


def start_budget(switches):
    """The round cap of a new loop: a "Judge rounds:" line, else 4, or 5 when the
    project turned the cap rule off."""
    if entry := switches.get("Judge rounds"):
        return entry["value"]
    return UNCAPPED_BUDGET if "round-cap" in rules_off(switches) else DEFAULT_BUDGET


def fit_rounds(panel, rounds, nbytes, switches, given, full_final=False, reason=""):
    """The round cap and the token budget of a new loop: the most rounds, up to
    `rounds`, whose estimate fits. A budget that holds no round is a question
    for the user, or refused when it is the user's own --tokens."""
    tokens_in = nbytes // BYTES_PER_TOKEN
    limit, source = token_limit(switches, given)
    cap = round_cap(panel, rounds, tokens_in, limit, full_final, reason)
    if not cap:
        one = estimate(panel, 1, tokens_in, full_final)
        need = limit_text(-(-one // (100 * KB)) * 100 * KB)
        if given is not None:
            raise Exit(
                2,
                f"Refused: --tokens {shown_value(given)} does not cover one round "
                f"(about {amount_text(one)}). Next: the same command with --tokens N, "
                f"at least {need}.",
            )
        raise Exit(
            3,
            f"STOP: one round of this loop costs about {amount_text(one)} weighted "
            f"tokens, more than the token budget of {limit_text(limit)} ({source}). "
            "Next: ask the user whether to spend more (the skill's options for the "
            "token budget); with their yes, the same command with --tokens N, at "
            f"least {need}.",
        )
    return {
        "limit": limit,
        "input": tokens_in,
        "cap": cap,
        "source": source,
        "cost": estimate(panel, cap, tokens_in, full_final, reason),
        "final": len(plan_rounds(panel, cap, full_final, reason)) > cap,
    }


def fit_lines(fit, rounds, nbytes, assumed):
    """The lines of start about the round cap, the budget and the estimate."""
    cap = fit["cap"]
    lines = []
    if cap < rounds:
        lines.append(
            f"Round cap: {count(cap, 'round')}, cut from {rounds} so the estimate "
            "fits the token budget"
        )
    lines.append(
        f"Token budget: {limit_text(fit['limit'])} weighted tokens ({fit['source']})"
    )
    final = " and the final round" if fit["final"] else ""
    note = " (a plan not written yet, assumed)" if assumed else ""
    lines.append(
        f"Estimate: about {amount_text(fit['cost'])} weighted "
        f"tokens ({FORMULA}) for at most {count(cap, 'round')}{final}, from "
        f"{bytes_text(nbytes)} of input{note}"
    )
    return lines


# A re-judge ---------------------------------------------------------------------


def earlier_result(old, kind, head):
    """The judge result of the earlier loop in words; '' when it has none."""
    if not old or old.get("outcome") not in JUDGE_RESULTS or not old.get("rounds"):
        return ""
    from loop_results import open_counts

    k, _ = open_counts(old)
    n = len(old["rounds"])
    words = (
        f"{outcome_text(old)} after {count(n, 'round')}, average "
        f"{average_text(old['rounds'][-1]['average'])}, {count(k, 'item')} left"
    )
    commit = old.get("commit") or ""
    if kind == "build" and SHA.fullmatch(commit):
        now = "the checked-out commit"
        if commit != head:
            now = "the branch has changed since"
        words += f", on {short(commit)} ({now})"
    return words


def rejudge_check(args, old, kind, ctx):
    """(the decision a new result would change, the earlier result), both ''
    for a loop with no earlier result. A loop that has one asks first."""
    text = None
    if args.rejudge is not None:
        text = clean(args.rejudge).strip()
        if not text:
            raise Exit(
                2,
                "Refused: --rejudge is empty. Next: the same command with the decision "
                "a new result would change in a few words.",
            )
    earlier = earlier_result(old, kind, ctx.head() if kind == "build" else "")
    if text is None:
        if earlier:
            raise Exit(
                3,
                f"STOP: this {kind} loop already has a judge result: {earlier}. Next: "
                "ask the user what decision a new result would change (the skill's "
                "options for a re-judge); with their answer, the same command with "
                "--rejudge and that decision in a few words.",
            )
        return "", ""
    if not earlier:
        raise Exit(
            2,
            "Refused: this loop has no earlier judge result. Next: the same command "
            "without --rejudge.",
        )
    return text, earlier


# The cost so far ----------------------------------------------------------------


def round_first(st, rnd):
    """True for a round whose judges read the work for the first time."""
    if rnd.get("final") and rnd.get("pricing") == 2:
        return True
    return rnd["n"] == 1 or (combines(st) and panel_of(st, rnd) == "full")


def price_input(st, nbytes):
    """Keep the original estimate for rounds written before sizes were recorded."""
    budget = st["token_budget"]
    for rnd in st["rounds"]:
        rnd.setdefault("input", budget["input"])
    if st["pending"]:
        st["pending"].setdefault("input", budget["input"])
    budget["input"] = nbytes // BYTES_PER_TOKEN


def priced_input(rnd, default):
    """Old estimates capped the entire read at twice the context allowance."""
    size = rnd.get("input", default)
    if size is not None and rnd.get("pricing", 1) == 1:
        return min(size, MAX_SURROUNDING_TOKENS)
    return size


def spent(st, saved=None, *, history=True):
    """(weighted tokens so far, judge runs, runs estimated): what each judge's
    save --tokens gave, the estimate where none was given."""
    current = st["token_budget"]["input"]
    runs = []
    for rnd in st["rounds"] if history else ():
        given = rnd.get("tokens") or {}
        first = round_first(st, rnd)
        size = priced_input(rnd, current)
        runs.extend((judge, given.get(judge), first, size) for judge in readers(rnd))
    # Status also counts saved answers until round moves them into history.
    if saved:
        first = not st["rounds"] or bool(st.get("final"))
        size = st["pending"].get("input", current)
        runs.extend((j, meta.get("tokens"), first, size) for j, meta in saved.items())
    total, previous, guessed = st.get("uncounted", (0, 0, 0))
    for judge, tokens, first, tokens_in in runs:
        if tokens_ok(tokens, False):
            total += tokens
        else:
            guessed += 1
            total += run_cost(tokens_in, is_combined(judge), first)
    return total, previous + len(runs), guessed


def next_cost(st, saved=()):
    """The estimate of the next round, or the runs left in the one briefed."""
    first = not st["rounds"] or bool(st.get("final"))
    if st["pending"].get("replacing"):
        return round_cost(next_judges(st), st["token_budget"]["input"], first)
    modes = st["pending"].get("modes", {})
    judges = [
        j for j in round_judges(st) if j not in saved and modes.get(j) != "skipped"
    ]
    return round_cost(judges, st["token_budget"]["input"], first)


def over_budget(st, saved=None):
    """True when the next round would take the loop past its token budget."""
    budget = st.get("token_budget")
    if not budget:
        return False
    return spent(st, saved)[0] + next_cost(st, saved or ()) > budget["limit"]


def cost_line(st, ahead=True, cost=None):
    cost = cost or cost_data(st)
    total, runs, guessed = cost["spent"], cost["runs"], cost["estimated"]
    limit = limit_text(cost["budget"])
    text = (
        f"Cost so far: {amount_text(total)} of {limit} weighted tokens "
        f"({count(runs, 'judge run')}"
    )
    text += f", {guessed} estimated)" if guessed else ")"
    if ahead and cost["next_round"]:
        what = (
            "the rest of this round"
            if st["pending"] and not st["pending"].get("replacing")
            else "the next round"
        )
        text += f"; {what} about {amount_text(cost['next_round'])}"
    steps = (st.get("sweep") or {}).get("steps", [])
    swept = sum(step.get("tokens") or 0 for step in steps)
    if swept:
        text += f"; the sweep {amount_text(swept)} on the builder's model, not counted"
    return text


def cost_data(st, saved=None):
    """The cost of status --json; None for a loop without a token budget."""
    if not st.get("token_budget"):
        return None
    total, runs, guessed = spent(st, saved)
    ahead = st["outcome"] in ("open", "spent")
    return {
        "spent": total,
        "budget": st["token_budget"]["limit"],
        "runs": runs,
        "estimated": guessed,
        "next_round": next_cost(st, saved or ()) if ahead else None,
    }


def spent_line(st, saved=None):
    total = spent(st, saved)[0]
    rounds = (
        " --rounds N"
        if len(st["rounds"]) >= st["budget"] and not st.get("final")
        else ""
    )
    alternatives = (
        ", accept or abandon"
        if st["rounds"]
        else " or loop.py abandon --note <summary>"
    )
    return (
        f"STOP: the token budget is reached: {amount_text(total)} of "
        f"{limit_text(st['token_budget']['limit'])} weighted tokens used, and the next "
        f"round (about {amount_text(next_cost(st, saved or ()))}) would pass it. "
        "Next: ask the user "
        "whether to spend more (the skill's options for the token budget); then "
        f"loop.py resume --tokens N{rounds} --note <summary>{alternatives}."
    )


def stop_at_budget(loop, saved=None):
    """Ask before spending more, even when the fitted round cap also ran out."""
    st = loop.st
    if st["outcome"] not in ("open", "budget", "blocked", "ask") or stop_now(st):
        return False
    if not over_budget(st, saved):
        return False
    st["outcome"] = "spent"
    return True
