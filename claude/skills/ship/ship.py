#!/usr/bin/env python3
"""Finish a pull request you opened: test record, CI wait, gated merge.

  ship.py status [--json] [--exit-zero]    every merge gate and why it holds or not
  ship.py prepare                          before the test: keep docs/uat/ out of
                                           git, print where the reports go
  ship.py record --result pass|fail ...    store one round of the acceptance test
  ship.py wait [--timeout S] [--grace S]   return when CI on the head commit is done
  ship.py merge [NUMBER] [--dry-run] [--stay]
                                           check the gates, wait for CI, merge;
                                           NUMBER must be this branch's own
  ship.py park --reason TEXT [--open ID]   stop for the owner: label the pull
                                           request, open an issue for the owner
  ship.py green [--base B]                 did the latest CI run on base and head pass
  ship.py combined [--release B]           merge the open stack locally and check it

Exit codes: 0 ok; 1 a failed or pending gate or check; 2 usage or tool error; 3 stop and
ask the user (a review, a release, someone else's pull request, a project that
asks first, or a test loop that does not converge). A passed round says
whether the pull request is a release: `record --result pass --release no`.

Standard library only. Needs git and a signed-in gh.
"""

# ruff: noqa: E402, F403, F405
from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import re
import shlex
import sys
import time

# Run from the install: no cache file may appear next to it.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import ship_stack
    from ship_behind import (
        base_gate,
        behind_refusal,
        branch_name,
        conflict_detail,
        github_behind,
        open_pr,
    )
    from ship_checks import ci_workflow, current_criteria
    from ship_ci import RUNS_HERE, RUNS_ON_PRS
    from ship_combined import cmd_combined
    from ship_gates import *
    from ship_judged import clean
    from ship_links import after_merge
    from ship_open_work import (
        park,
        park_judge_stop,
        parked_refusal,
        waiting,
    )
except ImportError as e:  # a module missing or broken in the install
    print(
        f"ship.py: cannot load its modules ({e}); install the kit again",
        file=sys.stderr,
    )
    raise SystemExit(2) from None

# ---------------------------------------------------------------- output


def render(repo, pr, gates):
    if pr:
        state = (pr.get("state") or "OPEN").lower()
        note = f" ({state})" if state != "open" else ""
        if not note and pr.get("isDraft"):
            note = " (draft)"
        title = (
            f"Pull request #{pr.get('number')}: {pr.get('headRefName')} -> "
            f"{pr.get('baseRefName')}{note}"
        )
    else:
        title = f"Branch {repo.branch}: no pull request"
    lines = [title]
    for g in gates:
        lines.append(f"  {WORD[g['state']]:<5} {g['gate']:<11} {g['detail']}")
        lines.extend(f"{'':19}{hint}" for hint in g["hints"])
    bad = [g for g in gates if g["state"] in ("fail", "pending")]
    if verdict(gates) == 0:
        lines.append("Result: ready to merge")
    elif any(g["stop"] for g in bad):
        mine = ", ".join(g["gate"] for g in bad if g["stop"])
        lines.append(f"Result: stop and ask the user ({mine})")
    else:
        lines.append(f"Result: not ready ({', '.join(g['gate'] for g in bad)})")
    return "\n".join(lines)


def report(repo, pr, gates):
    return {
        "schema": SCHEMA,
        "branch": repo.branch,
        "head": repo.head,
        "pr": pr
        and {
            "number": pr.get("number"),
            "url": pr.get("url"),
            "base": pr.get("baseRefName"),
            "draft": bool(pr.get("isDraft")),
        },
        "ready": verdict(gates) == 0,
        "stop": verdict(gates) == EXIT_STOP,
        "gates": [
            {k: g[k] for k in ("gate", "state", "detail", "hints")} for g in gates
        ],
    }


def cmd_status(args, repo):
    pr = repo.pr()
    gates = evaluate(repo, pr, args.allow_no_checks, args.base or "")
    numbers, lines, error = waiting(repo, pr)
    if args.json:
        found = {"waiting": numbers, "waiting_error": error}
        print(json.dumps({**report(repo, pr, gates), **found}, indent=2))
    else:
        print("\n".join([*lines, render(repo, pr, gates)]))
    return 0 if args.exit_zero else verdict(gates)


def cmd_prepare(args, repo):
    """Before the acceptance test: keep docs/uat/ out of git, say where to write.

    `status` changes nothing in the repository, so this is the step that adds
    the exclude line before the tester writes its first file.
    """
    problem = ensure_ignored(repo)
    if problem:
        problem = f"{problem}. Add the line docs/uat/ to .git/info/exclude by hand"
    stem = repo.record_file.with_suffix("").relative_to(repo.root).as_posix()
    try:
        (repo.root / stem).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        why = exc.strerror or type(exc).__name__
        problem = (
            problem or f"could not make the folder {stem}/: {why}. Make it by hand"
        )
    print(f"Report: {stem}.md")
    print(f"Screenshots: {stem}/")
    if problem:
        print(f"Not ready: {problem}.")
        return EXIT_FAIL
    print("docs/uat/ is kept out of git.")
    return 0


# ---------------------------------------------------------------- CI wait


def grace_seconds(args, repo, base=None):
    """How long to wait for the first check of a pull request into `base`.

    No time where no workflow runs for it, or where --allow-no-checks says none
    runs for this change: a check that does show up is still waited for.
    """
    if args.grace is not None:
        return args.grace
    if getattr(args, "allow_no_checks", False):
        return 0
    return FIRST_CHECK if repo.expects_checks(base) else 0


def settle_seconds(args, repo, pr):
    """How long a draft has to stay mergeable after it is marked ready.

    A workflow can skip a draft and start when it is marked ready. Where one
    says so, or where no check has really run on the head yet and a workflow
    here runs on pull requests, the first check gets as long to show up as it
    gets in `wait`. A push workflow does not start then.
    """
    if args.settle is not None:
        return args.settle
    base = pr.get("baseRefName")
    expected = repo.runs_on_prs(base) and not args.allow_no_checks
    if repo.starts_on_ready() or (expected and not ran_checks(pr)):
        return max(SETTLE, grace_seconds(args, repo, base))
    return SETTLE


def nap(step, waited, *limits):
    """Sleep `step` seconds, or less when one of the limits comes first."""
    left = [limit - waited for limit in limits if limit > waited]
    time.sleep(max(0.01, min([step, *left])))


def wait_for_ci(repo, args):
    """Poll until every check on the local HEAD has finished.

    Returns (ci gate, pull request). `grace` is how long to wait for the first
    check to show up, and for GitHub to see a push, before judging; None takes
    the default for the pull request's base, no time where no check is
    expected, but still SETTLE seconds for GitHub to show the push. No check
    at all is a failure when a workflow here runs on pull requests or on
    pushes to this branch, unless the caller says that none of them runs for
    this change. A head commit that asks GitHub to skip the workflows fails at
    once: no check will come. A draft whose checks were all skipped gets the
    gate status shows: a check is still to come once it is marked ready.
    """
    grace, no_checks_ok = args.grace, args.allow_no_checks
    expected = None
    floor = SETTLE if grace is None else 0
    skip = ""
    start = time.monotonic()
    # A shorter --timeout counts from the first wait. The watch after marking
    # ready shares its deadline, including the gate checks between the two.
    args.deadline = min(repo.ci_deadline, start + args.timeout)
    timeout = args.deadline - start
    shown = ""
    while True:
        pr = repo.pr()
        if pr is None or pr.get("state") != "OPEN":
            return gate("ci", "fail", f"no open pull request for {repo.branch}"), pr
        if expected is None:  # the base is known from the first answer on
            base = pr.get("baseRefName")
            expected = repo.expects_checks(base) and not no_checks_ok
            skip = skip_for(repo, repo.head, base) if expected else ""
            prs = repo.runs_on_prs(base) and not no_checks_ok
            if grace is None:
                grace = FIRST_CHECK if expected else 0
        waited = time.monotonic() - start
        seen = pr.get("headRefOid") == repo.head
        passed, failed, pending = sort_checks(
            pr.get("statusCheckRollup") if seen else []
        )
        if failed or (seen and passed and not pending):
            return ci_gate(pr, skip=skip, prs=prs), pr
        if seen and not pending and skip:  # no check is to come
            return gate("ci", "fail", skip_detail(skip, repo.head)), pr
        if seen and not pending and waited >= grace:
            if expected:
                detail = (
                    f"no check has shown up after {int(waited)} s, and {RUNS_HERE}: "
                    "look at the Actions tab; when none of them runs for this "
                    "change, add --allow-no-checks"
                )
                return gate("ci", "fail", detail), pr
            why = (
                "--allow-no-checks says none runs for this change"
                if no_checks_ok
                else "no workflow here runs on pull requests or on pushes to "
                "this branch"
            )
            return gate(
                "ci", "pass", f"no CI checks on this pull request, and {why}"
            ), pr
        if not seen and waited >= max(grace, floor):
            detail = (
                f"the pull request's head is {short(pr.get('headRefOid'))}, "
                f"local HEAD is {short(repo.head)}: push first"
            )
            return gate("ci", "fail", detail), pr
        if waited >= timeout:
            names = clean(check_names(pending)) or "no check has shown up"
            detail = (
                f"still running after {int(waited)} s: {names}. "
                f"Run ship.py {args.cmd} again"
            )
            return gate("ci", "pending", detail), pr
        if pending:
            line = f"waiting for CI: {len(passed)} finished, {len(pending)} running"
        elif seen:
            line = "waiting for the first check to show up"
        else:
            line = "waiting for GitHub to show the pushed commit"
        if line != shown:
            progress(line)
            shown = line
        nap(poll_seconds(), waited, timeout, *(() if pending else (grace, floor)))


def cmd_wait(args, repo):
    ci, _ = wait_for_ci(repo, args)
    print(f"CI {WORD[ci['state']]}: {ci['detail']}")
    for hint in ci["hints"]:
        print(f"  {hint}")
    return 0 if ci["state"] == "pass" else EXIT_FAIL


# ---------------------------------------------------------------- merge


def merge_plan(repo, pr, args):
    """Merge method and commit subject, following what the base branch does.

    Returns (method, subject, problem); `problem` says why there is no plan.
    """
    info = repo.info()
    allowed = [m for m, key in METHODS.items() if info.get(key)] or ["merge"]
    if args.method and args.method not in allowed:
        problem = (
            f"this repository does not allow {args.method} merges "
            f"(allowed: {', '.join(allowed)})"
        )
        return "", "", problem
    ref = f"refs/remotes/{repo.remote}/{pr.get('baseRefName')}"
    fmt = "--format=%h%x09%P%x09%s"  # the hash keeps the line from starting with a tab
    out = repo.try_git("log", "--first-parent", "-n", "30", fmt, ref)[1]
    rows = [line.split("\t", 2) for line in out.splitlines() if line.count("\t") >= 2]
    subjects = [subject for _, _, subject in rows]
    merges = [subject for _, parents, subject in rows if len(parents.split()) > 1]
    method = args.method
    if not method and "merge" in allowed and (merges or "squash" not in allowed):
        method = "merge"
    if not method:
        method = "squash" if "squash" in allowed else allowed[0]
    subject = args.subject
    sample = merges or subjects
    if not subject and method == "merge" and sample:
        conventional = sum(bool(CONVENTIONAL.match(s)) for s in sample)
        if conventional * 2 > len(sample):
            subject = f"chore: merge {pr.get('headRefName')}"
    return method, subject, ""


def watch(repo, number, target, deadline, settle=0, marked=False, expected=False):
    """Read the pull request again until GitHub's view of it has held still.

    Marking a draft ready can start checks, request a review from the code
    owners and bring branch protection in, and none of that shows at once. So
    after `marked` the pull request has to look mergeable for `settle` seconds
    and on two reads at least. With `expected`, a workflow here runs on pull
    requests, so by then a check must have run: one that was skipped on the
    draft does not count. Returns None when it can be merged, else the gate
    that does not hold.
    """
    looks = 2 if marked else 1
    start = time.monotonic()
    timeout = deadline - start
    calm_from = None
    calm = unknown = 0
    shown = ""
    while True:
        pr = repo.pr()
        state = (pr or {}).get("state") or "CLOSED"
        if state == "MERGED":
            return gate("pr", "fail", f"#{number} is already merged, not by this run")
        if state != "OPEN":
            return gate("pr", "fail", f"#{number} was closed")
        head, base = pr.get("headRefOid") or "", pr.get("baseRefName")
        if str(pr.get("number")) != number or base != target:
            return gate(
                "pr", "fail", "pull request or base changed: run ship.py merge again"
            )
        if head != repo.head:
            detail = (
                f"the head of #{number} is now {short(head)}, the tested commit "
                f"is {short(repo.head)}: pull and test again"
            )
            return gate("current", "fail", detail)
        review = review_gate(pr)
        if review["state"] != "pass":
            return review
        _, failed, pending = sort_checks(pr.get("statusCheckRollup"))
        if failed:
            detail = f"checks failed: {check_names(failed)}"
            return gate("ci", "fail", detail, hints=log_hints(failed))
        merge_state = pr.get("mergeStateStatus") or "UNKNOWN"
        if merge_state == "DIRTY" or pr.get("mergeable") == "CONFLICTING":
            detail = conflict_detail(repo, base, open_pr(number))
            return gate("up-to-date", "fail", detail)
        if merge_state == "BEHIND":
            detail = github_behind(repo, base, open_pr(number))
            return gate("up-to-date", "fail", detail)
        draft = bool(pr.get("isDraft")) or merge_state == "DRAFT"
        if draft and not marked:
            return gate("draft", "fail", f"#{number} was turned into a draft")
        waited = time.monotonic() - start
        step, limit, line = min(poll_seconds(), 3), timeout, shown
        if pending:
            # A check showed up: from here on the usual time to settle is enough.
            calm, calm_from, settle = 0, None, min(settle, SETTLE)
            if waited >= timeout:
                names = clean(check_names(pending))
                detail = (
                    f"checks still running after {int(waited)} s: {names}. "
                    "Run ship.py merge again"
                )
                return gate("ci", "pending", detail)
            step = poll_seconds()
            line = f"waiting for CI: {len(pending)} running"
        elif draft or merge_state == "UNKNOWN":
            calm, calm_from = 0, None
            unknown += 1  # counted over the whole watch, so this always ends
            if unknown >= UNKNOWN_LOOKS and draft:
                detail = (
                    f"GitHub still shows #{number} as a draft after it was "
                    "marked ready: run ship.py merge again"
                )
                return gate("draft", "pending", detail)
            if unknown >= UNKNOWN_LOOKS:
                detail = (
                    f"GitHub has not said whether #{number} can be merged: "
                    "run ship.py merge again"
                )
                return gate("mergeable", "pending", detail)
        else:
            calm += 1
            if calm_from is None:
                calm_from = waited
            limit = calm_from + settle
            if calm >= looks and waited >= limit:
                if marked and expected and not ran_checks(pr):
                    detail = (
                        f"no check ran on #{number} in the {int(waited)} s after "
                        f"it was marked ready, and {RUNS_ON_PRS}: look at the "
                        "Actions tab; when none of them runs for this change, "
                        "add --allow-no-checks"
                    )
                    return gate("ci", "fail", detail)
                return owner_hold(repo, pr)
            if settle >= 1:
                line = f"watching #{number} for {settle:g} s before the merge"
        if waited >= timeout:
            detail = f"#{number} has not settled yet. Run ship.py merge again"
            return gate("mergeable", "pending", detail)
        if line != shown:
            progress(line)
            shown = line
        nap(step, waited, timeout, limit)


def update_base(repo, base):
    """Switch to the merged base; one sentence on where that left the checkout."""
    for step in (
        ("fetch", "-q", repo.remote),
        ("checkout", "-q", base),
        ("merge", "-q", "--ff-only", f"{repo.remote}/{base}"),
    ):
        rc, out, err = repo.try_git(*step)
        if rc:
            why = git_said(err or out, rc).rstrip(".")
            failed = f"git {' '.join(step)} failed: {why}"
            now = repo.try_git("branch", "--show-current")[1] or "no branch"
            if now == base:
                return (
                    f"Now on {base}, which could not be brought up to "
                    f"{repo.remote}/{base}: {failed}."
                )
            return f"Still on {now}: {failed}."
    return f"Now on {base} at {short(repo.try_git('rev-parse', 'HEAD')[1])}."


def refusal(gates, dry_run):
    """The last line when a gate prevents a merge."""
    bad = [g for g in gates if g["state"] in ("fail", "pending")] or gates
    # A judge loop still running names its folder first: it will change the head.
    running = [g for g in bad if g.get("running")]
    first = next((g for g in bad if g["stop"]), (running or bad)[0])
    rest = ", ".join(g["gate"] for g in bad if g is not first)
    also = f" Also not holding: {rest}." if rest else ""
    line = f"{first['gate']}: {first['detail'].rstrip('.')}.{also}"
    if not dry_run and first["gate"] == "green" and first["state"] == "pending":
        line += " Run ship.py merge again."
    return f"STOP: {line} Ask the user." if first["stop"] else f"Not merged: {line}"


def login(repo):
    """The user's login, '' when gh cannot say."""
    try:
        return repo.user()
    except ToolError:
        return ""


def finish(args, repo, pr, followups=()):
    """Every gate holds: mark ready, watch, merge. The outcome is the last line."""
    number, base = str(pr.get("number")), pr.get("baseRefName")
    draft = bool(pr.get("isDraft"))
    method, subject, problem = merge_plan(repo, pr, args)
    if problem:
        print(f"Not merged: {problem}.")
        return EXIT_TOOL
    cmd = ["pr", "merge", number, f"--{method}", "--match-head-commit", repo.head]
    if subject:
        cmd.append(f"--subject={subject}")
    settle = settle_seconds(args, repo, pr) if draft else args.settle or 0
    if args.dry_run:
        first = ""
        if draft:
            first = f"mark #{number} ready, watch it for {settle:g} s, then "
        print(f"Dry run. Would {first}run: gh {shlex.join(cmd)}")
        return 0
    undrafted = ""
    if draft:
        # A retry cannot tell that we just marked a draft ready. Leave time
        # for the ready call, the first read and the full observation period.
        if time.monotonic() + 2 * GH_TIMEOUT + settle > repo.ci_deadline:
            print("Not merged: no time to watch the draft. Run ship.py merge again.")
            return EXIT_FAIL
        rc, out, err = repo.gh("pr", "ready", number)
        if rc:
            why = said(err or out, rc).rstrip(".")
            print(f"Not merged: gh pr ready failed: {why}.")
            return EXIT_TOOL
        undrafted = f" #{number} is no longer a draft."
    # Marking the draft ready starts a run only where a workflow runs on pull
    # requests: only there must a check have run by the end of the watch.
    expected = repo.runs_on_prs(base) and not args.allow_no_checks
    problem = watch(repo, number, base, args.deadline, settle, draft, expected)
    if problem:
        for hint in problem["hints"]:
            print(f"  {hint}")
        if problem["gate"] in ("pr", "draft"):
            undrafted = ""
        if problem["stop"]:
            print(f"STOP: {problem['detail']}.{undrafted} Ask the user.")
            return EXIT_STOP
        print(f"Not merged: {problem['detail']}.{undrafted}")
        return EXIT_FAIL
    # The base may have moved while the pull request was watched.
    again = base_gate(repo, pr)
    if again["state"] == "pass":
        again = green_gate(repo, base, pr.get("headRefName") or "", repo.head)
    if again["state"] != "pass":
        for hint in again["hints"]:
            print(f"  {hint}")
        retry = " Run ship.py merge again." if again["state"] == "pending" else ""
        print(f"Not merged: {again['detail'].rstrip('.')}.{undrafted}{retry}")
        return verdict([again])
    # The issue checklist can change even when the pull request body does not.
    repo.__dict__.pop("_links", None)
    for check in (
        linked_gate(repo, pr, followups),
        criteria_gate(repo, pr),
        tested_gate(repo, repo.head, pr, base),
    ):
        if check["state"] != "pass":
            print(refusal([check], False) + undrafted)
            return verdict([check])
    if command_timeout(repo, MERGE_TIMEOUT) < MERGE_TIMEOUT:
        print(f"Not merged: too little time left. Run ship.py merge again.{undrafted}")
        return EXIT_FAIL
    rc, out, err = repo.gh(*cmd, timeout=MERGE_TIMEOUT)
    if rc:
        why = said(err or out, rc).rstrip(".")
        print(f"Not merged: gh pr merge failed: {why}.{undrafted}")
        return EXIT_FAIL
    done = f"Merged #{number} into {base} ({method}) at {short(repo.head)}."
    # Said at once: the follow-up below can take a while, and the merge stands
    # whatever it finds. The outcome is still the last line.
    print(f"{done[:-1]}; checking its issues...", flush=True)
    try:
        for line in after_merge(repo, pr):
            print(line)
        for line in ship_stack.retarget(
            repo, pr.get("headRefName"), base, lambda: login(repo)
        ):
            print(line)
        print(done if args.stay else f"{done} {update_base(repo, base)}")
    except ToolError as exc:
        print(f"{done} Incomplete follow-up: {exc}.")
    return 0


def other_number(args, repo, pr):
    """The refusal when the number given is not this branch's pull request."""
    own = (pr or {}).get("number")
    if args.number in (None, own):
        return ""
    return (
        f"Not merged: #{args.number} is not the pull request of the checked-out "
        f"branch {repo.branch}, which {f'is #{own}' if own else 'has none'}. Next: "
        f"gh pr checkout {args.number}, then run ship.py merge {args.number} there."
    )


def cmd_merge(args, repo):
    pr = repo.pr()
    if wrong := other_number(args, repo, pr):
        print(wrong)
        return EXIT_FAIL
    gates = evaluate(repo, pr, args.allow_no_checks)
    before_ci = gates[:-1]
    if verdict(before_ci) == 0 and not args.dry_run:
        ci, seen = wait_for_ci(repo, args)
        if seen and (ci["state"] == "pass" or ci.get("coming")):
            if wrong := other_number(args, repo, seen):
                print(wrong)
                return EXIT_FAIL
            if any(seen.get(k) != pr.get(k) for k in ("number", "baseRefName")):
                print(
                    "Not merged: pull request or base changed. Run ship.py merge again."
                )
                return EXIT_FAIL
        pr = seen or pr
        if ci.get("coming"):
            # Only skipped checks on a draft: go on to mark it ready, which
            # starts the check that is to come, and say so.
            ci = {**ci, "state": "pass", "detail": ci["ready"]}
        if ci["state"] == "pass":
            # The base may have moved while the checks ran: check it again, and
            # CI on the head has to have passed as well as on the base; on a
            # draft whose jobs were all skipped, finish checks the head's run.
            base = pr.get("baseRefName") or ""
            head = (pr.get("headRefName") or "", pr.get("headRefOid") or "")
            fresh = (
                base_gate(repo, pr),
                green_gate(repo, base, *(() if ci.get("coming") else head)),
            )
            by_name = {g["gate"]: g for g in fresh}
            before_ci = [by_name.get(g["gate"], g) for g in before_ci]
        gates = [*before_ci, ci]
    if args.dry_run and gates[-1].get("coming"):
        # As the real merge does: marking the draft ready starts the check.
        gates[-1] = {**gates[-1], "state": "pass", "detail": gates[-1]["ready"]}
    print(render(repo, pr, gates))
    code = verdict(gates)
    if code:
        if code == EXIT_STOP and not args.dry_run:
            for line in park_judge_stop(repo, pr, gates):
                print(line)
        print(refusal(gates, args.dry_run))
        return code
    judged = next(g for g in gates if g["gate"] == "judged")
    return finish(args, repo, pr, judged.get("followups", ()))


# ---------------------------------------------------------------- entry


def seconds(text):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds")
    if value < 0:
        raise argparse.ArgumentTypeError("seconds cannot be negative")
    return value


def pr_number(text):
    if not re.fullmatch(r"#?[1-9][0-9]{0,9}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a pull request number")
    return int(text.lstrip("#"))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ship.py",
        description="Test record, CI wait and gated merge for a pull request "
        "you opened.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    status = sub.add_parser("status", help="show every merge gate")
    status.add_argument("--json", action="store_true", help="machine-readable")
    status.add_argument("--exit-zero", action="store_true", help="always exit 0")
    sub.add_parser(
        "prepare",
        help="before the test: keep docs/uat/ out of git, print where the reports go",
    )
    record = sub.add_parser("record", help="store one round of the acceptance test")
    record.add_argument("--result", required=True, choices=("pass", "fail"))
    record.add_argument(
        "--tester",
        default="agent",
        choices=("agent", "session"),
        help="who tested: a separate agent, or the building session",
    )
    record.add_argument(
        "--open",
        nargs="*",
        default=[],
        metavar="ID",
        help="ids of the blocker and should-fix findings still open",
    )
    record.add_argument("--notes", default="", help="one line about the round")
    record.add_argument(
        "--release",
        default="",
        choices=("yes", "no"),
        help="with a pass: does this pull request raise the version, add the "
        "notes of one, publish, deploy or move a release branch on?",
    )
    green = sub.add_parser(
        "green", help="is the latest CI run on the base and the head a success"
    )
    combined = sub.add_parser(
        "combined",
        help="check every open pull request stacked on the release branch locally",
        description="Merge the whole stack on a throwaway local branch and run "
        "the project's checks. This runs code from drafts, forks and other "
        "people's pull requests on this machine.",
    )
    combined.add_argument(
        "--release",
        type=branch_name,
        default=None,
        metavar="BRANCH",
        help="the branch the stack stands on (default: down from this branch "
        "through the open pull requests it heads)",
    )
    combined.add_argument(
        "--timeout",
        type=seconds,
        default=1800,
        metavar="S",
        help="time for each check, default 1800; after a failure every check "
        "runs again on the release and after each pull request to find the one "
        "that broke it, so a failed run can take (PRs + 2) times as long",
    )
    # Older callers supplied this to include other authors. All are included now.
    combined.add_argument(
        "--include-others", action="store_true", help=argparse.SUPPRESS
    )
    for cmd in (status, record, green):
        cmd.add_argument(
            "--base",
            type=branch_name,
            default=None,
            metavar="BRANCH",
            help="the branch to compare with while there is no pull request "
            "(default: branch.<name>.gh-merge-base, else the default branch); "
            "a pull request's own base always wins",
        )
    wait = sub.add_parser("wait", help="return when CI on the head commit is done")
    merge = sub.add_parser("merge", help="check the gates, wait for CI, merge")
    for cmd in (wait, merge):
        cmd.add_argument(
            "--timeout",
            type=seconds,
            default=CI_TIMEOUT,
            metavar="S",
            help="total seconds to wait for CI, including the watch after "
            "marking ready (default %(default)s)",
        )
        cmd.add_argument(
            "--grace",
            type=seconds,
            default=None,
            metavar="S",
            help="how long to wait for the first check to show up "
            f"(default {FIRST_CHECK} where {RUNS_HERE} and --allow-no-checks "
            "is not given, else 0)",
        )
    for cmd in (status, wait, merge):
        cmd.add_argument(
            "--allow-no-checks",
            action="store_true",
            help="accept a pull request on which no check shows up, when no "
            "workflow runs for this change",
        )
    merge.add_argument(
        "number",
        nargs="?",
        type=pr_number,
        metavar="NUMBER",
        help="the pull request to merge; it must be the checked-out branch's own",
    )
    merge.add_argument("--method", choices=tuple(METHODS), help="default: as the base")
    merge.add_argument("--subject", default="", help="commit subject of the merge")
    merge.add_argument("--dry-run", action="store_true", help="gates only, no merge")
    merge.add_argument(
        "--stay", action="store_true", help="do not switch to the base afterwards"
    )
    merge.add_argument(
        "--settle",
        type=seconds,
        default=None,
        metavar="S",
        help="how long a draft has to stay mergeable after it is marked ready "
        f"(default {SETTLE}; where a check is still to come, the --grace time "
        "when that is longer)",
    )
    park = sub.add_parser(
        "park",
        help="stop for the owner: label the pull request needs-owner and open an "
        "issue that names what is stuck",
    )
    park.add_argument("--reason", required=True, help="one line: what waits")
    park.add_argument(
        "--open", nargs="*", default=[], metavar="ID", help="the findings it holds"
    )
    return parser


def cmd_record_current(args, repo):
    """Record a round: a pass only while the tester's report has no parked
    finding, the branch contains its base, CI on the base is green, and with
    the acceptance criteria it was tested against. A stop goes to the owner."""
    asked = args.base or ""

    def green():
        pr = repo.pr()
        base = pick_base(repo, pr, asked, "record")[0]
        found = green_gate(repo, base)
        return "" if found["state"] == "pass" else found["detail"]

    def criteria():
        pr = repo.pr()
        base = pick_base(repo, pr, asked, "record")[0]
        if off_checks(repo, base).get("acceptance test"):
            return [], ""
        return current_criteria(repo, pr)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cmd_record(
            args,
            repo,
            behind=lambda: parked_refusal(repo) or behind_refusal(repo, asked),
            green=green,
            criteria=criteria,
        )
    lines = out.getvalue().splitlines()
    if code == EXIT_STOP:
        # The STOP line stays last: the agent reads it as the answer.
        try:
            rounds = load_record(repo.record_file)["rounds"]
            found = [f for f in rounds[-1].get("open") or [] if isinstance(f, str)]
            lines[-1:-1] = park(repo, stop_reason(rounds), found)
        except Exception as exc:  # the STOP line must still be printed
            why = clean(str(exc) or type(exc).__name__, 200)
            lines[-1:-1] = [f"Could not hand the stop to the owner: {why}"]
    for line in lines:
        print(line)
    return code


def cmd_park(args, repo):
    """Stop for the owner: a product decision the criteria do not settle."""
    for line in park(repo, args.reason, args.open):
        print(line)
    print(f"STOP: {clean(args.reason).rstrip('.')}. Ask the user.")
    return EXIT_STOP


def fetch_base(repo, base):
    ref = f"+refs/heads/{base}:refs/remotes/{repo.remote}/{base}"
    return repo.try_git("fetch", "-q", repo.remote, ref)


def cmd_green(args, repo):
    """One line: is the latest CI run on the base, and on this branch, a success.

    Without a remote, or without a CI workflow here and on the base, there is
    no CI to ask: that passes before gh is called.
    """
    if repo.try_git("remote", "get-url", repo.remote)[0]:
        print(f"green: ok: not checked: no remote {repo.remote}, so no CI to ask")
        return 0
    guess = args.base or repo.default_branch()
    if guess:
        fetch_base(repo, guess)  # a failure shows below, with the base in use
    # ponytail: the default branch stands in for a pull request's other base
    # here; `merge` still checks the real base through the green gate.
    if not ci_workflow(repo, guess):
        print("green: ok: no CI workflow")
        return 0
    pr = repo.pr()
    base, _, error = pick_base(repo, pr, args.base or "", "green")
    if error:
        print(f"green: FAIL: {error}")
        return EXIT_TOOL
    rc, out, err = fetch_base(repo, base)
    if rc:
        print(f"green: FAIL: could not fetch {base}: {git_said(err or out, rc)}")
        return EXIT_TOOL
    found = green_gate(repo, base, repo.branch, repo.head)
    if found["state"] == "pending":
        # The judge loop reports only the first line.
        found["detail"] += ". " + " ".join(found["hints"])
        found["hints"] = []
    print(f"green: {WORD[found['state']]}: {found['detail']}")
    for hint in found["hints"]:
        print(f"  {hint}")
    if found["state"] == "pass":
        return 0
    return EXIT_TOOL if found.get("tool") else EXIT_FAIL


COMMANDS = {
    "status": cmd_status,
    "prepare": cmd_prepare,
    "record": cmd_record_current,
    "wait": cmd_wait,
    "merge": cmd_merge,
    "park": cmd_park,
    "green": cmd_green,
    "combined": cmd_combined,
}


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd in ("record", "park"):
        args.open = finding_ids(args.open)
    if args.cmd == "record":
        if args.result == "pass" and args.open:
            parser.error("a passed round has no open findings; record it as fail")
        if args.result == "fail" and not args.open:
            parser.error("name the findings that are still open: --open F1 F2")
        if args.result == "pass" and not args.release:
            parser.error(
                "say whether this pull request is a release: --release yes or no"
            )
    quiet = getattr(args, "exit_zero", False)
    try:
        start = time.monotonic()
        repo = Repo()
        if args.cmd in ("wait", "merge"):
            # Count setup and the merge gates against the foreground limit.
            repo.ci_deadline = start + max(CI_TIMEOUT, args.timeout)
        return COMMANDS[args.cmd](args, repo)
    except ToolError as exc:
        if args.cmd in ("merge", "combined"):
            word = "merged" if args.cmd == "merge" else "combined"
            print(f"Not {word}: {str(exc).rstrip('.')}.")
            return EXIT_TOOL
        print(f"ship: {exc}", file=sys.stdout if quiet else sys.stderr)
        return 0 if quiet else EXIT_TOOL


if __name__ == "__main__":
    sys.exit(main())
