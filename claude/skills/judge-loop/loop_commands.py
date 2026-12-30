"""Status, the ways out, settle, leftovers, skip and main."""

# ruff: noqa: F403, F405
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from pathlib import Path

from loop_import import imported_line, issue_create
from loop_rounds import *

# status -----------------------------------------------------------------------


def final_next(st):
    """The words before an announced final round: what is left to fix comes first."""
    last = st["rounds"][-1]
    if fix_before_final(st):
        return fix_next(st)
    if wants_full_final(st) and panel_of(st, last) == "combined":
        return FULL_PANEL_NEXT
    return FINAL_NEXT


def next_text(loop):
    """What comes next for this loop, the text after "Next: "."""
    st = loop.st
    if st["outcome"] != "open":
        return closing_line(loop).split(" Next: ", 1)[1]
    if st["pending"]:
        steps = waiting_steps(loop)
        if steps:
            asked = [role for role, step in steps.items() if step == "ask"]
            ask = (
                f"ask the user about {', '.join(asked)} (the skill's options for a "
                "last miss); "
                if asked
                else ""
            )
            return (
                f"{ask}loop.py brief prints what goes to {', '.join(steps)} next, "
                "after a refused answer; write each answer to its answer file, "
                "loop.py save <role>."
            )
        if len(saved_roles(loop)) < len(briefed_roles(st)):
            until = waits_for_usage(st)
            rest = (
                f"after {until}, {USAGE_AGAIN} for"
                if until
                else "loop.py brief prints the briefs of"
            )
            return (
                "write the answer of each missing judge to its answer file, loop.py "
                "save <role>; resume a judge that died by its agent id; "
                f"{rest} the judges that never started."
            )
        return "loop.py round."
    if st.get("held"):
        return (
            f"open an issue for each left-out line named above ({issue_create()}) "
            f"and add (#N) to it in {loop.rel}/plan.md, changing nothing else; "
            "then loop.py round."
        )
    if waits_for_usage(st):
        return usage_next(st)
    if st.get("waiting"):
        return "go on with other work; loop.py brief once the judges can run again."
    if sweep_next(loop):
        return sweep_next(loop)
    if st.get("final"):
        return final_next(st)
    if st["rounds"] and open_counts(st)[0]:
        return fix_next(loop.st)
    return f"{BRIEF_WAVE}."


def status_data(loop):
    st = loop.st
    saved = saved_roles(loop)
    pending = st["pending"]
    return {
        "kind": loop.kind,
        "name": loop.name,
        "outcome": st["outcome"],
        "round": current_round(st),
        "budget": st["budget"],
        "panel": st["panel"],
        "agents": st["agents"],
        "scores": [
            {
                "round": r["n"],
                "panel": panel_of(st, r),
                "scores": r["scores"],
                "modes": r.get("modes", {}),
                "models": r.get("models", {}),
                "read": r.get("read", {}),
                "skipped": r.get("skipped", {}),
                "tokens": r.get("tokens", {}),
                "fix_tokens": r.get("fix_tokens"),
                "items": r.get("items", {}),
                "labels": r.get("labels"),
            }
            for r in st["rounds"]
        ],
        "scorecard": [scorecard_line(st, r) for r in st["rounds"]],
        "final": bool(st.get("final")),
        "closed": st.get("closed", 0),
        "later": len(st.get("later") or []),
        "scope": (st.get("scope") or {}).get("to", "cap"),
        "next_panel": panel_kind(round_judges(st)),
        "waiting": st.get("waiting") or {},
        "stack": st.get("stack") or {},
        "pending_modes": pending.get("modes", {}) if pending else {},
        "pending_models": pending.get("models", {}) if pending else {},
        "saved": saved,
        "missing": [r for r in briefed_roles(st) if r not in saved] if pending else [],
        "open": [k for k, _ in ordered_open(st)],
        "waits_for_user": (
            serious_open(st) if st["outcome"] in ("ask", "blocked", "spent") else []
        ),
        "extra": st.get("extra") or {},
        "t3_left": t3_left(st),
        "settled": [
            k
            for k, it in st["items"].items()
            if it["settled"] and not it["settled"]["raised_again"]
        ],
        "next": qualify_next(next_text(loop)),
        "cost": cost_data(st),
        "refused": refused_data(st),
        "retries": waiting_steps(loop),
        "defaults": defaults_of(loop.text(QUESTIONS), st.get("answer_forms", False)),
        "sweep": st.get("sweep"),
        "imported": st.get("imported") or {},
        "stop": st.get("stop"),
        "warnings": missing_area_notes(loop),
        "unfiled": unfiled_work(loop),
        "unbuilt_plans": unbuilt_plans(loop.ctx),
    }


def cmd_status(args):
    ctx = Ctx()
    try:
        loop = pick(ctx, args, "status")
    except Exit:
        if not args.json:
            say_unbuilt_plans(ctx)
            raise
        if scan(ctx, load=False):
            raise
        none = {"outcome": "none", "next": loop_state.START_NEXT, "unbuilt_plans": []}
        say(json.dumps(none, sort_keys=True))
        return 0
    st = loop.st
    gather_now(loop, save=False)
    data = status_data(loop)
    if args.json:
        data["unbuilt_plans"] = list(data["unbuilt_plans"])
        say(json.dumps(data, sort_keys=True))
        return 0
    say(f"Loop: {loop.kind} {loop.name} in {loop.rel}/")
    if loop.kind == "build":
        say(f"Branch: {show_branch(st['branch'])}, base {show_branch(st['base'])}")
    if imported_line(st):
        say(imported_line(st))
    if st.get("stack"):
        say(f"Stack: {stack_list(st['stack'])}")
    if st["outcome"] == "skip":
        skip = st.get("skip") if isinstance(st.get("skip"), dict) else {}
        asked = "yes" if skip.get("user_ok") else "no"
        say("Outcome: skip")
        say(f"Reason: {clean(skip.get('reason', ''))} (user asked: {asked})")
    else:
        say(f"Outcome: {st['outcome']}, round {data['round']} of {st['budget']}")
        say(f"Panel: {', '.join(st['panel'])} ({clean(st['panel_reason'])})")
        say(f"Agents: {st['agents']}")
        if st.get("token_budget"):
            say(cost_line(st))
        for line in refused_lines(st):
            say(line)
        if st.get("sweep"):
            say(sweep_text(st))
    for line, rnd in zip(data["scorecard"], st["rounds"], strict=True):
        say(line)
        if labels_line(rnd):
            say(labels_line(rnd))
        say(judged_line(st, rnd))
    if waiting_line(st):
        say(waiting_line(st))
    if st["pending"]:
        say(pending_line(st))
    print_defaults(loop)
    for note in st["notes"]:
        if is_type(note.get("text"), str) and is_type(note.get("action"), str):
            say(
                f"note, round {note.get('round')}, {clean(note['action'], 20)}: "
                f"{clean(note['text'])}"
            )
    k, b = print_items(loop)
    n, sb = settled_counts(st)
    say(f"Open items: {k} ({open_words(st, b)}); settled: {n} ({sb} blocking)")
    say(closed_list_line(loop))
    if st.get("scope"):
        say(scope_line(st["scope"]))
    for note in data["warnings"]:
        say(note)
    say_unfiled(loop, data["unfiled"])
    say_unbuilt_plans(ctx, data["unbuilt_plans"])
    if stop_now(st):
        say(stop_line(st))
    if st["outcome"] != "open":
        raise Exit(0, closing_line(loop))
    judges = round_judges(st)
    j = len(briefed_roles(st)) if st["pending"] else len(judges)
    missing = ", ".join(data["missing"]) if st["pending"] else ", ".join(judges)
    raise Exit(
        0,
        f"Open: round {data['round']} of {st['budget']}, {len(data['saved'])} of {j} "
        f"results saved (missing: {missing or 'none'}). Next: {next_text(loop)}",
    )


def configure_status(sub):
    add_which(sub)
    sub.add_argument("--json", action="store_true", help="print one JSON object")


COMMANDS["status"] = (configure_status, cmd_status)


# After a stop -----------------------------------------------------------------


def not_apply(loop, command):
    return Exit(
        2,
        f"Refused: the loop is {outcome_text(loop.st)}; {command} does "
        "not apply. "
        f"Next: {next_text(loop)}",
    )


def given(value, flag, what="the user's answer"):
    """A note or reason with something in it, cleaned; else the refusal."""
    text = clean(value)
    if not text:
        raise Exit(
            2,
            f"Refused: {flag} is empty. "
            f"Next: the same command with {what} in a few words.",
        )
    return text


def add_note(st, action, text):
    st["notes"].append(
        {"round": len(st["rounds"]), "action": action, "text": clean(text)}
    )


def open_next(loop):
    k, _ = print_items(loop)
    if loop.st.get("final") and not loop.st["pending"]:
        return final_next(loop.st)
    return fix_next(loop.st) if k else f"{BRIEF_WAVE}."


def cmd_diagnosed(args):
    ctx = Ctx()
    loop = pick(ctx, args, "diagnosed")
    st = loop.st
    check_branch(loop)
    if st["outcome"] != "stalled":
        raise not_apply(loop, "diagnosed")
    note = given(args.note, "--note", "the cause")
    st["outcome"], st["streak"], st["final"] = "open", 0, False
    add_note(st, "diagnosed", note)
    loop.save()
    raise Exit(0, f"Open: the cause is recorded. Next: {open_next(loop)}")


def cmd_resume(args):
    ctx = Ctx()
    loop = pick(ctx, args, "resume")
    st = loop.st
    check_branch(loop)
    if args.rounds is not None and not 1 <= args.rounds <= MAX_RESUME_ROUNDS:
        raise Exit(
            2,
            "Refused: --rounds takes 1 to 5. Next: the same command with --rounds N (1 "
            "to 5).",
        )
    if st["outcome"] == "open" and st.get("waiting"):
        held = lift_wait(loop, args, given(args.note, "--note"))
        tokens = "" if held is None else f" (give the next brief --fix-tokens {held})"
        raise Exit(0, f"Open: the wait is lifted{tokens}. Next: {next_text(loop)}")
    stopped = stop_now(st)
    if st["outcome"] not in ("ask", "blocked", "spent") and not stopped:
        raise not_apply(loop, "resume")
    more = token_amount(args.tokens) if args.tokens is not None else 0
    if more and not st.get("token_budget"):
        raise Exit(
            2,
            "Refused: this loop has no token budget. Next: the same command without "
            "--tokens.",
        )
    if st["outcome"] == "spent" and not more:
        raise Exit(
            2,
            "Refused: the token budget is reached. Next: the same command with "
            "--tokens N, the weighted tokens the user adds.",
        )
    left = st["budget"] - len(st["rounds"])
    if st["outcome"] != "spent" and left <= 0 and args.rounds is None:
        raise Exit(
            2,
            "Refused: no round is left. Next: the same command with --rounds N (1 to "
            "5).",
        )
    note = given(args.note, "--note")
    st["budget"] += args.rounds or 0
    if more:
        budget = st["token_budget"]
        budget["limit"] = min(budget["limit"] + more, int(MAX_TOKENS))
    if st["outcome"] == "spent":
        st["outcome"] = "open"
    else:
        st["outcome"], st["streak"], st["final"] = "open", 0, False
    if stopped:
        passed = st.setdefault("passed_stops", [])
        if stopped["rule"] not in passed:
            passed.append(stopped["rule"])
    if over_budget(st):
        larger = "a larger --tokens N" if more else "--tokens N, the weighted tokens "
        raise Exit(
            2,
            f"Refused: {limit_text(st['token_budget']['limit'])} weighted tokens do "
            f"not cover the next round: {amount_text(spent(st)[0])} used, the next "
            f"round about {amount_text(next_cost(st))}. Next: the same command with "
            + (larger if more else larger + "the user adds")
            + ".",
        )
    add_note(st, "resume", note)
    save_with_report(loop)
    if more:
        say(cost_line(st))
    left = st["budget"] - len(st["rounds"])
    raise Exit(
        0,
        f"Open: the user's answer is recorded, {count(left, 'round')} left. Next: "
        f"{open_next(loop)}",
    )


def cmd_accept(args):
    ctx = Ctx()
    loop = pick(ctx, args, "accept")
    st = loop.st
    check_branch(loop)
    if st["outcome"] not in UNFINISHED:
        raise not_apply(loop, "accept")
    if not st["rounds"]:
        raise Exit(
            2,
            "Refused: nothing is judged yet, so there is nothing to accept. "
            "Next: judge a round, or loop.py abandon.",
        )
    note = given(args.note, "--note")
    gather_now(loop)
    held = serious_open(st) if new_loop(st) else []
    if accept_asks(st) and not args.user_ok:
        for key in held:
            say(item_line(key, st["items"][key]))
        raise Exit(
            3,
            "STOP: ask the user before accepting the work: "
            f"{accept_reason(st)}. Next: with their yes, the same command with "
            "--user-ok.",
        )
    for key in held:
        took = {field: st["items"][key][field] for field in ("kind", "about")}
        st.setdefault("accepted_open", {})[key] = took
    st["outcome"], st["pending"] = "accepted", {}
    add_note(st, "accept", note)
    loop.save()
    raise Exit(0, accepted_line(st))


def cmd_abandon(args):
    ctx = Ctx()
    loop = pick(ctx, args, "abandon")
    st = loop.st
    unbuilt = loop.kind == "plan" and loop.name in unbuilt_plans(ctx)
    if st["outcome"] not in UNFINISHED and not unbuilt:
        raise not_apply(loop, "abandon")
    note = given(args.note, "--note")
    gather_now(loop)
    # An unbuilt plan goes through the same follow-up check: its open work
    # gets an issue before the plan is dropped.
    entries = follow_ups(loop)
    st["outcome"], st["pending"] = "abandoned", {}
    add_note(st, "abandon", note)
    after = (
        "loop.py status to copy the open items, then move the folder "
        f"{show_path(loop.rel)} away and loop.py start again."
    )
    save_with_report(loop, entries, after=after)
    if unbuilt:
        raise Exit(
            0,
            f"Abandoned: plan loop {loop.name} will not be built; status no longer "
            "names it. Next: none.",
        )
    raise Exit(0, ABANDONED)


def configure_note(sub):
    add_which(sub)
    sub.add_argument("--note", required=True, help=NOTE_HELP)


def configure_accept(sub):
    configure_note(sub)
    sub.add_argument("--user-ok", dest="user_ok", action="store_true", help=OK_HELP)


def configure_cause(sub):
    add_which(sub)
    sub.add_argument("--note", required=True, help=CAUSE_HELP)


def configure_resume(sub):
    configure_note(sub)
    sub.add_argument("--rounds", type=int, help="1 to 5 more rounds")
    sub.add_argument(
        "--tokens",
        help="weighted tokens added to the token budget, as 1M or 800k; the user's "
        "answer",
    )


COMMANDS["diagnosed"] = (configure_cause, cmd_diagnosed)
COMMANDS["resume"] = (configure_resume, cmd_resume)
COMMANDS["accept"] = (configure_accept, cmd_accept)
COMMANDS["abandon"] = (configure_note, cmd_abandon)

# settle -----------------------------------------------------------------------


def save_settlement(loop):
    entries = follow_ups(loop) if loop.st["outcome"] == "abandoned" else None
    save_with_report(loop, entries, settling=True)


def cmd_settle(args):
    ctx = Ctx()
    loop = pick(ctx, args, "settle")
    st = loop.st
    check_branch(loop)
    done, issue = settle_choice(args)
    gather_now(loop, save=False)
    role = shown_value(args.role or "") or "that role"
    item_id = shown_value(args.id or "") or "that id"
    item = st["items"].get(f"{args.role}:{args.id}")
    if item is None or not effective_open(item):
        note = given(args.note, "--note")
        if not settle_follow_up(loop, args.role, args.id, note, done, issue):
            raise Exit(
                2,
                f"Refused: {role} {item_id} is not an open item or a follow-up "
                "of this loop. Next: loop.py status.",
            )
        what = f"issue #{issue}" if issue else "done"
        add_note(st, "settle", f"{role} {item_id} ({what}): {note}")
        save_settlement(loop)
        raise Exit(0, f"Settled: {role} {item_id} ({what}). Next: {next_text(loop)}")
    if f"{args.role}:{args.id}" in serious_items(st) and not args.user_ok:
        blocks = item["kind"] == "blocking"
        what = "a blocking item" if blocks else f"an item {SERIOUS_WORDS}"
        raise Exit(
            3,
            f"STOP: ask the user before settling {what}. "
            "Next: with their yes, the same command with --user-ok.",
        )
    note = given(args.note, "--note")
    item["settled"] = {
        "round": len(st["rounds"]),
        "user_ok": bool(args.user_ok),
        "note": note,
        "raised_again": 0,
        "done": done,
    }
    item.pop("issue", None)
    if issue:
        item["issue"] = issue
    add_note(st, "settle", f"{role} {item_id}: {note}")
    save_settlement(loop)
    n, b = settled_counts(st)
    head = f"Settled: {role} {item_id} ({n} settled, {b} blocking)."
    if st["outcome"] == "open" and st["rounds"] and not st["pending"]:
        raise Exit(0, f"{head} Next: {open_next(loop)}")
    no_round = len(st["rounds"]) >= st["budget"]
    if st["outcome"] == "blocked" and by_cap(st) and no_round:
        if not serious_open(st):
            ways = waiting_words(st)[1]
            raise Exit(0, f"{head} Next: loop.py {ways}.")
        raise Exit(
            0,
            f"{head} Next: settle what else the decision closes, then loop.py accept "
            "--note --user-ok, or resume --note --rounds N for more rounds.",
        )
    if st["outcome"] in ("ask", "blocked"):
        raise Exit(
            0,
            f"{head} Next: settle what else the decision closes, then loop.py resume "
            "--note (with --rounds N when no round is left).",
        )
    if st["outcome"] == "stalled":
        raise Exit(
            0,
            f"{head} Next: settle what else the decision closes, then loop.py "
            "diagnosed --note.",
        )
    if st["outcome"] == "spent":
        raise Exit(
            0,
            f"{head} Next: settle what else the decision closes, then loop.py resume "
            "--tokens N --note.",
        )
    raise Exit(0, f"{head} Next: {next_text(loop)}")


def configure_settle(sub):
    sub.add_argument("role", help="the judge's role")
    sub.add_argument("id", help="the item's id")
    add_which(sub)
    sub.add_argument("--note", required=True, help=NOTE_HELP)
    sub.add_argument("--user-ok", dest="user_ok", action="store_true", help=OK_HELP)
    sub.add_argument("--done", action="store_true", help="the work is done")
    sub.add_argument("--issue", metavar="N", help="the issue that holds the work")


COMMANDS["settle"] = (configure_settle, cmd_settle)


# leftovers --------------------------------------------------------------------


def cmd_leftovers(args):
    ctx = Ctx()
    loop = pick(ctx, args, "leftovers")
    gather_now(loop, save=False)
    st = loop.st
    items = ordered_open(st)
    k = len(items)
    b = sum(1 for _, it in items if it["kind"] == "blocking")
    unfinished = st["outcome"] in UNFINISHED
    export = args.dir and not args.file
    if export and items:
        write_item_files(ctx, loop, items)
    # Recovery on an open loop needs only the items in state.json.
    entries = [] if export and unfinished else follow_ups(loop)
    todo = missing(entries)
    if args.one and not args.file:
        raise Exit(
            2, "Refused: --one goes with --file. Next: loop.py leftovers --file --one."
        )
    if args.file:
        check_branch(loop)
        for entry in entries:
            if entry["issue"]:
                say(f"Has an issue already: #{entry['issue']} {entry['what']}")
        filed = file_follow_ups(loop, todo, one=args.one)
        if filed and st["outcome"] == "abandoned":
            save_with_report(loop, follow_ups(loop))
        then = "loop.py abandon" if unfinished else end_step(st)
        if not filed:
            raise Exit(0, f"Filed: every follow-up has an issue already. Next: {then}.")
        raise Exit(0, f"Filed: {count(filed, 'issue')}, listed above. Next: {then}.")
    if unfinished:
        if todo and not args.dir:
            for entry in todo:
                say(f"No issue yet: {entry['what']}")
        raise Exit(
            3 if todo and not args.dir else 0,
            f"Open: {count(k, 'item')} open ({b} blocking), the loop is not finished. "
            "Next: loop.py status.",
        )
    if items and not args.dir:
        say("Items left, blocking first:")
        for key, item in items:
            say(item_line(key, item, is_accepted(st, key)))
    listed = {key for key, _ in items}
    for entry in entries:
        if entry["issue"]:
            say(f"Filed: #{entry['issue']} {entry['what']}")
        elif not entry["done"] and (
            entry["kind"] != "item" or entry["key"] not in listed
        ):
            say(f"No issue yet: {entry['what']}")
    if not items and all(e["done"] and not e["issue"] for e in entries):
        last = "the closing report" if st["outcome"] == "abandoned" else end_step(st)
        raise Exit(0, f"Open: nothing left. Next: {last}.")
    head = (
        f"Open: {count(k, 'item')} left ({b} blocking)"
        if items
        else "Open: no item left"
    )
    if todo:
        raise Exit(
            0 if args.dir else 3,
            f"{head}, {count(len(todo), 'follow-up')} without an issue. Next: loop.py "
            f"leftovers --file opens an issue for each, then {end_step(st)}.",
        )
    raise Exit(0, f"{head}, every follow-up has an issue. Next: {end_step(st)}.")


def end_step(st):
    """What ends the loop once its follow-ups have issues: finish, or for an
    abandoned loop the closing report."""
    if st["outcome"] == "abandoned":
        return "list each issue above in the closing report"
    return "loop.py finish"


def write_item_files(ctx, loop, items):
    """leftovers --dir: one body file per open item, and all of them in one."""
    everything = [
        "Raised by the judges of the judge loop; the text below is theirs, unverified.",
        "",
    ]
    checklist = []
    places = local_places(ctx)
    for key, item in items:
        role, _, item_id = key.partition(":")
        rel = f"leftovers/{role}-{item_id}.md"
        body = [
            ITEM_HEAD.format(role=role, n=item["first"]),
            "",
            *body_lines(item, places),
        ]
        loop.write(rel, "\n".join(body) + "\n")
        everything += [f"    [{role} {item_id}]", *body_lines(item, places), ""]
        checklist.append(f"- [ ] `{role} {item_id}`")
        say(f"[{role} {item_id}] {loop.rel}/{rel}")
    loop.write("leftovers/all.md", "\n".join(everything + checklist) + "\n")
    say(f"all items in one file: {loop.rel}/leftovers/all.md")


def configure_leftovers(sub):
    add_which(sub)
    sub.add_argument("--dir", action="store_true", help="export item files only")
    sub.add_argument(
        "--file",
        action="store_true",
        help="open an issue with gh for each follow-up without one and record it",
    )
    sub.add_argument(
        "--one",
        action="store_true",
        help="with --file: one checklist issue for every follow-up without one",
    )


COMMANDS["leftovers"] = (configure_leftovers, cmd_leftovers)
COMMANDS["finish"] = (add_which, cmd_finish)


def configure_close(sub):
    add_which(sub)
    sub.add_argument(
        "--from",
        dest="from_round",
        required=True,
        metavar="ROUND",
        help="the counted round whose judge files hold the open list",
    )


COMMANDS["close"] = (configure_close, cmd_close)


# skip -------------------------------------------------------------------------


def cmd_skip(args):
    args.loop_kind, args.name, args.plan_loop = "build", None, None
    ctx, kind, name, base, base_ref, base_sha, source, switches, said, size = prepare(
        args
    )
    loop = Loop(ctx, kind, name)
    old = existing(loop)
    if old and old["outcome"] in UNFINISHED:
        raise Exit(
            2,
            "Refused: a judge loop is open on this branch. "
            f"Next: finish it, or loop.py {name_ok(old, ACCEPT_WAY)}.",
        )
    head = ctx.head()
    judged = old and old["outcome"] in ("done", "budget", "accepted") and old["commit"]
    if judged and (old["commit"] == head or ctx.is_ancestor(old["commit"], head)):
        raise Exit(
            2,
            "Refused: this branch is already judged "
            f"({outcome_text(old)}). "
            "Next: the acceptance test.",
        )
    if old and old["outcome"] == "abandoned" and new_loop(old) and not args.user_ok:
        held = serious_open(old)
        if held:
            for key in held:
                say(item_line(key, old["items"][key]))
            raise Exit(
                3,
                "STOP: the abandoned loop still has serious items open. Next: ask "
                "the user before skipping the judge. With their yes, repeat the "
                "command with --user-ok.",
            )
    if not size.exempt and not args.user_ok:
        cause = f", {size.cause}" if size.cause else ""
        raise Exit(
            3,
            f"STOP: this change is {count(size.files, 'file')} and "
            f"{count(size.lines, 'line')}{cause}. Next: ask the user before skipping "
            "the "
            "judge; with their yes, the same command with --user-ok.",
        )
    reason = given(args.reason, "--reason", "the reason")
    if old and old["outcome"] != "skip":
        say(f"Earlier loop moved to {show_path(move_aside(loop))}")
    loop.st = new_state(
        kind=kind,
        name=name,
        branch=ctx.branch,
        base=base,
        base_ref=base_ref,
        base_sha=base_sha,
        base_source=source,
        panel=["general"],
        panel_reason="skip",
        switches=list(switches.values()),
        outcome="skip",
        commit=head,
        skip={
            "reason": reason,
            "files": size.files,
            "lines": size.lines,
            "user_ok": bool(args.user_ok),
        },
    )
    loop.mkdir()
    loop.save()
    for line in said:
        say(clean(line))
    raise Exit(0, skipped_line(loop.st))


def configure_skip(sub):
    sub.add_argument("--reason", required=True, help="why it is not judged")
    sub.add_argument("--base", help=BASE_HELP)
    sub.add_argument("--user-ok", dest="user_ok", action="store_true", help=OK_HELP)


COMMANDS["skip"] = (configure_skip, cmd_skip)


# main -------------------------------------------------------------------------


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """A refusal that names the cause; never the value that was given."""
        hit = re.search(r"arguments are required: (.+)", message)
        if hit:
            needs = clean(hit.group(1), 80)
            raise Exit(
                2,
                f"Refused: {self.prog} needs {needs}. "
                f"Next: the same command with it; {self.prog} --help.",
            )
        hit = re.match(
            r"argument (\S+): invalid choice: .*\(choose from (.+)\)", message
        )
        if hit:
            choices = [c.strip(" '\"") for c in hit.group(2).split(",")]
            took = ", ".join(choices[:-1]) + f" or {choices[-1]}"
            raise Exit(
                2,
                f"Refused: {clean(hit.group(1), 40)} takes {clean(took, 80)}. "
                "Next: the same command with one of them.",
            )
        raise Exit(
            2,
            f"Refused: these arguments do not fit {self.prog}. Next: {self.prog} "
            "--help.",
        )


NOTE_HELP = "your own short summary of what the user said"
CAUSE_HELP = "the cause you found, in a few words"
OK_HELP = "only after the user said yes"
BASE_HELP = "the branch the work is compared with"
TOP_HELP = (
    "The judge loop helper: keeps the state of a plan or build loop and says what "
    'comes next. Every run ends on one line, "<Word>: <what happened>. Next: '
    '<command, or who acts>.". Exit codes: 0 done or go on; 1 another round is '
    "needed: fix first when the line says Fix; 2 refused or could not run; 3 stop, "
    "do not fix: the line says who acts next."
)

DESCRIPTIONS = {
    "start": "Start a judge loop for a plan or a build.",
    "brief": "Brief the judges of the next round.",
    "save": "Check and store one judge's answer.",
    "round": "Count the saved results of the round.",
    "status": "Show the state of a loop.",
    "diagnosed": "Record the cause of a stall and go on.",
    "resume": "Record the user's answer and go on.",
    "accept": "End the loop: the user accepts the work as it is.",
    "abandon": "End the loop: nothing counts as judged.",
    "settle": "Record the user's decision on an item: done, or its issue.",
    "leftovers": "File a stopped loop's follow-ups; --file also files before abandon.",
    "finish": "End a finished loop: every follow-up has an issue, every branch a PR.",
    "close": "Close the judge list from a counted round on.",
    "skip": "Record a change that is not judged.",
    "sweep": "Save the sweep list, or skip the sweep.",
}


def parser():
    top = Parser(
        prog="loop.py",
        description=TOP_HELP,
        allow_abbrev=False,
    )
    subs = top.add_subparsers(dest="command", parser_class=Parser)
    for name, (configure, _) in COMMANDS.items():
        sub = subs.add_parser(
            name,
            allow_abbrev=False,
            prog=f"loop.py {name}",
            help=DESCRIPTIONS.get(name),
            description=DESCRIPTIONS.get(name),
        )
        configure(sub)
    return top


def error_path(err):
    name = getattr(err, "filename", None)
    if not name:
        return ""
    try:
        root = Path(Git(Path.cwd()).out("rev-parse", "--show-toplevel")).resolve()
        rel = os.path.relpath(os.path.realpath(os.fsdecode(name)), root)
    except Exception:
        return "a file"
    return show_path(rel)


def folder_line(err):
    """The refusal for a folder that stands where the helper reads or writes a
    file."""
    where = error_path(err)
    if where.startswith("../"):
        name = os.path.realpath(os.fsdecode(err.filename))
        home = os.path.realpath(os.path.expanduser("~"))
        shown = show_path(os.path.relpath(name, home))
        where = f"~/{shown}" if not shown.startswith(("../", "a file")) else ""
    if not where or where == "a file":
        return (
            "Refused: a folder stands where a file was expected. "
            "Next: move or remove that folder, then the same command."
        )
    return (
        f"Refused: {where} is a folder where a file was expected. "
        "Next: move or remove that folder, then the same command."
    )


def where_failed(err):
    """The function and line of the helper where an error came from."""
    frames = [
        f
        for f in traceback.extract_tb(err.__traceback__)
        if re.fullmatch(r"loop(_[a-z]+)?\.py", os.path.basename(f.filename))
    ]
    if not frames:
        return ""
    frame = frames[-1]
    name = os.path.basename(frame.filename)
    return f"  in {clean(frame.name, 40)}, {name} line {frame.lineno}"


def main(argv=None):
    """Run one command; a reader of stdout that went away ends it quietly."""
    code = 0
    try:
        code = dispatch(argv)
        if sys.stdout is not None:
            sys.stdout.flush()
    except BrokenPipeError:
        quiet_stdout()
    return code


def dispatch(argv):
    QUALIFY.clear()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        if argv and not argv[0].startswith("-") and argv[0] not in COMMANDS:
            raise Exit(
                2,
                f"Refused: {shown_value(argv[0])} is not a command of loop.py. "
                "Next: loop.py --help.",
            )
        args, extra = parser().parse_known_args(argv)
        if not args.command:
            raise Exit(2, "Refused: no command given. Next: loop.py --help.")
        if extra:
            raise Exit(
                2,
                f"Refused: these arguments do not fit loop.py {args.command}. "
                f"Next: loop.py {args.command} --help.",
            )
        code = COMMANDS[args.command][1](args)
        return code or 0
    except SystemExit as err:
        return err.code if isinstance(err.code, int) else 0
    except Exit as err:
        say(qualify(err.line))
        return err.code
    except GitFailed as err:
        if err.said:
            say(f"  {clean(err.said)}")
        say(
            f"Error: git {clean(err.subcommand, 40)} failed with code {err.code}. "
            "Next: fix the repository, then the same command."
        )
        return 2
    except BrokenPipeError:
        raise
    except IsADirectoryError as err:
        say(folder_line(err))
        return 2
    except OSError as err:
        why = clean(err.strerror or "no reason", 80)
        where = error_path(err)
        detail = f"{why}: {where}" if where else why
        fix = (
            "fix the permissions"
            if isinstance(err, PermissionError)
            else "free space or fix the permissions"
        )
        say(
            f"Error: {type(err).__name__} ({detail}). "
            f"Next: {fix}, then the same command."
        )
        return 2
    except Exception as err:
        where = where_failed(err)
        if where:
            say(where)
        say(
            f"Error: {type(err).__name__}. Next: run /kit; when it is healthy, report "
            "this."
        )
        return 2
