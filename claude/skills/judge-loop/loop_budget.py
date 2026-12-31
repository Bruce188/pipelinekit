"""The token budget of a loop: what its judges are expected to cost, the round
cap that keeps the estimate within the budget, the cost so far, and the
decision to judge a loop again."""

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
# the input and about as much code around it, up to a cap.
READ_FACTOR = 2
MAX_READ = 150_000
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
    read = min(MAX_READ, READ_FACTOR * tokens_in)
    if not first:
        read //= 2
    turns = RUN_TURNS * 3 // 2 if combined else RUN_TURNS
    output = RUN_OUTPUT * 2 if combined else RUN_OUTPUT
    return weighted(output, RUN_CONTEXT + read, turns * (RUN_CONTEXT + read // 2))


def round_cost(judges, tokens_in, first) -> int:
    return sum(run_cost(tokens_in, is_combined(j), first) for j in judges)


def plan_rounds(panel, n, full_final=False):
    """[(judges, first read)] of a loop of n rounds: a full panel runs the
    combined judges after round 1, and with full_final a final round of all
    six after them."""
    panel = list(panel)
    if n < 1:
        return []
    if set(panel) == set(FULL_PANEL) and n > 1:
        last = [(panel, True)] if full_final else []
        return [(panel, True)] + [(list(COMBINED), False)] * (n - 1) + last
    return [(panel, True)] + [(panel, False)] * (n - 1)


def estimate(panel, n, tokens_in, full_final=False) -> int:
    rounds = plan_rounds(panel, n, full_final)
    return sum(round_cost(j, tokens_in, first) for j, first in rounds)


def round_cap(panel, rounds, tokens_in, limit, full_final=False) -> int:
    """The most rounds, up to `rounds`, whose estimate fits in `limit`; 0: none."""
    cap = 0
    for n in range(1, rounds + 1):
        if estimate(panel, n, tokens_in, full_final) > limit:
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


def fit_rounds(panel, rounds, nbytes, switches, given, full_final=False):
    """The round cap and the token budget of a new loop: the most rounds, up to
    `rounds`, whose estimate fits. A budget that holds no round is a question
    for the user, or refused when it is the user's own --tokens."""
    tokens_in = nbytes // BYTES_PER_TOKEN
    limit, source = token_limit(switches, given)
    cap = round_cap(panel, rounds, tokens_in, limit, full_final)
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
    return {"limit": limit, "input": tokens_in, "cap": cap, "source": source}


def fit_lines(fit, panel, rounds, nbytes, assumed, full_final=False):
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
    final = ""
    if len(plan_rounds(panel, cap, full_final)) > cap:
        final = " and the final round"
    note = " (a plan not written yet, assumed)" if assumed else ""
    cost = estimate(panel, cap, fit["input"], full_final)
    lines.append(
        f"Estimate: about {amount_text(cost)} weighted "
        f"tokens ({FORMULA}) for at most {count(cap, 'round')}{final}, from "
        f"{bytes_text(nbytes)} of input{note}"
    )
    return lines


# A re-judge ---------------------------------------------------------------------


def build_change(old, ctx, head, base, base_ref):
    """Why the build changed: every refusal of the merge check in ship_judged.py,
    plus new commits and merges with changes of their own. Return '' for unchanged
    work and None when git cannot read the commits since the judged one."""
    commit = old.get("commit") or ""
    if not SHA.fullmatch(commit):
        return ""
    if old["base"] != base:
        was = show_branch(old["base"])
        return f"it was judged against {was}, this loop goes to {show_branch(base)}"

    def is_ancestor_of(ref):
        proc = ctx.git.run("merge-base", "--is-ancestor", commit, ref, ok=(0, 1))
        return proc.returncode == 0

    judged = f"the judged commit {short(commit)}"
    try:
        if commit != head and not is_ancestor_of(head):
            return f"{judged} is no longer on this branch (rebased or amended)"
        if is_ancestor_of(base_ref):
            return f"{judged} is already on {show_branch(base)}"
        if commit == head:
            return ""
        since = (f"{commit}..HEAD", f"^{base_ref}")
        commits = int(ctx.git.out("rev-list", "--count", "--no-merges", *since))
        if commits:
            return f"{count(commits, 'new commit')} since {judged}"
        # As with --remerge-diff, replay each two-parent merge separately.
        history = ctx.git.out(
            "log",
            "--merges",
            "--max-parents=2",
            "--format=%T %P",
            "--no-show-signature",
            *since,
        )
        merges = 0
        for line in history.splitlines():
            tree, ours, theirs = line.split()
            replay = ctx.git.run(
                "merge-tree",
                "--write-tree",
                "--name-only",
                "--no-messages",
                ours,
                theirs,
                ok=(0, 1),
            )
            # A conflict can leave our blob untouched. For clean replays,
            # compare whole trees so diff settings cannot hide submodules.
            if replay.returncode == 1 or replay.stdout.strip() != tree.encode():
                merges += 1
    except (GitFailed, ValueError):
        return None
    if merges:
        whose = "its" if merges == 1 else "their"
        return f"{count(merges, 'merge')} with changes of {whose} own since {judged}"
    return ""


def plan_lines(data):
    """Nonblank lines without issue marks or trailing whitespace."""
    from loop_issues import FILED

    # The repeated group captures the whitespace after the last mark in a run.
    marks = re.compile(rf"(?<!\s)(?P<before>\s*)(?:{FILED.pattern}(?P<after>\s*))+")

    def spacing(match):
        before, after = match["before"], match["after"]
        if match.start() == 0:
            return before
        return max(before, after, key=len) or " "

    return [
        content
        for line in data.decode().replace("\r", "\n").split("\n")
        if (content := marks.sub(spacing, line).rstrip())
    ]


def plan_bytes(path):
    """Skip special files such as pipes before opening a plan for comparison."""
    if not stat.S_ISREG(path.lstat().st_mode):
        return None
    return read_plain(path, MAX_TEXT_FILE)


def plan_change(loop, rnd):
    """A change beyond issue marks, only when both plans can be read."""
    folder = loop.path()
    try:
        live = plan_bytes(folder / "plan.md")
        judged = plan_bytes(folder / f"plan.r{rnd['n']}.md")
        if not judged or sha256(judged) != rnd["plan_sha256"]:
            return None
        if live and (lines := plan_lines(live)) and lines != plan_lines(judged):
            return live
    except (OSError, UnicodeDecodeError):
        return None
    return None


def earlier_plan(loop):
    """The plan in the last folder filled by move_aside, if it can be copied."""
    if loop.kind != "plan":
        return ""
    index = loop.st.get("plan_archive")
    if not is_type(index, int) or index < 1:
        return ""
    rel = f"{loop.rel}.{index}/plan.md"
    try:
        path = check_contained(loop.ctx.root, rel)
        if (
            path.is_file()
            and (data := read_plain(path, MAX_TEXT_FILE))
            and data.strip()
        ):
            return rel
    except (OSError, Exit):
        pass
    return ""


def earlier_result(old, kind, head, changed):
    """The judge result of the earlier loop in words."""
    from loop_results import open_counts

    k, _ = open_counts(old)
    n = len(old["rounds"])
    words = (
        f"{outcome_text(old)} after {count(n, 'round')}, average "
        f"{average_text(old['rounds'][-1]['average'])}, {count(k, 'item')} left"
    )
    commit = old.get("commit") or ""
    if kind == "build" and SHA.fullmatch(commit):
        if commit == head:
            now = "the checked-out commit"
        elif changed:
            now = "the branch has changed since"
        elif changed is None:
            now = "the commits since could not be read"
        else:
            now = "only clean merges of the base since"
        words += f", on {short(commit)} ({now})"
    return words


def rejudge_check(args, old, loop, base, base_ref):
    """Return the decision or reason, the earlier result and the plan to copy.
    Ask when the result still counts."""
    text = None
    if args.rejudge is not None:
        text = clean(args.rejudge).strip()
        if not text:
            raise Exit(
                2,
                "Refused: --rejudge is empty. Next: the same command with the decision "
                "a new result would change in a few words.",
            )
    if not old or old.get("outcome") not in JUDGE_RESULTS or not old.get("rounds"):
        if text is None:
            return "", "", None
        raise Exit(
            2,
            "Refused: this loop has no earlier judge result. Next: the same command "
            "without --rejudge.",
        )
    kind = loop.kind
    changed_plan = None
    if kind == "build":
        head = loop.ctx.head()
        reason = build_change(old, loop.ctx, head, base, base_ref)
    else:
        head = ""
        changed_plan = None if text else plan_change(loop, old["rounds"][-1])
        reason = "plan.md changed since that result" if changed_plan else ""
    earlier = earlier_result(old, kind, head, reason)
    if text or reason:
        return text or reason, earlier, changed_plan
    raise Exit(
        3,
        f"STOP: this {kind} loop already has a judge result: {earlier}. Next: "
        "ask the user what decision a new result would change (the skill's "
        "options for a re-judge); with their answer, the same command with "
        "--rejudge and that decision in a few words.",
    )


# The cost so far ----------------------------------------------------------------


def round_first(st, rnd):
    """True for a round whose judges read the work for the first time."""
    return rnd["n"] == 1 or (combines(st) and panel_of(st, rnd) == "full")


def spent(st):
    """(weighted tokens so far, judge runs, runs estimated): what each judge's
    save --tokens gave, the estimate where none was given."""
    tokens_in = st["token_budget"]["input"]
    total = runs = guessed = 0
    for rnd in st["rounds"]:
        given = rnd.get("tokens") or {}
        first = round_first(st, rnd)
        for judge in readers(rnd):
            runs += 1
            if judge in given:
                total += given[judge]
            else:
                guessed += 1
                total += run_cost(tokens_in, is_combined(judge), first)
    return total, runs, guessed


def next_cost(st):
    """The estimate of the next round, or of the one briefed."""
    first = not st["rounds"] or bool(st.get("final"))
    return round_cost(round_judges(st), st["token_budget"]["input"], first)


def over_budget(st):
    """True when the next round would take the loop past its token budget."""
    budget = st.get("token_budget")
    if not budget:
        return False
    return spent(st)[0] + next_cost(st) > budget["limit"]


def cost_line(st, ahead=True):
    total, runs, guessed = spent(st)
    limit = limit_text(st["token_budget"]["limit"])
    text = (
        f"Cost so far: {amount_text(total)} of {limit} weighted tokens "
        f"({count(runs, 'judge run')}"
    )
    text += f", {guessed} estimated)" if guessed else ")"
    if ahead and st["outcome"] in ("open", "spent"):
        text += f"; the next round about {amount_text(next_cost(st))}"
    steps = (st.get("sweep") or {}).get("steps", [])
    swept = sum(step.get("tokens") or 0 for step in steps)
    if swept:
        text += f"; the sweep {amount_text(swept)} on the builder's model, not counted"
    return text


def cost_data(st):
    """The cost of status --json; None for a loop without a token budget."""
    if not st.get("token_budget"):
        return None
    total, runs, guessed = spent(st)
    ahead = st["outcome"] in ("open", "spent")
    return {
        "spent": total,
        "budget": st["token_budget"]["limit"],
        "runs": runs,
        "estimated": guessed,
        "next_round": next_cost(st) if ahead else None,
    }


def spent_line(st):
    total = spent(st)[0]
    return (
        f"STOP: the token budget is reached: {amount_text(total)} of "
        f"{limit_text(st['token_budget']['limit'])} weighted tokens used, and the next "
        f"round (about {amount_text(next_cost(st))}) would pass it. Next: ask the user "
        "whether to spend more (the skill's options for the token budget); then "
        "loop.py resume --tokens N, accept or abandon."
    )


def stop_at_budget(loop):
    """Stop an open loop whose next round would pass its token budget."""
    st = loop.st
    if st["outcome"] != "open" or not over_budget(st):
        return False
    st["outcome"] = "spent"
    return True
