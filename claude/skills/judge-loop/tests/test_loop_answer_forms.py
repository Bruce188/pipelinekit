"""Questions as the planner leaves them for the session."""

import pytest


@pytest.mark.parametrize("answer", ["user: <reply>", "default: 409, because TBD"])
def test_unfilled_answers_stop_the_brief(sb, answer):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text(f"Q: Status?\nA: {answer}\n")
    run = sb.run("brief")
    assert run.code == 3 and "questions.md line 2" in run.out


def test_long_question_keeps_the_default_visible(sb):
    sb.start_build()
    choice = "409, because the shared handler uses it"
    question = "Which status for " + "a conflict in " * 24 + "the last step?"
    (sb.loopdir() / "questions.md").write_text(f"Q: {question}\nA: default: {choice}\n")
    for command in ("brief", "status"):
        assert choice in sb.run(command).out
