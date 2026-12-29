"""The kit's path rules as the installer writes them for a home, for the install tests.

python3 tests/kit_rules.py <CLAUDE_HOME> <template> <the home as a rule names it>:
the kit's path rules in that home's settings.json name the home and none names
~/.claude/ (rules_name in tests/test_install.sh).
"""

import json
import os
import sys


def named(rules: list[str], home: str, at: str = "~/.claude") -> list[str]:
    """Each rule for home as a rule names it (at), then for the folder home resolves to.

    The installer adds that second rule when home is below a link, as every
    test home is when TMPDIR is one (/var on macOS): an edit can name either path.
    """
    real = os.path.realpath(home)
    assert not set("\\*?[") & set(real), real  # no glob to escape in a rule
    out = []
    for r in rules:
        out.append(r.replace("~/.claude/", at + "/"))
        if "~/.claude/" in r and real != os.path.abspath(home):
            out.append(r.replace("~/.claude/", "/" + real + "/"))
    return out


if __name__ == "__main__":
    home, tmpl, at = sys.argv[1:]
    with open(os.path.join(home, "settings.json"), encoding="utf-8") as f:
        d = json.load(f)
    with open(tmpl, encoding="utf-8") as f:
        t = json.load(f)
    moved = 0
    for kind in ("deny", "ask"):
        want = named(t["permissions"][kind], home, at)
        moved += sum("~/.claude/" in r for r in t["permissions"][kind])
        have = d["permissions"][kind]
        assert have[len(have) - len(want) :] == want, (kind, have, want)
        assert not [r for r in have if "~/.claude/" in r], (kind, have)
    assert moved >= 5, f"only {moved} rules name the home"
    assert "mcp__serena__serena_repl" in d["permissions"]["deny"]
