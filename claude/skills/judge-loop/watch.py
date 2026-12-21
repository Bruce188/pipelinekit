#!/usr/bin/env python3
"""Watch one background Agent tool run for a stall.

The session starts the agent as before, in the background, then runs this
with the output file the Agent tool printed. On a stall it stops the commands
that provably belong to the agent and exits: 0 with the agent's final answer
saved, 3 for a first stall without one (stop the agent, start it once more), 4
for a second (stop the agent; the run failed), 5 when some of them would not
stop (stop the agent and start no other). When the agent finishes first, stop
this watcher with TaskStop: it stops what the agent left running and logs the
end. Processes that may be the agent's but are not proven are only listed.
"""

from __future__ import annotations

import contextlib
import json
import math
import signal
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
from agent_monitor import Monitor, Transcript, final_answer, stop, wait_for_stall  # noqa: E402
from loop_commands import Parser  # noqa: E402
from loop_state import Ctx, Loop, ensure_ignored, read_plain  # noqa: E402
from loop_text import NAME, Exit, GitFailed, slug  # noqa: E402

KINDS = ("plan", "before-build", "build")
# retry-due: stalled without an answer; the replacement logs retry when it starts.
OUTCOMES = ("retry-due", "finished", "ended", "failed")


class Stopped(Exception):
    """TaskStop (SIGTERM) or another stop signal."""


def stopped(signum, frame):
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, signal.SIG_IGN)
    raise Stopped


def stall_seconds(root):
    path = root / ".pipelinekit-stall-minutes"
    if path.is_file():
        with contextlib.suppress(ValueError, OSError):
            seconds = float(read_plain(path, 64) or 0) * 60
            if math.isfinite(seconds) and seconds >= 0.1:
                return seconds
    return 600


def loop_for(ctx, args):
    if not NAME.fullmatch(args.label):
        raise Exit(2, "Use a plain label.")
    name = args.name
    if args.kind != "plan":
        # The branch name as it is, or as the loop names it.
        if not ctx.branch or name not in (ctx.branch, slug(ctx.branch)):
            raise Exit(2, "Use the checked-out branch's name.")
        name = slug(ctx.branch)
    if not NAME.fullmatch(name):
        raise Exit(2, "Use a plain loop name.")
    loop = Loop(ctx, args.kind, name)
    # A folder without state blocks a later start of that loop.
    if args.kind != "before-build" and not loop.exists("state.json"):
        raise Exit(
            2, f"No {args.kind} loop {name}; before start build use before-build."
        )
    return loop


def attempt_number(rows, label):
    """2 right after a retry of this label; a run that ended starts over."""
    for row in reversed(rows):
        if row.get("label") == label and row.get("event") in OUTCOMES:
            return 2 if row["event"] == "retry-due" else 1
    return 1


def run(args):
    ctx = Ctx()
    loop = loop_for(ctx, args)
    # Keep setup notes off stdout, which holds only the result line.
    with contextlib.redirect_stdout(sys.stderr):
        ensure_ignored(ctx)
        loop.mkdir()
        rows = loop_events.read_rows(loop)
    number = attempt_number(rows, args.label)
    run_id = uuid.uuid4().hex
    start = time.monotonic()
    transcript = Transcript(args.transcript)
    monitor = Monitor(transcript)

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

    def stop_commands():
        count, left, unproven = stop(monitor)
        event("stop", processes=count, left=sorted(left), unproven=sorted(unproven))
        for pid, cmd in left.items():
            print(f"Would not stop, the agent's: pid {pid}: {cmd[:300]}")
        for pid, cmd in unproven.items():
            print(f"Not stopped, may be the agent's: pid {pid}: {cmd[:300]}")
        return left

    event("start")
    if number == 2:
        event("retry")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stopped)
    try:
        wait_for_stall(monitor, stall_seconds(ctx.root))
    except Stopped:
        # The agent ended and the session stopped this watcher.
        if stop_commands():
            print(
                "Some of the agent's commands would not stop: start no other "
                "agent on this checkout; tell the user [watch.stall]"
            )
        answer = final_answer(args.transcript)
        event("finished" if answer else "ended", tokens=transcript.tokens)
        return 0
    # A stop now would cut the outcome short.
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, signal.SIG_IGN)
    event("stall")
    kitlog.log("watch", "info", "watch.stall", "idle agent stopped")
    left = stop_commands()
    answer = final_answer(args.transcript)
    if answer:
        name = f"answer-{args.label}.md"
        loop_events.untracked(loop, name)
        loop.write(name, answer)
        tokens = transcript.tokens
        event("finished", recovered=True, tokens=tokens)
        if tokens is not None:
            print(f"tokens: {tokens}", file=sys.stderr)
        print(
            f"Stalled after its final answer: stop the agent; "
            f"the answer is in {loop.rel}/{name}."
        )
    elif number == 1 and not left:
        event("retry-due")
        print(
            "Stalled without a final answer: stop the agent, then start it "
            "once more [watch.stall]"
        )
        return 3
    else:
        event("failed")
    if left:
        # A replacement would work beside commands still changing the checkout.
        print(
            f"Stalled; {len(left)} of the agent's commands would not stop: stop "
            "the agent, start no other on this checkout, tell the user [watch.stall]"
        )
        return 5
    if answer:
        return 0
    print(
        "Stalled twice without a final answer: stop the agent; the run "
        "failed [watch.stall]"
    )
    return 4


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("name", help="the loop name; for a build, the branch name")
    parser.add_argument("label", help="one label per agent run; a retry reuses it")
    parser.add_argument("transcript", help="the output file the Agent tool printed")
    try:
        return run(parser.parse_args())
    except (KeyboardInterrupt, Stopped):
        return 130
    except (Exit, GitFailed, OSError, ValueError) as err:
        reason = err.line if isinstance(err, Exit) else type(err).__name__
        kitlog.log("watch", "error", "watch.run", "watchdog could not run")
        print(f"{reason} [watch.run]", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
