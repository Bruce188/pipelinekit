"""Questions as the planner leaves them for the session."""

import pytest


@pytest.mark.parametrize("answer", ["user: <reply>", "default: 409, because TBD"])
def test_unfilled_answers_stop_the_brief(sb, answer):
    sb.start_build()
    (sb.loopdir() / "questions.md").write_text(f"Q: Status?\nA: {answer}\n")
    run = sb.run("brief")
    assert run.code == 3 and "questions.md line 2" in run.out
