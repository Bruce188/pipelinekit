#!/usr/bin/env python3
"""Watch one background Agent tool run for a stall.

The session starts the agent as before, in the background, then runs this in
background Bash with the output file the Agent tool printed. When the agent is
idle for the window, the watcher stops the commands that provably belong to
it and exits: 0 when the transcript ends in its final answer (saved), 3 for a
first stall without one (stop the agent, start it once more), 4 for a second
(stop the agent; the run failed), 2 when it could not run or something the
agent ran may still run (stop the agent, start no other, tell the user). When
the agent finishes first, run this again with --done and the same kind, name
and label: the watcher stops what the agent left running and logs the end;
--done exits 0, or 2 when some of it would not stop. Processes that may be the
agent's but are not proven are only listed; they block a retry.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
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
from agent_monitor import (  # noqa: E402
    SKEW,
    Monitor,
    Transcript,
    final_answer,
    name,
    stop,
    task_dir,
    wait_for_stall,
)
from loop_commands import Parser  # noqa: E402
from loop_state import Ctx, Loop, ensure_ignored, read_plain  # noqa: E402
from loop_text import NAME, Exit, GitFailed, slug  # noqa: E402

# The project's window is clamped to these minutes; tests set seconds.
MINUTES = (1, 240)
TEST_WINDOW = "PIPELINEKIT_STALL_SECONDS"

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
    with contextlib.suppress(KeyError, ValueError):
        seconds = float(os.environ[TEST_WINDOW])
        if math.isfinite(seconds) and seconds > 0:
            return seconds
    path = root / ".pipelinekit-stall-minutes"
    if path.is_file():
        with contextlib.suppress(ValueError, OSError):
            minutes = float(read_plain(path, 64) or 0)
            if math.isfinite(minutes) and minutes > 0:
                return 60 * min(max(minutes, MINUTES[0]), MINUTES[1])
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


def marker(args):
    return f"done-{args.label}"


def blocked(left):
    """2 when some of the agent's processes would not stop, else 0."""
    if not left:
        return 0
    print(
        "Some of what the agent ran would not stop: start no other agent on "
        "this checkout; tell the user [watch.stall]"
    )
    return 2


def done(args):
    """The agent finished: tell its watcher, and wait until it logged the end."""
    loop = loop_for(Ctx(), args)
    rows = [r for r in loop_events.read_rows(loop) if r.get("label") == args.label]
    if not rows or rows[-1].get("event") in OUTCOMES:
        raise Exit(2, "No watcher runs with this label; read its exit code.")
    run_id = rows[-1].get("run")
    loop_events.untracked(loop, marker(args))
    loop.write(marker(args), b"")
    end = time.monotonic() + 60
    while time.monotonic() < end:
        time.sleep(0.2)
        rows = [r for r in loop_events.read_rows(loop) if r.get("run") == run_id]
        outcome = [r["event"] for r in rows if r.get("event") in OUTCOMES]
        if outcome:
            print(f"The watcher logged {outcome[0]}.")
            stops = [r for r in rows if r.get("event") == "stop"]
            left = [p for r in stops for p in r.get("left") or []]
            listed = [p for r in stops for p in r.get("unproven") or []]
            if listed:
                pids = ", ".join(map(str, listed))
                print(
                    f"Not stopped, may be the agent's (pids {pids}): "
                    "the watcher's output names them."
                )
            return blocked(left)
    raise Exit(2, "The watcher did not log the end within 60 seconds.")


def transcript_of(args, folder):
    """The Agent tool's output file: a link in this session's task folder."""
    path = os.path.abspath(args.transcript)
    if (
        folder is None
        or not os.path.islink(path)
        or os.path.realpath(os.path.dirname(path)) != folder
    ):
        raise Exit(
            2,
            "Run this in background Bash with the output file the Agent tool "
            "printed for the agent.",
        )
    begin = 0
    if args.continued:
        with contextlib.suppress(OSError):
            begin = os.stat(path).st_size
    # The link is made when the agent starts: no call of it is older.
    return Transcript(path, begin, os.lstat(path).st_mtime - SKEW)


def run(args):
    ctx = Ctx()
    loop = loop_for(ctx, args)
    folder = task_dir()
    transcript = transcript_of(args, folder)
    # Keep setup notes off stdout, which holds only the result line.
    with contextlib.redirect_stdout(sys.stderr):
        ensure_ignored(ctx)
        loop.mkdir()
        rows = loop_events.read_rows(loop)
    number = attempt_number(rows, args.label)
    run_id = uuid.uuid4().hex
    start = time.monotonic()
    monitor = Monitor(transcript, folder)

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
        """(left, unproven): what would not stop and what may be the agent's."""
        count, left, unproven = stop(monitor)
        extra = {"unwatched": transcript.unwatched} if transcript.unwatched else {}
        event(
            "stop",
            processes=count,
            left=sorted(left),
            unproven=sorted(unproven),
            **extra,
        )
        # The program name only: arguments can hold secrets.
        for pid, cmd in left.items():
            print(f"Would not stop, the agent's: pid {pid} ({name(cmd)})")
        for pid, cmd in unproven.items():
            print(f"Not stopped, may be the agent's: pid {pid} ({name(cmd)})")
        if extra:
            print(
                f"{extra['unwatched']} background calls named no output file: "
                "their commands were not watched or stopped [watch.run]"
            )
        return left, unproven

    def finish():
        answer = final_answer(transcript.path, transcript.start)
        if answer:
            file = f"answer-{args.label}.md"
            loop_events.untracked(loop, file)
            loop.write(file, answer)
            return f"{loop.rel}/{file}"
        return None

    flag = marker(args)
    loop_events.untracked(loop, flag)
    with contextlib.suppress(FileNotFoundError):
        loop.path(flag).unlink()
    event("start")
    if number == 2:
        event("retry")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stopped)
    try:
        ended = wait_for_stall(
            monitor, stall_seconds(ctx.root), lambda: loop.exists(flag)
        )
    except Stopped:
        # TaskStop: SIGKILL follows within about a second, so this may not end.
        ended = True
    # A stop now would cut the outcome short.
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, signal.SIG_IGN)
    if ended:
        with contextlib.suppress(FileNotFoundError):
            loop.path(flag).unlink()
        left, _ = stop_commands()
        answer = final_answer(transcript.path, transcript.start)
        event("finished" if answer else "ended", tokens=transcript.tokens)
        return blocked(left)
    if transcript.size < 0:
        event("ended")
        raise Exit(2, "The Agent tool's output file names no transcript.")
    saved = finish()
    if saved:
        # Answered, then idle: also a session slow to run --done. No stall.
        left, _ = stop_commands()
        tokens = transcript.tokens
        event("finished", recovered=True, tokens=tokens)
        if tokens is not None:
            print(f"tokens: {tokens}", file=sys.stderr)
        print(f"The agent gave its final answer: stop the agent; it is in {saved}.")
        return blocked(left)
    event("stall")
    kitlog.log("watch", "info", "watch.stall", "idle agent stopped")
    left, unproven = stop_commands()
    saved = finish()
    if saved:
        # The answer landed while its commands were stopped.
        event("finished", recovered=True, tokens=transcript.tokens)
        print(f"Stalled after its final answer: stop the agent; it is in {saved}.")
        return blocked(left)
    unsure = [
        why
        for why, bad in (
            ("some of its processes would not stop", left),
            ("processes that may be its were left alone", unproven),
            ("background calls named no output file", transcript.unwatched),
            ("what its foreground calls left cannot be seen here", not monitor.listing),
        )
        if bad
    ]
    if number == 1 and not unsure:
        event("retry-due")
        print(
            "Stalled without a final answer: stop the agent, then start it "
            "once more [watch.stall]"
        )
        return 3
    event("failed")
    if left or number == 1:
        # A replacement would work beside commands that may change the checkout.
        print(
            f"Stalled without a final answer; {'; '.join(unsure)}: stop the agent, "
            "start no other on this checkout, tell the user [watch.stall]"
        )
        return 2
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
    parser.add_argument(
        "transcript", nargs="?", help="the output file the Agent tool printed"
    )
    parser.add_argument(
        "--continued",
        action="store_true",
        help="the agent is continued on this output file: start this first",
    )
    parser.add_argument(
        "--done",
        action="store_true",
        help="the agent finished: its watcher stops what it left; wait for that",
    )
    try:
        args = parser.parse_args()
        if args.done:
            return done(args)
        if not args.transcript:
            raise Exit(2, "Name the output file the Agent tool printed.")
        return run(args)
    except (KeyboardInterrupt, Stopped):
        return 130
    except (Exit, GitFailed, OSError, ValueError) as err:
        reason = err.line if isinstance(err, Exit) else type(err).__name__
        kitlog.log("watch", "error", "watch.run", "watchdog could not run")
        print(f"{reason} [watch.run]", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
