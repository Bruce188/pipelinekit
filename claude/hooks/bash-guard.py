#!/usr/bin/env python3
"""Allow simple Bash commands before loading the full checks in guardcore.py."""

import json
import os
import re
import sys

sys.dont_write_bytecode = True
if __name__ == "__main__" and sys.argv[1:] in ([], ["merge"]):
    # This runs for every Bash command: most need no parse at all.
    import io

    _input = sys.stdin.buffer.read()
    try:
        _cmd = json.loads(_input.decode("utf-8"))["tool_input"]["command"]
        if not (
            not isinstance(_cmd, str)
            or re.search(r"[$`\\*?\[{|<\0]", _cmd)
            or re.search(
                r"(?i)gh|merge|graphql|enqueue|curl|wget|git|docker|podman|sql|maria"
                r"|allow_|\b(while|until|for|select|alias)\b",
                re.sub(r"['\"]", "", _cmd),
            )
        ):
            sys.exit(0)
    except (ValueError, TypeError, KeyError, RecursionError):
        pass  # The full check reports invalid hook input.
    sys.stdin = io.TextIOWrapper(io.BytesIO(_input), encoding="utf-8")

hooks = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, hooks)
if __name__ != "__main__":
    # Each in-process invocation reads its own installation and environment.
    import runpy

    core = runpy.run_path(os.path.join(hooks, "guardcore.py"))
    globals().update({k: v for k, v in core.items() if not k.startswith("__")})
else:
    try:
        # Do not fall back to another installation on PYTHONPATH.
        if not os.path.isfile(os.path.join(hooks, "guardcore.py")):
            raise ImportError
        from guardcore import main

        status = main()
        if status not in (0, 2, 3):
            raise ValueError
    except (Exception, SystemExit):
        reason = "bash-guard cannot load guardcore.py"
        try:
            import kitlog

            kitlog.log("bash-guard", "error", "internal.crash", reason)
        except Exception:
            pass
        print(
            f"BLOCKED: {reason} [internal.crash]\n"
            "Next: run /kit to see what is broken, then run the command again.",
            file=sys.stderr,
        )
        status = 2
    sys.exit(status)
