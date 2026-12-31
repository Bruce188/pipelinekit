#!/usr/bin/env python3
"""SessionStart hook: check the kit install, speak only when something is wrong.

Runs the self-check in quick mode (no probes, well under a second). A healthy
install, warnings included, prints nothing. Problems print one JSON object: a
line for the user and a short note for Claude, both naming /kit. Both carry
the number of problems and no text from the report, so nothing a file holds
can end up in them.

It also counts, from the kit's event log, commit attempts without a secret
scan (gitleaks missing) and the guard overrides logged since the last session
that got this far, and adds them to that line; with none it says nothing. A
mark in the state directory keeps each one from being counted twice; a first
run looks back a week.

It never holds up a session: every path exits 0 and a check that takes too
long is dropped without a word. Its own failures go to the event log as
`session-check.timeout` and `session-check.failed`, where /kit shows them.

PIPELINEKIT_SESSION_CHECK=0 switches it off. Stdlib only.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import time

HOOK = "session-check"
TIMEOUT = 4  # seconds; settings.json gives the hook 5
REPAIR = "The kit's installer is the repair path and the user runs it."
UNSCANNED = "pre-commit.no-gitleaks"
STAMP = "%Y-%m-%dT%H:%M:%SZ"
LOOK_BACK = 7 * 86400  # seconds a first run looks back


def record(rule, reason, data=None):
    try:
        sys.dont_write_bytecode = True  # leave no __pycache__ beside the hooks
        import kitlog

        kitlog.log(HOOK, "error", rule, reason, data)
    except Exception:
        pass


def hook_input():
    """What Claude Code sent on stdin, or {} when that is not a JSON object."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        data = json.loads(sys.stdin.read() or "{}")
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def logged_events(path):
    """The unscanned-commit and override events in one log file."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return
    for line in lines:
        if "override" not in line and UNSCANNED not in line:
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict) and isinstance(event.get("ts"), str):
            yield event


def since_last():
    """(unscanned attempts, overrides) logged since the mark; moves the mark on."""
    try:
        sys.dont_write_bytecode = True
        import kitlog

        now = time.strftime(STAMP, time.gmtime())
        mark_file = os.path.join(kitlog.state_dir(), "seen-by-session-check")
        try:
            with open(mark_file, encoding="utf-8") as f:
                mark, _, count = f.read(64).strip().partition(" ")
            time.strptime(mark, STAMP)
            # Old marks covered the entire second.
            seen = int(count) if count else None
        except (OSError, ValueError):
            mark = time.strftime(STAMP, time.gmtime(time.time() - LOOK_BACK))
            seen = None
        unscanned = overrides = 0
        counts = {}
        log = kitlog.log_path()
        for event in [*logged_events(log + ".1"), *logged_events(log)]:
            ts = event["ts"]
            try:
                time.strptime(ts, STAMP)
            except ValueError:
                continue
            if not mark <= ts <= now:
                continue
            counts[ts] = counts.get(ts, 0) + 1
            if ts == mark and (seen is None or counts[ts] <= seen):
                continue
            if event.get("rule") == UNSCANNED:
                unscanned += 1
            elif event.get("kind") == "override":
                overrides += 1
        if unscanned or overrides:
            newest = max(counts)
            fd = os.open(mark_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"{newest} {counts[newest]}\n")
        return unscanned, overrides
    except Exception:
        return 0, 0


def since_text(unscanned, overrides):
    parts = []
    if unscanned:
        attempts = "attempt" if unscanned == 1 else "attempts"
        parts.append(f"{unscanned} commit {attempts} skipped the secret scan")
    if overrides:
        guards = "1 guard was" if overrides == 1 else f"{overrides} guards were"
        parts.append(f"{guards} overridden")
    return "since the last session, " + " and ".join(parts) if parts else ""


def say(message, context):
    out = {
        "systemMessage": message,
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        },
    }
    print(json.dumps(out))


def could_not_run(reason, advice, data):
    record("session-check.failed", reason, data)
    say(
        f"pipelinekit: the session-start check could not run ({reason}). {advice}",
        "The pipelinekit session-start check could not run, so the state of "
        f"the kit's guard hooks is unknown. {REPAIR}",
    )


def run_checker(checker, env):
    """The checker's exit code and output. On a timeout it and all it started end."""
    p = subprocess.Popen(
        [sys.executable, checker, "--quick", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        errors="replace",
        env=env,
        start_new_session=True,  # its own process group, so a child can go too
    )
    try:
        out, _ = p.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
            p.communicate(timeout=1)
        raise
    return p.returncode, out


def main():
    if os.environ.get("PIPELINEKIT_SESSION_CHECK") == "0":
        return
    data = hook_input()
    home = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    checker = os.path.join(home, "skills", "kit", "check.py")
    if not os.path.isfile(checker):
        could_not_run(
            "skills/kit/check.py is missing", "Run the kit's installer again.", data
        )
        return
    env = dict(os.environ)
    if not env.get("CLAUDE_HOME") and os.path.isfile(
        os.path.join(home, "settings.json")
    ):
        env["CLAUDE_HOME"] = home  # check the install this hook sits in
    try:
        code, out = run_checker(checker, env)
    except subprocess.TimeoutExpired:
        record("session-check.timeout", f"no result within {TIMEOUT} seconds", data)
        return
    except OSError as exc:
        reason = f"check.py did not start: {exc.strerror or type(exc).__name__}"
        could_not_run(reason, "Run the kit's installer again.", data)
        return
    try:
        results = json.loads(out)["results"]
        fails = [r for r in results if r["level"] == "fail"]
    except (ValueError, KeyError, TypeError, RecursionError):
        reason = f"check.py gave no report, exit {code}"
        could_not_run(reason, "Run /kit to see why.", data)
        return
    unscanned, overrides = since_last()
    since = since_text(unscanned, overrides)
    advice = " Install gitleaks." if unscanned else ""
    logged = (
        f" The kit's event log shows that, {since}; /kit lists them." if since else ""
    )
    if not fails:
        if since:
            say(f"pipelinekit: {since}.{advice} Run /kit for the log.", logged.strip())
        return
    found = "1 problem" if len(fails) == 1 else f"{len(fails)} problems"
    also = f"; {since}" if since else ""
    say(
        f"pipelinekit: {found} in this install{also}.{advice} Run /kit for the report.",
        f"The pipelinekit session-start check found {found} in the kit install, "
        f"so some of its guard hooks may not be working. /kit gives the report. "
        f"{REPAIR}{logged}",
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # a broken check must not get in the way of a session
        record("session-check.failed", f"hook crashed: {type(exc).__name__}")
    sys.exit(0)
