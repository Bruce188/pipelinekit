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
