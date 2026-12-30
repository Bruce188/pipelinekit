#!/usr/bin/env python3
"""Finish a pull request you opened: test record, CI wait, gated merge.

  ship.py status [--json] [--exit-zero]    every merge gate and why it holds or not
  ship.py prepare                          before the test: keep docs/uat/ out of
                                           git, print where the reports go
  ship.py record --result pass|fail ...    store one round of the acceptance test
  ship.py wait [--timeout S] [--grace S]   return when CI on the head commit is done
  ship.py merge [--dry-run] [--stay]       check the gates, wait for CI, merge
  ship.py park --reason TEXT [--open ID]   stop for the owner: label the pull
                                           request, open an issue for the owner
  ship.py green [--base B]                 did the latest CI run on base and head pass
  ship.py combined [--release B]           merge the open stack locally and check it

Exit codes: 0 ok; 1 a gate or a check failed; 2 usage or tool error; 3 stop and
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
import shlex
import sys
import time

# Run from the install: no cache file may appear next to it.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import ship_stack
    from ship_behind import behind_refusal, branch_name
    from ship_checks import ci_workflow, current_criteria
    from ship_ci import RUNS_HERE, RUNS_ON_PRS
    from ship_combined import cmd_combined
    from ship_gates import *
    from ship_judged import clean
    from ship_links import after_merge, links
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


def wait_for_ci(repo, timeout, grace=None, no_checks_ok=False):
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
    expected = None
    floor = SETTLE if grace is None else 0
    skip = ""
    start = time.monotonic()
    shown = ""
    while True:
        pr = repo.pr()
        if pr is None or pr.get("state") != "OPEN":
            return gate("ci", "fail", f"no open pull request for {repo.branch}"), pr
        if repo.merge_pr and not repo.merge_pr.get("isDraft") and pr.get("isDraft"):
            detail = f"#{pr['number']} was turned into a draft"
            return gate("ci", "fail", detail), pr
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
            names = check_names(pending) or "no check has shown up"
            detail = f"still running after {int(waited)} s: {names}"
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
    ci, _ = wait_for_ci(repo, args.timeout, args.grace, args.allow_no_checks)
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


def watch(repo, number, timeout, settle=0, marked=False, expected=False):
    """Read the pull request again until GitHub's view of it has held still.

    Marking a draft ready can start checks, request a review from the code
    owners and bring branch protection in, and none of that shows at once. So
    after `marked` the pull request has to look mergeable for `settle` seconds
    and on two reads at least. With `expected`, a workflow here runs on pull
    requests, so by then a check must have run: one that was skipped on the
    draft does not count. Return the last view for evaluation and any
    failure specific to the watch.
    """
    looks = 2 if marked else 1
    start = time.monotonic()
    calm_from = None
    calm = unknown = 0
    shown = ""
    while True:
        pr = repo.pr()
        state = (pr or {}).get("state") or "CLOSED"
        if state == "MERGED":
            return pr, gate(
                "pr", "fail", f"#{number} is already merged, not by this run"
            )
        if state != "OPEN":
            return pr, gate("pr", "fail", f"#{number} was closed")
        head = pr.get("headRefOid") or ""
        if head != repo.head:
            detail = (
                f"the head of #{number} is now {short(head)}, "
                f"local HEAD {short(repo.head)}. Pull and check status, "
                "then test again if the content changed"
            )
            return pr, gate("current", "fail", detail)
        _, failed, pending = sort_checks(pr.get("statusCheckRollup"))
        merge_state = pr.get("mergeStateStatus") or "UNKNOWN"
        # Stop waiting immediately. evaluate supplies the same refusal and
        # exit code as it would have before the wait.
        if (
            failed
            or review_gate(pr)["state"] != "pass"
            or merge_state in ("DIRTY", "BEHIND")
            or pr.get("mergeable") == "CONFLICTING"
        ):
            return pr, None
        draft = bool(pr.get("isDraft")) or merge_state == "DRAFT"
        if draft and not marked:
            return pr, gate("draft", "fail", f"#{number} was turned into a draft")
        waited = time.monotonic() - start
        step, limit, line = min(poll_seconds(), 3), timeout, shown
        if pending:
            # A check showed up: from here on the usual time to settle is enough.
            calm, calm_from, settle = 0, None, min(settle, SETTLE)
            if waited >= timeout:
                names = check_names(pending)
                detail = f"checks still running after {int(waited)} s: {names}"
                return pr, gate("ci", "pending", detail)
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
                return pr, gate("draft", "pending", detail)
            if unknown >= UNKNOWN_LOOKS:
                detail = (
                    f"GitHub has not said whether #{number} can be merged: "
                    "run ship.py merge again"
                )
                return pr, gate("mergeable", "pending", detail)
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
                    return pr, gate("ci", "fail", detail)
                return pr, None
            if settle >= 1:
                line = f"watching #{number} for {settle:g} s before the merge"
        if line != shown:
            progress(line)
            shown = line
        nap(step, waited, limit)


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


def refusal(gates):
    """The last line when a gate prevents a merge."""
    bad = [g for g in gates if g["state"] in ("fail", "pending")] or gates
    # A judge loop still running names its folder first: it will change the head.
    running = [g for g in bad if g.get("running")]
    first = next((g for g in bad if g["stop"]), (running or bad)[0])
    rest = ", ".join(g["gate"] for g in bad if g is not first)
    also = f" Also not holding: {rest}." if rest else ""
    line = f"{first['gate']}: {first['detail'].rstrip('.')}.{also}"
    return f"STOP: {line} Ask the user." if first["stop"] else f"Not merged: {line}"


def login(repo):
    """The user's login, '' when gh cannot say."""
    try:
        return repo.user()
    except ToolError:
        return ""


def recheck(repo, pr, args):
    """Run the same gates on the latest poll, without waiting for CI again."""
    fresh = Repo()
    # Keep evidence of changes across polls, but no cached GitHub answers.
    fresh.issue_states = repo.issue_states
    fresh.merge_pr = repo.merge_pr
    fresh.pr_change = repo.pr_change
    gates = evaluate(fresh, pr, args.allow_no_checks)
    if verdict(gates[:-1]) == 0:
        number = pr["number"]
        before, _ = links(repo, number)
        after, error = links(fresh, number)
        name, detail = "linked", repo.pr_change
        if (fresh.branch, fresh.head) != (repo.branch, repo.head):
            name, detail = "current", "local branch or HEAD changed during the wait"
        elif (
            not detail
            and not error
            and any(before[k] != after[k] for k in ("body", "closingIssuesReferences"))
        ):
            change = "body" if before["body"] != after["body"] else "closing issues"
            detail = f"pull request #{number} {change} changed"
        if detail:
            gates = [
                gate(name, "fail", detail) if g["gate"] == name else g for g in gates
            ]
    return fresh, gates


def restore_draft(repo, number, pr):
    if pr and pr.get("isDraft"):
        return
    if pr and pr.get("state") == "MERGED":
        return
    if pr and pr.get("state") == "CLOSED":
        print(f"#{number} is still marked ready.")
        return
    rc, out, err = repo.gh("pr", "ready", number, "--undo")
    if rc:
        print(f"Could not restore draft #{number}: {said(err or out, rc)}")
    else:
        print(f"Restored draft #{number}.")


def finish(args, repo, pr):
    """Mark ready, watch, then check every gate once more before merging."""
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
    if draft:
        rc, out, err = repo.gh("pr", "ready", number)
        if rc:
            why = said(err or out, rc).rstrip(".")
            print(f"Not merged: gh pr ready failed: {why}.")
            return EXIT_TOOL
    try:
        # Marking the draft ready starts a run only where a workflow runs on pull
        # requests: only there must a check have run by the end of the watch.
        expected = repo.runs_on_prs(base) and not args.allow_no_checks
        latest, problem = watch(repo, number, args.timeout, settle, draft, expected)
        if problem:
            if draft:
                restore_draft(repo, number, latest)
            print(f"Not merged: {problem['detail']}.")
            return EXIT_FAIL
        repo, gates = recheck(repo, latest, args)
        if verdict(gates):
            if draft:
                restore_draft(repo, number, latest)
            print(render(repo, latest, gates))
            return refuse_merge(args, repo, latest, gates)
        # Last remote read before the head-pinned merge.
        pr = repo.pr()
    except BaseException:  # Restore the draft even on Ctrl-C, then propagate.
        if draft:
            restore_draft(repo, number, None)
        raise
    if pr != latest:
        if draft:
            restore_draft(repo, number, pr)
        if not pr or pr.get("state") != "OPEN":
            print(f"Not merged: #{number} is no longer open.")
        elif pr.get("isDraft"):
            print(f"Not merged: #{number} was turned into a draft.")
        elif (review := review_gate(pr))["stop"]:
            print(refusal([review]))
            return EXIT_STOP
        else:
            fields = sorted(
                k for k in pr.keys() | latest.keys() if pr.get(k) != latest.get(k)
            )
            print(
                f"Not merged: #{number} changed after the gates: {', '.join(fields)}."
            )
        return EXIT_FAIL
    if repo.judge_record and not repo.judge_record.is_file():
        if draft:
            restore_draft(repo, number, pr)
        print(f"Not merged: judge record deleted after the gates for #{number}.")
        return EXIT_FAIL
    rc, out, err = repo.gh(*cmd, timeout=120)
    if rc:
        if draft:
            restore_draft(repo, number, pr)
        why = said(err or out, rc).rstrip(".")
        print(f"Not merged: gh pr merge failed: {why}.")
        return EXIT_FAIL
    done = f"Merged #{number} into {base} ({method}) at {short(repo.head)}."
    # Said at once: the follow-up below can take a while, and the merge stands
    # whatever it finds. The outcome is still the last line.
    print(f"{done[:-1]}; checking its issues...", flush=True)
    for line in after_merge(repo, pr):
        print(line)
    for line in ship_stack.retarget(
        repo, pr.get("headRefName"), base, lambda: login(repo)
    ):
        print(line)
    print(done if args.stay else f"{done} {update_base(repo, base)}")
    return 0


def cmd_merge(args, repo):
    pr = repo.pr()
    repo.merge_pr = pr
    gates = evaluate(repo, pr, args.allow_no_checks)
    if verdict(gates[:-1]) == 0 and not args.dry_run:
        ci, seen = wait_for_ci(repo, args.timeout, args.grace, args.allow_no_checks)
        pr = seen or pr
        if ci["state"] == "pass" or ci.get("coming"):
            repo, gates = recheck(repo, pr, args)
        else:
            gates[-1] = ci
    if gates[-1].get("coming"):
        # As the real merge does: marking the draft ready starts the check.
        gates[-1] = {**gates[-1], "state": "pass", "detail": gates[-1]["ready"]}
    print(render(repo, pr, gates))
    if verdict(gates):
        return refuse_merge(args, repo, pr, gates)
    return finish(args, repo, pr)


def refuse_merge(args, repo, pr, gates):
    code = verdict(gates)
    if code == EXIT_STOP and not args.dry_run:
        for line in park_judge_stop(repo, pr, gates):
            print(line)
    print(refusal(gates))
    return code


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
        help="merge the open stacked pull requests on a throwaway branch from "
        "the release branch and run the project's checks; never leaves this "
        "machine",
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
    combined.add_argument(
        "--include-others",
        action="store_true",
        help="also merge other people's pull requests (left out by "
        "default: their code runs on this machine)",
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
            "--timeout", type=seconds, default=1800, metavar="S", help="default 1800"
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
            items, error = [], ""
        else:
            items, error, _ = current_criteria(repo, pr)
        return items, error, base, (pr or {}).get("number")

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
        return COMMANDS[args.cmd](args, Repo())
    except ToolError as exc:
        if args.cmd in ("merge", "combined"):
            word = "merged" if args.cmd == "merge" else "combined"
            print(f"Not {word}: {str(exc).rstrip('.')}.")
            return EXIT_TOOL
        print(f"ship: {exc}", file=sys.stdout if quiet else sys.stderr)
        return 0 if quiet else EXIT_TOOL


if __name__ == "__main__":
    sys.exit(main())
