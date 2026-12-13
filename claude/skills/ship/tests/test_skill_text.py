"""Text checks for the ship skill: the brief a tester agent gets."""

from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "SKILL.md"
# The rules for every agent, with the two file-reading rules, and the answer limit.
EVERY_AGENT = (
    "read it whole, once.",
    "search first, then read only those lines.",
    "Read nothing twice.",
    "Fewer, fuller tool calls",
    "Keep tool output short",
    "The same error after about 10 calls: stop and report it.",
    "Return at most 15 lines; the details go to the report.",
)


LINT_RULE = (
    "Before every push (steps 2 and 5), run the lint commands the project's CI "
    "runs (in pipelinekit: the `lint` job of `.github/workflows/ci.yml`) "
    "locally, exactly as CI runs them. A lint error in lines this branch "
    "changed is fixed here; one that comes from a branch below is reported, "
    "not fixed here."
)


def test_every_push_is_linted_as_ci_does_first():
    text = " ".join(SKILL.read_text(encoding="utf-8").split())
    assert LINT_RULE in text


# The same words in the kit-builder agent: kit/tests/test_agents.py.
FOREGROUND_RULE = (
    "in the foreground with a timeout of at most 10 minutes; never sleep, "
    "poll or end the turn to wait for your own background job."
)


def test_long_commands_run_in_the_foreground():
    text = " ".join(SKILL.read_text(encoding="utf-8").split())
    assert (
        "Run long commands (the test suite, `ship.py wait`, `ship.py merge`) "
        + FOREGROUND_RULE
    ) in text
    # `merge` waits for CI too, by default for 30 minutes.
    assert (
        "Before `merge`, run `wait --timeout 540` until CI is done (again while "
        "it still runs), then `merge --timeout 540`: each returns within that "
        "limit."
    ) in text
    assert "While CI runs longer" not in text


def read_tester_brief() -> str:
    text = SKILL.read_text(encoding="utf-8")
    return text.split("\n## Tester brief\n", 1)[1].split("\n## ", 1)[0]


def test_the_tester_brief_gives_the_rules_for_every_agent():
    brief = read_tester_brief()
    for words in EVERY_AGENT:
        assert words in brief, words
