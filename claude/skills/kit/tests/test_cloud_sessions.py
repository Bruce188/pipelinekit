"""Cloud sessions: the rule, the brief, the page and the lines /kit shows."""

import re
import subprocess

import pytest
from check_fixtures import KIT, REPO, check
from test_side_sessions import flat, read, resume_note, rule, section, states

BRIEF = "claude/skills/kit/cloud-brief.md"


def page():
    return flat(read("docs-source/sessions.md"))


def template():
    """The text to fill in and send: the one code block of the brief file."""
    (block,) = re.findall(r"^````text\n(.*?)^````$", read(BRIEF), re.M | re.S)
    return block


# ---------------------------------------------------------------- the rule


def test_an_issue_runs_in_the_cloud_by_default_when_it_can():
    text = flat(rule())
    for phrase in (
        "It runs in a cloud session when you have a tool that starts one",
        "the project and the branch it starts from are on GitHub",
        "no secret, key, live data, running service or device of this computer",
        "Otherwise it runs on this computer",
        "Money, credentials and production access stay here",
    ):
        assert phrase in text, phrase


def test_one_line_says_where_it_runs_and_why_not_in_the_cloud():
    text = flat(rule())
    assert "one line that links both and says where it runs" in text
    assert "and that line says why" in text


def test_the_switch_is_named_in_the_rule_and_on_the_page():
    for text in (flat(rule()), page()):
        assert "`Cloud: off`" in text
        assert "`Cloud: not <paths>`" in text


def test_the_computing_stays_off_this_computer():
    text = flat(rule())
    assert "builds, fix passes and the project's tests run in the cloud session" in text
    assert "The acceptance test and the judges run where the main session runs" in text
    assert "whatever a rule above or a skill says" in text
    assert "read the CI result of the pushed commit" in text
    assert "the merge with its gates" in text


def test_work_is_called_running_once_it_has_started():
    text = flat(rule())
    assert "Say it runs only once the tools show it started" in text
    assert "say why and what the user can do, and build here" in text


def test_a_cloud_branch_without_a_message_is_noticed():
    (row,) = [v for k, v in states(rule()).items() if k.startswith("Pull request open")]
    assert "Open the pull request if there is none" in row
    assert "can finish without a message" in flat(rule())
    assert "can finish without a message" in resume_note()


def test_the_rule_names_the_brief_and_the_install_has_it(kit):
    assert "`${CLAUDE_HOME}/skills/kit/cloud-brief.md`" in rule()
    installed = kit["home"] / "skills" / "kit" / "cloud-brief.md"
    assert installed.read_text() == read(BRIEF)
    assert f"{kit['home']}/skills/kit/cloud-brief.md" in (
        (kit["home"] / "CLAUDE.md").read_text()
    )


# ---------------------------------------------------------------- the brief


def test_the_brief_has_every_part():
    text = template()
    for part in (
        "Issue:",
        "Start from:",
        "New branch:",
        "Files:",
        "Checks:",
        "Commits:",
        "Done when:",
        "Limits:",
    ):
        assert re.search(rf"^{part}", text, re.M), part


def test_the_brief_carries_the_limits():
    limits = flat(template().split("Limits:", 1)[1])
    for limit in (
        "Push only the new branch or branches named above",
        "never the base branch or another existing branch",
        "No force push",
        "no pull request",
        "no merge",
        "no change to settings",
        "no secrets",
    ):
        assert limit in limits, limit


def test_the_session_gets_the_rule_for_a_branch_name_of_the_app():
    text = flat(template())
    assert (
        "If the app gave this session a branch name of its own, that one takes the "
        "place of the new branch: push it, and name it in your last message"
    ) in text
    assert "or the one the app gave you" in flat(template().split("Limits:", 1)[1])


def test_the_brief_can_carry_a_stack():
    text = flat(template())
    for phrase in (
        "<for a stack, each issue in full, bottom first>",
        "<for a stack, one branch per issue, bottom first, each made from the one "
        "before it>",
        "In a stack, a change to a lower branch is merged up, never rebased",
        "no merge but that",
        "each branch with its last commit",
    ):
        assert phrase in text, phrase
    assert "as one stack in one session, whose brief names its branches" in flat(rule())
    assert "one pull request per branch, bottom-up" in flat(read(BRIEF))


def test_the_rule_hands_the_brief_to_a_session_that_can_start_one():
    text = flat(rule())
    assert "or can hand its brief to a session that has one" in text


def test_the_brief_names_its_session_and_starts_no_other():
    assert "You are the session for this issue" in flat(template())
    assert "start no other session" in flat(template())


def test_the_brief_says_what_to_do_when_no_session_starts():
    text = flat(section(read(BRIEF), "When it does not start"))
    assert "hand the filled-in brief to a session that has one" in text
    assert "never both" in text


def test_no_secret_goes_into_the_brief():
    text = flat(read(BRIEF))
    assert "Name a secret, never write its value" in text


# ---------------------------------------------------------------- the page


def test_the_page_covers_cloud_sessions():
    text = page()
    for phrase in (
        "What a cloud session can see",
        "same usage allowance",
        "building, tests and fix passes",
        "`~/.claude`",
        "has not been pushed",
        "without the tools to start cloud sessions",
    ):
        assert phrase in text, phrase


# ---------------------------------------------------------------- /kit


def session_lines(out):
    part = out.partition("\nSessions\n")[2]
    lines = []
    for line in part.splitlines():
        if not line.startswith("  "):
            break
        lines.append(line.strip())
    return lines


def repo_with(kit, path, text):
    subprocess.run(["git", "init", "-q", str(path)], check=True, env=kit["env"])
    (path / "CLAUDE.md").write_text(text)
    return path


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("Cloud: off\n", "Cloud: off (CLAUDE.md:1)"),
        ("# P\n\n- cloud: OFF\n", "Cloud: off (CLAUDE.md:3)"),
        ("Cloud: not src/pay/, *.sql\n", "Cloud: not src/pay/, *.sql (CLAUDE.md:1)"),
        ("Cloud: off\nCloud: not a/\n", "Cloud: off (CLAUDE.md:1)"),
        ("# P\n", "Cloud: no line, issues are built in the cloud when they can be"),
        (
            "```\nCloud: off\n```\n",
            "Cloud: no line, issues are built in the cloud when they can be",
        ),
    ],
)
def test_kit_shows_the_cloud_line(kit, tmp_path, text, line):
    rc, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, text))
    assert rc == 0, out
    assert f"[info] {line}" in session_lines(out)


@pytest.mark.parametrize("value", ["never", "not", "off for now", ""])
def test_kit_names_a_cloud_line_it_cannot_read(kit, tmp_path, value):
    _, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, f"Cloud: {value}\n"))
    assert (
        "[info] Cloud: CLAUDE.md:1 is not used, its value is neither off nor "
        "not <paths>" in session_lines(out)
    )
    assert (
        "[info] Cloud: no valid line, issues are built in the cloud when they can be"
        in session_lines(out)
    )


def test_kit_names_each_ignored_session_line(kit, tmp_path):
    text = (
        "Cloud: not src/\nCloud: off\nCloud: not test/\n"
        "Side sessions: 2\nSide sessions: 5\nCloud sessions: 7\nCloud sessions: 09\n"
    )
    _, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, text))
    lines = session_lines(out)
    for line in (
        "Cloud: not src/ (CLAUDE.md:1)",
        "Side sessions: 2 (CLAUDE.md:4)",
        "Cloud sessions: 7 (CLAUDE.md:6)",
        "Cloud: off (CLAUDE.md:2) ignored",
        "Cloud: not test/ (CLAUDE.md:3) ignored",
        "Side sessions: 5 (CLAUDE.md:5) ignored",
        "Cloud sessions: 09 (CLAUDE.md:7) ignored",
    ):
        assert f"[info] {line}" in lines


def test_kit_suggests_session_spellings_only_for_settings(kit, tmp_path):
    text = """Clowd: off
- Side session: 2
Cloudsessions: 4
Clowd: off to a good start.
We use Side session: 3
<!--
Clowd: off
-->
```
Cloudsessions: 1
```
    Side session: 3
#Cloud: off
Loud: off
Cloudy: off
Clout: not much
Clould: off
Cloud session: 4
Clodu: off
Clod: off
Clouds: off
Aloud: off
"""
    _, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, text))
    lines = session_lines(out)
    assert [line for line in lines if "not understood" in line] == [
        "[info] CLAUDE.md:1 Clowd: not understood, use Cloud:",
        "[info] CLAUDE.md:2 Side session: not understood, use Side sessions:",
        "[info] CLAUDE.md:3 Cloudsessions: not understood, use Cloud sessions:",
        "[info] CLAUDE.md:17 Clould: not understood, use Cloud:",
        "[info] CLAUDE.md:18 Cloud session: not understood, use Cloud sessions:",
        "[info] CLAUDE.md:19 Clodu: not understood, use Cloud:",
    ]
    assert sum("no valid line" in line for line in lines) == 3


def test_misplaced_colon_is_reported_but_not_read(kit, tmp_path):
    repo = repo_with(kit, tmp_path, "Cloud : off\nCloud: not src/\n")
    _, out = check(kit, "--quick", cwd=repo)
    lines = session_lines(out)
    assert "[info] CLAUDE.md:1 Cloud: remove the space before the colon" in lines
    assert "[info] Cloud: not src/ (CLAUDE.md:2)" in lines


def test_session_sentences_give_the_same_report_as_an_empty_file(kit, tmp_path):
    repo = repo_with(kit, tmp_path, "")
    _, empty = check(kit, "--quick", cwd=repo)
    sentences = [
        f"{name} {rest}"
        for name in ("Cloud", "Side sessions", "Cloud sessions")
        for rest in (
            "not needed here.",
            "not available?",
            "not available yet",
            "not enabled by default.",
            "not recommended for v1.2.",
            "not used in CI/CD.",
            "off by default.",
            "on request only.",
            "2 or more at once.",
            "3. That was the old limit.",
            "can wait until tomorrow.",
            "work well here.",
        )
    ]
    (repo / "CLAUDE.md").write_text("\n".join(sentences))
    _, out = check(kit, "--quick", cwd=repo)
    assert session_lines(out) == session_lines(empty)


def test_missing_colon_with_case_and_optional_period(kit, tmp_path):
    settings = [
        ("Cloud", ["off", "on", "not src/ test/", "not *.sql", "not file.txt"]),
        ("Side sessions", ["1", "09", "99"]),
        ("Cloud sessions", ["1", "09", "99"]),
    ]
    text, expected = [], []
    for name, values in settings:
        for value in values:
            for ending in ("", "."):
                text.append(f"{name.swapcase()}\t{value.swapcase()}{ending}")
                expected.append(
                    f"[info] CLAUDE.md:{len(text)} missing colon after {name}"
                )
    _, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, "\n".join(text)))
    lines = session_lines(out)
    assert [line for line in lines if "missing colon" in line] == expected
    assert sum("no valid line" in line for line in lines) == 3


def test_missing_colon_needs_a_whole_valid_value(kit, tmp_path):
    text = """Cloud off
Side sessions 2
Cloud sessions 09
Cloud not src/ test/
Cloud off by default.
Side sessions 2 or more
Cloud sessions 100
Cloud computing is useful.
"""
    _, out = check(kit, "--quick", cwd=repo_with(kit, tmp_path, text))
    lines = session_lines(out)
    assert [line for line in lines if "missing colon" in line] == [
        "[info] CLAUDE.md:1 missing colon after Cloud",
        "[info] CLAUDE.md:2 missing colon after Side sessions",
        "[info] CLAUDE.md:3 missing colon after Cloud sessions",
        "[info] CLAUDE.md:4 missing colon after Cloud",
    ]
    assert sum("no valid line" in line for line in lines) == 3


def test_the_project_wins_over_the_users_own_line(kit, tmp_path):
    with (kit["home"] / "CLAUDE.md").open("a") as f:
        f.write("\nCloud: off\n")
    repo = repo_with(kit, tmp_path, "# P\n")
    _, out = check(kit, "--quick", cwd=repo)
    (line,) = [x for x in session_lines(out) if "Cloud: " in x]
    assert re.fullmatch(r"\[info\] Cloud: off \(~/\.claude/CLAUDE\.md:\d+\)", line)
    (repo / "CLAUDE.md").write_text("Cloud: not a/\n")
    _, out = check(kit, "--quick", cwd=repo)
    assert "[info] Cloud: not a/ (CLAUDE.md:1)" in session_lines(out)


def test_outside_a_repository_there_is_no_session_part(kit, tmp_path):
    (tmp_path / "CLAUDE.md").write_text("Cloud: off\n")
    _, out = check(kit, "--quick", cwd=tmp_path)
    assert session_lines(out) == []


def test_kit_works_without_the_judge_loop(kit, tmp_path):
    script = "import sys; sys.path.insert(0, sys.argv[1]); import check_sessions as s\n"
    script += "s.PARSER = 'none'; print(s.markdown_lines())"
    p = subprocess.run(
        ["python3", "-c", script, str(KIT)], capture_output=True, text=True
    )
    assert p.stdout.strip() == "None", p.stderr


def test_kit_answers_with_a_session_line_the_project_sets():
    steps = section(read("claude/skills/kit/SKILL.md"), "How to answer")
    for number in (1, 4):
        step = re.search(rf"^{number}\. (.*)$", steps, re.M).group(1)
        assert "Sessions" in step and "CLAUDE.md" in step


def test_the_docs_name_the_section():
    for rel in ("claude/skills/kit/SKILL.md", "docs-source/self-check.md"):
        assert re.search(r"^\| Sessions \|.*`Cloud: off`", read(rel), re.M), rel
    assert (REPO / "documentation" / "sessions.html").read_text().count("Cloud: off")
