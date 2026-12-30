"""One rule for what a planner decides and what the user is asked, and the list of
the defaults taken by it.

The text tests read repository files and skip outside the repository.
"""

from __future__ import annotations

import json
import random
import sys
import unicodedata
from pathlib import Path

import pytest
from loop_fixtures import loop

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent / "SKILL.md"
REPO = HERE.parents[3]
RULE = (
    "Take a clear default yourself (what already exists, a project convention, or an "
    "option you would recommend that is cheap to undo) and write the choice down with "
    "its reason. Ask the user only about scope, money, security, data loss, a product "
    "choice without a clear favourite, or something hard to undo, and take no default "
    "there."
)
RECORD = "`A: default: <choice>, because <reason>`"
KEPT = "Q: Which status for a clash?\nA: default: 409, because the handler gives it\n"
SHOWN = "  Which status for a clash? 409, because the handler gives it"
HEAD = "Defaults taken without asking: 1. Show the user this list; one they change gets"


def flat(rel):
    path = REPO / rel
    if not (REPO / "claude" / "CLAUDE.md.template").is_file() or not path.is_file():
        pytest.skip("not running from the repository")
    return " ".join(path.read_text(encoding="utf-8").split())


# The rule ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel",
    [
        "claude/agents/kit-planner.md",
        "claude/skills/judge-loop/SKILL.md",
        "claude/CLAUDE.md.template",
        "docs-source/skills.md",
        "documentation/skills.html",
    ],
)
def test_the_same_rule_stands_everywhere_once(rel):
    assert flat(rel).count(RULE) == 1


def test_the_planner_prompt_gives_the_rule_and_the_form():
    text = SKILL.read_text(encoding="utf-8")
    start = text.index("Start: kit-planner")
    prompt = text[start : text.index("Start: kit-planner", start + 1)]
    assert RULE in prompt
    assert (
        "In questions.md a default is a Q: line with A: default: <choice>, because "
        "<reason> under it; a question for the user is a Q: line alone."
    ) in prompt
    assert "Append what you cannot decide" not in text


def test_the_planner_writes_a_default_with_its_reason():
    text = flat("claude/agents/kit-planner.md")
    assert RECORD in text
    assert "instead of guessing" not in text


def test_the_session_checks_the_questions_before_it_asks():
    text = " ".join(SKILL.read_text(encoding="utf-8").split())
    for words in (
        "check each open question in `questions.md` against the rule in the planner's "
        "prompt and answer one with a clear default yourself, in its form",
        "Show the user the defaults `brief` and `status` list, in one short list",
    ):
        assert words in text, words
    text = flat("claude/CLAUDE.md.template")
    assert (
        "Before the first round, answer the planner's questions that have a clear "
        "default yourself, show the user every default taken in one short list, ask "
        "the user every open question in one batch"
    ) in text
    assert "Do not ask about things that have a conventional default" not in text


# The list ----------------------------------------------------------------------


def ask(sb, text, *which):
    (sb.loopdir(*which) / "questions.md").write_text(text)


def test_a_default_lets_the_loop_go_on_and_is_listed(sb):
    sb.start_plan()
    ask(sb, KEPT, "plan", "p1")
    run = sb.run("brief")
    assert run.code == 0, run
    at = next(i for i, line in enumerate(run.lines) if line.startswith(HEAD))
    assert run.lines[at + 1] == SHOWN
    status = sb.run("status")
    assert SHOWN in status.lines
    data = json.loads(sb.run("status", "--json").out)
    assert data["defaults"] == [SHOWN.strip()]


def test_only_a_default_is_listed(sb):
    sb.start_build()
    ask(sb, "Q: which way?\nA: user: left\n")
    for command in ("brief", "status"):
        assert "Defaults taken" not in sb.run(command).out
    assert json.loads(sb.run("status", "--json").out)["defaults"] == []


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Q: a?\nA: default: b, because c\n", ["a? b, because c"]),
        ("- Q2: a?\n- A2: Default: b\n", []),
        ("Q: a?\nmore words\nA: default: b, because c\n", ["a? b, because c"]),
        ("Q: a?\nA: default: b, because c\nA: d\n", []),
        ("Q: a?\nA: default:\n", []),
        ("Q: a?\nA: the default\n", []),
        ("Q: a?\nQ: d?\nA: default: b, because c\n", ["d? b, because c"]),
        ("Q: a?\n<!-- A: default: b, because c -->\n", []),
    ],
)
def test_what_counts_as_a_default(text, want):
    assert loop.defaults_of(text, forms=True) == want


def test_the_list_is_shown_again_only_when_it_changed(sb):
    sb.start_build()
    ask(sb, KEPT)
    assert HEAD in sb.run("brief").out
    assert sb.save("general", 9).code == 0
    sb.run("round")
    if sb.state()["outcome"] != "open":
        assert sb.run("resume", "--note", "x").code == 0
    sb.change("app.py", 5, tag="r2")
    run = sb.run("brief")
    assert run.code == 0 and "Defaults taken" not in run.out, run
    ask(sb, KEPT + "\nQ: Which log level?\nA: default: info, because the rest is\n")
    sb.change("app.py", 7, tag="r3")
    run = sb.run("brief")
    assert "Defaults taken without asking: 2." in run.out, run


def test_a_question_that_is_left_stops_with_the_rule(sb):
    sb.start_build()
    ask(sb, KEPT + "\nQ: Delete the old rows?\n")
    run = sb.run("brief")
    assert run.code == 3, run
    assert (
        "Next: put A: default: <choice>, because <reason> under a question with a "
        "clear default; ask the user the rest with the question tool, in one batch;"
    ) in run.last


@pytest.mark.parametrize(
    "answer",
    [
        "default:",
        "Default: ",
        "default: , because it is cheap",
        "default: <!-- x -->",
        "default: because it is cheap",
        "default: tbd",
        "default: none yet",
        "default: ~~not yet~~.",
        *[
            f"default: **{answer.upper()}.**, because it can wait"
            for answer in (
                "none yet",
                "not yet",
                "not decided",
                "undecided",
                "to be decided",
                "tbd",
                "tba",
                "n/a",
                "no idea",
                "don't know",
                "ask the user",
            )
        ],
        "default: .",
    ],
)
def test_a_default_without_a_choice_is_refused(sb, answer):
    sb.start_build()
    ask(sb, KEPT + f"\nQ: Which log level?\nA: {answer}\n")
    run = sb.run("brief")
    assert run.code == 3, run
    assert (
        "questions.md line 5: this default names no choice; write "
        "A: default: <choice>, because <reason>, or leave out the A: line to ask the "
        "user"
    ) in run.lines
    assert len(json.loads(sb.run("status", "--json").out)["defaults"]) == 1
    # a choice lets the loop go on
    ask(sb, KEPT + "\nQ: Which log level?\nA: default: info, because it is cheap\n")
    assert sb.run("brief").code == 0


@pytest.mark.parametrize(
    "answer",
    [
        "default",
        "default.",
        "**default**",
        "__default__",
        'default: " ", because cheap',
        "default: pending!",
        "default: **<choice>**, because cheap",
        "**default:**",
        "default : -",
        "**default**: ?",
        "default: <choice>, because <reason>",
        "default: **pending**",
        "default: — because cheap",
        "default: **tbd**‒ because cheap",
        "default: unknown−",
        "**default: unknown because**.",
        "default: <choice>, because cheap",
        "default: \u3164",
        "default: \u200b",
        "default: _",
        "default: ½",
        *[
            f"default: {mark}"
            for mark in ("-", "--", "?", "!", ";", ":", '""', "()", "*")
        ],
    ],
)
def test_empty_choice_stops_brief(sb, answer):
    sb.start_build()
    ask(sb, f"Q: Which status?\nA: {answer}\n")
    run = sb.run("brief")
    assert run.code == 3 and "this default names no choice" in run.out, run
    assert json.loads(sb.run("status", "--json").out)["defaults"] == []


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ("default: x, because cheap", "x, because cheap"),
        ("default: ٢, because cheap", "٢, because cheap"),
        ("default: 待機, because usual", "待機, because usual"),
        ("default: हिन्दी ไทย ที่, because cheap", "हिन्दी ไทย ที่, because cheap"),
        ("default: a\u034f\ufe0f\u200bb\x1bc, because cheap", "a b c, because cheap"),
        ("default: because.py, because cheap", "because.py, because cheap"),
        ("default: /, because cheap", "/, because cheap"),
        *[
            (f"default: {choice}, because cheap", f"{choice}, because cheap")
            for choice in (
                "none",
                "no",
                "pending orders only",
                "todo list",
                "unknown users are refused",
                "none of the two, keep the old one",
            )
        ],
        ("default: 0, because cheap", "0, because cheap"),
        ("default: **on**, because cheap", "**on**, because cheap"),
    ],
)
def test_default_choice_is_listed(sb, answer, shown):
    sb.start_build()
    ask(sb, f"Q: Which status?\nA: {answer}\n")
    run = sb.run("brief")
    assert run.code == 0 and f"  Which status? {shown}" in run.lines, run


@pytest.mark.parametrize("answer", ["**pending**", "-", "\u200b", "…"])
def test_marks_do_not_supply_an_answer(answer):
    entry = loop.question_entries(f"Q: Which status?\nA: {answer}")[0]
    assert not entry["answered"]


def test_question_choices():
    undecided = ("tbd", "none yet", "not decided", "not yet decided", "undecided")
    values = ("pending", "unknown", "todo")
    cases = [
        ("default: **none** yet", False),
        ("default: not **decided**", False),
        ("unknown", False),
        ("no idea", False),
        ("waiting for the user", False),
        ("awaiting the user's answer", False),
        ("default: unknown, because", False),
        ("default: pending, because   ", False),
        ("pending", False),
        ("\u2003\u00a0", False),
        *[(f"default: {word}", False) for word in values],
        *[(f"default: {op}", True) for op in (">=", "<=", "/", "字", "x", "a/b")],
    ]
    for word in (*undecided, *values, ">=", "<="):
        marked = "\u2003".join(f"**{w.upper()}**" for w in word.split())
        for choice in (word, marked, f"‘{marked}’", f"“{word}”", f"[{word}]"):
            for prefix in ("", "# ", "- ", "> "):
                for sep in (", ", " - ", " — ", " – "):
                    answer = (
                        f"default: {prefix}{choice}{sep}because new orders start in it"
                    )
                    cases.append((answer, word in (">=", "<=")))
                cases.append((f"default: {prefix}{choice}", word in (">=", "<=")))
    wrong = []
    for answer, expected in cases:
        text = f"Q: Status?\nA: {answer}"
        entry = loop.question_entries(text)[0]
        listed = expected and answer.startswith("default:")
        if entry["answered"] != expected or bool(loop.defaults_of(text)) != listed:
            wrong.append(answer)
    assert not wrong, wrong[:10]


MARKS = ("", "**", "__", "*", "_", "`", "``")
DASHES = [
    c
    for c in map(chr, range(sys.maxunicode + 1))
    if unicodedata.category(c) == "Pd"
    or unicodedata.name(c, "")
    in {
        "MINUS SIGN",
        "HEAVY MINUS SIGN",
        "SUPERSCRIPT MINUS",
        "SUBSCRIPT MINUS",
        "MODIFIER LETTER MINUS SIGN",
        "COMMERCIAL MINUS SIGN",
        "SWUNG DASH",
    }
]


@pytest.mark.parametrize("dash", DASHES, ids=unicodedata.name)
@pytest.mark.parametrize("mark", MARKS)
def test_default_dashes(dash, mark):
    for word in ("", *loop.UNDECIDED, "unknown", "pending", "todo"):
        text = f"Q: Which?\nA: default: {mark}{word}{mark}{dash}"
        assert not loop.defaults_of(text), text
        assert not loop.defaults_of(text + " because cheap"), text
    for choice in (f"{dash}1", f"x{dash}y", f"{dash}flag"):
        text = f"Q: Which?\nA: default: {choice}, because cheap"
        assert loop.defaults_of(text) == [f"Which? {choice}, because cheap"]


@pytest.mark.parametrize("mark", MARKS)
@pytest.mark.parametrize("end", ["", ".", "!", "…", "。"])
def test_marks_are_no_reason(mark, end):
    text = f"Q: Which?\nA: {mark}default: unknown because"
    assert not loop.defaults_of(text + mark + end)
    assert not loop.defaults_of(text + " " + mark + end)
    assert not loop.defaults_of(text + " cheap" + mark + end)


def test_decorated_defaults(sb):
    sb.start_build()
    for answer in (
        "~~default: unknown because~~",
        "(default: unknown because)",
        "default： tbd。 because cheap",
        "default: ==unknown==",
        r"default: \*unknown\*",
        "default: unknown |",
        "default: unknown because</b>",
    ):
        ask(sb, f"Q: Which?\nA: {answer}\n")
        run = sb.run("brief")
        assert run.code == 3 and "questions.md line 2: this default" in run.out, answer


def test_random_default_words():
    rng = random.Random(508)
    marks = list("。·¿¡«»„‚、|\\*=~[](){}") + ["<b>", "</b>", "<span title='x'>"]
    real = [
        "unknown-host",
        "TBD-1 branch",
        "C++",
        "v2.1",
        "/a/b",
        "हिन्दी",
        "字",
        "ที่",
        "٢",
        "0",
        ">=",
        "<=",
        "/",
        "because.py",
    ]
    for _ in range(500):
        a, b, c, d = rng.choices(marks, k=4)
        prefix = f"Q: Which?\nA: {a}default{b}{rng.choice(':：﹕∶')}"
        word = rng.choice(sorted(loop.UNDECIDED) + ["unknown", "pending", "todo tbd"])
        text = f"{prefix} {c}{word}{d}" + rng.choice(["", " because cheap"])
        assert loop.question_entries(text)[0]["no_choice"] == 2, text
        choice = rng.choice(real)
        assert loop.defaults_of(f"{prefix} {choice}, because cheap"), prefix


def test_literal_default_text():
    rng = random.Random(1508)
    for _ in range(100):
        name = rng.choice(["String", "int", "List<T>", "main"])
        choice = rng.choice([f"List<{name}>", f"src/<{name}>/file", f"`<{name}>`/path"])
        answer = f"{choice}, because cheap"
        assert loop.defaults_of(f"Q: Which?\nA: default: {answer}") == [
            f"Which? {answer}"
        ]


@pytest.mark.parametrize("choice", ["<main>", "<b>", "`<main>`"])
def test_angle_choice(choice):
    text = f"Q: Which?\nA: default: {choice}, because cheap"
    assert loop.defaults_of(text) == [f"Which? {choice}, because cheap"]


def test_undecided_phrases():
    rng = random.Random(3508)
    phrases = sorted(
        loop.UNDECIDED
        | {
            "T.B.D.",
            "not decided yet",
            "to be decided later",
            "to be confirmed",
            "not sure",
            "unknown yet",
            "still undecided",
            "[unknown](x)",
            "待定",
            "pending",
            "unknown",
            "todo",
            "ask the user",
        }
    )
    for phrase in phrases:
        for _ in range(20):
            left, right = rng.choice([("“", "”"), ("[", "]"), ("(", ")"), ("", "")])
            mark = rng.choice(MARKS)
            end = rng.choice(["。", "·", rng.choice(DASHES)])
            reason = rng.choice(["", " because cheap", ", because it can wait"])
            text = (
                f"Q: Which?\nA: default: {left}{mark}{phrase}{mark}{right}{end}{reason}"
            )
            assert loop.question_entries(text)[0]["no_choice"] == 2, text


@pytest.mark.parametrize(
    "choice",
    [
        "<>",
        "???/???",
        "&nbsp;",
        "default: unknown",
        "default: default: tbd",
        "‘’",
        "「」",
    ],
)
def test_empty_plain_choice(choice):
    text = f"Q: Which?\nA: default: {choice}, because cheap"
    assert loop.question_entries(text)[0]["no_choice"] == 2


@pytest.mark.parametrize("sep", ["-", "=", "—"])
def test_default_separator(sep):
    for word in ("unknown", "tbd"):
        text = f"Q: Which?\nA: default {sep} {word}"
        assert loop.question_entries(text)[0]["no_choice"] == 2
    assert loop.defaults_of(f"Q: Which?\nA: default {sep} x, because cheap") == [
        "Which? x, because cheap"
    ]


@pytest.mark.parametrize("quote", ['"', "'", "`", "``"])
def test_literal_status_needs_a_reason(quote):
    choice = f"{quote}pending{quote}"
    text = f"Q: Which?\nA: default: {choice}"
    assert loop.question_entries(text)[0]["no_choice"] == 2
    assert loop.defaults_of(text + ", because cheap") == [
        f"Which? {choice}, because cheap"
    ]


OPEN_FORMS = [
    "T.B.A.",
    "TO-DO",
    "TBC",
    "not known",
    "unsure",
    "unclear",
    "I don't know",
    "no decision yet",
    "undecided for now",
    "T.B.D.",
    "not decided yet",
    "undecided",
    "not sure",
    "to be decided later",
    "tbd. because later",
    "unknown．",
    "unknown·",
    "==unknown==",
    r"\*unknown\*",
    "unknown |",
    "unknown because</b>",
    "[unknown](x)",
    "<>",
    "???/???",
    "&nbsp;",
    '""',
    "''",
    "``",
    "T B A",
    "T-B-D",
    "t.b.c.",
    "to do",
    "to be announced",
    "not yet known",
    "I do not know",
    "I don’t know",
    "no decision",
    "unanswered",
    "to be confirmed",
    "not yet decided",
    "still unsure",
    "not **decided**",
    "not&nbsp;sure",
    "T&#46;B&#46;D",
    "unknown",
    "no idea",
    "none yet",
    "待定",
    "n/a",
    "pending",
    "still pending",
    "todo",
    "tba",
    "to be determined",
    "not yet",
    "ask the user",
    "awaiting input",
    "no reply yet",
    "not known at the moment",
    "unclear for now",
    "not decided later",
    "T·B·D",
    "not-known",
    "still undecided",
    "not sure yet",
    "T.B.C. for now",
]
OPENINGS = ("", "I am", "I'm", "we are", "it is", "still")
CORES = (
    "undecided",
    "undetermined",
    "unknown",
    "unsure",
    "unclear",
    "unresolved",
    "not decided",
    "not determined",
    "not known",
    "not sure",
    "not certain",
    "not settled",
    "not chosen",
    "not confirmed",
    "to be decided",
    "to be discussed",
    "to be agreed",
    "to be confirmed",
    "to be determined",
)
TAILS = (
    "",
    "yet",
    "so far",
    "for now",
    "later",
    "at this time",
    "at present",
    "at the moment",
    "right now",
    "currently",
)
OPEN_FORMS.extend(
    " ".join(part for part in (opening, core, tail) if part)
    for opening in OPENINGS
    for core in CORES
    for tail in TAILS
)
REAL_CHOICES = [
    '"undetermined" because cheap',
    "status undetermined",
    "to be discussed label",
    "not sure button",
    "List<String>, because cheap",
    "<main>",
    "<b>",
    '"pending", because cheap',
    "pending orders only",
    "unknown-host",
    "because.py",
    "todo list",
    "yes",
    "no",
    "0",
    "1",
    "true",
    "false",
    "none",
    "null",
    "/",
    ">=",
    "<=",
    "=",
    ">",
    "<",
    "字",
    "待機",
    "a/b",
    "--flag",
    "-1",
    "409",
    "pending requests",
    "unknown users",
    "tbd.txt",
    "not sure mode",
    "to do list",
    "no decision required",
    "use TBA",
    "x-y",
    "one",
    "two words",
    "a.b.c",
    "local",
    "remote",
    "never",
    "always",
    "one at a time",
    "later",
    "now",
    "ask the admin",
    "default.json",
    "use UTF-8",
    "src/<name>/file",
    "x &amp; y",
    "next week",
    "on",
    "off",
    "auto",
    "**green**",
    "[red](x)",
    "CLI",
    "JSON",
    "a = b",
    "UTC",
    "high",
    "as needed",
    "new orders",
]
REAL_CHOICES.extend(
    choice
    for core in CORES
    for choice in (f"status {core}", f"{core} label", f'"{core}" because cheap')
)


@pytest.mark.parametrize("prefix", ["default: ", ""])
@pytest.mark.parametrize(
    "choices, answered", [(OPEN_FORMS, False), (REAL_CHOICES, True)]
)
def test_shared_answer_table(prefix, choices, answered):
    assert len(set(choices)) >= 100
    wrong = []
    for choice in choices:
        text = f"Q: Which?\nA: {prefix}{choice}"
        entry = loop.question_entries(text)[0]
        if entry["answered"] != answered or bool(loop.defaults_of(text)) != (
            bool(prefix) and answered
        ):
            wrong.append(choice)
    assert not wrong, wrong
    if not answered:
        for choice in choices:
            answer = (
                f"default: {choice}, because cheap" if prefix else f"user: {choice}"
            )
            text = f"Q: Which?\nA: {answer}"
            assert not loop.question_entries(text, forms=True)[0]["answered"], answer


@pytest.mark.parametrize("prefix", ["", "default: "])
def test_undecided_answer_stops_brief(sb, prefix):
    sb.start_build()
    for answer in (
        "T.B.D.",
        "not decided yet",
        "undecided",
        "not sure",
        "to be decided later",
        "undetermined",
        "I am not sure",
        "to be discussed",
        "not decided so far",
        "unknown at this time",
    ):
        ask(sb, f"Q: Which?\nA: {prefix}{answer}\n")
        assert sb.run("brief").code == 3, answer


@pytest.mark.parametrize("prefix", ["default: ", ""])
def test_explicit_choices_with_reasons(prefix):
    choices = [
        '"not decided"',
        "`none yet`",
        "-",
        "~",
        "$",
        "*",
        "&",
        '"default"',
        '<input type="text">',
        '"because"',
        '"not because of this"',
        "'???'",
        '"<choice>"',
    ]
    wrong = [
        c
        for c in choices
        if not loop.question_entries(f"Q: Which?\nA: {prefix}{c}, because cheap")[0][
            "answered"
        ]
    ]
    assert not wrong, wrong
    for choice in choices:
        text = f"Q: Which?\nA: {prefix or 'user: '}{choice}, because cheap"
        assert loop.question_entries(text, forms=True)[0]["answered"], choice
