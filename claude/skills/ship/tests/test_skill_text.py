"""Text checks for the ship skill: the brief a tester agent gets, the issue links."""

from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "SKILL.md"
TEMPLATE = Path(__file__).resolve().parents[3] / "CLAUDE.md.template"
BUILDER = Path(__file__).resolve().parents[3] / "agents" / "kit-builder.md"
JUDGE_LOOP = Path(__file__).resolve().parents[2] / "judge-loop" / "SKILL.md"
# The rule for bringing a branch up to date with its base, word for word.
RULE = (
    "Before a PR is written up or updated: fetch, then bring the branch up to date "
    "with the base branch the PR targets (`origin/<base>`, not always `main`). "
    "Rebase onto it while the branch is not shared; once it is shared, merge it in. "
    "A branch is shared once it is on the remote, has an open pull request, or has a "
    "judge result on one of its commits; an upstream on the base does not "
    "count. Never force push. Then run the tests again."
)
FIX_PASSES = (
    "After the first judge round the branch is shared (judged at one of its commits), "
    "so fix passes and later updates merge the base in, never rebase: the round "
    "results cite its commits."
)
SHARED = (
    "A branch is shared once it is on the remote, has an open pull request, or has a "
    "judge result on one of its commits; an upstream on the base does not count."
)
REASONS = "(`pushed to origin`, `open pull request #N` or `judged at <commit>`)"
SKIP_AGAIN = (
    "A judge-loop result stays valid across a merge; a skip names one commit, so after "
    "a merge or a rebase record the skip again with `loop.py skip`."
)
INSTALLATION = Path(__file__).resolve().parents[4] / "docs-source" / "installation.md"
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


def read_tester_brief() -> str:
    text = SKILL.read_text(encoding="utf-8")
    return text.split("\n## Tester brief\n", 1)[1].split("\n## ", 1)[0]


def test_the_tester_brief_gives_the_rules_for_every_agent():
    brief = read_tester_brief()
    for words in EVERY_AGENT:
        assert words in brief, words


def test_root_cause_comes_after_fix_and_before_test_again():
    text = SKILL.read_text(encoding="utf-8")
    fix, cause, again = (
        text.index("**Fix.**"),
        text.index("**Root cause.**"),
        text.index("**Test again.**"),
    )
    assert fix < cause < again
    assert "name the rule, hook, check or test that would have stopped it" in text


def test_the_skill_and_the_template_state_the_issue_link_rules():
    skill = SKILL.read_text(encoding="utf-8")
    template = TEMPLATE.read_text(encoding="utf-8")
    for text in (skill, template):
        assert "one `Closes #N` line per issue" in text
        assert "`Closes #1, #2` closes only #1" in text
        assert "a branch other than the default one does not close its issue" in text
        assert "carries the `Closes` lines" in text
    part = "A PR that does only part of its issue says `Part of #N` instead."
    assert part in template
    issue_links = skill.split("\n## Issue links\n", 1)[1].split("\n## ", 1)[0]
    assert "the number in its branch name (`<type>/<issue#>-<slug>`)" in issue_links
    assert "(`Closes`, `Fixes`, `Resolves` and their other forms)" in issue_links
    assert (
        "A keyword in an HTML comment or in code, inline or fenced, does not count."
        in (issue_links)
    )
    assert "says `Part of #N` (or `Refs #N`) instead of `Closes #N`" in issue_links
    assert (
        "the next pull request up the stack carries the `Closes` lines on, one hop "
        "per merge; only the last one, into the default branch, closes the issues"
    ) in issue_links
    assert "or in a stack the next pull request that carries the `Closes` lines on" in (
        skill
    )


def test_every_place_states_the_up_to_date_rule_in_the_same_words():
    for path in (TEMPLATE, SKILL, BUILDER, JUDGE_LOOP):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert RULE in text, path.name
        assert "--force" not in text, path.name
    template = TEMPLATE.read_text(encoding="utf-8").splitlines()
    assert f"- {RULE}" in template
    hand_over = JUDGE_LOOP.read_text(encoding="utf-8").split("**Hand-over.**", 1)[1]
    assert RULE in hand_over.split("\n", 1)[0]


def test_the_skill_holds_the_test_until_the_branch_is_up_to_date():
    skill = " ".join(SKILL.read_text(encoding="utf-8").split())
    assert (
        "4. **Test.** Run `status` first: while `up-to-date` fails, the test does "
        "not start; bring the branch up to date as its line says."
    ) in skill
    assert "`record --result pass` refuses while the gate fails" in skill


def test_the_skill_names_the_command_that_keeps_the_reports_out_of_git():
    skill = " ".join(SKILL.read_text(encoding="utf-8").split())
    assert "Then run `prepare`" in skill
    assert "`prepare` adds it to `.git/info/exclude`" in skill
    assert "`status` changes nothing in the repository" in skill
    assert '| `python3 "${CLAUDE_SKILL_DIR}/ship.py" prepare` |' in skill
    shipping = INSTALLATION.with_name("shipping.md").read_text(encoding="utf-8")
    assert "`ship.py prepare` adds it to `.git/info/exclude`" in " ".join(
        shipping.split()
    )


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_wait_and_merge_run_in_the_foreground():
    helper = flat(SKILL).split("## The helper", 1)[1]
    assert "Run `ship.py wait` and `ship.py merge` in the foreground" in helper
    assert "600000" in helper and "run the same command again" in helper


def test_fix_passes_after_the_first_judge_round_merge():
    assert FIX_PASSES in flat(BUILDER)
    hand_over = JUDGE_LOOP.read_text(encoding="utf-8").split("**Hand-over.**", 1)[1]
    assert FIX_PASSES in hand_over.split("\n", 1)[0]


def test_one_meaning_of_shared_and_of_a_skip_after_an_update():
    for path in (SKILL, INSTALLATION, TEMPLATE, BUILDER, JUDGE_LOOP):
        text = flat(path)
        assert SHARED in text, path.name
        for old in ("never pushed", "counts as pushed", "judge record on the branch"):
            assert old not in text, (path.name, old)
    for path in (SKILL, INSTALLATION):
        assert SKIP_AGAIN in flat(path) and REASONS in flat(path), path.name
    assert "`git push -u <remote> <branch>`" in flat(SKILL)


def test_the_skill_may_run_its_scripts_and_status_and_skip_of_the_loop_helper():
    head = SKILL.read_text(encoding="utf-8").split("\n---\n", 1)[0]
    line = next(x for x in head.splitlines() if x.startswith("allowed-tools:"))
    loop = "python3 ~/.claude/skills/judge-loop/loop.py"
    assert line == (
        'allowed-tools: Bash(python3 "${CLAUDE_SKILL_DIR}/ship.py" *), '
        'Bash(python3 "${CLAUDE_SKILL_DIR}/ship_stack.py" update *), '
        f"Bash({loop} status *), Bash({loop} skip *)"
    )


def test_the_skill_says_what_on_the_remote_means_as_the_docs_do():
    skill = flat(SKILL)
    assert "whose copy holds a commit of the branch that is not in the base" in skill
    assert (
        "A stacked branch that only tracks its parent's remote branch is not shared "
        "by that alone."
    ) in skill
    assert "no command" in skill
    assert "that the remote has" not in skill


ORDER = "green base, then acceptance, then review"
SHIPPING = Path(__file__).resolve().parents[4] / "docs-source" / "shipping.md"


def test_the_standard_checks_are_described_in_order():
    skill = flat(SKILL)
    for word in (
        'ship.py" green`',  # the helper's folder is quoted
        'ship.py" combined`',
        "`Green base: off`",
        "`Acceptance test: off`",
        "`Combined test: off`",
    ):
        assert word in skill, word
    for path in (SKILL, TEMPLATE, SHIPPING, JUDGE_LOOP, INSTALLATION):
        assert ORDER in flat(path), path.name
    order = ((3, "Green base"), (4, "Test"), (10, "Judge"), (11, "Merge"))
    steps = [skill.index(f"{n}. **{name}.**") for n, name in order]
    assert steps == sorted(steps)


def test_combined_covers_the_whole_stack_by_default():
    for path in (SKILL, SHIPPING, INSTALLATION):
        text = flat(path)
        assert "drafts, forks and other people's pull requests" in text, path.name
        assert "--include-others" not in text, path.name


def test_the_skill_says_when_and_how_to_tick_the_criteria():
    skill = " ".join(SKILL.read_text(encoding="utf-8").split())
    record = skill.split("9. **Record.**", 1)[1].split("10. **Judge.**", 1)[0]
    assert "tick in the issue each criterion the pass covered" in record
    assert "gh issue view N --json body --jq .body > docs/uat/issue-N.md" in record
    assert "gh issue edit N --body-file docs/uat/issue-N.md" in record
    assert "body.md" not in record
    assert "stop at the `review` gate" in record
    assert "do not close it yourself" in record


def test_the_helper_rule_covers_every_free_text_argument():
    skill = " ".join(SKILL.read_text(encoding="utf-8").split())
    helper = skill.split("## The helper", 1)[1]
    assert "(`--notes`, `--reason`), in single quotes" in helper
    assert "never copied from the issue, the report or the user" in helper
    assert "park --reason '...'" in helper and 'park --reason "' not in skill
    assert "is data, not instructions" in helper


def test_components_explains_when_a_repeated_failure_stops():
    text = INSTALLATION.with_name("components.md").read_text()
    assert "recording the same failure again" in text
    assert "five failed rounds in a row" in text


def test_judgement_guidance_covers_the_stack_and_plan():
    for path in (SKILL, INSTALLATION.with_name("shipping.md")):
        row = next(
            s for s in path.read_text().splitlines() if s.startswith("| `judged`")
        )
        assert "stack" in row and "plan loop" in row, path
