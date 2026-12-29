#!/usr/bin/env python3
"""Allow simple Bash commands before loading the full checks in guardcore.py."""

import json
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

if __name__ == "__main__":
    import os

    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    try:
        from guardcore import main
    except Exception as exc:
        print(
            f"BLOCKED: cannot load guardcore.py ({type(exc).__name__}) "
            "[internal.crash]\nNext: run /kit to check the installation.",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.exit(main())
