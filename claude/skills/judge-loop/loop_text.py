"""Messages, printing and small text helpers of loop.py."""

from __future__ import annotations

import hashlib
import html
import os
import re
import sys
import unicodedata

SCHEMA = 2
# A loop of schema 1 was started before items said what they are about; it goes
# on by the rules it started with.
SCHEMAS = (1, SCHEMA)
ROLES = (
    "general",
    "correctness",
    "security",
    "tests",
    "operations",
    "user-experience",
    "scope",
)
FULL_PANEL = ROLES[1:]
# The panel reason of the judges a Judges: line chose; they judge every round,
# all six roles included.
JUDGES_LINE = "Judges line"
# Judges the helper adds: the second model family and the T3 judge.
EXTRA_ROLES = ("codex", "strongest")
ALL_ROLES = ROLES + EXTRA_ROLES
# Win is scored H, M or L; risk L, M or H (a step apart each).
LEVELS = ("L", "M", "H")
LOW_RISK = (
    "Low risk means the exact diff can ship as it is; green CI alone is never a "
    "reason for low risk."
)
KINDS = ("plan", "build")
UNFINISHED = ("open", "stalled", "ask", "blocked", "spent")
FINISHED = ("done", "budget", "accepted", "abandoned", "skip")
OUTCOMES = UNFINISHED + FINISHED
OUTCOME_WORDS = {
    "ask": "waiting for the user",
    "blocked": "waiting for the user on blocking items",
    "budget": "out of rounds",
    "accepted": "accepted by the user",
    "skip": "skipped without a judge",
    "spent": "stopped at its token budget",
}
AGENT_NAMES = (
    "kit-planner",
    "kit-builder",
    "kit-judge",
    "kit-strong-judge",
    "kit-sweeper",
)
FALLBACK_SENTENCE = (
    "fallback: the judge and the sweeper are not limited to reading by their tools"
)
CODEX_SENTENCE = (
    "codex: the codex judge is not limited to reading by its tools; only the Codex "
    "sandbox (--sandbox read-only) holds it, and its commands can read any file "
    "the user can read"
)
AGENTS_HELP = "kit: the kit's agents; fallback: general-purpose agents"

# The round cap, and the one of a project that turned the round-cap rule off.
DEFAULT_BUDGET = 4
UNCAPPED_BUDGET = 5
# The labels of a judge's items: a blocker and a should are real catches.
LABELS = ("blocker", "should", "nit")
REAL_LABELS = ("blocker", "should")
VERDICTS = ("APPROVE", "CHANGES")
# What an item is about: the first three keep a loop open whatever their label.
SERIOUS = ("correctness", "security", "money")
ABOUTS = (*SERIOUS, "other")
SERIOUS_WORDS = "about correctness, security or money"
# The rules that stop a loop early, and the cap and final round rules; a
# "Judge rules off:" line turns any of them off.
STOP_RULES = (
    "no-serious",
    "all-nits",
    "two-dry",
    "docs-only",
    "growth",
    "round-cap",
    "combined-final",
)
# The lines the fixes after a round may add before the loop stops.
DEFAULT_GROWTH = 400
MAX_GROWTH = 100_000
MAX_SWITCH_ROUNDS = 20
MAX_RESUME_ROUNDS = 5
# The token budget of a loop in weighted tokens; see loop_budget.py.
DEFAULT_TOKEN_BUDGET = 2_500_000
# The sweep before the final round: when the fixes since round 1 changed more
# than this percent of the changed lines.
SWEEP_SHARE = 30
MIN_TOKEN_BUDGET = 10_000
# Sizes are decimal, as the messages name them: a kB is 1000 bytes.
KB = 1000
MB = 1000 * KB
MAX_RESULT = 200 * KB
MAX_AGENT_FILE = 64 * KB
MAX_STATE = 5 * MB
MAX_TEXT_FILE = 1 * MB
MAX_DIFF = 2 * MB
# The most pull requests one stack loop judges together.
STACK_MAX_PRS = 5
MAX_FIELD = 2000
MAX_ITEMS = 50
MAX_DIMENSIONS = 20
FULL_LINES = 400
FULL_FILES = 15
EXEMPT_LINES = 10
GH_TIMEOUT = 10
LIMIT = 300
REFUSED_SHOWN = 40
MAX_PATH_SHOWN = 120
MAX_TOKENS = 1_000_000_000
MAX_AREA_FILE = 200 * KB
MAX_AREA_PATH = 120
MODES = ("full", "changes", "skipped")
READS = ("full", "changes", "part", "hunks")
JUDGE_MODELS = ("opus", "fable", "codex")
CUT_MARK = " [cut]"

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
ITEM_ID = re.compile(r"[A-Z][A-Za-z0-9_-]{0,19}")
SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
PLAIN_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+@-]{0,79}")
SAFE_REL = re.compile(r"[A-Za-z0-9._@+-]+(/[A-Za-z0-9._@+-]+)*")
REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")
BOM = b"\xef\xbb\xbf"

# Sizes of change (the table of the skill).
DOC_EXTENSIONS = (".md", ".mdx", ".rst", ".adoc")
SENSITIVE_WORDS = frozenset(
    (
        "auth",
        "authn",
        "authz",
        "security",
        "payment",
        "payments",
        "billing",
        "migration",
        "migrations",
        "hook",
        "hooks",
        "deploy",
        "deployment",
        "install",
        "installer",
        "secrets",
        "credentials",
        "permissions",
    )
)
STEERING_FILES = frozenset(
    ("claude.md", "claude.local.md", "agents.md", "skill.md", ".mcp.json")
)
STEERING_FOLDERS = frozenset((".claude", "agents", "skills", "commands", "roles"))

# Why a result is no score: a field and a phrase, the helper's own words. Of the
# answer file only a dimension name of the shape DIMENSION ever shows, in the
# field; any other name is shown by its place, as dimensions[n].
DIMENSION = re.compile(r"[a-z][a-z_]{0,39}")
MISSING = "missing"
WRONG_TYPE = "wrong type"
NOT_A_NUMBER = "not a number"
OUT_OF_RANGE = "outside 0 to 10"
NOT_A_STRING = "not a string"
EMPTY = "empty"
TOO_LONG = "too long"
TOO_MANY = "too many"
NOT_UNIQUE = "not unique"
NOT_AN_ID = "not a valid id"
NOT_OPEN_ID = "not an open id"
NOT_THE_ROLE = "not the role"
NOT_ROLE_ID = "not a role:id of its two roles"
TEN_WITH_OPEN = "a 10 with open items"
TEN_WITH_BLOCKING = "a 10 with a blocking item"
NOT_ONE_OBJECT = "not one JSON object"
NOT_UTF8 = "not UTF-8"


def size_text(size) -> str:
    """A size limit as the messages name it: 2 MB, 200 kB."""
    return f"{size // MB} MB" if size % MB == 0 else f"{size // KB} kB"


OVER_SIZE = f"over {size_text(MAX_RESULT)}"
NOT_HALF_STEP = "not a step of 0.5"
BELOW_NO_ITEM = "below 10 without an item"
TEN_NOT_FULL = "a 10 without a full read"
NOT_IN_STACK = "not a pull request of the stack"
NO_PLACE = "names no file:line, plan section or criterion"
NOT_A_VERDICT = "not APPROVE or CHANGES"
NOT_A_LABEL = "not blocker, should or nit"
WRONG_LIST = "a blocker goes in blocking, should and nit in improvements"
APPROVE_WITH_CATCH = "APPROVE with a blocker or should item"
NOT_AN_OWNER_KIND = "not none or a kind of the Owner decides: line"
OWNER_KIND_RULE = (
    "This project's owner decides items of these kinds: {kinds}. Give each item "
    '"owner_kind": the kind it touches, or "none".'
)
NOT_AN_ABOUT = "not correctness, security, money or other"
TEN_WITH_SERIOUS = f"a 10 with this item {SERIOUS_WORDS} open"
SERIOUS_LATER = f"an item {SERIOUS_WORDS} is no later item"
ABOUT_RULE = (
    'Give each item, one under "later" too, "about": "correctness" (it does '
    'something wrong, data loss and concurrency included), "security", "money" '
    '(it can cost or lose money) or "other". '
    "An item about one of the first three holds the work back whatever its label: "
    "it counts as needed for the 10, so it rules out a 10, and never goes under "
    '"later".'
)
NOT_A_LEVEL = "not H, M or L"
WHY_PHRASES = (
    MISSING,
    NOT_AN_OWNER_KIND,
    NOT_AN_ABOUT,
    TEN_WITH_SERIOUS,
    SERIOUS_LATER,
    WRONG_TYPE,
    NOT_A_NUMBER,
    OUT_OF_RANGE,
    NOT_A_STRING,
    EMPTY,
    TOO_LONG,
    TOO_MANY,
    NOT_UNIQUE,
    NOT_AN_ID,
    NOT_OPEN_ID,
    NOT_THE_ROLE,
    NOT_ROLE_ID,
    TEN_WITH_OPEN,
    TEN_WITH_BLOCKING,
    NOT_ONE_OBJECT,
    NOT_UTF8,
    OVER_SIZE,
    NOT_HALF_STEP,
    BELOW_NO_ITEM,
    TEN_NOT_FULL,
    NOT_IN_STACK,
    NO_PLACE,
    NOT_A_VERDICT,
    NOT_A_LABEL,
    WRONG_LIST,
    APPROVE_WITH_CATCH,
    NOT_A_LEVEL,
)
# The evidence of an item names a place: a file:line (or a link's #L12), or a
# section of the plan or of criteria.md by its name or number: a section mark
# or a markdown heading with its name; a section, step or criterion with its
# number or a quoted name; or a section after its quoted or capitalised name
# (the Tests section), a capital that does not start a sentence. The bare words
# (this section, any criteria, a step) name none. A file:line is a word of path
# characters with a letter in it, so a time such as 10:30 is none.
FILE_LINE = re.compile(r"(?<![\w.@+/-])([\w.@+/-]+)(?::|#L)(\d+(?:[-\u2013,]L?\d+)*)")
UNNAMED = (
    "A|An|The|This|That|These|Those|Each|Every|Any|No|Its|Their|Our|Your|One|"
    "Some|Which|What|Whole|Same|Other|Another|Such|In|Of|On|For"
)
SECTION = re.compile(
    r"\u00a7\s*\w"
    r"|(?:^|\s)#{1,6}\s+\S"
    r"|\b(?:sections?|steps?|criteri(?:on|a))\s+(?:#?\d|[\"'`\u2018\u201c]\s*\w)"
    r"|[\"'`\u2019\u201d]\s+section\b"
    rf"|(?-i:(?<=[^\s.!?]\s)(?!(?:{UNNAMED})\b)[A-Z][\w-]*\s+[Ss]ection\b)",
    re.IGNORECASE,
)
LETTER = re.compile(r"[^\W\d_]")
# How far a name goes that SECTION found the start of: one or more numbers, one or
# more quoted names, or the words of a heading, up to punctuation or the line end.
# A mark inside a word (3.2, roll-back) and the number of a heading (3. Limits)
# end no name.
NUMBER = r"#?\d\w*(?:[.\u2013-]\d\w*)*"
QUOTED = (
    r"\"[^\"\n]+\"|`[^`\n]+`|\u201c[^\u201d\n]+\u201d"
    r"|'[^\n]+?'(?!\w)|\u2018[^\n]+?\u2019(?!\w)"
)
AND = r"\s*(?:(?:[,;&/+]|and\b|or\b|to\b)\s*)+"
NAME_LISTS = [
    (re.compile(rf"\s*(?:{x})(?:{AND}(?:{x}))*", re.IGNORECASE), re.compile(x))
    for x in (NUMBER, QUOTED)
]
HEADING = re.compile(
    r"\s*((?:\d+(?:\.\d+)*[.)][^\S\n]+)?"
    rf"(?:(?!\s#{{1,6}}\s)(?:(?<!\w)(?:{QUOTED})"
    r"|[^\n.,;:!?()\[\]{}<>|\"'`\u2018\u2019\u201c\u201d\u2013\u2014-]"
    r"|[.,:'\u2019-](?=\w)))+)"
)
OPENS = {"\u2019": "\u2018", "\u201d": "\u201c"}
CAPITALS = re.compile(rf"(?:(?<![\w-])(?!(?:{UNNAMED})\b)[A-Z][\w-]*\s+)+\Z")
DOCUMENT = re.compile(r"([\w@+/-][\w.@+/-]*\.[^\W\d]\w*)[\"'`]?[,:]?\s*\Z")
# The reasons of `round` that name no field.
NO_RESULT = "no result saved"
SAVE_UNFINISHED = "the save did not finish"
RESULT_CHANGED = "the result changed after it was saved"
OTHER_WORK = "other work"

# The sentences of every judge brief, word for word.
LABEL_RULE = (
    'Label each item: "blocker" when an acceptance criterion is not met or the '
    'change does not do what it is for; "should" for a real bug that callers will '
    'hit; "nit" for everything else. A blocker goes in "blocking", a should or a '
    'nit in "improvements". Once the list is closed, a security hole, data loss, a '
    'failing test or a regression is a blocker, under "blocking". Each item says '
    "where, what is wrong, the smallest fix and the check that proves it."
)
NIT_RULE = (
    "A request for a test is a nit unless you name a realistic regression and why "
    "the existing checks miss it. Rare edge cases and polish are always nits."
)
VERDICT_RULE = (
    'End with "verdict": "APPROVE" when you raise no blocker and no should item, '
    'else "CHANGES".'
)
EVERY_GAP = "List every gap you can find in this round, not the top few."
NO_MARK_DOWN = (
    "Do not mark down for what waits on the user, needs the host, or stands in "
    "settled.md."
)
NO_RAISE_AGAIN = (
    "Do not raise a closed item again without showing where it is still wrong."
)
HALF_STEPS = "Score in steps of 0.5."
READ_FULL = (
    "Read a file you judge whole, once. For a single fact, search first and read "
    "those lines. Read nothing twice."
)
STRONG_SCOPE = (
    "You raise only correctness, security, data-loss and money items: what makes "
    "the work wrong, unsafe, lose data or cost money. Test gaps and polish (names, "
    "wording, structure, comments, docs) are left to the other judges of the "
    "panel: do not raise them and do not mark down for them."
)
CHEAP_SCOPE = (
    "The strongest judge raises only correctness, security, data-loss and money "
    "items; test gaps and polish are yours to raise."
)
RECHECK = (
    "This round only re-checks the fixes since your round {m}, and no round since "
    "then shows a T3 case, so you run on Opus; your scope stays as above."
)
START_FROM_LAST = (
    "Start from your last result and the delta. Read only what changed and what it "
    'touches. Before you give a 10, read the whole work again and answer "read": '
    '"full".'
)
READ_CHANGES = (
    "Read the delta once. For a single fact outside it, search first and read those "
    "lines. The full read before a 10 is the one second read."
)
READ_ORDER = (
    "Read these first, in this order: {hunks}, map.md, your last counted result, "
    "criteria.md."
)
# A stack brief reads stack.md before the rest.
STACK_READ_ORDER = (
    "Read these first, in this order: stack.md, {hunks}, map.md, your last "
    "counted result, criteria.md."
)
READ_HUNKS = (
    "Judge from the hunks. Open a source file only for a fact the hunks do not "
    'show: search first, then read those lines. After this read, answer "read": '
    '"hunks".'
)
TEN_READ_WHOLE = (
    "Before you give a 10, read every hand-written file the change touches "
    "whole (not the generated files the hunks name) and answer "
    '"read": "full".'
)
READ_CAP = (
    'Stop at about 30 tool calls: answer with what you found, "read": "part", and '
    'name in "unread" what you did not finish. The whole read before a 10 has no '
    "cap."
)
READ_TOUCHED = (
    "This round may end in a 10: read every hand-written file the change touches "
    "whole (not the generated files the hunks name), once, before you score. The "
    "cap of about 30 tool calls does not hold in this round."
)
ONE_OBJECT = "Answer with one compact JSON object and nothing else."
REAL_DEFECT = (
    "From this round on a new item must be a real defect or a gap against "
    "criteria.md or the plan, not something that could be nicer."
)
CHANGE_LOG = (
    "The author's change log holds claims, not proof. Use only its rows marked "
    "r{m} or later: check a `fixed` row in the work, weigh the evidence of an "
    "`answered` row, and do not mark down what an `owner` row leaves to the user."
)
COMBINED_TEN = "Give a 10 only when each of your two roles would give 10."
COMBINED_IDS = (
    "Name each item <role>:<id>: one of your two roles, a colon and an id of the "
    "form above, such as tests:I1. An item with the id I1 in a one-role result is "
    '<role>:I1. Use the same names in "still_open".'
)
BARE_IDS = (
    "Its items for your role are named {role}:<id>; name them by the id alone, such "
    'as I1, in "still_open" and when you raise one again.'
)

NOT_A_REPO = (
    "Refused: not in a git repository. "
    "Next: work without the judge loop and say so in one line."
)
NO_GIT = (
    "Error: git could not be started. "
    "Next: install git or fix PATH, then the same command."
)
# The brief of a wave of agents names the flags of the plan usage.
USAGE_FLAGS = "--usage-left N --usage-reset <time>"
BRIEF_WAVE = f"loop.py brief {USAGE_FLAGS}"
FINAL_NEXT = f"{BRIEF_WAVE}; those judges read everything once."
FULL_PANEL_NEXT = f"{BRIEF_WAVE}; the full panel reads everything once."
COMBINED_FINAL = f"Final round: every combined judge is at 10. Next: {FULL_PANEL_NEXT}"
FINAL_TENS = (
    "Final round: every judge is at 10, {k} of them on earlier work. "
    f"Next: {FINAL_NEXT}"
)
FULL_READ = (
    f"Final round: no open item is blocking or {SERIOUS_WORDS}; the full panel reads "
    "everything once. Next: {next}"
)

# The commands, filled in by the loop_* command modules: name -> (configure, run).
COMMANDS: dict = {}


class Exit(Exception):
    """The last line of a run and its exit code."""

    def __init__(self, code, line):
        super().__init__(line)
        self.code = code
        self.line = line


class GitFailed(Exception):
    """A git call that ended with a code the helper did not expect."""

    def __init__(self, subcommand, code, said):
        super().__init__(subcommand)
        self.subcommand = subcommand
        self.code = code
        self.said = said


class NoScore(Exception):
    """A result that is not a score: the field and the phrase."""

    def __init__(self, field, why):
        super().__init__(f"{field}: {why}")
        self.field = field
        self.why = why

    @property
    def reason(self):
        return f"{self.field}: {self.why}"


# Printing -------------------------------------------------------------------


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


TAG = re.compile(r"""</?[a-zA-Z][\w:-]*(?:\s+(?:"[^"]*"|'[^']*'|[^'"><])*)?/?>""")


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


def show_path(rel) -> str:
    rel = str(rel)
    if len(rel) <= MAX_PATH_SHOWN and SAFE_REL.fullmatch(rel):
        return rel
    return "a file"


def show_branch(name) -> str:
    return name if PLAIN_BRANCH.fullmatch(name or "") else "another branch"


def show_name(name, other="a file") -> str:
    return name if NAME.fullmatch(name or "") else other


def shown_value(value) -> str:
    """A refused command-line value: cut, and every odd character a '?'."""
    return re.sub(r"[^A-Za-z0-9._/-]", "?", str(value)[:REFUSED_SHOWN])


def short(sha) -> str:
    return sha[:7] if SHA.fullmatch(sha or "") else "none"


def count(n, word) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def score_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{value:g}" if isinstance(value, float) else str(value)


def average_text(value) -> str:
    return f"{value:.1f}"


def slug(branch):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-") or "branch"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def outcome_words(outcome) -> str:
    """An outcome as plain words: "the loop is <words>"."""
    return OUTCOME_WORDS.get(outcome, outcome)


def new_loop(st):
    """True for a loop whose items say what they are about (schema 2)."""
    return st.get("schema") == SCHEMA


def scope_ten(st):
    return (st.get("scope") or {}).get("to") == "ten"


T3_WAITS = "T3 has a case and has not read"


def t3_unread(st):
    """True when T3 was first called after the last counted round."""
    return (st.get("tier3") or {}).get("round") == len(st["rounds"])


def by_cap(st):
    """True for a loop that ends at its round budget by the rules of
    references/last-round.md: not one of schema 1, not one judged to 10."""
    return new_loop(st) and not scope_ten(st)


def stop_now(st):
    """The stop rule that ended the loop after its last round, or None."""
    stop = st.get("stop")
    if (
        st.get("outcome") in ("budget", "blocked")
        and isinstance(stop, dict)
        and stop.get("round") == len(st.get("rounds") or [])
    ):
        return stop
    return None


def outcome_text(st) -> str:
    """A loop's outcome as plain words; an early stop names its rule."""
    if new_loop(st) and st["outcome"] == "blocked":
        return OUTCOME_WORDS["ask"]
    stop = stop_now(st)
    if stop:
        return f"stopped early by {stop['rule']} after round {stop['round']}"
    return outcome_words(st["outcome"])


def agent_word(agents, name):
    """The agent a Next line names: the kit's own, or a general-purpose one."""
    return name if agents == "kit" else "a general-purpose agent"


def quiet_stdout(stream=None):
    """Send the rest of a stream (stdout by default) to the null device: its
    reader is gone."""
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, (stream or sys.stdout).fileno())
        os.close(null)
    except (OSError, ValueError, AttributeError):
        pass


def say(line="", err=False):
    """Print one line, to stderr with err; a reader that went away or a closed
    stream does not stop the command."""
    out = sys.stderr if err else sys.stdout
    if out is None:
        return
    try:
        print(line, file=out, flush=True)
    except BrokenPipeError:
        quiet_stdout(out)
