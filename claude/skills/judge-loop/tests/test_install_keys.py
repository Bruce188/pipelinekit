"""The installer names the judge-loop switch lines a reinstall would drop.

Its list of keys must match the keys the skill reads.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1]
INSTALL = SKILL.parents[2] / "scripts" / "install.sh"


def skill_keys():
    # Read KEYS from the source: importing loop_start here would load the
    # helper's modules a second time for the tests that run after this one.
    tree = ast.parse((SKILL / "loop_start.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(n, ast.Name) and n.id == "KEYS" for n in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("KEYS is gone from loop_start.py")


def install_lists():
    if not INSTALL.is_file():
        pytest.skip("not running from the repository")
    text = INSTALL.read_text(encoding="utf-8")
    keys = re.search(r"^keys = (\{.*?\})$", text, re.M | re.S)
    pat = re.search(r"\((judge loop[a-z |]*)\)\\s\*:", text)
    assert keys and pat, "the switch-key list in install.sh moved"
    return ast.literal_eval(keys.group(1)), pat.group(1).split("|")


# Switch lines other skills read: "Merges:" holds the ship skill's merge.
OTHER_KEYS = {"merges": "Merges"}


def test_install_names_every_switch_key_the_skill_reads():
    keys, words = install_lists()
    want = {**skill_keys(), **OTHER_KEYS}
    assert "Merges:" in (SKILL.parent / "ship" / "ship_gates.py").read_text()
    assert sorted(keys) == sorted(want)
    assert sorted(words) == sorted(want)
    assert all(keys[k] == want[k] + ":" for k in want)
