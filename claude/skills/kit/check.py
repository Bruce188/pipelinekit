#!/usr/bin/env python3
"""pipelinekit self-check: report what is not working in an installed kit.

Usage:
  check.py [--json] [--quick] [--verbose] [--exit-zero] [--days N] [--session ID]
           [--no-remote | --refresh]
  check.py --write-manifest REPO_ROOT

Sections: install, changes since install (against the install manifest), a
live probe of every hook (must block, must allow), the environment, whether
the remote has a newer kit (asked at most once a day, while the other
checks run, never a failure), and the activity of the hooks: what they
blocked, asked about or failed on in the last N days (default 7), read from
their event log.
`--quick` skips the probes, the update check, the activity and everything slow.

Exit 0 = healthy, 1 = problems found, 2 = the checker itself failed.
Stdlib only. Reads $CLAUDE_HOME (default ~/.claude) and changes nothing in it.
"""

# ruff: noqa: E402, F403, F405
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
import threading
import time
import types

# Run from the install: no cache file may appear next to it.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from check_core import *
    from check_project import check_project
except ImportError as e:  # a module missing or broken in the install
    print(
        f"check.py: cannot load its modules ({e}); install the kit again",
        file=sys.stderr,
    )
    raise SystemExit(0 if "--exit-zero" in sys.argv else 2) from None

# gh's login and Playwright. Without the file, only Changes since install says
# so (`missing: skills/kit/check_tools.py`), and not with --quick.
try:
    import check_tools
except ImportError:
    check_tools = None
try:  # what a cloud session needs; read with --cloud only
    import check_cloud
except ImportError:
    check_cloud = None
try:  # which parts are active; in a cloud session only
    import check_parts
except ImportError:
    check_parts = None
try:  # the Bash sandbox and gh's login file
    import check_sandbox
except ImportError:
    check_sandbox = None

# ---------------------------------------------------------------- environment


def is_wsl() -> bool:
    try:
        with open("/proc/sys/kernel/osrelease", encoding="utf-8") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def check_design_plugin(c: Check) -> None:
    """One info line when the user settings enable frontend-design as a plugin
    and the kit's copy is installed (without it there are no two copies).

    A key is repeated only when it reads as a plain name; the rest are counted.
    """
    if not os.path.isfile(c.path(f"skills/{DESIGN_SKILL}/SKILL.md")):
        return
    plugins = as_dict(as_dict(c.settings).get("enabledPlugins"))
    found = [
        key
        for key, on in plugins.items()
        if on is True and DESIGN_PLUGIN_KEY.fullmatch(key)
    ]
    if not found:
        return
    shown = sorted(key for key in found if plain(key, PLAIN_NAME))
    if shown:
        more = len(found) - 1
        tail = f"Plugin: {shown[0]}" + (f" and {more} more" if more else "")
    else:
        tail = f"Plugin entries: {len(found)}"
    c.add("environment", "info", f"{DESIGN_PLUGIN_NOTE} {tail}")


def check_project_lines(c: Check) -> None:
    """The project's `High risk:` and `Second family:` lines, read by the judge
    loop's own rule; information only."""
    top = git_value("rev-parse", "--show-toplevel")
    if not top:
        return
    here = os.path.dirname(os.path.abspath(__file__))
    loop_dir = os.path.join(here, "..", "judge-loop")
    sys.path.insert(0, os.path.normpath(loop_dir))
    try:
        from loop_start import parse_switches
    except Exception:  # noqa: BLE001 - no judge loop next to the kit: show nothing
        return
    finally:
        sys.path.pop(0)
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        path = os.path.join(top, rel)
        try:
            if os.path.islink(path) or os.path.getsize(path) > 1_000_000:
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for key, value, number, _ in parse_switches(text):
            if key in ("High risk", "Second family") and value is not None:
                shown = ", ".join(value) if isinstance(value, list) else value
                c.add(
                    "environment",
                    "info",
                    f"{key}: {clean(shown)} ({rel}:{number}; the judge loop reads it "
                    "from the base branch)",
                )


def check_environment(c: Check) -> None:
    v = sys.version_info
    version = f"python3 {v.major}.{v.minor}.{v.micro}"
    if v >= (3, 10):
        c.add("environment", "info", version)
    else:
        c.add("environment", "warn", f"{version}: the kit is tested on 3.10 and newer")
    if is_wsl():
        c.add("environment", "info", WSL_NOTE)
    if os.environ.get("PIPELINEKIT_SESSION_CHECK") == "0":
        c.add(
            "environment",
            "info",
            "the session-start check is switched off (PIPELINEKIT_SESSION_CHECK=0)",
        )
    check_design_plugin(c)
    if check_sandbox:  # reads settings and starts no program: --quick too
        check_sandbox.check(c)
    check_project_lines(c)
    if c.quick:
        return
    # Chromium starts while the tools below answer; its lines keep their place.
    browser: list[tuple] = []
    probe = None
    if check_tools:
        probe = threading.Thread(
            target=check_tools.check_playwright,
            args=(
                types.SimpleNamespace(add=lambda *line: browser.append(line)),
                check_tools.python_playwright(),
            ),
            daemon=True,
        )
        probe.start()
    for prog, args, missing in (
        (
            "gitleaks",
            ["version"],
            "gitleaks not installed (pre-commit secret scan skipped)",
        ),
        (
            "claude",
            ["--version"],
            "claude CLI not on PATH (install: https://claude.ai/install.sh)",
        ),
        (
            "gh",
            ["--version"],
            "gh not installed (the ship skill needs it for pull requests)",
        ),
    ):
        if not shutil.which(prog):
            c.add("environment", "info", missing)
            continue
        rc, out, err = run([prog, *args])
        if rc != 0:
            # What a crashing program prints is not a version: do not echo it.
            command = " ".join([prog, *args])
            how = "did not run to the end" if rc is None else f"failed (exit {rc})"
            c.add(
                "environment",
                "warn",
                f"{command} {how}",
                fix=f"run {command} to see the error, then reinstall {prog}",
            )
            continue
        first = ((out or err).strip().splitlines() or ["version unknown"])[0]
        label = "claude CLI" if prog == "claude" else prog
        c.add("environment", "pass", f"{label}: {first.removeprefix('gh version ')}")
        if prog == "gh" and check_tools:
            check_tools.check_gh_login(c)
    if probe:
        probe.join()
        for line in browser:
            c.add(*line)
        with contextlib.suppress(OSError):  # the current folder may be gone
            check_tools.check_node_playwright(
                c, os.getcwd(), git_value("rev-parse", "--show-toplevel")
            )
    local = git_value("config", "--local", "--get", "core.hooksPath")
    if local and not same_path(local, c.path("git-hooks")):
        shown = shown_path(local)
        c.add(
            "environment",
            "warn",
            "this repository sets its own core.hooksPath"
            + (f" ({shown})" if shown else "")
            + ": the kit git hooks do not run here",
        )


# ---------------------------------------------------------------- activity


def check_activity(c: Check) -> None:
    """What the hooks blocked, asked about, let through or failed on."""
    off = os.environ.get("PIPELINEKIT_LOG") == "0"
    if off:
        c.add("activity", "info", "the event log is switched off (PIPELINEKIT_LOG=0)")
    now = time.time()
    since = now - c.days * 86400
    directory = state_dir()
    logs = [os.path.join(directory, n) for n in ("events.jsonl.1", "events.jsonl")]
    # A log that is there and cannot be read is named, not taken for empty.
    lost = [
        p
        for p in logs
        if os.path.lexists(p) and not (os.path.isfile(p) and os.access(p, os.R_OK))
    ]
    if os.path.lexists(directory) and not (
        os.path.isdir(directory) and os.access(directory, os.R_OK | os.X_OK)
    ):
        lost = [directory]
    for path in lost:
        c.add("activity", "info", f"the event log cannot be read: {clean(path)}")
    seen: set[tuple] = set()
    groups: dict[tuple[str, str, str], dict] = {}
    for e in read_events(directory):
        # An event from the future was written by a clock that was wrong.
        if e["when"] < since or e["when"] > now + 300:
            continue
        if c.session and e.get("session") != c.session:
            continue
        key = (e["hook"], e["rule"], e["kind"])
        call = e.get("tool_use_id")
        if isinstance(call, str) and call:
            # One command can trip the same rule once per program in it.
            if (call, *key) in seen:
                continue
            seen.add((call, *key))
        g = groups.setdefault(key, {"count": 0, "last": -1, "reason": ""})
        g["count"] += 1
        if e["when"] >= g["last"]:
            g["last"] = e["when"]
            g["reason"] = clean(e.get("reason") or "", 200)
    if not groups:
        if not off and not lost:
            c.add("activity", "info", f"no blocks, asks or hook errors ({c.window})")
        return
    ordered = sorted(groups.items(), key=lambda kv: (-kv[1]["last"], kv[0]))
    hidden: list[str] = []
    extra = 0
    for n, ((hook, rule, kind), g) in enumerate(ordered):
        when = time.gmtime(g["last"])
        c.activity.append(
            {
                "hook": hook,
                "rule": rule,
                "kind": kind,
                "count": g["count"],
                "last": time.strftime("%Y-%m-%dT%H:%M:%SZ", when),
                "reason": g["reason"],
            }
        )
        if n >= ACTIVITY_LINES:
            # A failed hook is not dropped for newer blocks.
            if kind != "error" or extra >= ACTIVITY_LINES:
                hidden.append(kind)
                continue
            extra += 1
        times = "once" if g["count"] == 1 else f"{g['count']} times"
        msg = (
            f"{rule} ({hook}): {EVENT_KINDS[kind]} {times}, "
            f"last {time.strftime('%Y-%m-%d %H:%M UTC', when)}"
        )
        if g["reason"]:
            msg += f": {g['reason']}"
        c.add("activity", "warn" if kind == "error" else "info", msg)
    if hidden:
        failed = hidden.count("error")
        c.add(
            "activity",
            "warn" if failed else "info",
            f"{plural(len(hidden), 'more rule')} not shown"
            + (f", {failed} of them failed" if failed else "")
            + " (--json lists them all)",
        )


# ---------------------------------------------------------------- report


# ---------------------------------------------------------------- updates


def age(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{round(seconds / 60)} minutes ago"
    return f"{round(seconds / 3600)} hours ago"


def remote_env() -> dict:
    """git may not ask for a password: there is nobody to answer."""
    return dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true")


def ask_remote(checkout: str, branch: str) -> dict:
    """What origin has on the branch: state ok, gone or unreachable."""
    ref = f"refs/heads/{branch}"
    rc, out = run_group(
        ["git", "-C", checkout, "ls-remote", "--heads", "origin", ref],
        remote_env(),
        UPDATE_TIMEOUT,
    )
    if rc != 0:
        return {"state": "unreachable", "commit": ""}
    for line in out.splitlines():
        commit, _, name = line.partition("\t")
        if name.strip() == ref and COMMIT.fullmatch(commit):
            return {"state": "ok", "commit": commit}
    return {"state": "gone", "commit": ""}


def update_cache() -> str:
    return os.path.join(state_dir(), "update.json")


def cached_answer(checkout: str, branch: str, now: float) -> dict | None:
    data = as_dict(load_json(update_cache())[0])
    state, at = data.get("state"), data.get("checked_at")
    commit = str(data.get("commit") or "")
    if (
        data.get("checkout") != checkout
        or data.get("branch") != branch
        or state not in UPDATE_TTL
        or isinstance(at, bool)
        or not isinstance(at, (int, float))
        or not 0 <= now - at < UPDATE_TTL[state]
        or (state == "ok" and not COMMIT.fullmatch(commit))
    ):
        return None
    return {"state": state, "commit": commit, "checked_at": at}


def store_answer(checkout: str, branch: str, answer: dict) -> None:
    """Best effort: without the file the remote is asked again next time."""
    path = update_cache()
    record = {
        "checked_at": answer["checked_at"],
        "checkout": checkout,
        "branch": branch,
        "state": answer["state"],
        "commit": answer["commit"],
    }
    with contextlib.suppress(OSError):
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f)
        os.replace(path + ".tmp", path)


def checkout_problem(checkout: str, installer: bool = False) -> str:
    """Why the checkout an install was made from cannot be used, or ''."""
    # A path that is not absolute would mean the directory this runs in.
    if not os.path.isabs(checkout) or not os.path.isdir(checkout):
        return "the checkout this install was made from is not there"
    if not os.path.exists(os.path.join(checkout, ".git")):
        return "the folder this install was made from is not a git checkout"
    script = os.path.join(checkout, "scripts", "install.sh")
    if installer and not os.path.isfile(script):
        return "the checkout this install was made from has no scripts/install.sh"
    return ""


HAND_FIX = "git pull --ff-only in the checkout, then the installer"


def branch_problem(branch: str) -> str:
    """Why the branch in the install manifest cannot be used, or ''."""
    if not branch:
        return "the install was made from a checkout that was on no branch"
    if not BRANCH.fullmatch(branch):
        return "the branch in the install manifest is not a name the kit takes"
    return ""


def update_source(c: Check) -> tuple[str, str, str]:
    """Checkout, branch and commit the install was made from."""
    m = as_dict(c.manifest)
    checkout, branch, installed = (
        str(m.get(k) or "") for k in ("checkout", "branch", "commit")
    )
    return checkout, branch, installed


def start_update(c: Check) -> None:
    """Ask origin in the background when check_update will need its answer.

    The probes and the environment checks take their seconds meanwhile, so a
    remote that does not answer adds at most what is left of its 5 seconds
    once they are done.
    """
    checkout, branch, installed = update_source(c)
    if (
        not c.remote
        or os.environ.get("PIPELINEKIT_UPDATE_CHECK") == "0"
        or checkout_problem(checkout, installer=True)
        or not COMMIT.fullmatch(installed)
        or branch_problem(branch)
        or (not c.refresh and cached_answer(checkout, branch, time.time()))
    ):
        return
    answer: dict = {}
    asked_at = int(time.time())

    def ask() -> None:
        answer.update(ask_remote(checkout, branch), checked_at=asked_at)

    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    c.asking = (thread, answer)


def answer_of_origin(c: Check, checkout: str, branch: str, now: float) -> dict:
    """The answer start_update asked for, or a new one."""
    if c.asking is None:
        return dict(ask_remote(checkout, branch), checked_at=int(now))
    thread, answer = c.asking
    thread.join(UPDATE_TIMEOUT + 5)  # run_group ends the call after the timeout
    if "state" in answer:
        return dict(answer)
    return {"state": "unreachable", "commit": "", "checked_at": int(now)}


def check_update(c: Check) -> None:
    """Is the remote ahead of this install? Informs; never a problem."""

    def skip(reason: str, why: str, fix: str = "") -> None:
        c.update = {"state": "unknown", "reason": reason}
        c.add("update", "info", f"not checked: {why}", fix)

    if os.environ.get("PIPELINEKIT_UPDATE_CHECK") == "0":
        c.update = {"state": "off", "reason": "switched-off"}
        c.add(
            "update",
            "info",
            "the update check is switched off (PIPELINEKIT_UPDATE_CHECK=0)",
        )
        return
    checkout, branch, installed = update_source(c)
    if checkout_problem(checkout, installer=True):
        # A checkout without its installer gets it back from origin.
        fix = "" if checkout_problem(checkout) else HAND_FIX
        return skip("no-checkout", checkout_problem(checkout, installer=True), fix)
    if not COMMIT.fullmatch(installed):
        return skip("no-commit", "the install manifest names no commit")
    head = git_value("-C", checkout, "rev-parse", "HEAD")
    if COMMIT.fullmatch(head) and head != installed:
        c.add(
            "update",
            "info",
            f"the checkout is at {head[:7]}, this install was made from "
            f"{installed[:7]}: the installer brings the install in line",
            REPAIR_FIX,
        )
    if branch_problem(branch):
        return skip("no-branch", branch_problem(branch))
    now = time.time()
    answer = None if c.refresh else cached_answer(checkout, branch, now)
    if answer is None:
        if not c.remote:
            return skip(
                "no-remote",
                "no recent answer of origin, and this run does not ask it",
            )
        answer = answer_of_origin(c, checkout, branch, now)
        store_answer(checkout, branch, answer)
    remote = answer["commit"]
    when = f"checked {age(max(0, now - answer['checked_at']))}"
    if answer["state"] == "unreachable":
        hours = UPDATE_TTL["unreachable"] // 3600
        return skip(
            "unreachable",
            f"origin did not answer (offline, no access or no such remote), {when}",
            f"origin is asked again {plural(hours, 'hour')} after that; to ask "
            f"now: python3 {c.path('skills/kit/check.py')} --refresh",
        )
    if answer["state"] == "gone":
        return skip("branch-gone", f"origin has no branch {branch}, {when}")
    c.update = {
        "state": "current",
        "branch": branch,
        "installed": installed,
        "remote": remote,
        "checked_at": int(answer["checked_at"]),
    }
    if remote == installed:
        c.add(
            "update",
            "pass",
            f"up to date with origin/{branch} ({remote[:7]}, {when})",
        )
        return None
    rc, _, _ = run(
        ["git", "-C", checkout, "merge-base", "--is-ancestor", remote, installed],
        timeout=5,
    )
    if rc == 0:
        c.update["state"] = "ahead"
        c.add(
            "update",
            "pass",
            f"ahead of origin/{branch}: this install is from {installed[:7]}, "
            f"the remote is at {remote[:7]} ({when})",
        )
        return None
    c.update["state"] = "available"
    count = git_value("-C", checkout, "rev-list", "--count", f"{installed}..{remote}")
    behind = f", {plural(int(count), 'commit')} ahead" if count.isdigit() else ""
    c.add(
        "update",
        "info",
        f"update available: origin/{branch} is at {remote[:7]}{behind}, "
        f"this install is from {installed[:7]} ({when})",
        "/kit update in a session, or from a shell: "
        f"python3 {c.path('skills/kit/update.py')} plan",
    )
    return None


def kit_info(c: Check) -> dict:
    m = as_dict(c.manifest)
    names_shown = {
        "version": PLAIN_VERSION,
        "commit": PLAIN_COMMIT,
        "branch": PLAIN_BRANCH,
        "installed_at": PLAIN_TIME,
    }
    # The checkout is named once, in the repair command.
    return {k: plain(m.get(k), p) for k, p in names_shown.items()}


def render_text(c: Check, verbose: bool) -> str:
    kit = {k: clean(v) for k, v in kit_info(c).items()}
    head = " ".join(x for x in ("pipelinekit", kit["version"]) if x)
    ref = ", ".join(x for x in (kit["commit"][:7], kit["branch"]) if x)
    lines = [
        head
        + (f" ({ref})" if ref else "")
        + f" at {c.home}"
        + (" (quick check)" if c.quick else "")
    ]
    for key, title in SECTIONS:
        items = [i for i in c.items if i["section"] == key]
        if not items:
            continue
        lines.append(f"{title} ({c.window})" if key == "activity" else title)
        whole = verbose or key in ("update", "parts")
        shown = [i for i in items if whole or i["level"] != "pass"]
        for i in shown:
            lines.append(f"  [{i['level']}] {i['msg']}")
            if "fix" in i:
                lines.append(f"         fix: {i['fix']}")
        hidden = len(items) - len(shown)
        if hidden:
            lines.append(f"  [pass] {plural(hidden, 'check')}")
    fails, warns = c.count("fail"), c.count("warn")
    if fails:
        lines.append(f"Result: {plural(fails, 'problem')}, {plural(warns, 'warning')}")
    elif warns:
        lines.append(f"Result: working, {plural(warns, 'warning')}")
    else:
        lines.append("Result: healthy")
    if fails or any(i.get("fix") == REPAIR_FIX for i in c.items):
        lines.append(f"Repair: {repair_hint(c)}")
    return "\n".join(lines)


def render_json(c: Check) -> str:
    return json.dumps(
        {
            "schema": SCHEMA,
            "home": c.home,
            "mode": "quick" if c.quick else "full",
            "kit": kit_info(c),
            "healthy": c.count("fail") == 0,
            "counts": {k: c.count(k) for k in ("fail", "warn", "info", "pass")},
            "repair": repair_hint(c),
            "results": c.items,
            "update": c.update,
            "activity": c.activity,
        },
        indent=2,
    )


def run_checks(
    home: str,
    quick: bool,
    days: int = 7,
    session: str = "",
    remote: bool = True,
    refresh: bool = False,
    cloud: bool = False,
    from_skill: bool = False,
) -> Check:
    c = Check(home, quick, days, session)
    c.remote, c.refresh = remote, refresh
    if not quick:
        start_update(c)
    check_install(c)
    check_drift(c)
    if not quick:
        probe(c)
    check_environment(c)
    if check_parts:
        check_parts.check_parts(c, from_skill)
    if cloud and check_cloud:
        check_cloud.check_cloud(c)
    elif cloud:
        c.add("cloud", "fail", "check_cloud.py is missing", "run the installer again")
    check_project(c)
    if quick:
        c.update = {"state": "unknown", "reason": "quick"}
    else:
        check_update(c)
        check_activity(c)
    return c


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Report what is not working in a pipelinekit install."
    )
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    ap.add_argument(
        "--quick", action="store_true", help="no live probes, no slow checks"
    )
    ap.add_argument(
        "-v", "--verbose", action="store_true", help="list passed checks too"
    )
    ap.add_argument("--exit-zero", action="store_true", help="exit 0 whatever is found")
    ap.add_argument(
        "--days",
        type=int,
        default=7,
        metavar="N",
        help="activity of the last N days (1 to 365, default 7)",
    )
    ap.add_argument(
        "--session",
        default="",
        metavar="ID",
        help="activity of one Claude Code session only",
    )
    ap.add_argument(
        "--cloud",
        action="store_true",
        help="also check that this session can judge and test a branch and send "
        "the records to the machine that merges",
    )
    asking = ap.add_mutually_exclusive_group()
    asking.add_argument(
        "--no-remote",
        action="store_true",
        help="do not ask the remote for updates; a stored answer is still shown "
        "while it is fresh (24 hours, 1 hour for one that did not answer)",
    )
    asking.add_argument(
        "--refresh",
        action="store_true",
        help="ask the remote for updates now, also when it answered earlier",
    )
    # Only the /kit skill passes it: its report then shows that skills load.
    ap.add_argument("--from-skill", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--write-manifest", metavar="REPO_ROOT", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if not 1 <= args.days <= 365:
        ap.error("--days takes a whole number from 1 to 365")
    if args.session and not SESSION.fullmatch(args.session):
        ap.error("--session takes a session id (letters, digits, - and _)")
    home = os.environ.get("CLAUDE_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude"
    )
    if args.write_manifest:
        write_manifest(args.write_manifest, home)
        return 0
    c = run_checks(
        home,
        args.quick,
        args.days,
        args.session,
        not args.no_remote,
        args.refresh,
        args.cloud,
        args.from_skill,
    )
    print(render_json(c) if args.json else render_text(c, args.verbose))
    return 0 if args.exit_zero or c.count("fail") == 0 else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        # A character the terminal cannot show must not end the report.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        code = main()
    except Exception as exc:  # the checker must not die with a traceback
        print(f"pipelinekit check failed: {type(exc).__name__}: {clean(exc)}")
        code = 0 if "--exit-zero" in sys.argv else 2
    raise SystemExit(code)
