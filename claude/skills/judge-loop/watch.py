#!/usr/bin/env python3
"""Watch one background Agent tool run for a stall.

The session starts the agent as before, in the background, then runs this
with the output file the Agent tool printed. It exits only on a stall: 0 with
the agent's final answer saved, 3 for a first stall without one (start the
agent once more), 4 for a second (the run failed). On a stall the session
stops the agent with TaskStop. When the agent finishes, stop this watcher.
"""

from __future__ import annotations

import contextlib
import json
import math
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# The installed script also runs under PYTHONSAFEPATH.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hooks"))

import kitlog  # noqa: E402
import loop_events  # noqa: E402
from agent_monitor import final_answer, wait_for_stall  # noqa: E402
from loop_commands import Parser  # noqa: E402
from loop_state import Ctx, Loop, ensure_ignored, read_plain  # noqa: E402
from loop_text import NAME, Exit, GitFailed, slug  # noqa: E402

KINDS = ("plan", "before-build", "build")


def stall_seconds(root):
    path = root / ".pipelinekit-stall-minutes"
    if path.is_file():
        with contextlib.suppress(ValueError, OSError):
            seconds = float(read_plain(path, 64) or 0) * 60
            if math.isfinite(seconds) and seconds >= 0.1:
                return seconds
    return 600


def run(args):
    ctx = Ctx()
    if not NAME.fullmatch(args.name) or not NAME.fullmatch(args.label):
        raise Exit(2, "Use a plain loop name and label.")
    if args.kind != "plan" and args.name != slug(ctx.branch):
        raise Exit(2, "Use the checked-out branch's loop name.")
    loop = Loop(ctx, args.kind, args.name)
    # Keep setup notes off stdout, which holds only the result line.
    with contextlib.redirect_stdout(sys.stderr):
        ensure_ignored(ctx)
        loop.mkdir()
        rows = loop_events.read_rows(loop)
    number = 1 + sum(
        1 for r in rows if r.get("label") == args.label and r.get("event") == "retry"
    )
    run_id = uuid.uuid4().hex
    start = time.monotonic()

    def event(kind, **extra):
        row = dict(
            time=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            elapsed=round(time.monotonic() - start, 3),
            run=run_id,
            label=args.label,
            attempt=number,
            event=kind,
            **extra,
        )
        loop_events.append(loop, (json.dumps(row) + "\n").encode())

    event("start")
    wait_for_stall(args.transcript, stall_seconds(ctx.root))
    event("stall")
    kitlog.log("watch", "error", "watch.stall", "idle agent stopped")
    answer, tokens = final_answer(args.transcript)
    event("stop")
    if answer:
        name = f"answer-{args.label}.md"
        loop.write(name, answer)
        event("finished", recovered=True, tokens=tokens)
        if tokens is not None:
            print(f"tokens: {tokens}", file=sys.stderr)
        print(
            "Stalled after its final answer: stop the agent; "
            f"the answer is in {loop.rel}/{name}."
        )
        return 0
    if number == 1:
        event("retry")
        print(
            "Stalled without a final answer: stop the agent and start it once more "
            "[watch.stall]"
        )
        return 3
    event("failed")
    print(
        "Stalled twice without a final answer: stop the agent; the run failed "
        "[watch.stall]"
    )
    return 4


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("name")
    parser.add_argument("label", help="one label per agent run; a retry reuses it")
    parser.add_argument("transcript", help="the output file the Agent tool printed")
    try:
        return run(parser.parse_args())
    except KeyboardInterrupt:
        return 130
    except (Exit, GitFailed, OSError, ValueError) as err:
        reason = err.line if isinstance(err, Exit) else type(err).__name__
        kitlog.log("watch", "error", "watch.run", "watchdog could not run")
        print(f"{reason} [watch.run]", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
