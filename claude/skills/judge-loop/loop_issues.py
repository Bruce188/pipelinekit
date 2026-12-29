"""Follow-ups: what a judge loop leaves open gets an issue number before it ends.

A follow-up is an item with an owner: row as its last row in changes.md, an open
item, a settled item, a later item, or an entry of questions.md. It is resolved
by an issue number, or, where the work is done, by settle --done (an answered
question counts as done). brief stops while an owner row or a question waits
for the user; abandon and finish stop while any follow-up has neither, and
both stop while a branch of a build loop is not pushed or has no pull request.
See references/follow-ups.md.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re
from types import SimpleNamespace

from loop_branches import *
from loop_closed import *

QUESTIONS = "questions.md"
PLAN_SETTLED = "plan-settled.md"
STOP_REPORT = "stop-report.md"
Q_LINE = re.compile(r"Q[0-9]{0,3}:\s*\S.*")
A_LINE = re.compile(r"A[0-9]{0,3}:\s*(\S.*)")
# A status left while waiting for the question tool is not the owner's reply.
PENDING_ANSWER = re.compile(
    r"(?:pending|awaiting|waiting for)(?: (?:the )?(?:owner|user)(?:'s)?)?"
    r"(?: (?:answer|response|reply|decision|input))?"
    r"|(?:answer|response|reply) pending|no (?:answer|response|reply)(?: yet)?"
    r"|unanswered|tbd|todo|to be decided|to be determined"
    r"|not (?:yet )?(?:asked|answered)(?: yet)?|unasked"
    r"|(?:still )?to (?:be )?ask(?:ed)?"
    r"|(?:will )?ask (?:the )?(?:owner|user)(?: later)?",
    re.I,
)
LATER_LINE = re.compile(r"Later[0-9]{0,3}:\s*\S.*")
ISSUE_LINE = re.compile(r"Issue[0-9]{0,3}:\s*#([0-9]{1,9})\b.*")
ISSUE_ARG = re.compile(r"#?([0-9]{1,9})")
ISSUE_URL = re.compile(r"https?://[^/\s]+/[^/\s]+/[^/\s]+/issues/([1-9][0-9]{0,8})")
LOOP_ISSUE = re.compile(r"[A-Za-z]+[/-]([0-9]{1,9})-")
# Plans use <issue>-<slug>, but a date such as 2026-12-export is not an issue.
PLAN_ISSUE = re.compile(r"(?![0-9]{4}-[0-9]{1,2}-)([0-9]{1,9})-.+")
GH_CREATE_TIMEOUT = 60
GH_CANNOT = "gh cannot check it"
LABEL = re.compile(r"[^\x00-\x1f,]{1,50}")
ITEM_HEAD = (
    "Raised by the {role} judge in round {n} of the judge loop; the text below "
    "is the judge's, unverified."
)


# questions.md -------------------------------------------------------------------


def question_entries(text):
    """The entries of questions.md, each {n, line, end, answered, laters, issues}.

    An entry starts at a Q: line and holds the lines up to the next one: A: is
    the answer, each Later: a decision to build later (its line number), each
    Issue: #N an issue, matched to the decisions in order. Text
    before the first Q: line that is not a heading is one entry too; it has
    no answer unless it holds an A: line."""
    entries = []
    loose = None
    for i, raw in enumerate(text.split("\n"), 1):
        line = re.sub("^" + LIST_MARK, "", raw.strip())
        if not line:
            continue
        heading = HEADING.fullmatch(line)
        if heading:
            line = heading[2].strip().rstrip("#").rstrip()
        # Match the labels and pending answers without Markdown emphasis.
        bold = line.startswith(("**", "__"))
        line = line.replace("**", "").replace("__", "").strip()
        answer = A_LINE.fullmatch(line)
        later = LATER_LINE.fullmatch(line)
        hit = ISSUE_LINE.fullmatch(line)
        if Q_LINE.fullmatch(line) or (
            (heading or bold) and line.endswith("?") and not (answer or later or hit)
        ):
            entries.append(new_entry(i))
            continue
        if heading and not (answer or later or hit):
            continue
        if entries:
            entry = entries[-1]
        else:
            loose = loose or new_entry(i)
            entry = loose
        entry["end"] = i
        if hit:
            entry["issues"].append(int(hit.group(1)))
        elif later:
            entry["laters"].append(i)
        elif answer:
            value = " ".join(COMMENT.sub("", answer[1]).split())
            entry["answered"] = bool(
                value and not PENDING_ANSWER.fullmatch(value.rstrip(".…"))
            )
    if loose:
        entries.insert(0, loose)
    for n, entry in enumerate(entries, 1):
        entry["n"] = n
    return entries


def new_entry(line):
    return {"line": line, "end": line, "answered": False, "laters": [], "issues": []}


def add_issue_line(loop, n, number):
    """Write Issue: #number under entry n of questions.md."""
    text = loop.text(QUESTIONS)
    entry = next(e for e in question_entries(text) if e["n"] == n)
    lines = text.split("\n")
    lines.insert(entry["end"], f"Issue: #{number}")
    loop.write(QUESTIONS, "\n".join(lines))


def settled_text(st):
    lines = []
    for key, item in st["items"].items():
        settled = item["settled"]
        if not settled:
            continue
        role, _, item_id = key.partition(":")
        line = (
            f"- [{role} {item_id}] raised in round {item['first']}: "
            f"{clean(item['problem'])} | note: {clean(settled['note'])}"
        )
        if settled["raised_again"]:
            line += f" | raised again in round {settled['raised_again']}"
        if item.get("issue"):
            line += f" | issue #{item['issue']}"
        lines.append(line)
    return "\n".join(lines) + "\n" if lines else "Nothing is settled.\n"


def write_settled(loop):
    """settled.md: this loop's settled items, then those of the plan loop it
    follows."""
    text = settled_text(loop.st)
    plan = loop.text(PLAN_SETTLED)
    if plan.strip():
        name = (loop.st.get("plan_loop") or {}).get("name", "")
        text += f"\nFrom plan loop {name}:\n\n{plan.strip()}\n"
    loop.write("settled.md", text)


# Work left out ------------------------------------------------------------------

LEFT_OUT = re.compile(r"left out\b.*", re.I)
HEADING = re.compile(r" {0,3}(#{1,6})\s+(.*)")
ISSUE_MARK = r"\(#[1-9][0-9]{0,8}(?:,[ \t]*#[1-9][0-9]{0,8})*\)"
FILED = re.compile(rf" ?(?:{ISSUE_MARK}[ \t]*)+$", re.M)
# "None.", "Nothing is left out.", "None for this change.": an empty section,
# when it is the section's only entry.
NOTHING = re.compile(
    r"(?:[-*+]\s+)?(?:none|nothing|n/a)"
    r"(?:\s+(?:is\s+)?left\s+out|\s+yet|\s+for\s+this\s+change)?\.?",
    re.I,
)
LIST_MARK = r"(?:[-*+]|[0-9]{1,3}[.)])\s+"
FOLLOWUP_ROW = re.compile(
    rf"\s*(?:{LIST_MARK})?"
    r"(?:r[0-9]{1,4}\s+)?(?:\[[^\]]{1,60}\]\s+)?\**follow[- ]?ups?\**:\**\s*(\S.*)",
    re.I,
)
LEFT_OUT_LINE = "Left out without an issue: {line}"
FOLLOWUP_LINE = "Follow-up without an issue: {line}"
UNFILED_HOLD = (
    "Refused: {n} of {rel}/{file} {verb} no issue, so the loop cannot end done. "
    "Next: open an issue for each (gh issue create "
    "or GitHub Issues) and add (#N) to its {unit}, "
    "changing nothing else; then loop.py round."
)
UNFILED_FINISH = (
    "STOP: {n} {verb} no issue. Next: loop.py leftovers --file opens one for "
    "each and adds (#N) to its {unit}; or open each by hand "
    "(gh issue create or GitHub Issues) and "
    "add (#N) to its {unit} in {rel}/{file}{rest}; then loop.py finish."
)
NOT_BUILT = (
    "plan {name}: judged, not built. Next: {step} Or, when it will not be built: "
    "loop.py abandon --kind plan --name {name} --note <why>."
)
WORK_KINDS = ("left-out", "followup")


def verb(n):
    return "has" if n == 1 else "have"


def outside_fences(lines):
    """Keep original line numbers for filing, skipping Markdown examples."""
    fence = ""
    for i, line in enumerate(lines):
        mark = re.match(r"\s*(`{3,}|~{3,})(.*)", line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif mark:
            fence = mark[1]
        else:
            yield i, line


def left_out_entries(text):
    """The entries under the plan's `## Left out` heading that are not an empty
    section's "None.": each (index of its first line, first line, whole entry).
    Indented list items start new entries; fenced code blocks are skipped."""
    entries, inside, level = [], False, 0
    for i, line in outside_fences(text.split("\n")):
        head = HEADING.fullmatch(line)
        if head:
            title = head[2].strip()
            left = LEFT_OUT.fullmatch(title)
            if not inside or len(head[1]) <= level:
                inside, level = bool(left), len(head[1])
            if left:
                inline = title.partition(":")[2].strip()
                if inline:
                    entries.append([i, inline, inline])
            continue
        entry = line.strip()
        if not inside or not entry:
            continue
        if entries and line[0] in " \t" and not re.match(LIST_MARK, entry):
            entries[-1][2] += "\n" + entry
        else:
            entries.append([i, entry, entry])
    if len(entries) == 1 and NOTHING.fullmatch(entries[0][2]):
        return []
    return [tuple(e) for e in entries]


def left_out_lines(text):
    """The left-out entries without an issue number, by their first line."""
    entries = left_out_entries(text)
    return [first for _, first, whole in entries if not FILED.search(whole)]


def followup_rows(text):
    """The followup: rows of changes.md: each (index of its line, the row)."""
    rows = []
    for i, line in outside_fences(text.split("\n")):
        row = FOLLOWUP_ROW.fullmatch(line.rstrip())
        if row and not NOTHING.fullmatch(row[1]):
            rows.append((i, line.strip()))
    return rows


def followup_lines(text):
    """The followup: rows of changes.md without an issue number."""
    return [r for _, r in followup_rows(text) if not FILED.search(r)]


def marks_only(judged, live):
    """True when live differs from judged at most by (#N) marks."""

    def bare(text):
        return FILED.sub("", text.replace("\r\n", "\n"))

    return bare(judged) == bare(live)


def work_text(loop, name, digest=None):
    """Do not lose a row to decoding errors or trust a changed judged copy."""
    data = loop.read(name)
    if digest is not None and (not data or sha256(data) != digest):
        raise Exit(
            2,
            f"Refused: plan loop {loop.name} has no judged plan ({name} is not "
            "the plan that was judged). Next: finish that loop, or start without "
            "--plan-loop.",
        )
    if name == "plan.md" and loop.st.get("rounds") and not data:
        raise Exit(
            2, f"Refused: {loop.rel}/plan.md is missing or empty. Next: restore it."
        )
    try:
        return (data or b"").decode("utf-8")
    except UnicodeDecodeError:
        raise Exit(
            2, f"Refused: {loop.rel}/{name} is not UTF-8. Next: restore valid UTF-8."
        ) from None


def plan_source(loop):
    """Use plan.md only when it differs from the judged copy by marks alone."""
    rounds = loop.st.get("rounds") or []
    live = work_text(loop, "plan.md")
    if not rounds:
        return "plan.md", live
    name = f"plan.r{rounds[-1]['n']}.md"
    judged = work_text(loop, name, rounds[-1]["plan_sha256"])
    if marks_only(judged, live):
        return "plan.md", live
    return name, judged


def unfiled_work(loop):
    """What the loop leaves out without an issue: the plan's left-out lines of
    a plan loop, the followup: rows of a build loop."""
    if loop.kind == "plan":
        return left_out_lines(plan_source(loop)[1])
    return followup_lines(work_text(loop, "changes.md"))


def work_follow_ups(loop):
    """One follow-up per issue number on the plan's left-out entries (a plan
    loop) or on the followup: rows of changes.md (a build loop), and one with
    no issue for each entry or row without a number."""
    if loop.kind == "plan":
        source, text = plan_source(loop)
        rows, kind, label = left_out_entries(text), "left-out", "left-out work"
    else:
        source, kind, label = "changes.md", "followup", "followup row"
        rows = [(i, r, r) for i, r in followup_rows(work_text(loop, source))]
    out, places = [], local_places(loop.ctx)
    for i, first, whole in rows:
        first = hide_places(first, places)
        numbers = [
            int(n)
            for marks in FILED.findall(whole)
            for n in re.findall(r"#([0-9]+)", marks)
        ]
        for number in numbers or [0]:
            out.append(
                {
                    "what": f"{label} ({source} line {i + 1}): {clean(first, 80)}",
                    "kind": kind,
                    "file": source,
                    "line": i,
                    "text": whole,
                    "issue": number,
                    "done": False,
                }
            )
    return out


def visible_entries(entries):
    """Limit only unfiled work in human output. Filing still sees every entry."""
    seen = 0
    for entry in entries:
        if entry["kind"] in WORK_KINDS and not entry["issue"]:
            seen += 1
            if seen > 20:
                continue
        yield entry
    if seen > 20:
        say(f"{seen - 20} more without an issue. See loop.py status --json.")


def say_unfiled(loop, lines):
    form = LEFT_OUT_LINE if loop.kind == "plan" else FOLLOWUP_LINE
    for line in lines[:20]:
        say(form.format(line=clean(line)))
    if len(lines) > 20:
        say(f"{len(lines) - 20} more without an issue. See loop.py status --json.")


def hold_unfiled(loop, lines):
    """A build loop stops here, before its round is counted; a plan loop's
    round names the lines once it is saved."""
    if loop.kind == "build":
        raise unfiled_hold(loop, lines)


def unfiled_hold(loop, lines):
    """The Exit of a round that cannot end the loop done: a line of plan.md or a
    followup: row of changes.md has no issue."""
    say_unfiled(loop, lines)
    unit, file = ("row", "changes.md") if loop.kind == "build" else ("line", "plan.md")
    return Exit(
        2,
        UNFILED_HOLD.format(
            n=count(len(lines), unit),
            unit=unit,
            rel=loop.rel,
            file=file,
            verb=verb(len(lines)),
        ),
    )


def hold_plan(loop, rnd):
    """Keep a plan that every judge passed open while its left-out work has no
    issue; `round` ends it done once the numbers are added (held_check)."""
    st = loop.st
    st["held"] = {"round": rnd["n"], "budget": st["budget"]}
    st["outcome"], st["final"] = "open", False
    st["budget"] = max(st["budget"], rnd["n"] + 1)


def held_check(loop, briefing):
    """A held plan whose plan.md differs from the judged copy only by (#N)
    marks needs no new wave. brief refuses; round ends it done once every
    line has its number. A plan changed beyond the marks is judged again."""
    st = loop.st
    hold = st["held"]
    if plan_source(loop)[0] != "plan.md":
        if briefing:
            del st["held"]
            return
        raise Exit(
            2,
            f"Refused: {loop.rel}/plan.md changed beyond issue numbers since round "
            f"{hold['round']}, so it is judged again. Next: loop.py brief.",
        )
    lines = unfiled_work(loop)
    if lines and briefing:
        say_unfiled(loop, lines)
        raise Exit(
            2,
            f"Refused: the plan passed round {hold['round']} and waits only for "
            f"issue numbers ({count(len(lines), 'line')} without one). Next: open "
            "an issue for each (gh issue create or GitHub Issues) and add (#N) "
            "to its line in "
            f"{loop.rel}/plan.md, changing nothing else; then loop.py round.",
        )
    if briefing:
        raise Exit(
            2,
            f"Refused: only issue numbers changed since round {hold['round']}, so "
            "no new wave is needed. Next: loop.py round.",
        )
    if lines:
        raise unfiled_hold(loop, lines)
    st["outcome"], st["budget"] = "done", hold["budget"]
    del st["held"]
    loop.save()


def unbuilt_plans(ctx):
    """{name: state} of the plan loops that ended done, at their budget or
    accepted, that no build loop (other than an abandoned one) names as its
    plan loop."""
    plans, built = {}, set()
    for lp in scan(ctx, load=False):
        st = loop_state.lenient(lp)
        if st is None:
            continue
        if lp.kind == "plan" and st["outcome"] in ("done", "budget", "accepted"):
            plans[lp.name] = st
        elif lp.kind == "build" and st["outcome"] != "abandoned":
            built.add(st["plan_loop"])
    return {name: st for name, st in plans.items() if name not in built}


def say_unbuilt_plans(ctx, plans=None):
    """Name each unbuilt plan (unbuilt_plans, read again when not given) and
    its way on; the names, for status --json."""
    plans = unbuilt_plans(ctx) if plans is None else plans
    for name, st in plans.items():
        step = plan_handover({**st, "name": name, "rounds": [None] * st["rounds"]})
        if not st.get("finished"):
            step = f"loop.py finish --kind plan --name {name}, then {step}"
        say(NOT_BUILT.format(name=name, step=step))
    return list(plans)


# Follow-ups ---------------------------------------------------------------------


def owner_keys(loop):
    """The items whose last row in changes.md is an owner: row."""
    last = {}
    for rnd, role, item_id, kind in change_rows(loop):
        key = f"{role}:{item_id}"
        if rnd >= last.get(key, (0, ""))[0]:
            last[key] = (rnd, kind)
    items = loop.st["items"]
    return {key for key, (_, kind) in last.items() if kind == "owner" and key in items}


def follow_ups(loop):
    """Every follow-up of the loop, in the order items, later items, questions;
    each {what, kind, issue, done} and where it is kept."""
    st = loop.st
    owners = owner_keys(loop)
    out = []
    for key, item in st["items"].items():
        role, _, item_id = key.partition(":")
        tag = f"[{role} {item_id}]"
        settled = item["settled"]
        is_open = effective_open(item)
        if key in owners:
            what = f"owner row {tag}"
        elif is_open:
            what = f"open item {tag}"
        elif settled:
            what = f"settled item {tag}"
        else:
            continue
        done = bool(settled and settled.get("done")) and not is_open
        out.append(
            {
                "what": what,
                "kind": "item",
                "key": key,
                "owner": key in owners,
                "issue": item.get("issue", 0),
                "done": done,
            }
        )
    for i, entry in enumerate(st.get("later") or []):
        out.append(
            {
                "what": f"later item [{entry['role']} {entry['id']}]",
                "kind": "later",
                "index": i,
                "issue": entry.get("issue", 0),
                "done": bool(entry.get("done")),
            }
        )
    questions = loop.text(QUESTIONS)
    lines = questions.split("\n")
    for entry in question_entries(questions):
        out.extend(question_follow_ups(entry, lines))
    out.extend(work_follow_ups(loop))
    # The build copies questions.md, but plan items stay in the plan folder.
    plan = st["plan_loop"]
    present = {e["issue"] for e in out}
    owners = owner_issues(out)
    inherited_owners = set(plan.get("owners", []))
    for number in plan.get("issues", []):
        owner = number in inherited_owners
        if number not in present or (owner and number not in owners):
            out.append(
                {
                    "what": f"plan loop {st['plan_loop']['name']}",
                    "kind": "plan",
                    "owner": owner,
                    "issue": number,
                    "done": False,
                }
            )
    return out


def question_follow_ups(entry, lines):
    """One follow-up per Later: line (or one for the question), and one more for
    each Issue: line past those, so every number is listed."""
    n, laters, issues = entry["n"], entry["laters"], entry["issues"]
    out = []
    for slot in range(max(1, len(laters), len(issues))):
        source = laters[slot] if slot < len(laters) else entry["line"]
        if len(laters) > 1 and slot < len(laters):
            what = f"decision for later {slot + 1} of question {n}"
            where = source
        else:
            what = f"decision for later: question {n}" if laters else f"question {n}"
            where = entry["line"]
        out.append(
            {
                "what": f"{what} ({QUESTIONS} line {where})",
                "kind": "question",
                "entry": entry,
                "text": lines[source - 1],
                "slot": slot,
                "issue": issues[slot] if slot < len(issues) else 0,
                "done": entry["answered"] and not laters,
            }
        )
    return out


def missing(entries):
    """The follow-ups with no issue number and no done."""
    return [e for e in entries if not e["issue"] and not e["done"]]


def needs_owner(entry):
    """A later decision is already approved. An open question needs the owner."""
    return not entry["done"] and (
        entry.get("owner")
        or (entry["kind"] == "question" and not entry["entry"]["laters"])
    )


def brief_check(loop):
    """Refuse a brief while an owner row or a question waits for the user."""
    entries = follow_ups(loop)
    waiting = [e for e in missing(entries) if needs_owner(e)]
    check_owners(loop, entries)
    if not waiting:
        return
    for entry in waiting:
        say(f"waits for the user: {entry['what']}")
    k = len(waiting)
    raise Exit(
        3,
        f"STOP: {count(k, 'decision')} {'waits' if k == 1 else 'wait'} for the "
        "user. Next: ask the user with the question tool, in one batch; record "
        "each answer: for an owner row loop.py settle <role> <id> --note <why> "
        "with --done or --issue N, or a fixed: row in changes.md once it is "
        "built; for a question an A: line under it, or Issue: #N once it is "
        "an issue; then loop.py brief.",
    )


def gaps_exit(loop, gaps, command):
    for entry in visible_entries(gaps):
        say(f"No issue yet: {entry['what']}")
    return Exit(
        3,
        f"STOP: {count(len(gaps), 'follow-up')} without an issue. Next: loop.py "
        "leftovers --file opens an issue for each (loop.py settle <role> <id> "
        "--issue N --note <why> records one filed by hand; Issue: #N under a "
        "question in questions.md), then the same command.",
    )


def settle_choice(args):
    """(done, issue) from --done and --issue; refused unless exactly one."""
    if bool(args.done) == (args.issue is not None):
        raise Exit(
            2,
            "Refused: settle needs --done (the work is done) or --issue N (the "
            "issue that holds it), one of them. Next: the same command with one.",
        )
    if args.done:
        return True, 0
    hit = ISSUE_ARG.fullmatch(args.issue.strip())
    if not hit or not int(hit.group(1)):
        raise Exit(
            2,
            "Refused: --issue takes an issue number, as 12 or #12. Next: the same "
            "command with the number.",
        )
    return False, int(hit.group(1))


def settle_follow_up(loop, role, item_id, note, done, issue):
    """Record done or an issue on a follow-up that is not an open item: an
    owner row, a settled item or a later item; an issue recorded before is
    replaced. False when there is none."""
    st = loop.st
    key = f"{role}:{item_id}"
    for entry in follow_ups(loop):
        if entry["kind"] == "item" and entry["key"] == key:
            item = st["items"][key]
            if not item["settled"]:
                item["settled"] = {
                    "round": len(st["rounds"]),
                    "user_ok": False,
                    "raised_again": 0,
                }
            item["settled"].update(note=note, done=done)
            item.pop("issue", None)
            if issue:
                item["issue"] = issue
            return True
        if entry["kind"] == "later":
            later = st["later"][entry["index"]]
            if (later["role"], later["id"]) == (role, item_id):
                later["done"] = done
                later["decided"] = True
                later.pop("issue", None)
                if issue:
                    later["issue"] = issue
                return True
    return False


# gh -----------------------------------------------------------------------------


def loop_issue(st):
    """Use a plan's explicit issue before falling back to a typed branch."""
    if st["kind"] == "plan":
        hit = PLAN_ISSUE.fullmatch(st["name"])
        if hit and int(hit.group(1)):
            return int(hit.group(1))
    for text in (st["name"], st.get("branch") or ""):
        hit = LOOP_ISSUE.match(text)
        if hit and int(hit.group(1)):
            return int(hit.group(1))
    return 0


def issue_numbers(entries):
    return list(dict.fromkeys(e["issue"] for e in entries if e["issue"]))


def owner_issues(entries):
    return {e["issue"] for e in entries if e["issue"] and needs_owner(e)}


def issue_snapshot(entries):
    return {"issues": issue_numbers(entries), "owners": sorted(owner_issues(entries))}


def report_key(st):
    return "abandoned_report" if st["outcome"] == "abandoned" else "finished"


def finish_current(loop, entries=None):
    """questions.md and changes.md can change outside the helper."""
    finished = loop.st.get(report_key(loop.st))
    if not finished or loop.st["outcome"] in UNFINISHED:
        return False
    if entries is None:
        entries = follow_ups(loop)
    return (
        not missing(entries)
        and issue_numbers(entries) == finished["issues"]
        and sorted(owner_issues(entries)) == finished.get("owners", [])
    )


def owner_login(ctx):
    """Use the remote's owner. For a path remote, ask gh for the repo owner."""
    repo = remote_repo(ctx)
    if repo:
        return repo.split("/", 1)[0], ""
    if repo is None:
        return "", "cannot read OWNER/REPO from the remote URL"
    owner, why = gh_json(ctx, ["api", "repos/{owner}/{repo}", "--jq", ".owner"])
    login = owner.get("login") if isinstance(owner, dict) else None
    if not isinstance(login, str) or not login:
        return "", why or "gh gave no owner login"
    return login, ""


def issue_problems(loop, entries):
    """Check each number once, including assignment for unanswered questions."""
    ctx = loop.ctx
    owners = owner_issues(entries)
    numbers = issue_numbers(entries)
    if not numbers:
        return [], []
    github = ctx.has_remote and on_github(ctx)
    work = {e["issue"] for e in entries if e["kind"] in WORK_KINDS}
    login, error = "", ""
    if owners and github:
        login, error = owner_login(ctx)
    unknown, unassigned = [], []
    for number in numbers:
        owner = number in owners
        if not github:
            if number in work:
                unknown.append(f"issue #{number}: {GH_CANNOT} without a GitHub remote")
            if owner:
                unassigned.append(
                    f"issue #{number}: cannot check assignment off GitHub"
                )
            continue
        fields = "number,assignees" if owner else "number"
        data, why = gh_json(ctx, ["issue", "view", str(number), "--json", fields])
        if why and "could not resolve to an issue" in why.lower():
            unknown.append(f"issue #{number}: not found ({why})")
        elif why or (owner and error):
            unknown.append(f"issue #{number}: {GH_CANNOT} ({why or error})")
        elif (
            not isinstance(data, dict)
            or type(data.get("number")) is not int
            or data["number"] != number
        ):
            unknown.append(f"issue #{number}: {GH_CANNOT} (unexpected issue number)")
        elif owner:
            users = data.get("assignees") if isinstance(data, dict) else None
            if not isinstance(users, list) or not any(
                isinstance(u, dict)
                and str(u.get("login")).casefold() == login.casefold()
                for u in users
            ):
                unassigned.append(
                    f"issue #{number}: not assigned to the owner (@{login})"
                )
    return unknown, unassigned


def check_owners(loop, entries):
    owners = [e for e in entries if needs_owner(e)]
    unknown, unassigned = issue_problems(loop, owners)
    if unknown or unassigned:
        whats = {}
        for entry in owners:
            whats.setdefault(entry["issue"], entry["what"])
        for line in unknown + unassigned:
            number = int(ISSUE_REF.search(line)[1])
            say(f"{whats[number]}: {line}" if number in whats else line)
        raise Exit(
            3,
            "STOP: an owner question has no verified assignment. Next: ask with "
            "the question tool and record the answer, or assign each issue to "
            "the repository owner and retry with gh signed in.",
        )


# Filing -------------------------------------------------------------------------


def hide_places(text, places):
    return hide_local(text, places)


def issue_body(loop, entry, parent, places):
    st = loop.st
    lines = [f"Follow-up of #{parent}." if parent else "Follow-up of a judge loop.", ""]
    if entry["kind"] == "item":
        item = st["items"][entry["key"]]
        role = entry["key"].partition(":")[0]
        lines += [ITEM_HEAD.format(role=role, n=item["first"]), ""]
        lines += body_lines(item, places)
        if entry.get("owner"):
            lines += ["", "The fixer left this item to the owner (an owner: row)."]
        if item["settled"]:
            note = hide_places(clean(item["settled"]["note"], MAX_FIELD), places)
            lines += ["", "Settled with this note:", "", f"    {note}"]
    elif entry["kind"] == "later":
        later = st["later"][entry["index"]]
        lines += [ITEM_HEAD.format(role=later["role"], n=later["round"]), ""]
        lines += body_lines(later, places)
    elif entry["kind"] in WORK_KINDS:
        where = "the plan leaves out" if entry["kind"] == "left-out" else "was found"
        lines += [f"Work {where}, as written in the loop:", ""]
        lines += [f"    {hide_places(clean(entry['text'], MAX_FIELD), places)}"]
    else:
        text = loop.text(QUESTIONS).split("\n")
        part = text[entry["entry"]["line"] - 1 : entry["entry"]["end"]]
        lines += ["A question for the owner from the judge loop:", ""]
        lines += [f"    {hide_places(clean(line, MAX_FIELD), places)}" for line in part]
    return "\n".join(lines) + "\n"


def issue_summary(loop, entry, places):
    """Include the problem next to the tag in the title without local paths."""
    kind = entry["kind"]
    if kind == "item":
        text = loop.st["items"][entry["key"]]["problem"]
    elif kind == "later":
        text = loop.st["later"][entry["index"]]["problem"]
    elif kind == "question":
        text = entry["text"]
    else:
        return entry["what"]  # Work rows already include their first line.
    return f"{entry['what']}: {clean(hide_local(text, places), 80)}"


def body_name(entry):
    if entry["kind"] == "item":
        return entry["key"].replace(":", "-")
    if entry["kind"] == "later":
        return "later-" + entry["what"].split("[", 1)[1].rstrip("]").replace(" ", "-")
    if entry["kind"] in WORK_KINDS:
        return f"{entry['kind']}-{entry['line'] + 1}"
    slot = f"-{entry['slot'] + 1}" if entry["slot"] else ""
    return f"question-{entry['entry']['n']}{slot}"


def filing_key(entry):
    """Track a question or work row by its text even when earlier lines move."""
    if "text" in entry:
        return entry["kind"] + "-" + sha256(entry["text"].encode())
    return body_name(entry)


def record_issue(loop, entry, number):
    st = loop.st
    if entry["kind"] == "item":
        st["items"][entry["key"]]["issue"] = number
    elif entry["kind"] == "later":
        st["later"][entry["index"]]["issue"] = number
    elif entry["kind"] in WORK_KINDS:
        add_work_mark(loop, entry, number)
    else:
        add_issue_line(loop, entry["entry"]["n"], number)


def add_work_mark(loop, entry, number):
    """Append (#N) to the left-out line of plan.md or the followup: row of
    changes.md the entry was read from."""
    lines = loop.text(entry["file"]).split("\n")
    i = entry["line"]
    line = lines[i].removesuffix("\r")
    lines[i] = f"{line} (#{number})" + lines[i][len(line) :]
    loop.write(entry["file"], "\n".join(lines))


def file_follow_ups(loop, todo, one=False):
    """Open an issue for every follow-up without one and record its number;
    stop with the list of those left when gh fails. The number of issues
    opened."""
    ctx, st = loop.ctx, loop.st
    if not todo:
        return 0
    uncertain = set(st.get("unconfirmed", []))
    if any(filing_key(e) in uncertain for e in todo):
        raise filing_failed(
            todo, "a previous issue creation was not confirmed", created=True
        )
    # Before any issue is opened: its number could not be recorded.
    judged = {e["file"] for e in todo if e["kind"] == "left-out"} - {"plan.md"}
    if judged:
        name = judged.pop()
        raise Exit(
            3,
            f"STOP: {loop.rel}/plan.md changed since the judged copy {name}, so no "
            f"issue is opened. Next: put plan.md back to {name} (only (#N) marks "
            "may differ), then the same command.",
        )
    if report_key(st) in st:
        save_with_report(loop)
    parent = loop_issue(st)
    if not parent:
        raise filing_failed(todo, "no parent issue in the loop name or branch")
    if not ctx.has_remote or not on_github(ctx):
        raise filing_failed(todo, "no GitHub remote")
    data, why = gh_json(ctx, ["issue", "view", str(parent), "--json", "labels"])
    if why:
        raise filing_failed(todo, why)
    names = []
    labels = data.get("labels") if isinstance(data, dict) else None
    for label in labels if isinstance(labels, list) else []:
        name = label.get("name") if isinstance(label, dict) else None
        if isinstance(name, str) and name.strip() and LABEL.fullmatch(name):
            names.append(name)
    if not names:
        raise filing_failed(todo, f"parent issue #{parent} has no usable labels")
    places = local_places(ctx)
    owner = ""
    if any(e["kind"] == "question" or e.get("owner") for e in todo):
        owner, why = owner_login(ctx)
        if why:
            raise filing_failed(todo, why)
    if one:
        lines = [f"Follow-ups of #{parent}, one box each:", ""]
        for e in todo:
            lines.append(f"- [ ] {hide_places(clean(e['what'], MAX_FIELD), places)}")
        rel = "leftovers/checklist.md"
        loop.write(rel, "\n".join(lines) + "\n")
        title = f"Follow-ups of #{parent}: {count(len(todo), 'item')}"
        number = create_issue(loop, todo, title, rel, names, owner, one=True)
        for entry in todo:
            if entry["kind"] == "question":
                entry = fresh_question(loop, entry)
            record_issue(loop, entry, number)
            say(f"Filed: #{number} {entry['what']}")
        write_followups(loop)
        loop.save()
        return 1
    filed = 0
    for i, entry in enumerate(todo):
        if entry["kind"] == "question":
            entry = todo[i] = fresh_question(loop, entry)
        rel = f"leftovers/{body_name(entry)}.md"
        loop.write(rel, issue_body(loop, entry, parent, places))
        title = f"Follow-up of #{parent}: {issue_summary(loop, entry, places)}"
        assign = entry["kind"] == "question" or entry.get("owner")
        number = create_issue(
            loop, todo[i:], title, rel, names, owner if assign else ""
        )
        record_issue(loop, entry, number)
        write_followups(loop)
        loop.save()
        filed += 1
        say(f"Filed: #{number} {entry['what']}")
    return filed


def create_issue(loop, todo, title, rel, names, owner, one=False):
    """gh issue create; the new number, or Exit with the list of todo."""
    args = [
        "issue",
        "create",
        "--title",
        title,
        "--body-file",
        str(loop.path(rel)),
        *(f"--label={name}" for name in dict.fromkeys(names)),
    ]
    if owner:
        args.append(f"--assignee={owner}")
    # Save the affected entries before the external write. A timeout, missing
    # URL or failed local save must not cause another create on the next run.
    loop.st["unconfirmed"] = [filing_key(e) for e in (todo if one else todo[:1])]
    loop.save()
    out, why = run_gh(loop.ctx, args, timeout=GH_CREATE_TIMEOUT)
    hit = ISSUE_URL.fullmatch(out.strip()) if out else None
    if not hit:
        raise filing_failed(todo, why or "gh gave no issue URL", created=True)
    del loop.st["unconfirmed"]
    return int(hit.group(1))


def fresh_question(loop, entry):
    """The entry of the same question read again: each Issue: line filed
    before it moves the lines below."""
    key = (entry["entry"]["n"], entry["slot"])
    for current in follow_ups(loop):
        if current["kind"] == "question" and (
            (current["entry"]["n"], current["slot"]) == key
        ):
            return current
    return entry


def filing_failed(todo, why, created=False):
    for entry in visible_entries(todo):
        say(f"No issue yet: {entry['what']}")
    if created:
        return Exit(
            3,
            f"STOP: gh may have opened an issue ({why}). Next: check the repository "
            "for it before filing by hand. Record its number with loop.py settle "
            "<role> <id> --issue N --note <why>, Issue: #N under the question, "
            "or (#N) on the work row before retrying.",
        )
    return Exit(
        3,
        f"STOP: {count(len(todo), 'follow-up')} could not be filed ({why}). Next: "
        "fix gh (gh auth status), then the same command or file each "
        "by hand and record it with loop.py settle <role> <id> --issue N --note "
        "<why>, or Issue: #N under the question in questions.md.",
    )


# finish -------------------------------------------------------------------------


def report_allowed(path, fields):
    """Write/Edit hook. Read live follow-ups without running git or gh."""
    ctx = SimpleNamespace(root=path.parents[4])
    loop = Loop(ctx, path.parent.name, path.parents[1].name)
    loop.st = json.loads(loop.read("state.json", MAX_STATE))
    if loop.st["kind"] != loop.kind or loop.st["name"] != loop.name:
        return False
    entries = follow_ups(loop)
    if not finish_current(loop, entries):
        return False
    if "old_string" in fields:
        text = loop.text(path.name)
        old = fields["old_string"]
        if not old or old not in text:
            return False
        times = -1 if fields.get("replace_all") else 1
        text = text.replace(old, fields["new_string"], times)
    else:
        text = fields.get("content", "")
    return len(text.encode("utf-8")) <= MAX_TEXT_FILE and not missing_refs(
        text, issue_numbers(entries)
    )


REPORT_BEGIN = "<!-- judge-loop report -->"
REPORT_END = "<!-- end judge-loop report -->"
REPORT_MARKER = re.compile(rf"^({REPORT_BEGIN}|{REPORT_END})\r?$", re.MULTILINE)


def report_section(loop, entries):
    st = loop.st
    lines = [
        REPORT_BEGIN,
        f"## {loop.kind.title()} loop {loop.name}",
        "",
        f"Outcome: {outcome_name(st)} after {count(len(st['rounds']), 'round')}.",
    ]
    if st["rounds"]:
        lines.append(averages_line(st))
    settled = settled_text(st).strip().replace("<!--", "&lt;!--")
    lines.extend(["", settled, "", "### Follow-up issues", ""])
    if st.get("later"):
        lines.extend([f"See `{loop.rel}/{FOLLOWUPS}` for the later items.", ""])
    refs = [f"- #{e['issue']} {e['what']}" for e in entries if e["issue"]]
    lines.extend(refs or ["None."])
    lines.append(REPORT_END)
    return "\n".join(lines) + "\n"


def write_report(loop, entries):
    """Replace the generated block, or remove it when revoking a result."""
    text = loop.text(STOP_REPORT)
    section = report_section(loop, entries) if entries is not None else ""
    start = None
    for marker in REPORT_MARKER.finditer(text):
        if marker[1] == REPORT_BEGIN:
            start = marker.start()
        elif start is not None:
            text = text[:start] + section + text[marker.end() :].removeprefix("\n")
            break
    else:
        if not section:
            return
        if text:
            text += "\n" if text.endswith("\n") else "\n\n"
        text += section
    data = text.encode("utf-8")
    if len(data) > MAX_TEXT_FILE:
        raise Exit(
            2,
            f"Refused: {STOP_REPORT} would exceed {MAX_TEXT_FILE:,} bytes. "
            "Next: move some notes to another file, then the same command.",
        )
    if data:
        loop.write(STOP_REPORT, data)
    else:
        loop.remove(STOP_REPORT)


def save_with_report(loop, entries=None, *, after=None, settling=False):
    """Verify and save a report, or revoke the old one with the state change."""
    st = loop.st
    key = report_key(st)
    previous = st.pop(key, None)
    if entries is not None:
        if st["outcome"] == "abandoned":
            check_abandon(loop, entries)
        else:
            check_finish(loop, entries)
        st[key] = issue_snapshot(entries)
        if key == "finished":
            st[key]["commit"] = loop.ctx.head() or ""
    loop.check_size(after)
    try:
        if settling:
            write_settled(loop)
            write_followups(loop)
        if entries is not None or previous:
            write_report(loop, entries)
        loop.save(after)
    except BaseException:
        loop.put_back()
        raise


def check_abandon(loop, entries):
    branches = branch_problems(loop, issue_numbers(entries))
    for line in branches:
        say(line)
    gaps = missing(entries)
    if gaps:
        raise gaps_exit(loop, gaps, "abandon")
    check_owners(loop, entries)
    work = [e for e in entries if e["kind"] in WORK_KINDS]
    unknown, _ = issue_problems(loop, work)
    if unknown:
        for line in unknown:
            say(line)
        raise Exit(
            3,
            "STOP: cannot verify left-out work. Next: check the numbers and gh, "
            "then retry.",
        )
    if branches:
        fix_gh = any("cannot check its pull request" in line for line in branches)
        raise Exit(
            3,
            f"STOP: the loop cannot end with {count(len(branches), 'problem')}. "
            "Next: push each branch, open its pull request or reopen it, and list "
            "the missing issue numbers in its body"
            f"{'; fix gh (gh auth status)' if fix_gh else ''}; then the same command.",
        )


def check_finish(loop, entries):
    unfiled = unfiled_work(loop)
    if unfiled:
        say_unfiled(loop, unfiled)
        k, plan = len(unfiled), loop.kind == "plan"
        raise Exit(
            3,
            UNFILED_FINISH.format(
                n=count(k, "left-out line" if plan else "follow-up row"),
                unit="line" if plan else "row",
                verb=verb(k),
                rel=loop.rel,
                file="plan.md" if plan else "changes.md",
                rest=", changing nothing else" if plan else "",
            ),
        )
    gaps = missing(entries)
    issues = issue_numbers(entries)
    branches = branch_problems(loop, issues)
    numbers, unassigned = issue_problems(loop, entries)
    unchecked = [line for line in numbers if GH_CANNOT in line]
    wrong = [line for line in numbers if GH_CANNOT not in line]
    problems = branches + numbers + unassigned
    for entry in visible_entries(gaps):
        say(f"No issue yet: {entry['what']}")
    for line in problems:
        say(line)
    if gaps or problems:
        parts, steps = [], []
        if gaps:
            parts.append(f"{count(len(gaps), 'follow-up')} without an issue")
            steps.append(
                "loop.py leftovers --file (loop.py settle <role> <id> --issue N "
                "--note <why> records one filed by hand)"
            )
        if problems:
            parts.append(count(len(problems), "problem"))
        if branches:
            steps.append(
                "push each branch, open its pull request or reopen it, and list "
                "the missing issue numbers in its body"
            )
        if unassigned:
            steps.append("assign each owner question to the repository owner")
        if wrong:
            steps.append(
                "correct each issue number named above (loop.py settle <role> <id> "
                "--issue N --note <why>, or the Issue: line of a question)"
            )
        if unchecked:
            steps.append("fix gh (gh auth status)")
        raise Exit(
            3,
            f"STOP: the loop cannot end with {' and '.join(parts)}. Next: "
            f"{'; '.join(steps)}; then loop.py finish.",
        )


def cmd_finish(args):
    ctx = Ctx()
    loop = pick(ctx, args, "finish")
    st = loop.st
    if st["outcome"] in UNFINISHED:
        raise Exit(
            2,
            f"Refused: this loop is not finished ({outcome_text(st)}). "
            "Next: loop.py status.",
        )
    check_branch(loop)
    abandoned = st["outcome"] == "abandoned"
    # Invalidate the cached check first, even if the report itself is unreadable.
    previous = st.pop(report_key(st), None)
    if previous:
        loop.save()
    if not abandoned:
        say_owner_waits(st)
    try:
        entries = follow_ups(loop)
        save_with_report(loop, entries)
    except Exception:
        if previous:
            write_report(loop, None)
        raise
    if abandoned:
        raise Exit(0, ABANDONED)
    issues = st["finished"]["issues"]
    for entry in entries:
        if entry["issue"]:
            say(f"Follow-up: #{entry['issue']} {entry['what']}")
    waits = owner_waits(st) if st["outcome"] in ("done", "budget") else []
    held = owner = ""
    if waits:
        # Added to the snapshot save_with_report verified, not in place of it.
        st["finished"]["waits"] = [key for key, _ in waits]
        loop.save()
        verb = "waits" if len(waits) == 1 else "wait"
        held = (
            f" The pull request stays open: {count(len(waits), 'item')} named "
            f"above {verb} for the owner, as the project's Owner decides: line asks."
        )
        owner = OWNER_AFTER
    if st.get("later"):
        say(f"Later items: {loop.rel}/{FOLLOWUPS}")
    say(f"Closing report: {loop.rel}/{STOP_REPORT}")
    if not issues:
        raise Exit(
            0, f"Finished: no follow-up issue.{held} Next: {owner}{after_next(st)}"
        )
    raise Exit(
        0,
        f"Finished: {count(len(issues), 'follow-up issue')} listed above.{held} "
        f"Next: {owner}{after_next(st)}",
    )
