"""The judged gate's copies of the judge loop's patterns stay the loop's, and
the CLAUDE.md reader never opens what is not a regular file."""

import importlib
import os
import sys

import pytest
import ship_judged
from ship_fixtures import SHIP

LOOP_DIR = SHIP.parents[1] / "judge-loop"


def loop_module(name):
    if not (LOOP_DIR / f"{name}.py").is_file():
        pytest.skip("the judge-loop skill is not next to ship")
    sys.path.insert(0, str(LOOP_DIR))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


@pytest.mark.parametrize(
    ("module", "name"),
    [
        ("loop_issues", "FOLLOWUP_ROW"),
        ("loop_issues", "FILED"),
        ("loop_issues", "Q_LINE"),
        ("loop_issues", "LATER_LINE"),
        ("loop_issues", "ISSUE_LINE"),
        ("loop_modes", "ROW"),
    ],
)
def test_the_leftover_patterns_are_the_judge_loops(module, name):
    theirs = getattr(loop_module(module), name)
    ours = getattr(ship_judged, name)
    assert ours.pattern == theirs.pattern
    assert ours.flags == theirs.flags


def test_the_list_mark_is_the_judge_loops():
    assert ship_judged.LIST_MARK == loop_module("loop_issues").LIST_MARK


@pytest.mark.parametrize("kind", ["folder", "fifo"])
def test_read_policy_does_not_open_what_is_not_a_file(tmp_path, monkeypatch, kind):
    path = tmp_path / "CLAUDE.md"
    if kind == "folder":
        path.mkdir()
    elif not hasattr(os, "mkfifo"):
        pytest.skip("no named pipes here")
    else:
        os.mkfifo(path)

    def no_open(*_):
        raise AssertionError("opened")

    monkeypatch.setattr(os, "open", no_open)
    text, why = ship_judged.read_policy(tmp_path / "CLAUDE.md")
    assert text is None
    assert why == (
        "a folder, not a file"
        if kind == "folder"
        else "a named pipe, not a regular file"
    )


def test_read_policy_names_a_link_to_nothing(tmp_path):
    (tmp_path / "CLAUDE.md").symlink_to(tmp_path / "gone.md")
    assert ship_judged.read_policy(tmp_path / "CLAUDE.md") == (
        None,
        "a link to a missing file",
    )
