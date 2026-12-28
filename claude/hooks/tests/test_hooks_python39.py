"""The hooks run on the python3 that is first on PATH: on a Mac that is 3.9.
A hook that cannot start blocks nothing, so none may need a newer Python."""

import ast
from pathlib import Path

import pytest

HOOKS = sorted(Path(__file__).resolve().parents[1].glob("*.py"))


@pytest.mark.parametrize("hook", HOOKS, ids=lambda p: p.name)
def test_a_hook_uses_nothing_newer_than_python_39(hook):
    tree = ast.parse(hook.read_text(encoding="utf-8"), feature_version=(3, 9))
    strict = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", "") == "zip"
        and any(k.arg == "strict" for k in node.keywords)
    ]
    assert not strict, f"{hook.name}: zip(strict=) on line {strict} needs Python 3.10"
