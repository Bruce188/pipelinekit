"""Side session instructions in the template, resume reminder, /kit and docs."""

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SETTING = "archives a session when its pull request closes"
LIST = "docs/loops/sessions-<name>.md"
# The rule is loaded in every session, so it stays short.
MAX_RULE = 4200  # bytes
# State -> what its row must say, in the template and on the page.
STATES = {
    "Working": r"Leaves? it alone",
    "Merged, closed or result delivered": r"archives? it, starts? the next issue",
    "Pull request open": r"checks, review, merge",
    "Stopped before it was done": r"next step once.*fresh session from the issue",
    "Waiting for the user": r"in one list, and pass(es)? the answer on",
    "Waiting for something else": r"picks? it up when that is over",
    "No longer needed": r"Says? so in the issue and archives? it",
}


def read(rel):
    return (REPO / rel).read_text(encoding="utf-8")


def flat(text):
    return " ".join(text.split())


def section(text, heading):
    match = re.search(rf"^## {heading}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, heading
    return match.group(1)


def rule():
    return section(read("claude/CLAUDE.md.template"), "Side sessions")


def states(text):
    """The rows of the state table: state -> action."""
    rows = re.findall(r"^\| (.+?) \| (.+) \|$", text, re.M)
    return {k: v for k, v in rows if k != "State"}


def resume_note():
    tree = ast.parse(read("claude/hooks/session-check.py"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "RESUMED":
            return ast.literal_eval(node.value)
    raise AssertionError("no RESUMED")


def test_template_has_the_side_session_rule():
    headings = re.findall(r"^## (.+)$", read("claude/CLAUDE.md.template"), re.M)
    i = headings.index("Side sessions")
    assert headings[i - 1].startswith("GitHub")
    assert "Deploy platforms" in headings[i + 1 :]


def test_the_rule_stays_short():
    assert len(rule().encode()) <= MAX_RULE


def test_one_issue_gets_one_session_with_its_own_branch():
    text = flat(rule())
    for phrase in (
        "find or create its issue (goal, acceptance criteria, decisions made)",
        "start one session for it",
        "give the user one line that links both",
        "its own worktree and branch",
        "ends in one pull request (or one stack) or one stated result",
        "Issues that touch the same files run one after another",
    ):
        assert phrase in text, phrase


def test_a_started_session_starts_none_itself():
    # Every session loads this rule, so without this each one would start another.
    text = flat(rule())
    assert "Its first message names the issue and says it is the session for it" in text
    assert "builds the issue itself and starts none" in text


def test_small_work_starts_no_session():
    text = flat(rule())
    assert "No session for a quick question (answer it here)" in text
    assert "a small fix (do it here)" in text
    assert "it writes issues and decisions, and builds nothing" in text


def test_the_limit_and_the_line_that_changes_it():
    for text in (flat(rule()), flat(read("docs-source/sessions.md"))):
        assert "At most 3" in text
        assert "`Side sessions: N`" in text
        assert "by priority" in text


def test_every_state_has_one_action_in_the_rule_and_on_the_page():
    for text in (rule(), read("docs-source/sessions.md")):
        found = states(text)
        assert len(found) == len(STATES)
        for state, action in STATES.items():
            row = [k for k in found if k.startswith(state)]
            assert len(row) == 1, state
            assert re.search(action, found[row[0]]), state


def test_a_stopped_session_is_picked_up_from_its_issue():
    (row,) = [v for k, v in states(rule()).items() if k.startswith("Stopped")]
    assert "write what is done and what is left in the issue" in row
    assert "start a fresh session from the issue" in row
    assert row.index("next step once") < row.index("what is left in the issue")


def test_the_list_is_a_file_and_is_gone_through_at_fixed_moments():
    text = flat(rule())
    assert f"`{LIST}`" in text
    for moment in (
        "when a session reports",
        "before you start one",
        "before you end a turn",
        "when this session is opened again",
    ):
        assert moment in text, moment
    assert "real state from the tools" in text
    assert "docs/loops/" in read("claude/config/never-stage.txt").splitlines()


def test_a_quiet_session_is_noticed():
    text = flat(rule())
    assert "never just idle" in text
    assert "schedule one check within the hour" in text
    assert "never a waiting loop" in text


def test_archiving_loses_no_work():
    text = flat(rule())
    assert "Before archiving, commit and push what is left" in text
    assert "to the session's branch" in text
    assert "What cannot be pushed: name it in the issue and keep a copy" in text


def test_what_is_never_archived():
    text = flat(rule())
    assert "Never archive one the user opened, a pinned one or a running one" in text
    assert "also one the user typed in, unless they asked to keep it" in text
    assert "the user drove themself" not in text


def test_an_answer_passes_on_no_approval():
    for text in (flat(rule()), resume_note()):
        assert "what needed the user's yes still needs it" in text
    page = flat(read("docs-source/sessions.md"))
    assert "what needed your yes still needs it" in page


def test_without_the_tools_nothing_is_said():
    text = flat(rule())
    assert "the tools that start, list, message and archive sessions" in text
    assert "Without them, as in the CLI, skip this section" in text
    assert "say nothing about it" in text


def test_hook_and_template_agree():
    text, note = flat(rule()), resume_note()
    for phrase in (
        LIST,
        "one the user opened, a pinned one or a running one",
        "next step once",
        "as in the CLI",
    ):
        assert phrase in note and phrase in text, phrase


def test_the_page_names_the_projects_line_and_the_list():
    page = flat(read("docs-source/sessions.md"))
    for phrase in (
        f"`{LIST}`",
        "one line that links both",
        "A quick question",
        "a small fix",
        "startup|resume",
        "PIPELINEKIT_SESSION_CHECK=0",
        "In the CLI and anywhere else without the tools",
        "Claude skips this rule silently",
        "Claude says nothing",
        SETTING,
    ):
        assert phrase in page, phrase


def test_kit_mentions_the_desktop_setting_even_when_healthy():
    steps = section(read("claude/skills/kit/SKILL.md"), "How to answer")
    first = re.search(r"^1\. (.*)$", steps, re.M).group(1)
    assert "step 8" in first and first.endswith("and stop.")
    last = re.search(r"^8\. (.*)$", steps, re.M).group(1)
    assert SETTING in last and "extra" in last


def test_sessions_page_is_published():
    assert "[Sessions](sessions.html)" in read("docs-source/index.md")
    page = read("documentation/sessions.html")
    assert "<h1>Side sessions</h1>" in page
    for state in STATES:
        assert f"<td>{state}" in page, state


def test_hook_tables_cover_both_events():
    for path in ("README.md", "docs-source/hooks.md"):
        assert "| `session-check.py` | SessionStart `startup`, `resume` |" in read(path)
