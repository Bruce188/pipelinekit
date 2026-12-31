"""Keep the judge-loop entry point small and its conditional instructions reachable."""

from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / "SKILL.md"


def test_skill_budget():
    raw = SKILL.read_bytes()
    assert len(raw) < 45_000
    assert len(raw.splitlines()) < 1_500


@pytest.mark.parametrize(
    "name",
    ("STACKS", "SWEEP", "T3", "BUDGET", "CLOSED-LIST", "READS", "LIMITS"),
)
def test_skill_requires_each_reference(name):
    file = f"{name}.md"
    pointers = [
        line for line in SKILL.read_text(encoding="utf-8").splitlines() if file in line
    ]
    assert pointers
    for line in pointers:
        assert "read" in line.lower() and "before" in line.lower()
    assert SKILL.with_name(file).is_file()


def test_disabled_loop_has_no_reading_step(sb):
    sb.sweep = True
    sb.on_base("CLAUDE.md", "Judge loop: off\n")
    sb.change()
    run = sb.run("start", "build")
    assert run.code == 0 and run.last.endswith("Next: work without it."), run


def test_abandon_cancels_the_waiting_sweep(sb):
    import json

    sb.sweep = True
    sb.start_plan()
    run = sb.run("abandon", "--note", "drop the change")
    assert run.code == 0 and "SWEEP.md" not in run.last, run
    assert "SWEEP.md" not in json.loads(sb.run("status", "--json").out)["next"]


def test_docs_only_lists_indentation_sensitive_files():
    from loop_stops import INDENTED, INDENTED_NAMES

    text = (SKILL.parent / "references" / "stopping.md").read_text(encoding="utf-8")
    rule = next(line for line in text.splitlines() if line.startswith("| `docs-only`"))
    missing = [
        name for name in INDENTED + INDENTED_NAMES if f"`{name}`" not in rule.lower()
    ]
    assert not missing
