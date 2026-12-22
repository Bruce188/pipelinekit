"""Every skill's tests folder runs in CI."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"


def runner_lines(text=None):
    """The lines that run pytest or bash, with YAML comments taken off."""
    if text is None:
        text = WORKFLOW.read_text(encoding="utf-8")
    code = (re.sub(r"(^|\s)#.*", "", line).rstrip() for line in text.splitlines())
    runs = (line for line in code if not re.match(r"\s*(-\s*)?name:", line))
    return [line for line in runs if re.search(r"\b(pytest|bash)\b", line)]


def test_a_comment_does_not_count_as_a_run():
    text = (
        "      # python -m pytest claude/skills/judge-loop/tests\n"
        "      - run: python -m pytest -q claude/skills/kit/tests  # the kit\n"
        "      - name: pytest of claude/skills/ship/tests\n"
        "        name: bash claude/skills/ship/tests\n"
    )
    assert runner_lines(text) == [
        "      - run: python -m pytest -q claude/skills/kit/tests"
    ]


def test_every_skill_tests_folder_runs_in_ci():
    folders = sorted((REPO / "claude" / "skills").glob("*/tests"))
    assert folders, "no claude/skills/*/tests folder found"
    lines = runner_lines()
    missing = []
    for folder in folders:
        rel = folder.relative_to(REPO).as_posix()
        pattern = re.compile(r"(?<![\w./-])" + re.escape(rel) + r"(?=/|\s|$)")
        if not any(pattern.search(line) for line in lines):
            missing.append(rel)
    assert not missing, (
        "tests folders no line of .github/workflows/ci.yml runs with pytest "
        f"or bash: {missing}"
    )


def trigger_block(name, text=None):
    """The lines nested under one trigger of the workflow's `on:` block."""
    if text is None:
        text = WORKFLOW.read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"  {name}:", line))
    block = []
    for line in lines[start + 1 :]:
        if line.strip() and not line.startswith("    "):
            break
        block.append(line)
    return block


def test_a_branch_filter_under_pull_request_is_seen():
    text = "on:\n  pull_request:\n    branches:\n      - main\n  schedule:\n"
    assert any("branches" in line for line in trigger_block("pull_request", text))


def test_pull_requests_to_any_base_run_ci():
    block = trigger_block("pull_request")
    assert not any(re.match(r"\s*branches(-ignore)?:", line) for line in block), (
        "a branch filter under pull_request skips stacked pull requests (#453)"
    )
    assert any(re.match(r"\s*- main$", line) for line in trigger_block("push"))
