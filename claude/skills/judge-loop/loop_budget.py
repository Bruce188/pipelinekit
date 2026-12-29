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
# Count the entire input and cap only the surrounding code a judge reads.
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


def owner_kinds(switches):
    """The kinds of item an "Owner decides:" line names, in its order: switch
    entries as a dict by key or as the list a state keeps."""
    entries = switches.values() if isinstance(switches, dict) else switches
    for entry in entries:
        if isinstance(entry, dict) and entry.get("key") == "Owner decides":
            return list(entry.get("value") or [])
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
    return rnd["n"] == 1 or (combines(st) and panel_of(st, rnd) == "full")


def live_input(loop):
    """The bytes of a job's input as it is now; None when it cannot be read."""
    try:
        file = loop.work_file()
        return loop.read(file) if loop.path(file).is_file() else None
    except (Exit, OSError):
        return None


def round_kept(loop, document=None):
    """True while the briefed round still stands: a job's input, and the copy its
    judges read, are what was briefed."""
    pending = loop.st["pending"]
    if not pending or loop.kind != "job":
        return bool(pending)
    if document is None:
        document = live_input(loop)
    if not document or sha256(document) != pending["sha256"]:
        return False
    try:
        copy = loop.read(loop.work_file(pending["round"]))
    except (Exit, OSError):
        return False
    return bool(copy) and sha256(copy) == pending["sha256"]


def go_on(loop):
    """Open a job stopped at its budget whose briefed input is back: the round
    its judges were started for goes on without an answer of the user."""
    st = loop.st
    if loop.kind != "job" or st["outcome"] != "spent" or job_needs_answer(st):
        return
    if round_kept(loop):
        st["outcome"] = "open"


def round_input(st, rnd=None, *, loop=None, document=None):
    """Use the size handed to the judges, or the live input for an unbriefed job.
    Older rounds and loops without a readable input fall back to known sizes.
    """
    initial = (st.get("token_budget") or {}).get("input")
    if st.get("kind") != "job":
        return initial
    if rnd is not None:
        return rnd.get("input", initial)
    if document is None and loop is not None:
        document = live_input(loop)
    if document is not None:
        return len(document) // BYTES_PER_TOKEN
    return st["rounds"][-1].get("input", initial) if st["rounds"] else initial


def saved_answers(loop):
    from loop_modes import saved_meta

    return saved_meta(loop)


def spent(st, saved=None):
    """(weighted tokens so far, judge runs, runs estimated): what each judge's
    save --tokens gave, the estimate where none was given."""
    runs = []
    for rnd in st["rounds"]:
        given = rnd.get("tokens") or {}
        first = round_first(st, rnd)
        size = round_input(st, rnd)
        runs.extend((judge, given.get(judge), first, size) for judge in readers(rnd))
    # Saved answers count too until round moves them into history.
    if saved:
        tokens_in = round_input(st, st["pending"])
        first = not st["rounds"] or bool(st.get("final"))
        runs.extend(
            (j, meta.get("tokens"), first, tokens_in) for j, meta in saved.items()
        )
    total = guessed = 0
    for judge, tokens, first, size in runs:
        if tokens_ok(tokens, False):
            total += tokens
        else:
            guessed += 1
            total += run_cost(size, is_combined(judge), first)
    return total, len(runs), guessed


def next_cost(loop, saved=(), document=None, live=True):
    """The estimate of the runs left in the round briefed, else of the next
    round. With live, a job whose input changed since the brief needs a new round
    on the input as it is now."""
    st = loop.st
    first = not st["rounds"] or bool(st.get("final"))
    pending = st["pending"]
    if live and not round_kept(loop, document):
        pending = {}
    if pending:
        modes = pending.get("modes", {})
        judges = [
            j for j in round_judges(st) if j not in saved and modes.get(j) != "skipped"
        ]
    else:
        judges = next_judges(st)
    size = round_input(st, pending or None, loop=loop, document=document)
    return round_cost(judges, size, first)


def budget_numbers(loop, document=None):
    """(the cost so far with the saved answers in it, the price ahead): the two
    numbers of the budget check, the stop, status of a stopped job and resume."""
    saved = saved_answers(loop)
    return spent(loop.st, saved)[0], next_cost(loop, saved, document)


def over_budget(loop, document=None):
    """True when the next round would take the loop past its token budget."""
    st = loop.st
    budget = st.get("token_budget")
    if not budget:
        return False
    return sum(budget_numbers(loop, document)) > budget["limit"]


def cost_line(loop, ahead=True, cost=None, live=False):
    st = loop.st
    live = live or st["outcome"] == "spent"
    cost = cost or cost_data(loop, live=live)
    total, runs, guessed = cost["spent"], cost["runs"], cost["estimated"]
    limit = limit_text(cost["budget"])
    text = (
        f"Cost so far: {amount_text(total)} of {limit} weighted tokens "
        f"({count(runs, 'judge run')}"
    )
    text += f", {guessed} estimated)" if guessed else ")"
    if ahead and cost["next_round"]:
        rest = round_kept(loop) if live else st["pending"]
        what = "the rest of this round" if rest else "the next round"
        text += f"; {what} about {amount_text(cost['next_round'])}"
    steps = (st.get("sweep") or {}).get("steps", [])
    swept = sum(step.get("tokens") or 0 for step in steps)
    if swept:
        text += f"; the sweep {amount_text(swept)} on the builder's model, not counted"
    return text


def cost_data(loop, saved=None, live=False):
    """The cost of status --json; None for a loop without a token budget. The
    price ahead of a stopped job is that of its input as it is now."""
    st = loop.st
    if not st.get("token_budget"):
        return None
    if saved is None:
        saved = saved_answers(loop)
    live = live or st["outcome"] == "spent"
    total, runs, guessed = spent(st, saved)
    ahead = st["outcome"] in ("open", "spent")
    return {
        "spent": total,
        "budget": st["token_budget"]["limit"],
        "runs": runs,
        "estimated": guessed,
        "next_round": next_cost(loop, saved, live=live) if ahead else None,
    }


def job_needs_answer(st):
    """A budget stop can also be a flat score or the last allowed round."""
    return not st.get("final") and (
        st["streak"] >= 2 or len(st["rounds"]) >= st["budget"]
    )


def spent_line(loop):
    st = loop.st
    total, need = budget_numbers(loop)
    rounds = (
        " --rounds N"
        if len(st["rounds"]) >= st["budget"] and not st.get("final")
        else ""
    )
    if st["pending"] and round_kept(loop) and not job_needs_answer(st):
        if not need:
            return "Every judge of the briefed round has saved. Next: loop.py round."
        return (
            "The briefed round goes on (the judges still missing cost about "
            f"{amount_text(need)}). Next: loop.py brief."
        )
    if loop.kind == "job" and total + need <= st["token_budget"]["limit"]:
        action = f"resume{rounds} --note <summary>" if job_needs_answer(st) else "brief"
        return (
            f"The next round fits (about {amount_text(need)}). Next: loop.py {action}."
        )
    return (
        f"STOP: the token budget is reached: {amount_text(total)} of "
        f"{limit_text(st['token_budget']['limit'])} weighted tokens used, and the next "
        f"round (about {amount_text(need)}) would pass it. Next: ask the user "
        "whether to spend more (the skill's options for the token budget); then "
        f"loop.py resume --tokens N{rounds}, accept or abandon."
    )


def stop_at_budget(loop, document=None):
    """Ask before spending more, even when the fitted round cap also ran out."""
    st = loop.st
    if st["outcome"] not in ("open", "budget", "blocked", "ask") or stop_now(st):
        return False
    if not over_budget(loop, document):
        return False
    st["outcome"] = "spent"
    return True
