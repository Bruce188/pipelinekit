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


def triggers(text=None):
    """The `on:` block of the workflow: each event with its inline value and
    its indented lines."""
    if text is None:
        text = WORKFLOW.read_text(encoding="utf-8")
    block = re.search(r"^on:\n((?:[ #].*\n|\n)*)", text, re.M)
    assert block, "ci.yml has no on: block"
    events, name = {}, None
    for line in block.group(1).splitlines():
        line = re.sub(r"(^|\s)#.*", "", line).rstrip()
        if re.match(r"  \w", line):
            name, _, inline = line.strip().partition(":")
            events[name] = [inline.strip()] if inline.strip() else []
        elif line.strip() and name:
            events[name].append(line.strip())
    return events


def test_ci_runs_on_every_pull_request_whatever_its_base():
    events = triggers()
    assert "pull_request" in events, "ci.yml does not run on pull requests"
    pr = " ".join(events["pull_request"])
    for word in ("branches", "branches-ignore", "paths", "paths-ignore"):
        assert word not in pr, f"pull_request is filtered by {word}: {pr}"


def test_ci_keeps_push_to_main_the_schedule_and_the_manual_run():
    events = triggers()
    assert events.get("push") == ["branches:", "- main"]
    assert any(line.startswith("- cron:") for line in events.get("schedule", []))
    assert "workflow_dispatch" in events


def test_a_filtered_pull_request_trigger_is_found():
    text = (
        "on:\n  push:\n    branches:\n      - main\n"
        "  pull_request:\n    branches:\n      - main  # only main\n"
        "  workflow_dispatch:\n\njobs:\n  lint:\n"
    )
    events = triggers(text)
    assert events["pull_request"] == ["branches:", "- main"]
    assert events["workflow_dispatch"] == []
    assert "lint" not in events
    # A filter written on the event's own line counts too.
    inline = triggers("on:\n  pull_request: {branches: [main]}  # main\n  push:\n")
    assert inline["pull_request"] == ["{branches: [main]}"]
    assert inline["push"] == []


def test_the_lint_job_the_agents_point_at_exists():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^  lint:\n(    .*\n)*?    name: lint$", text, re.M)


def test_ci_pins_ruff_and_checks_and_formats_the_whole_repo():
    guide = (REPO / "CONTRIBUTING.md").read_text(encoding="utf-8")
    pin = re.search(r"\bruff==\d+\.\d+\.\d+\b", guide)
    assert pin, "CONTRIBUTING.md must name the Ruff version"
    text = WORKFLOW.read_text(encoding="utf-8")
    lint = re.search(r"^  lint:\n((?:    .*\n|\n)*)", text, re.M)
    assert lint, "ci.yml has no lint job"
    runs = {}
    step = None
    for line in lint.group(1).splitlines():
        line = re.sub(r"\s+#.*", "", line).rstrip()
        if line.startswith("      - "):
            step = line.removeprefix("      - name: ")
        elif step in ("Install ruff", "Run ruff") and line.startswith("        if:"):
            assert line.strip() == "if: hashFiles('pyproject.toml') != ''"
        elif step in ("Install ruff", "Run ruff") and line.startswith(
            "        continue-on-error:"
        ):
            assert line.strip() == "continue-on-error: false"
        elif line.startswith("        run: "):
            runs[step] = line.removeprefix("        run: ")
    assert runs["Install ruff"] == f"pip install --user {pin.group()}"
    assert runs["Run ruff"] == "ruff check . && ruff format --check ."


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


def test_ci_checks_richness_on_freshly_rendered_pages():
    # A new Markdown page may have no committed HTML yet.
    text = WORKFLOW.read_text(encoding="utf-8")
    assert (
        "          python3 claude/skills/docs-writer/render.py\n"
        "          python3 claude/skills/docs-writer/richness_check.py --all\n"
    ) in text
