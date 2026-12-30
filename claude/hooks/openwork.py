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
  `owner:` row (judge-loop's owner_keys), and a `Q:`
  entry in questions.md with no reply: no `A:` line that is a real answer, no
  `Later:` and no `Issue: #N` line (judge-loop's question_entries). A question
  repeated in both files counts once;
- branches whose last ship round failed: a test record,
  docs/uat/<branch-slug>.json (the branch name with / as -), whose last round
  has result fail, for a branch that still exists here (every such record when
  git cannot list the branches).

What it returns holds counts and fixed text only, never text from those files.
It reads at most MAX_LOOPS loop folders and MAX_RECORDS records, each file up to
a size limit and MAX_TOTAL bytes in all; links, junctions, anything that is not
a plain file and a file it cannot read are left out. Past the deadline
summary() is given, past MAX_TOTAL, or with more loop folders or records than
it reads, it reports what it counted, saying more may wait, and sets
Budget.late; a deadline that has passed before it starts raises OutOfTime.
Stdlib only.
"""

from __future__ import annotations

import html
import itertools
import json
import os
import re
import stat
import subprocess
import time
import unicodedata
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
# of NAME, ROW, UNFINISHED, MARK, Q_LINE, A_LINE, EMPTY_ANSWER and COMMENT
# equal; SETTLED_LINE is checked by behaviour only (PARITY_QUESTIONS).
MARK = r"(?:[-*]\s+)?"
Q_LINE = re.compile(MARK + r"Q[0-9]{0,3}:\s*(\S.*)")
A_LINE = re.compile(MARK + r"A[0-9]{0,3}:\s*(\S.*)")
EMPTY_ANSWER = re.compile(MARK + r"A[0-9]{0,3}:()")
SETTLED_LINE = re.compile(
    MARK + r"(?:Later[0-9]{0,3}:\s*\S|Issue[0-9]{0,3}:\s*#[0-9]).*"
)
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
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


class SlowAnswer(OutOfTime):
    """The next answer could take longer than the remaining budget."""


class Budget:
    end = float("inf")
    left = MAX_TOTAL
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
        data = os.read(fd, min(limit, Budget.left) + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    Budget.left -= len(data)
    if Budget.left < 0:
        raise OutOfTime("too much to read")
    return data if len(data) <= limit else None


def read_json(path, limit):
    data = read(path, limit)
    if data and time.monotonic() + len(data) / PARSE_RATE > Budget.end:
        raise OutOfTime("no time to parse")
    try:
        value = json.loads(data.decode("utf-8")) if data else None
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


def entries(folder, limit):
    """Up to limit entries of a folder that is not a link; when it holds more,
    the rest go uncounted and Budget.late is set."""
    if not real_dir(folder):
        return []
    try:
        with os.scandir(folder) as it:
            found = list(itertools.islice(it, limit + 1))
    except OSError:
        return []
    if len(found) > limit:
        Budget.late = True
    return found[:limit]


def loop_folders(root):
    folder = os.path.join(root, "docs", "loops")
    if not real_dir(os.path.join(root, "docs")):
        return
    for entry in entries(folder, MAX_LOOPS):
        in_time()
        if not NAME.fullmatch(entry.name) or not real_dir(entry.path):
            continue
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


# Is an answer still open? From here to symbol_choice() a copy of judge-loop's
# loop_text.py: the words that mean "no answer yet" (PENDING_ANSWER and
# UNDECIDED), and how a reply is cleaned up before it is matched. Change it there
# first; a test holds every name below equal.
LIMIT = 300
BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")
# A status left while waiting for the question tool is not the owner's reply.
PENDING_ANSWER = re.compile(
    r"(?:pending|awaiting|waiting for)(?: (?:the )?(?:owner|user)(?: s)?)?"
    r"(?: (?:answer|response|reply|decision|input))?"
    r"|(?:answer|response|reply) pending|no (?:answer|response|reply)(?: yet)?"
    r"|unanswered"
    r"|not (?:yet )?(?:asked|answered)(?: yet)?|unasked"
    r"|(?:still )?to (?:be )?ask(?:ed)?"
    r"|(?:will )?ask (?:the )?(?:owner|user)(?: later)?",
    re.I,
)
UNDECIDED = {
    "still open",
    "none yet",
    "not yet",
    "not decided",
    "not yet decided",
    "undecided",
    "undetermined",
    "unresolved",
    "unknown",
    "pending",
    "todo",
    "tbd",
    "t.b.d.",
    "t.b.a.",
    "t.b.c.",
    "tbc",
    "to do",
    "to be announced",
    "not known",
    "not yet known",
    "unsure",
    "unclear",
    "i don't know",
    "i do not know",
    "no decision",
    "to be confirmed",
    "not sure",
    "not certain",
    "not determined",
    "not settled",
    "not chosen",
    "not confirmed",
    "to be discussed",
    "to be agreed",
    "待定",
    "tba",
    "to be decided",
    "to be determined",
    "n/a",
    "no idea",
    "don't know",
    "<choice>",
}
TAG = re.compile(r"""</?[a-zA-Z][\w:-]*(?:\s+(?:"[^"]*"|'[^']*'|[^'"><])*)?/?>""")


def clean(text: object, limit: int = LIMIT, *, marks=False) -> str:
    """One line of characters that show (the rule of clean() in check.py)."""
    out = []
    letter = False
    for ch in unicodedata.normalize("NFC", str(text)[: limit * 8]):
        kind = unicodedata.category(ch)
        if kind[0] in "CZ" or ch in BLANK:
            out.append(" ")
            letter = False
        elif marks and kind.startswith("M"):
            if (
                letter
                and ch != "\u034f"
                and "VARIATION SELECTOR" not in unicodedata.name(ch, "")
            ):
                out.append(ch)
        elif kind not in ("Mn", "Me"):
            out.append(ch)
            letter = ch.isalpha()
    return " ".join("".join(out).split())[:limit]


def is_dash(c):
    return unicodedata.category(c) == "Pd" or unicodedata.name(c, "") in {
        "MINUS SIGN",
        "HEAVY MINUS SIGN",
        "SUPERSCRIPT MINUS",
        "SUBSCRIPT MINUS",
        "MODIFIER LETTER MINUS SIGN",
        "COMMERCIAL MINUS SIGN",
        "SWUNG DASH",
    }


def is_colon(ch):
    return ch in "∶ː׃ꓽ" or "COLON" in unicodedata.name(ch, "").split()


def word_line(text):
    """Keep offsets in the normalized line so separators can still be inspected."""
    chars = []
    letter = False
    for ch in text:
        if letter and unicodedata.category(ch).startswith("M"):
            chars.append(ch)
            continue
        letter = ch.isalpha() and not is_dash(ch) and not is_colon(ch)
        chars.append(ch if letter or ch.isdigit() else " ")
    return "".join(chars)


UNDECIDED_WORDS = re.compile(
    # word_line splits contractions at the apostrophe.
    r"(?:(?:i am|i m|we are|it is|still) )?(?:"
    + "|".join(
        re.escape(" ".join(word_line(phrase).split()))
        for phrase in sorted(UNDECIDED)
        if phrase != "<choice>"
    )
    + r"|(?:todo|tbd|tba|tbc)(?: (?:todo|tbd|tba|tbc))+)"
    r"(?: (?:yet|so far|for now|later|at this time|at present|"
    r"at the moment|right now|currently))?"
)


def normalized_answer(value):
    # Fractions are not digits, even when compatibility expansion contains digits.
    text = "".join(
        " " if unicodedata.category(c) == "No" and not c.isdigit() else c
        for c in html.unescape(value)
    )
    text = unicodedata.normalize("NFKC", text)
    # Only the link label answers the question.
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    # A single element name can itself be the value. The template's
    # <choice> still denotes a blank.
    if not re.fullmatch(
        r"`*<(?!choice>)[a-z][\w:-]*>`*(?:[, ]+because\b.*)?", text, re.I
    ):
        text = TAG.sub("", text)
    return clean(text, len(text), marks=True)


def question_answer(value, forms):
    """Check the form before accepting a reply or listing a default."""
    if not forms:
        return (*legacy_answer(value), "")
    tag, separator, body = value.partition(":")
    body = body.strip()
    if separator and tag.casefold() == "user":
        answered, _ = answer_choice(body)
        if body.casefold() == "<reply>":
            answered = False
        return False, answered, "", "" if answered else "missing a user reply"
    if not separator or tag.casefold() != "default":
        # Preserve the specific diagnostic for an empty, decorated template.
        default, answered, _ = legacy_answer(value)
        if default and not answered:
            return True, False, "", ""
        return (
            False,
            False,
            "",
            "missing A: user: <reply> or A: default: <choice>, because <reason>",
        )
    answered, reason = answer_choice(body)
    if not answered:
        return True, False, "", ""
    # A comma inside a quoted literal does not introduce its reason.
    literal = re.match(r"""(["']|`+).*?\1(?=,|$)""", body)
    tail = body[literal.end() :] if literal else body
    why = re.search(r",\s+because\s+(.+)", tail, re.I)
    explanation = " ".join(word_line(normalized_answer(why[1])).split()) if why else ""
    if (
        not reason
        or not explanation
        or why[1].casefold() == "<reason>"
        or UNDECIDED_WORDS.fullmatch(explanation.casefold())
    ):
        return True, False, "", "this default needs a reason after ', because '"
    return True, True, body, ""


def legacy_answer(value):
    """Return whether this is a default, whether it answers, and what to list."""
    # Mask tags for separator offsets only. Slice the original for display.
    masked = TAG.sub(lambda m: " " * len(m[0]), value)
    # Ignore punctuation before the first word, including leading colons.
    start = re.search(r"\S", word_line(masked))
    at = next(
        (
            i
            for i in range(start.start() if start else 0, len(value))
            if is_colon(masked[i])
            or (
                (masked[i] == "=" or is_dash(masked[i]))
                and masked[i - 1].isspace()
                and masked[i + 1 : i + 2].isspace()
            )
        ),
        len(value),
    )
    head = value[:at]
    if word_line(normalized_answer(head)).strip().casefold() != "default":
        answered, _ = answer_choice(value)
        return False, answered, ""

    shown = value[at + 1 :]
    opening = re.match(r"[`*_~]+", head)
    if opening:
        shown = shown.removeprefix(opening[0])
    shown = shown.strip()
    answered, reason = answer_choice(shown)
    if not reason:
        shown += " (no reason given)"
    return True, answered, shown


def answer_choice(value):
    """Does a plain answer or default name a choice, and give a reason?"""
    # Read a literal before removing tags or looking for "because" inside it.
    raw = html.unescape(value).strip()
    literal = re.fullmatch(r"""(["']|`+)(.*?)\1,?\s+because\s+(.+)""", raw, re.I)
    if literal and word_line(normalized_answer(literal[3])).strip():
        content = clean(literal[2], len(literal[2]), marks=True)
        return bool(
            content and not (literal[1].startswith("`") and not content.strip("`"))
        ), True
    # Match the entire value before stripping markup. A stray emphasis
    # marker after an empty template is not an operator.
    token = re.fullmatch(r"(.+?),?\s+because\s+(.+)", raw, re.I)
    if token and word_line(normalized_answer(token[2])).strip():
        name = token[1]
        if name in {"~", "$", "*", "&"} or (name == "-" and raw.startswith("-,")):
            return True, True
        if (
            TAG.fullmatch(name)
            and not name.startswith("</")
            and name.casefold() != "<choice>"
        ):
            return True, True
    text = normalized_answer(value)
    words = word_line(text)
    # A filename such as because.py is a choice.
    because = next(
        (
            m
            for m in re.finditer(r"(?<!\S)because(?!\S)", words, re.I)
            if not re.match(r"\.\w", text[m.end() :])
        ),
        None,
    )
    reason = bool(because and words[because.end() :].strip())
    end = because.start() if because else len(words)
    choice = " ".join(words[:end].casefold().split())
    if not choice:
        return symbol_choice(text[:end]), reason
    choice = re.sub(r"^(?:default(?: |$))+", "", choice)
    answered = bool(choice) and not (
        UNDECIDED_WORDS.fullmatch(choice) or PENDING_ANSWER.fullmatch(choice)
    )
    return answered, reason


def symbol_choice(text):
    """Operators and the root path can stand alone."""
    token = text.strip().rstrip(",").strip().strip("`*_")
    return (
        token in {"/", "=", ">", "<"}
        or any(op in text for op in (">=", "<="))
        or (
            len(token) == 1
            and unicodedata.category(token) == "Sm"
            and not is_dash(token)
            and token not in "|~"
        )
    )


def answer_time(value):
    """Seconds question_answer() may take, slow side; a regex cannot stop. Long
    runs of brackets cost the square, a run of backticks the cube."""
    size = len(value)
    ticks = max(map(len, re.findall("`+", html.unescape(value))), default=0)
    return size * 5e-5 + size**2 * 2e-8 + ticks**3 * 4e-10


def waiting_items(folder, st):
    """Count each owner item and any extra unanswered questions in this loop."""
    owners = owner_items(folder, st)
    unmatched = Counter(owners.values())
    open_questions = []  # [question text, settled, answered]
    forms = st.get("answer_forms", False)  # A: user: or A: default:, as judge-loop
    lines = read_text(os.path.join(folder, "questions.md")).split("\n")
    for i, raw in enumerate(lines):
        if i % CHECK_EVERY == 0:
            in_time()
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if q := Q_LINE.fullmatch(line):
            open_questions.append([q[1].strip(), False, False])
        elif not open_questions:
            continue  # text before the first Q: is no question of its own here
        elif SETTLED_LINE.fullmatch(line):
            open_questions[-1][1] = True  # a Later: or Issue: line settles it
        elif a := A_LINE.fullmatch(line) or (forms and EMPTY_ANSWER.fullmatch(line)):
            value = " ".join(COMMENT.sub("", a[1]).split())
            if time.monotonic() + answer_time(value) > Budget.end:
                raise SlowAnswer("no time to read an answer")
            # The last A: line counts.
            open_questions[-1][2] = question_answer(value, forms)[1]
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
        tally["answers"] += waiting_items(folder, st)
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
    if git is None or wait <= 0:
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
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    return set(p.stdout.decode("utf-8", "replace").splitlines())


def failed_ships(root):
    """Branches here whose last ship round failed."""
    folder = os.path.join(root, "docs", "uat")
    if not real_dir(os.path.join(root, "docs")):
        return 0
    found = []
    for entry in entries(folder, MAX_RECORDS):
        if not entry.name.endswith(".json"):
            continue
        data = read_json(entry.path, MAX_RECORD)
        rounds = data.get("rounds") if data else None
        if not isinstance(rounds, list) or not rounds:
            continue
        last, branch = rounds[-1], data.get("branch")
        failed = isinstance(last, dict) and last.get("result") == "fail"
        if failed and isinstance(branch, str):
            found.append(branch)
    if not found:
        return 0
    here = branches(root)
    return sum(1 for b in found if here is None or b in here)


def count(n, word, plural=None):
    return f"{n} {word}" if n == 1 else f"{n} {plural or word + 's'}"


def verb(n, one, more):
    return one if n == 1 else more


def summary(start, deadline=None):
    """(line for the user, note for Claude), or None when nothing is open."""
    Budget.end = float("inf") if deadline is None else deadline
    Budget.left = MAX_TOTAL
    Budget.late = False
    in_time()
    root = checkout_root(start)
    if root is None:
        return None
    tally, named = Counter(), []
    try:
        loops(root, tally, named)
        tally["failed"] = failed_ships(root)
    except OutOfTime as exc:
        Budget.late = True
        if isinstance(exc, SlowAnswer) and not any(tally.values()):
            return (
                "pipelinekit: the count stopped early, so more may wait.",
                "Tell the user the open work count stopped before it could finish.",
            )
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
        where = "loop.py status"
        if answers:
            where += ", docs/loops/<name>/<kind>/questions.md"
        parts.append(", ".join(loop_parts) + f" ({where})")
    if failed:
        branch = count(failed, "branch", "branches")
        parts.append(
            f"the last ship round failed on {branch} (docs/uat/<branch-slug>.json)"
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
