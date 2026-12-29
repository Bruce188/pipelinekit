"""The hooks run on the python3 that is first on PATH: on a Mac that is 3.9.
A hook that cannot start blocks nothing, so none may need a newer Python."""

import ast
from pathlib import Path

import pytest

# Keyword arguments that Python 3.10 added.
PYTHON_310 = {("zip", "strict"), ("glob", "root_dir"), ("iglob", "root_dir")}
HOOKS = sorted(Path(__file__).resolve().parents[1].glob("*.py"))


def called(node):
    return getattr(node.func, "id", "") or getattr(node.func, "attr", "")


@pytest.mark.parametrize("hook", HOOKS, ids=lambda p: p.name)
def test_a_hook_uses_nothing_newer_than_python_39(hook):
    tree = ast.parse(hook.read_text(encoding="utf-8"), feature_version=(3, 9))
    newer = [
        f"{k.arg}= on line {node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for k in node.keywords
        if (called(node), k.arg) in PYTHON_310
    ]
    assert not newer, f"{hook.name}: {newer} needs Python 3.10"
