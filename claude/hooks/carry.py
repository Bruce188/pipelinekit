#!/usr/bin/env python3
"""A checkout's open-work run. Only a user prompt can start one.

The session checks remote state and records one result per completed step.
Hooks use only bounded local data. Never copy free text into hook context.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import select
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

try:
    import kitlog
    import openwork
except ImportError:
    if __name__ == "__main__" and len(sys.argv) == 1:
        sys.exit(0)
    raise

LIMIT = 256_000
WORK = re.compile(
    r"(?:please )?(?:just )?"
    r"(?:continue(?: with| autonomously and fix)?|keep working on|"
    r"work through|work on|fix|handle|process|tackle|finish|resolve) "
    r"(?:all (?:(?:the|our) )?(?:open )?|(?:the |our )?open )"
    r"(?:issues|pull requests|prs)"
    r"(?: (?:and|&) (?:the )?(?:open )?(?:issues|pull requests|prs))?"
    r"(?: until there are none| until they are done| through the cloud)?(?: please)?"
)
UNCLEAR = re.compile(
    r"""[?<>“”‘’"`~]|(?<!\w)'|^ {4}|^\t|"""
    r"\b(?:no|not|never|don'?t(?! understand\b)|"
    r"if|unless|later|tomorrow|after|when|instead)\b",
    re.M,
)
STOP = re.compile(
    r"(?:that's enough, )?(?:please )?(?:stop|cancel|pause|halt|/stop)"
    r"(?: now| this| the work| working on these)?[.!]?"
)
WAITS = ("cloud", "ci", "reset")
TERMINAL = ("owner", "done", "stalled")
GUIDE = "Follow Carry on. Run carry.py status before acting and after each step."


def location(start):
    root = openwork.checkout_root(start)
    if not root:
        return None
    key = hashlib.sha256(os.fsencode(os.path.realpath(root))).hexdigest()[:24]
    path = Path(kitlog.state_dir()) / f"carry-{key}.json"
    rules = Path(root) / "CLAUDE.md"
    if os.path.lexists(rules):
        text = openwork.read(rules, LIMIT)
        if text is None:
            return None
        if any(line.strip().lower() == b"carry on: off" for line in text.splitlines()):
            path.unlink(missing_ok=True)
            return None
    return path


def save(path, state):
    raw = json.dumps(state).encode()
    if len(raw) > LIMIT:
        raise ValueError("run too large")
    kitlog.private_dir(str(path.parent))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(raw)
    os.replace(temp.name, path)


def next_step(state):
    """Fixed instructions, with only checked numbers and times from disk."""
    items = state["items"]
    if not items:
        return "List open issues and pull requests and record the next steps."
    waiting = []
    ready = []
    for number, item in items.items():
        if not re.fullmatch("[1-9][0-9]{0,11}", number):
            raise ValueError("bad item")
        action = item["next"]
        if action in TERMINAL:
            continue
        if action == "check":
            return (
                f"Read #{number}'s cloud result, check its branch and open a "
                "draft PR or say why you cannot."
            )
        if action == "ready":
            ready.append(number)
        elif action in WAITS:
            waiting.append((int(item["until"]), number, action))
        else:
            raise ValueError("bad next step")
    if waiting:
        until, number, action = min(waiting)
        if until <= time.time():
            if action == "cloud":
                return (
                    f"Check cloud for #{number} now. After disconnect, read the "
                    "last progress note in run output and verify the pushed branch."
                )
            return f"Check {action} for #{number} now."
    if ready:
        return f"Continue #{ready[0]} and independent work now."
    if waiting:
        when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(until))
        return f"Wait for {action} on #{number} until {when}, then check again."
    return ""


def reminder(start, session):
    path = location(start)
    state = path and openwork.read_json(path, LIMIT)
    if state:
        step = next_step(state) or "Report outstanding decisions once and finish."
        if session and state.get("session") == session:
            return f"Resume this session's open work. {GUIDE} {step}"
        return (
            f"Open work was in progress. {step} See carry.py status. "
            "Do not act on this reminder alone."
        )


def requests_work(text):
    """Only direct instructions in unquoted, unambiguous prose."""
    if UNCLEAR.search(text):
        return False
    return any(
        WORK.fullmatch(" ".join(clause.split()))
        for clause in re.split(r"[,;.!\n]", text)
    )


def task_finished(path, state, text):
    """A delivered result is progress once, even if its notice is replayed."""
    task = re.search(r"<task-id>([a-z0-9._-]{1,128})</task-id>", text)
    if not task or not re.search(r"<status>(completed|failed|killed)</status>", text):
        return
    seen = state.setdefault("finished", [])
    if task[1] not in seen:
        seen.append(task[1])
        state.update(reminded=False, parked=False)
        save(path, state)
        print("Read the background result and record the next step.", GUIDE)


def prompt(path, data, session):
    raw = data["prompt"].lower()
    text = " ".join(raw.split())
    state = openwork.read_json(path, LIMIT)
    owner = state and state.get("session") == session
    if text.startswith("<task-notification>") and text.endswith("</task-notification>"):
        if owner:
            task_finished(path, state, text)
        return
    if STOP.fullmatch(text):
        if owner:
            path.unlink(missing_ok=True)
        return
    if requests_work(raw):
        if not state:
            state = {"items": {}}
    elif not state or text.rstrip(".!") not in ("continue", "carry on", "resume"):
        if owner:
            print("Handle this message first, then resume open work.", GUIDE)
        return
    if not owner:
        state.update(session=session, reminded=False, parked=False)
        save(path, state)
    print(GUIDE, next_step(state))


def hook(data):
    event = data["hook_event_name"]
    session = data["session_id"]
    if not session or not isinstance(session, str) or data.get("stop_hook_active"):
        return
    path = location(data["cwd"])
    if not path:
        return
    if event == "UserPromptSubmit":
        prompt(path, data, session)
    elif event == "Stop":
        state = openwork.read_json(path, LIMIT)
        if not state or state.get("session") != session:
            return
        step = next_step(state)
        # A wait can become due without another prompt or record command.
        # Older runs used True for an already delivered reminder.
        if not step or state["reminded"] in (True, step):
            return
        if state["parked"] and step.startswith("Wait "):
            return
        state["reminded"] = step
        save(path, state)
        kitlog.log("carry", "block", "carry.next", "open work remains", data)
        print(
            json.dumps(
                {
                    "decision": "block",
                    "reason": f"Open work remains [carry.next]\nNext: {step} {GUIDE}",
                }
            )
        )


def record(items, number, step, result, action, *deadline):
    if not re.fullmatch("[1-9][0-9]{0,11}", number):
        raise ValueError("expected issue or PR number")
    if action not in (*WAITS, "ready", "check", "owner", "done"):
        raise ValueError("unknown next step")
    item = items.setdefault(number, {"seen": {}})
    key = hashlib.sha256(json.dumps([step, result]).encode()).hexdigest()
    seen = item["seen"]
    seen[key] = seen.get(key, 0) + 1
    if seen[key] >= 2 and action not in TERMINAL:
        action = "stalled"
    item.update(step=step, result=result, next=action)
    item.pop("until", None)
    if action in WAITS:
        (until,) = deadline
        item["until"] = int(until)


def command(verb, *args):
    if verb in ("check", "claim", "solved", "release"):
        import issue_claims

        sys.exit(issue_claims.command(verb, *args))
    path = location(os.getcwd())
    state = path and openwork.read_json(path, LIMIT)
    if not state:
        print("No active run.")
        return
    items = state["items"]
    if verb in ("stop", "finish"):
        if verb == "finish" and items and next_step(state):
            raise ValueError("work remains")
        path.unlink()
        return
    if verb == "record":
        if items.get(args[0], {}).get("next") != "stalled":
            record(items, *args)
            state.update(reminded=False, parked=False)
    elif verb == "until":
        number, until = args
        if items[number]["next"] not in WAITS or int(until) <= time.time():
            raise ValueError("expected a waiting item and future time")
        if items[number]["until"] != int(until):
            items[number]["until"] = int(until)
            state.update(reminded=False, parked=False)
    elif verb == "park" and next_step(state).startswith("Wait "):
        state["parked"] = True
    elif verb != "status":
        raise ValueError("expected status, record, until, park, stop or finish")
    step = next_step(state)
    if verb != "status":
        save(path, state)
    print(step or "Report decisions and stalled items once, then finish.")
    for number, item in items.items():
        print(f"#{number}", json.dumps({k: v for k, v in item.items() if k != "seen"}))


def read_event():
    """Bound even a pipe whose writer never closes it."""
    fd = sys.stdin.fileno()
    deadline = time.monotonic() + 0.5
    raw = bytearray()
    while len(raw) <= LIMIT:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return
        chunk = os.read(fd, 65536)
        if not chunk:
            hook(json.loads(raw))
            return
        raw.extend(chunk)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        try:
            command(*sys.argv[1:])
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            sys.exit(str(exc))
    else:
        with contextlib.suppress(Exception):  # never hold a turn on a fault
            sys.stdout.reconfigure(encoding="utf-8")
            read_event()
