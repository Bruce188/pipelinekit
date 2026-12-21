"""Follow-ups: what a judge loop leaves open gets an issue number before it ends.

A follow-up is an item with an owner: row as its last row in changes.md, an open
item, a settled item, a later item, or an entry of questions.md. It is resolved
by an issue number, or, where the work is done, by settle --done (an answered
question counts as done). brief stops while an owner row or a question waits
for the user; abandon and finish stop while any follow-up has neither, and
finish also stops while a branch of the loop is not pushed or has no pull
request. See references/follow-ups.md.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import re
import shutil
import subprocess
from types import SimpleNamespace

from loop_closed import *

QUESTIONS = "questions.md"
PLAN_SETTLED = "plan-settled.md"
STOP_REPORT = "stop-report.md"
ISSUE_REF = re.compile(r"(?<![\w/#])#([1-9][0-9]{0,8})\b")
MARK = r"(?:[-*]\s+)?"
Q_LINE = re.compile(MARK + r"Q[0-9]{0,3}:\s*\S.*")
A_LINE = re.compile(MARK + r"A[0-9]{0,3}:\s*\S.*")
LATER_LINE = re.compile(MARK + r"Later[0-9]{0,3}:\s*\S.*")
ISSUE_LINE = re.compile(MARK + r"Issue[0-9]{0,3}:\s*#([0-9]{1,9})\b.*")
ISSUE_ARG = re.compile(r"#?([0-9]{1,9})")
ISSUE_URL = re.compile(r"/issues/([0-9]{1,9})\s*\Z")
LOOP_ISSUE = re.compile(r"[A-Za-z]+[/-]([0-9]{1,9})-")
# Plans use <issue>-<slug>, but a date such as 2026-12-export is not an issue.
PLAN_ISSUE = re.compile(r"(?![0-9]{4}-[0-9]{1,2}-)([0-9]{1,9})-.+")
# The host of a remote URL (scheme://[user@]host or user@host:path).
REMOTE_HOST = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]+@)?|[^@/:]+@)([^/:]+)")
GH_CREATE_TIMEOUT = 60
GH_CANNOT = "gh cannot check it"
LABEL = re.compile(r"[^\x00-\x1f,]{1,50}")
ITEM_HEAD = (
    "Raised by the {role} judge in round {n} of the judge loop; the text below "
    "is the judge's, unverified."
)


# questions.md -------------------------------------------------------------------


def question_entries(text):
    """The entries of questions.md, each {n, line, end, answered, later, issue}.

    An entry starts at a Q: line and holds the lines up to the next one: A: is
    the answer, Later: a decision to build later, Issue: #N its issue. Text
    before the first Q: line that is not a heading is one entry too; it has
    no answer unless it holds an A: line."""
    entries = []
    loose = None
    for i, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if Q_LINE.fullmatch(line):
            entries.append(new_entry(i))
            continue
        if entries:
            entry = entries[-1]
        else:
            loose = loose or new_entry(i)
            entry = loose
        entry["end"] = i
        hit = ISSUE_LINE.fullmatch(line)
        if hit:
            entry["issue"] = int(hit.group(1))
        elif LATER_LINE.fullmatch(line):
            entry["later"] = True
        elif A_LINE.fullmatch(line):
            entry["answered"] = True
    if loose:
        entries.insert(0, loose)
    for n, entry in enumerate(entries, 1):
        entry["n"] = n
    return entries


def new_entry(line):
    return {"line": line, "end": line, "answered": False, "later": False, "issue": 0}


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
    for entry in question_entries(loop.text(QUESTIONS)):
        where = f"question {entry['n']} ({QUESTIONS} line {entry['line']})"
        out.append(
            {
                "what": f"decision for later: {where}" if entry["later"] else where,
                "kind": "question",
                "entry": entry,
                "issue": entry["issue"],
                "done": entry["answered"] and not entry["later"],
            }
        )
    # The build copies questions.md, but plan items stay in the plan folder.
    present = {e["issue"] for e in out}
    for number in st["plan_loop"].get("issues", []):
        if number not in present:
            out.append(
                {
                    "what": f"plan loop {st['plan_loop']['name']}",
                    "kind": "plan",
                    "issue": number,
                    "done": False,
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
        or (entry["kind"] == "question" and not entry["entry"]["later"])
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
    for entry in gaps:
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
                    "note": note,
                    "raised_again": 0,
                }
            item["settled"]["done"] = done
            item.pop("issue", None)
            if issue:
                item["issue"] = issue
            return True
        if entry["kind"] == "later":
            later = st["later"][entry["index"]]
            if (later["role"], later["id"]) == (role, item_id):
                later["done"] = done
                later.pop("issue", None)
                if issue:
                    later["issue"] = issue
                return True
    return False


# gh -----------------------------------------------------------------------------


def run_gh(ctx, args, timeout=GH_TIMEOUT):
    """(stdout, '') of a gh command, or (None, why it failed)."""
    gh = shutil.which("gh")
    if not gh:
        return None, "gh is not installed"
    try:
        proc = subprocess.run(
            [gh, *args],
            cwd=ctx.root,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"gh gave no answer in {timeout} seconds"
    except (OSError, subprocess.SubprocessError):
        return None, "gh did not run"
    if proc.returncode:
        said = clean(proc.stderr.decode("utf-8", "replace"), 160)
        return None, f"gh failed with code {proc.returncode}" + (
            f": {said}" if said else ""
        )
    return proc.stdout.decode("utf-8", "replace"), ""


def gh_json(ctx, args):
    out, why = run_gh(ctx, args)
    if why:
        return None, why
    try:
        return json.loads(out), ""
    except ValueError:
        return None, "gh gave no JSON"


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


# Branches -----------------------------------------------------------------------


def loop_branches(st):
    """The loop's branch, then the other branches of its stack."""
    names = [st["branch"]] if st.get("branch") else []
    for entry in (st.get("stack") or {}).get("prs", []):
        if entry.get("branch") and entry["branch"] not in names:
            names.append(entry["branch"])
    return names


def missing_refs(text, numbers):
    """Whole issue references only: #120 is not a reference to #12."""
    present = {int(hit) for hit in ISSUE_REF.findall(text)}
    return [f"#{n}" for n in numbers if n not in present]


def branch_problems(loop, numbers):
    """Each branch of a build loop that has commits not pushed or no pull
    request; a gh that cannot answer counts as a problem."""
    ctx = loop.ctx
    if loop.kind != "build":
        return []
    if not ctx.has_remote:
        say("note: no remote, so no branch is checked for a push or a pull request")
        return []
    github = on_github(ctx)
    if not github:
        say("note: the remote is not on GitHub, so no pull request is checked")
    out = []
    for name in loop_branches(loop.st):
        shown = show_branch(name)
        prs, why = None, ""
        if github:
            prs, why = gh_json(
                ctx,
                [
                    "pr",
                    "list",
                    "--head",
                    name,
                    "--state",
                    "all",
                    "--json",
                    "number,state,body" if numbers else "number,state",
                ],
            )
        pulls = [p for p in prs if isinstance(p, dict)] if isinstance(prs, list) else []
        pr = next(
            (
                p
                for state in ("OPEN", "MERGED")
                for p in pulls
                if p.get("state") == state
            ),
            None,
        )
        if pr and numbers:
            body = pr.get("body")
            absent = missing_refs(body if isinstance(body, str) else "", numbers)
            if absent:
                out.append(
                    f"branch {shown}: pull request #{pr.get('number')} is missing "
                    f"follow-ups {', '.join(absent)}"
                )
        if pr and pr["state"] == "MERGED":
            continue
        local = f"refs/heads/{name}"
        upstream = f"refs/remotes/{ctx.remote}/{name}"
        has_local = ctx.git.code("rev-parse", "--verify", "-q", local) == 0
        has_up = ctx.git.code("rev-parse", "--verify", "-q", upstream) == 0
        if has_local and not has_up:
            out.append(f"branch {shown}: not pushed")
            continue
        if has_local:
            ahead = int(ctx.git.out("rev-list", "--count", f"{upstream}..{local}"))
            if ahead:
                out.append(f"branch {shown}: {count(ahead, 'commit')} not pushed")
                continue
        if not github:
            continue
        if why:
            out.append(f"branch {shown}: cannot check its pull request ({why})")
        elif not pr:
            out.append(f"branch {shown}: no pull request")
    return out


def on_github(ctx):
    """True unless the remote's URL names a host other than GitHub (a path
    or a URL gh cannot place counts as GitHub, so gh is asked)."""
    proc = ctx.git.run("remote", "get-url", ctx.remote, ok=None)
    url = os.fsdecode(proc.stdout).strip() if proc.returncode == 0 else ""
    hit = REMOTE_HOST.match(url)
    if not hit:
        return True
    host = hit.group(1).lower()
    return host in (
        "github.com",
        "ssh.github.com",
        os.environ.get("GH_HOST", "github.com").lower(),
    )


def issue_numbers(entries):
    return list(dict.fromkeys(e["issue"] for e in entries if e["issue"]))


def finish_current(loop, entries=None):
    """questions.md and changes.md can change outside the helper."""
    finished = loop.st.get("finished")
    if not finished or loop.st["outcome"] in UNFINISHED:
        return False
    if entries is None:
        entries = follow_ups(loop)
    return not missing(entries) and issue_numbers(entries) == finished["issues"]


def issue_problems(loop, entries):
    """Check each number once, including assignment for unanswered questions."""
    ctx = loop.ctx
    owners = {e["issue"] for e in entries if e["issue"] and needs_owner(e)}
    numbers = issue_numbers(entries)
    if not numbers:
        return [], []
    github = ctx.has_remote and on_github(ctx)
    login, error = "", ""
    if owners and github:
        user, error = gh_json(ctx, ["api", "user"])
        login = user.get("login") if isinstance(user, dict) else None
        if not isinstance(login, str) or not login:
            error = error or "gh gave no owner login"
    unknown, unassigned = [], []
    for number in numbers:
        owner = number in owners
        if not github:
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
        elif owner:
            users = data.get("assignees") if isinstance(data, dict) else None
            if not isinstance(users, list) or not any(
                isinstance(u, dict)
                and str(u.get("login")).casefold() == login.casefold()
                for u in users
            ):
                unassigned.append(f"issue #{number}: not assigned to the owner (@me)")
    return unknown, unassigned


def check_owners(loop, entries):
    unknown, unassigned = issue_problems(loop, [e for e in entries if needs_owner(e)])
    if unknown or unassigned:
        for line in unknown + unassigned:
            say(line)
        raise Exit(
            3,
            "STOP: an owner question has no verified assignment. Next: ask with "
            "the question tool and record the answer, or assign each issue to "
            "the owner (@me) and retry with gh signed in.",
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
    else:
        text = loop.text(QUESTIONS).split("\n")
        part = text[entry["entry"]["line"] - 1 : entry["entry"]["end"]]
        lines += ["A question for the owner from the judge loop:", ""]
        lines += [f"    {hide_places(clean(line, MAX_FIELD), places)}" for line in part]
    return "\n".join(lines) + "\n"


def body_name(entry):
    if entry["kind"] == "item":
        return entry["key"].replace(":", "-")
    if entry["kind"] == "later":
        return "later-" + entry["what"].split("[", 1)[1].rstrip("]").replace(" ", "-")
    return f"question-{entry['entry']['n']}"


def record_issue(loop, entry, number):
    st = loop.st
    if entry["kind"] == "item":
        st["items"][entry["key"]]["issue"] = number
    elif entry["kind"] == "later":
        st["later"][entry["index"]]["issue"] = number
    else:
        add_issue_line(loop, entry["entry"]["n"], number)


def file_follow_ups(loop, todo):
    """Open an issue for every follow-up without one and record its number;
    stop with the list of those left when gh fails. The number of issues
    opened."""
    ctx, st = loop.ctx, loop.st
    if not todo:
        return 0
    if st.pop("finished", None):
        loop.save()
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
    filed = 0
    for i, entry in enumerate(todo):
        if entry["kind"] == "question":
            entry = todo[i] = fresh_question(loop, entry)
        rel = f"leftovers/{body_name(entry)}.md"
        loop.write(rel, issue_body(loop, entry, parent, places))
        args = [
            "issue",
            "create",
            "--title",
            f"Follow-up of #{parent}: {entry['what']}",
            "--body-file",
            str(loop.path(rel)),
            *(f"--label={name}" for name in dict.fromkeys(names)),
        ]
        if entry["kind"] == "question" or entry.get("owner"):
            args.append("--assignee=@me")
        out, why = run_gh(ctx, args, timeout=GH_CREATE_TIMEOUT)
        hit = ISSUE_URL.search(out.strip()) if out else None
        if not hit or not int(hit.group(1)):
            raise filing_failed(
                todo[i:], why or "gh gave no issue number", created=True
            )
        number = int(hit.group(1))
        record_issue(loop, entry, number)
        loop.save()
        filed += 1
        say(f"Filed: #{number} {entry['what']}")
    return filed


def fresh_question(loop, entry):
    """The entry of the same question read again: each Issue: line filed
    before it moves the lines below."""
    n = entry["entry"]["n"]
    for current in follow_ups(loop):
        if current["kind"] == "question" and current["entry"]["n"] == n:
            return current
    return entry


def filing_failed(todo, why, created=False):
    for entry in todo:
        say(f"No issue yet: {entry['what']}")
    late = (
        " (gh may have opened the first one anyway: look for it in the issues and "
        "record it with loop.py settle or an Issue: line before you run it)"
        if created and "no answer in" in why
        else ""
    )
    return Exit(
        3,
        f"STOP: {count(len(todo), 'follow-up')} could not be filed ({why}). Next: "
        f"fix gh (gh auth status), then the same command{late}; or file each "
        "by hand and record it: loop.py settle <role> <id> --issue N --note "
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
    if loop.st["outcome"] == "abandoned":
        if missing(entries):
            return False
    elif not finish_current(loop, entries):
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
    return not missing_refs(text, issue_numbers(entries))


def write_report(loop, entries):
    """Refresh the loop's section, keeping any other notes in the report."""
    st = loop.st
    begin = "<!-- judge-loop report -->"
    end = "<!-- end judge-loop report -->"
    lines = [
        begin,
        f"## {loop.kind.title()} loop {loop.name}",
        "",
        f"Outcome: {st['outcome']} after {count(len(st['rounds']), 'round')}.",
    ]
    if st["rounds"]:
        lines.append(averages_line(st))
    lines.extend(["", settled_text(st).strip(), "", "### Follow-up issues", ""])
    refs = [f"- #{e['issue']} {e['what']}" for e in entries if e["issue"]]
    lines.extend(refs or ["None."])
    lines.append(end)
    section = "\n".join(lines)
    text = loop.text(STOP_REPORT)
    before, _, rest = text.partition(begin)
    _, found, after = rest.partition(end)
    if found:
        text = before + section + after
    else:
        text = (text.rstrip() + "\n\n" if text else "") + section + "\n"
    loop.write(STOP_REPORT, text)


def cmd_finish(args):
    ctx = Ctx()
    loop = pick(ctx, args, "finish")
    st = loop.st
    if st["outcome"] in UNFINISHED or st["outcome"] == "abandoned":
        raise Exit(
            2,
            f"Refused: this loop is not finished ({outcome_text(st)}). "
            "Next: loop.py status.",
        )
    check_branch(loop)
    # A recheck must revoke the earlier pass even if a file or gh cannot be read.
    if st.pop("finished", None):
        loop.save()
    entries = follow_ups(loop)
    gaps = missing(entries)
    issues = issue_numbers(entries)
    branches = branch_problems(loop, issues)
    numbers, unassigned = issue_problems(loop, entries)
    unchecked = [line for line in numbers if GH_CANNOT in line]
    wrong = [line for line in numbers if GH_CANNOT not in line]
    problems = branches + numbers + unassigned
    for entry in gaps:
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
                "push each branch, open its pull request and list the missing "
                "issue numbers in its body"
            )
        if unassigned:
            steps.append("assign each owner question to the owner (@me)")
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
    for entry in entries:
        if entry["issue"]:
            say(f"Follow-up: #{entry['issue']} {entry['what']}")
    st["finished"] = {"commit": ctx.head() or "", "issues": issues}
    loop.check_size()
    write_report(loop, entries)
    loop.save()
    say(f"Closing report: {loop.rel}/{STOP_REPORT}")
    if not issues:
        raise Exit(0, f"Finished: no follow-up issue. Next: {after_next(st)}")
    raise Exit(
        0,
        f"Finished: {count(len(issues), 'follow-up issue')} listed above. Next: "
        f"{after_next(st)}",
    )
