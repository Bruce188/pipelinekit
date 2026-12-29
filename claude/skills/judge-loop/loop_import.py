"""Records made on another machine, and gh where only its REST API answers.

`ship.py import` writes a loop that ran elsewhere into docs/loops/ and leaves a
stamp in its state: who exported it, from what, when and for which commit.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

from loop_text import clean

STAMP = "imported"
STAMP_KEYS = ("account", "made_in", "exported_at", "commit", "record", "at")
REST = Path(__file__).resolve().parent.parent / "ship" / "ship_rest.py"
_loaded = {}


def imported_ok(st):
    """The stamp of an import; optional."""
    stamp = st.get(STAMP)
    return stamp is None or (
        isinstance(stamp, dict)
        and set(stamp) == set(STAMP_KEYS)
        and all(isinstance(value, str) for value in stamp.values())
    )


def imported_line(st):
    """Where this record came from, or '' for a loop of this machine."""
    stamp = st.get(STAMP)
    if not stamp:
        return ""
    part = {key: clean(stamp[key], 40) for key in STAMP_KEYS}
    return (
        f"Imported: made in {part['made_in']}, exported by {part['account']} at "
        f"{part['exported_at']} for {part['commit'][:7]} (record "
        f"{part['record'][:7]}), imported at {part['at']}"
    )


def rest():
    """ship_rest.py of the ship skill next to this one, or None without it."""
    if "module" not in _loaded:
        module = None
        spec = importlib.util.spec_from_file_location("ship_rest", REST)
        if spec and REST.is_file():
            module = importlib.util.module_from_spec(spec)
            written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
            try:  # no cache file may appear in the install
                spec.loader.exec_module(module)
            finally:
                sys.dont_write_bytecode = written
        _loaded["module"] = module
    return _loaded["module"]


def over_rest(args, cwd, timeout, code, said):
    """The answer of a gh command that failed only because this session has no
    GraphQL API, read over REST: (code, stdout, stderr), or None when gh failed
    for another reason or the command has no REST form."""
    found = rest() if code else None
    if not found or not found.refused(said) or list(args[:2]) not in found.FORMS:
        return None
    found.SEEN["refused"] = True
    return found.over_rest([str(a) for a in args], cwd, timeout, found.run_gh)


def cloud_advice():
    module = _loaded.get("module")
    return os.environ.get("CLAUDE_CODE_REMOTE", "").lower() == "true" or (
        module and module.rest_only()
    )


def issue_create():
    if cloud_advice():
        return 'gh api -X POST repos/{owner}/{repo}/issues -f title="<title>"'
    return "gh issue create"
