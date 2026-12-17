"""The installer names the judge-loop switch lines a reinstall would drop.

Its list of keys must match the keys the skill reads.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1]
INSTALL = SKILL.parents[2] / "scripts" / "install.sh"


def skill_keys():
    path = SKILL / "loop_start.py"
    spec = importlib.util.spec_from_file_location("loop_start_keys", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.KEYS


def install_lists():
    if not INSTALL.is_file():
        pytest.skip("not running from the repository")
    text = INSTALL.read_text(encoding="utf-8")
    keys = re.search(r"^keys = (\{.*?\})$", text, re.M | re.S)
    pat = re.search(r"\((judge loop[a-z |]*)\)\\s\*:", text)
    assert keys and pat, "the switch-key list in install.sh moved"
    return ast.literal_eval(keys.group(1)), pat.group(1).split("|")


def test_install_names_every_switch_key_the_skill_reads():
    keys, words = install_lists()
    want = skill_keys()
    assert sorted(keys) == sorted(want)
    assert sorted(words) == sorted(want)
    assert all(keys[k] == want[k] + ":" for k in want)
