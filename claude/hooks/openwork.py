"""The open work a new session should hear about, as counts.

session-check.py calls summary() when a session starts. It looks in the
checkout the session starts in for:

- judge loops that stopped for the owner: a loop folder,
  docs/loops/<name>/<plan|build>, whose state.json says ask, blocked, stalled
  or spent;
- judge loops on hold: an open loop kept waiting for its judges or a usage
  reset (`loop.py wait` or the usage guard), counted apart, as they wait for
  no one;
- items that wait for the owner's answer, in loops not yet finished: an open
  item whose latest row in changes.md, from the last round that read for its
  role up to the last counted round (judge-loop's counting_rows), is an
  `owner:` row (judge-loop's owner_keys), and an entry in questions.md with
  no reply. Non-heading text before the first `Q:` counts as one entry.
  A real answer on an `A:` line, a `Later:` or an `Issue: #N` line settles
  the entry (judge-loop's question_entries). A question repeated in both
  files counts once;
- branches whose last ship round failed: a test record,
  docs/uat/<branch-slug>.json (the branch name with / as -), whose last round
  has result fail, for a branch that still exists here (every such record when
  git cannot list the branches, none if the listing runs out of time).
  A failed combined check in docs/uat/combined-<release-slug>.json counts
  separately, even when the release branch exists only on the remote.

The note for Claude lists up to MAX_NAMED checked loop folder names and kinds.
The user sees the name and kind when only one loop counts. No text from the
files is quoted. It reads up to MAX_LOOPS loop folders and MAX_RECORDS ship
records, newest modification time first. Each file has a size limit and the
total is bounded by MAX_TOTAL. It skips links, junctions and files that are
unreadable or not plain files. Past the deadline
summary() is given, past MAX_TOTAL, or with more loop folders or records than
it reads, it reports what it counted, saying more may wait, and sets
Budget.late; a deadline that has passed before it starts raises OutOfTime.
Stdlib only.
"""

from __future__ import annotations

import heapq
import json
import os
import re
import stat
import subprocess
import time
from collections import Counter

KINDS = ("plan", "build")
WAITING = ("ask", "blocked", "stalled", "spent")  # the loop stopped for the owner
UNFINISHED = ("open", *WAITING)  # judge-loop's UNFINISHED
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
ROW = re.compile(
    r"- r([0-9]{1,4}) \[([a-z-]+) ([A-Z][A-Za-z0-9_-]{0,19})\] "
    r"(fixed|answered|owner): (\S.*)"
)
# questions.md, as judge-loop's loop_issues.py reads it; a test holds the copies
# of NAME, ROW, UNFINISHED, MARK, Q_LINE, A_LINE, COMMENT and PENDING_ANSWER
# equal; SETTLED_LINE is checked by behaviour only (PARITY_QUESTIONS).
MARK = r"(?:[-*]\s+)?"
Q_LINE = re.compile(MARK + r"Q[0-9]{0,3}:\s*(\S.*)")
A_LINE = re.compile(MARK + r"A[0-9]{0,3}:\s*(\S.*)")
SETTLED_LINE = re.compile(
    MARK + r"(?:Later[0-9]{0,3}:\s*\S|Issue[0-9]{0,3}:\s*#[0-9]{1,9}\b).*"
)
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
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
MAX_LOOPS = 200
MAX_RECORDS = 200
MAX_STATE = 5 * 1024 * 1024  # as in judge-loop
MAX_TEXT = 200_000  # changes.md and questions.md, as in judge-loop
MAX_RECORD = 1_000_000
MAX_NAMED = 10  # loops named in the note for Claude
MAX_TOTAL = 32 * 1024 * 1024  # bytes read in all
GIT_WAIT = 1  # seconds for the list of branches
PARSE_RATE = 2_000_000  # bytes of JSON a second, slow side; json.loads cannot stop
CHECK_EVERY = 1024  # steps between clock checks in the longer loops
REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: a link or junction on Windows


class OutOfTime(Exception):
    """The deadline passed or MAX_TOTAL bytes were read."""


class Budget:
    end = float("inf")
    left = MAX_TOTAL
    interrupted = False  # time or byte budget exhausted
    late = False  # the last summary() stopped counting early


def in_time():
    if time.monotonic() > Budget.end:
        raise OutOfTime("deadline")


def checkout_root(start):
    """The nearest folder at or above start that holds .git; None without one."""
    here = os.path.abspath(start)
    while True:
        if os.path.lexists(os.path.join(here, ".git")):
            return here
        up = os.path.dirname(here)
        if up == here:
            return None
        here = up


def plain(st, test):
    """st passes test and is no link, junction or other reparse point."""
    return test(st.st_mode) and not getattr(st, "st_file_attributes", 0) & REPARSE_POINT


def read(path, limit):
    """The bytes of a plain file of at most limit bytes, else None."""
    in_time()
    try:
        if not plain(os.lstat(path), stat.S_ISREG):
            return None
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, os.O_RDONLY | flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = bytearray()
        while len(data) <= limit:
            in_time()
            chunk = os.read(fd, min(65536, limit + 1 - len(data), Budget.left + 1))
            if not chunk:
                break
            Budget.left -= len(chunk)
            if Budget.left < 0:
                raise OutOfTime("too much to read")
            data.extend(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    return bytes(data) if len(data) <= limit else None


def parse_number(text):
    """Bound conversion even on Python without an integer digit limit."""
    if len(text) > 640:  # Python's smallest configurable integer digit limit
        raise ValueError("number too long")
    return int(text) if text.lstrip("-").isdigit() else float(text)


def read_json(path, limit):
    data = read(path, limit)
    if not data:
        return None
    if time.monotonic() + len(data) / PARSE_RATE > Budget.end:
        raise OutOfTime("no time to parse")
    try:
        value = json.loads(
            data.decode("utf-8"), parse_int=parse_number, parse_float=parse_number
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def read_text(path):
    data = read(path, MAX_TEXT)
    return data.decode("utf-8", "replace") if data else ""


def real_dir(path):
    try:
        return plain(os.lstat(path), stat.S_ISDIR)
    except OSError:
        return False


def entries(folder, limit, matches, file_type):
    """Keep only the newest matching entries, with the name breaking ties."""
    if not real_dir(folder):
        return []

    def candidates():
        with os.scandir(folder) as it:
            for entry in it:
                in_time()
                if not matches(entry.name):
                    continue
                try:
                    info = os.lstat(entry.path)
                except OSError:
                    continue
                if plain(info, file_type):
                    yield info.st_mtime_ns, entry.name, entry

    try:
        found = heapq.nlargest(limit + 1, candidates())
    except OSError:
        return []
    if len(found) > limit:
        Budget.late = True
    return [entry for _, _, entry in found[:limit]]


def loop_folders(root):
    folder = os.path.join(root, "docs", "loops")
    if not real_dir(os.path.join(root, "docs")):
        return
    for entry in entries(folder, MAX_LOOPS, NAME.fullmatch, stat.S_ISDIR):
        in_time()
        for kind in KINDS:
            path = os.path.join(entry.path, kind)
            if real_dir(path):
                yield path


def is_open(item):
    """judge-loop's effective_open, read leniently."""
    if not isinstance(item, dict) or not item.get("open"):
        return False
    settled = item.get("settled")
    return not settled or (
        isinstance(settled, dict) and bool(settled.get("raised_again"))
    )


def last_seen(st):
    """judge-loop's last_seen for every role in one pass: the latest round in
    which a judge that covers the role read (not skipped; a combined judge such
    as correctness+tests covers both), 0 when that round has no number. Also
    the number of the last counted round, the upper end of the rows."""
    rounds = st.get("rounds")
    seen, steps, top = {}, 0, 0
    for rnd in rounds if isinstance(rounds, list) else []:
        steps += 1
        if steps % CHECK_EVERY == 0:
            in_time()
        if not isinstance(rnd, dict) or not isinstance(rnd.get("scores"), dict):
            continue
        modes, n = rnd.get("modes"), rnd.get("n")
        modes = modes if isinstance(modes, dict) else {}
        n = n if isinstance(n, int) else 0
        top = n
        for judge in rnd["scores"]:
            steps += 1
            if steps % CHECK_EVERY == 0:
                in_time()
            if modes.get(judge) != "skipped" and isinstance(judge, str):
                for role in judge.split("+"):
                    seen[role] = n
    return seen, top


def owner_items(folder, st):
    """The owner: text of each open item whose latest counted row is an owner:
    row, keyed by role and id; a later round wins, then a later line."""
    items = st.get("items")
    if not isinstance(items, dict):
        return {}
    (seen, top), latest = last_seen(st), {}
    lines = read_text(os.path.join(folder, "changes.md")).splitlines()
    for i, line in enumerate(lines):
        if i % CHECK_EVERY == 0:
            in_time()
        m = ROW.match(line)
        if not m:
            continue
        rnd, last = int(m.group(1)), seen.get(m.group(2), 0)
        key = f"{m.group(2)}:{m.group(3)}"
        if last and last <= rnd <= top and rnd >= latest.get(key, (0,))[0]:
            latest[key] = (rnd, m.group(4), m.group(5).rstrip())
    return {
        key: text
        for key, (_, kind, text) in latest.items()
        if kind == "owner" and is_open(items.get(key))
    }


def waiting_items(folder, st):
    """Count each owner item and any extra unanswered questions in this loop."""
    owners = owner_items(folder, st)
    unmatched = Counter(owners.values())
    open_questions = []  # [question text, settled, answered]
    lines = read_text(os.path.join(folder, "questions.md")).split("\n")
    for i, raw in enumerate(lines):
        if i % CHECK_EVERY == 0:
            in_time()
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if q := Q_LINE.fullmatch(line):
            open_questions.append([q[1].strip(), False, False])
            continue
        if not open_questions:
            open_questions.append([line, False, False])
        if SETTLED_LINE.fullmatch(line):
            open_questions[-1][1] = True  # a Later: or Issue: line settles it
        elif a := A_LINE.fullmatch(line):
            value = " ".join(COMMENT.sub("", a[1]).split())
            replied = value and not PENDING_ANSWER.fullmatch(value.rstrip(".…"))
            open_questions[-1][2] = bool(replied)  # the last A: line counts
    found = len(owners)
    for question, settled, answered in open_questions:
        if settled or answered:
            continue
        # Only pair a question with one owner row of the same wording.
        if unmatched[question]:
            unmatched[question] -= 1
        else:
            found += 1
    return found


def loops(root, tally, named):
    """Add to tally the loops that wait for the owner (waiting), the loops on
    hold (held) and the items that wait for an answer (answers); add each loop
    counted to named as (kind, name), both checked folder names."""
    for folder in loop_folders(root):
        st = read_json(os.path.join(folder, "state.json"), MAX_STATE)
        outcome = st.get("outcome") if st else None
        if outcome not in UNFINISHED:
            continue
        before = sum(tally.values())
        if outcome in WAITING:
            tally["waiting"] += 1
        elif isinstance(st.get("waiting"), dict) and st["waiting"]:
            tally["held"] += 1
        try:
            tally["answers"] += waiting_items(folder, st)
        finally:
            if sum(tally.values()) > before:
                name = os.path.basename(os.path.dirname(folder))
                named.append((os.path.basename(folder), name))


def spellings(path):
    """path as written and with its links resolved."""
    return {os.path.normcase(f(path)) for f in (os.path.abspath, os.path.realpath)}


def git_program(root):
    """git from PATH, never from a folder inside the checkout or a relative one,
    however either is spelled (a link to the checkout is inside it too)."""
    names = ("git.exe", "git") if os.name == "nt" else ("git",)
    tops = spellings(root)

    def inside(path):
        return any(
            where == top or where.startswith(top.rstrip(os.sep) + os.sep)
            for where in spellings(path)
            for top in tops
        )

    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or not os.path.isabs(folder) or inside(folder):
            continue
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isfile(path) and os.access(path, os.X_OK) and not inside(path):
                return path
    return None


def branches(root):
    """The local branch names; None when git cannot list them."""
    git = git_program(root)
    wait = min(GIT_WAIT, Budget.end - time.monotonic())
    if wait <= 0:
        raise OutOfTime("no time to list branches")
    if git is None:
        return None
    env = dict(os.environ, NoDefaultCurrentDirectoryInExePath="1")
    env["GIT_TERMINAL_PROMPT"] = "0"
    # No command the checkout's git config names may run, whatever the arguments.
    pinned = ["-c", "core.fsmonitor=false", "-c", "core.pager=cat"]
    listing = ["for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/"]
    try:
        p = subprocess.run(
            [git, *pinned, *listing],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=wait,
        )
    except subprocess.TimeoutExpired as exc:
        raise OutOfTime("branch listing timed out") from exc
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    return set(p.stdout.decode("utf-8", "replace").splitlines())


def failed_ships(root, tally):
    """Count failed branch rounds and failed combined release checks."""
    folder = os.path.join(root, "docs", "uat")
    if not real_dir(os.path.join(root, "docs")):
        return
    found = []
    for entry in entries(
        folder, MAX_RECORDS, lambda n: n.endswith(".json"), stat.S_ISREG
    ):
        data = read_json(entry.path, MAX_RECORD)
        if not data:
            continue
        release = data.get("release")
        combined = (
            entry.name.startswith("combined-")
            and isinstance(release, str)
            and bool(release)
        )
        # ship.py combined writes just the latest result at the top level.
        rounds = data.get("rounds", [data] if combined else None)
        if not isinstance(rounds, list) or not rounds:
            continue
        last = rounds[-1]
        if not isinstance(last, dict) or last.get("result") != "fail":
            continue
        if combined:
            tally["combined"] += 1
        elif isinstance(data.get("branch"), str):
            found.append(data["branch"])
    if found:
        here = branches(root)
        tally["failed"] = sum(1 for b in found if here is None or b in here)


def count(n, word, plural=None):
    return f"{n} {word}" if n == 1 else f"{n} {plural or word + 's'}"


def verb(n, one, more):
    return one if n == 1 else more


def summary(start, deadline=None):
    """(line for the user, note for Claude), or None when nothing is open."""
    Budget.end = float("inf") if deadline is None else deadline
    Budget.left = MAX_TOTAL
    Budget.interrupted = False
    Budget.late = False
    in_time()
    root = checkout_root(start)
    if root is None:
        return None
    tally, named = Counter(), []
    try:
        loops(root, tally, named)
        failed_ships(root, tally)
    except OutOfTime:
        Budget.interrupted = True
        Budget.late = True  # report what was counted rather than nothing
    waiting, held, answers, failed = (
        tally[k] for k in ("waiting", "held", "answers", "failed")
    )
    parts = []
    loop_parts = []
    if waiting:
        word = verb(waiting, "waits", "wait")
        loop_parts.append(f"{count(waiting, 'judge loop')} {word} for you")
    if held:
        word = verb(held, "is", "are")
        loop_parts.append(f"{count(held, 'judge loop')} {word} on hold")
    if answers:
        word = verb(answers, "waits", "wait")
        loop_parts.append(f"{count(answers, 'item')} {word} for your answer")
    if loop_parts:
        kind, name = named[0] if len(named) == 1 else ("<kind>", "<name>")
        where = f"loop.py status --kind {kind} --name {name}"
        if answers:
            where += f", docs/loops/{name}/{kind}/questions.md"
        parts.append(", ".join(loop_parts) + f" ({where})")
    if failed:
        branch = count(failed, "branch", "branches")
        parts.append(
            f"the last ship round failed on {branch} (docs/uat/<branch-slug>.json)"
        )
    if tally["combined"]:
        releases = count(tally["combined"], "release")
        parts.append(
            f"the last combined check failed for {releases} "
            "(docs/uat/combined-<release-slug>.json)"
        )
    if not parts:
        return None
    if Budget.late:
        parts.append("the count stopped early, so more may wait")
    found = "; ".join(parts)
    note = [
        f"The pipelinekit session-start hook found open work in this checkout: {found}."
    ]
    if loop_parts:
        shown = [f"`--kind {kind} --name {name}`" for kind, name in named[:MAX_NAMED]]
        if len(named) > MAX_NAMED:
            shown.append(f"{len(named) - MAX_NAMED} more")
        listed = f": {', '.join(shown)}" if shown else ""
        note.append(
            "`python3 ~/.claude/skills/judge-loop/loop.py status --kind <kind> "
            "--name <name>` shows one loop and its open items. The loops "
            f"counted{listed}."
        )
    if held:
        note.append(
            "A loop on hold waits for its judges or a usage reset, not for the "
            "user; work on something else until it can go on."
        )
    if failed:
        note.append(
            "docs/uat/<branch-slug>.json holds each branch's ship record, named "
            "after the branch with / and other unsafe characters as -; "
            "`python3 ~/.claude/skills/ship/ship.py status` shows only the "
            "checked-out branch, so switch to the branch first."
        )
    note.append(
        "Tell the user these counts before you start new work. Run those "
        "commands or open the loop files only when the user asks."
    )
    return f"pipelinekit: {found}.", " ".join(note)
