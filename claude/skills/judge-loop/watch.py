#!/usr/bin/env python3
"""Run one headless agent under the judge-loop watchdog."""

from __future__ import annotations

import contextlib
import json
import math
import signal
import subprocess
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
from agent_monitor import attempt  # noqa: E402
from loop_commands import Parser  # noqa: E402
from loop_start import check_agents  # noqa: E402
from loop_state import Ctx, Loop, ensure_ignored, read_plain  # noqa: E402
from loop_text import AGENT_NAMES, NAME, Exit, GitFailed, slug  # noqa: E402


def stall_seconds(root):
    path = root / ".pipelinekit-stall-minutes"
    if path.is_file():
        with contextlib.suppress(ValueError, OSError):
            seconds = float(read_plain(path, 64) or 0) * 60
            if math.isfinite(seconds) and seconds >= 0.1:
                return seconds
    return 600


def command_for(ctx, args):
    if args.agent == "codex":
        return ["codex", "exec", "--json", "-"]
    command = ["claude", "-p", "--verbose", "--output-format", "stream-json"]
    if args.agent in AGENT_NAMES:
        check_agents(ctx, args.agents, "brief")
        judge = args.agent == "kit-judge"
        command.extend(["--model", "fable" if judge else "opus"])
        if args.agents == "kit":
            command.extend(["--agent", args.agent])
            if judge:
                command.extend(["--tools", "Read,Grep,Glob"])
            elif args.agent == "kit-planner":
                command.extend(["--tools", "Read,Grep,Glob,Write,Edit"])
    if args.effort:
        command.extend(["--effort", args.effort])
    return command


def run(args):
    ctx = Ctx()
    if not NAME.fullmatch(args.name) or not NAME.fullmatch(args.label):
        raise Exit(2, "Use a plain loop name and prompt label.")
    if args.kind != "plan" and args.name != slug(ctx.branch):
        raise Exit(2, "Use the checked-out branch's loop name.")
    loop = Loop(ctx, args.kind, args.name)
    source = f"prompt-{args.label}.md"
    if not loop.path(source).is_file() or not (prompt := loop.read(source)):
        raise Exit(2, f"Write the brief to {loop.rel}/{source} first.")
    # Keep setup notes separate from the answer, including in fallback mode.
    with contextlib.redirect_stdout(sys.stderr):
        command = command_for(ctx, args)
        ensure_ignored(ctx)
    window = stall_seconds(ctx.root)
    run_id = uuid.uuid4().hex
    start = time.monotonic()

    def event(kind, **extra):
        row = dict(
            time=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            elapsed=round(time.monotonic() - start, 3),
            run=run_id,
            agent=args.agent,
            label=args.label,
            attempt=number,
            event=kind,
            **extra,
        )
        loop_events.append(loop, (json.dumps(row) + "\n").encode())
        if kind == "stall":
            kitlog.log("watch", "error", "watch.stall", "idle agent stopped")

    for number in (1, 2):
        event("start")
        try:
            stalled, code, answer, tokens = attempt(
                command, prompt, ctx.root, window, event
            )
        except (Exception, KeyboardInterrupt):
            event("failed")
            raise
        if answer and (stalled or code == 0):
            event("finished", recovered=stalled, tokens=tokens)
            if tokens is not None:
                print(f"tokens: {tokens}", file=sys.stderr)
            sys.stdout.write(answer)
            return 0
        if not stalled:
            event("failed", code=code)
            print(f"No successful final answer (agent exit {code}).", file=sys.stderr)
            return code if code > 0 and code != 4 else 1
        if number == 1:
            event("retry")
    event("failed")
    print("Agent stalled twice without a final answer [watch.stall]", file=sys.stderr)
    return 4


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("kind", choices=("plan", "before-build", "build", "uat"))
    parser.add_argument("name")
    parser.add_argument("agent", choices=(*AGENT_NAMES, "tester", "codex", "claude"))
    parser.add_argument("label", help="read prompt-LABEL.md from the loop folder")
    parser.add_argument("--agents", choices=("kit", "fallback"), default="kit")
    parser.add_argument("--effort", choices=("low", "medium", "high"))
    signal.signal(signal.SIGTERM, interrupted)
    try:
        return run(parser.parse_args())
    except KeyboardInterrupt:
        return 130
    except (Exit, GitFailed, OSError, ValueError, subprocess.SubprocessError) as err:
        reason = err.line if isinstance(err, Exit) else type(err).__name__
        kitlog.log("watch", "error", "watch.run", "watchdog could not run")
        print(f"{reason} [watch.run]", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
