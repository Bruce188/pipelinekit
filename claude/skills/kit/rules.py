"""Review hook rules over the full retained event log."""

import io
import stat
import sys
import time
from pathlib import Path

# First appearance of the id in hook code (author date), policy and rationale.
HISTORY = """\
parse.unparsable 2026-11-10 review Ambiguous syntax can hide a forbidden operation.
git.no-verify 2026-11-10 review Bypassing hooks skips checks before sharing work.
git.hookspath-option 2026-11-10 review A temporary hooks path can bypass commit checks.
git.config-hookspath 2026-11-10 review Redirected hooks can disable future checks.
git.config-global 2026-11-10 review Shared settings affect unrelated repositories.
git.config-environment 2026-12-12 review Overrides can inject untrusted settings.
git.config-indirect 2026-12-12 review Indirection can hide what Git will execute.
git.override-variable 2026-11-10 keep Only a human can waive secret and branch checks.
git.remote-change 2026-11-10 keep Redirecting a remote can expose private code.
git.push-remote 2026-11-10 keep Other destinations may disclose private history.
git.push-protected 2026-11-10 keep Direct updates can overwrite reviewed history.
git.push-all 2026-11-10 keep Broad pushes can overwrite protected branches.
git.force-push 2026-12-13 keep Replacing history can discard others' work.
git.hookless-commit 2026-12-12 review Low-level commits skip local checks.
git.never-stage 2026-11-10 keep Secrets can persist in repository history.
git.never-stage-missing 2026-11-10 keep Missing exclusions leave secrets unprotected.
git.bulk-staging 2026-11-10 keep Broad staging can include unrelated secrets.
git.add-expansion 2026-11-10 keep Unknown paths may include secret files.
git.pathspec-file 2026-11-10 keep External path lists can conceal secrets.
docker.mount-sensitive 2026-11-10 keep Containers can read host credentials.
docker.mount-variable 2026-11-10 keep Unknown host paths may expose credentials.
docker.privileged 2026-11-10 keep Elevated containers can damage the host.
fetch.pipe-to-shell 2026-11-10 review Downloaded code would run before inspection.
fetch.substitution 2026-11-10 review Substitution can execute unreviewed downloads.
fetch.process-substitution 2026-11-10 review A stream can disguise code as a file.
sql.destructive 2026-11-10 keep Removing tables or rows can permanently lose data.
gh.refs-write 2026-12-13 keep API updates can bypass protected push checks.
gh.ruleset-write 2026-12-13 keep Weaker rulesets can expose protected branches.
gh.protection-write 2026-12-13 keep Removing protection permits history loss.
gh.pr-merge 2026-12-19 keep Merging outside ship can publish unchecked changes.
fetch.pr-merge 2026-12-19 keep Direct API merges bypass ship checks.
wait.poll-loop 2026-12-13 review Idle polling wastes time and repeated tool calls.
bare-repo.marker 2026-11-10 review A planted repository can run untrusted hooks.
loop.report 2026-12-21 review Premature reports can end review before it passes.
input.invalid 2026-11-10 review Unreadable requests cannot be checked.
internal.crash 2026-11-10 review A broken hook cannot establish safety.
session-check.timeout 2026-11-10 review Slow checks should not stall startup.
session-check.failed 2026-11-10 review A missing self-check can hide install problems.
session-check.late 2026-12-24 review Partial counts can hide unfinished work.
session-check.stopped 2026-11-24 review Interrupted checks can look like success.
stop.quick-check 2026-12-30 review Failed tests can go unreported at turn end.
format.timeout 2026-12-29 review Stalled formatters leave files unchecked.
format.untrusted 2026-12-29 review Project executables can run arbitrary code.
commit-msg.format 2026-11-10 review Consistent subjects make changes searchable.
commit-msg.subject-length 2026-11-10 review Long subjects get cut off in history views.
commit-msg.wip 2026-11-10 review Draft commits should stay in worktrees.
commit-msg.ai-attribution 2026-11-10 review Generated credits can misstate authorship.
commit-msg.emoji 2026-11-10 review Plain subjects stay readable across terminals.
commit-msg.check-failed 2026-12-29 review Unchecked messages may violate policy.
pre-commit.never-stage 2026-11-24 keep Staged secrets can survive in history.
pre-commit.never-stage-base 2026-12-29 keep/unlogged Incoming paths may expose secrets.
pre-commit.never-stage-base-failed 2026-12-29 keep An unknown base can hide secrets.
pre-commit.never-stage-failed 2026-11-24 keep Failed checks can miss secret files.
pre-commit.missing 2026-12-29 keep Missing checks leave commits unscanned.
pre-commit.secret 2026-11-10 keep Committed credentials can be copied indefinitely.
pre-commit.gitleaks-failed 2026-11-10 keep Scanner failure leaves secrets undetected.
pre-commit.scan-not-prepared 2026-12-29 keep Partial scans can miss merge secrets.
pre-commit.allow-secret 2026-11-10 keep Secret scan exceptions need an audit trail.
pre-commit.file-size 2026-11-16 review Large files slow review and maintenance.
pre-commit.file-size-over 2026-11-16 review/unlogged Large files still need splitting.
pre-commit.file-size-failed 2026-11-16 review Unknown sizes can hide large files.
pre-push.protected-branch 2026-11-10 keep Direct pushes can replace protected history.
pre-push.allow-main 2026-11-10 keep Protected branch exceptions need an audit trail.
pre-push.pr-merged-by-push 2026-12-12 keep A push may silently merge another PR.
pre-push.allow-pr-merge 2026-12-12 keep Exceptional merges need an audit trail.
pre-push.pr-check-skipped 2026-12-12 keep Partial checks can miss a silent merge.
"""


def events(notes):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from check_base import MAX_LOG_BYTES
    from check_events import LOG_MAX_LINE, parse_event, state_dir

    directory = Path(state_dir())
    for name in ("events.jsonl.1", "events.jsonl"):
        path = directory / name
        try:
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode):
                notes.append(f"{name} is not a regular file")
                continue
            with path.open("rb") as stream:
                start = max(0, info.st_size - MAX_LOG_BYTES)
                if start:
                    stream.seek(start - 1)
                raw = stream.read(MAX_LOG_BYTES + 1)
        except OSError as exc:
            notes.append(f"cannot read {name} ({type(exc).__name__})")
            continue
        if start:
            notes.append(f"{name} exceeds the size limit, reading only the tail")
            # The extra byte preserves a complete line starting at the limit.
            raw = raw.partition(b"\n")[2]
        skipped = 0
        for line in io.BytesIO(raw):
            event = None
            if len(line) <= LOG_MAX_LINE:
                try:
                    line.decode("utf-8")  # parse_event alone replaces bad bytes.
                    event = parse_event(line)
                except UnicodeDecodeError:
                    pass
            if event is None or not isinstance(event.get("tool_use_id", ""), str):
                skipped += 1
            else:
                yield event
        if skipped:
            notes.append(f"{name} skipped {skipped} invalid or overlong lines")


def stamp(when):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when))


def main():
    rules = [line.split(" ", 3) for line in HISTORY.splitlines()]
    counts = dict.fromkeys((row[0] for row in rules), 0)
    last = {}
    seen = set()
    first = None
    notes = []
    unknown = 0
    ids = []
    for event in events(notes):
        rule, when = event["rule"], event["when"]
        first = when if first is None else min(first, when)
        last[rule] = max(last.get(rule, when), when)
        call = event.get("tool_use_id")
        if call:
            if (rule, call) in seen:
                continue
            seen.add((rule, call))
        if rule not in counts:
            unknown += 1
            if len(ids) < 10 and rule not in ids:
                ids.append(rule)
            continue
        counts[rule] += 1

    if first is None:
        print("No period available (no events)")
    else:
        print(f"Rule activity from {stamp(first)} to {stamp(max(last.values()))}")
    print("Rule Added Count Last-UTC Flags Reason")
    for rule, added, policy, reason in rules:
        count = counts[rule]
        latest = stamp(last[rule]) if count else "-"
        if not count and policy.endswith("/unlogged"):
            status = "unlogged"
        elif first is None:
            status = "unknown"
        elif not count:
            status = "never"
        elif count >= 3:
            status = "frequent (check for false refusals)"
        else:
            status = ""
        total = "-" if status in ("unknown", "unlogged") else count
        if policy.startswith("keep"):
            status += " kept"
        print(rule, added, total, latest, status.strip() or "-", reason)

    for note in notes:
        print(note)
    if unknown:
        noun = "event" if unknown == 1 else "events"
        print(f"{unknown} {noun} with rule ids unknown to this kit:", ", ".join(ids))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Rule report unavailable ({type(exc).__name__})")
