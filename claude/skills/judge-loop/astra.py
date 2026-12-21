#!/usr/bin/env python3
"""Run the judge loop's planner, builder or fixer on GPT-6.3 Astra through Codex.

  astra.py status [--json] [--worktree DIR]
  astra.py run --role planner|builder|fixer --prompt-file F [--worktree DIR]
               [--effort E (xhigh for the builder, else high)] [--model M]
               [--timeout SECONDS (7000)]
  astra.py built-by --base REF
  astra.py agents-md [--check] [--dir DIR] [--global]

By default the planner and the builder run here and the fixer on Opus
(astra_status.ON_ASTRA). `status` exits 0 when Codex can take the work and 3
when the work stays on Opus, with the reason on one line (astra_status.py).
Codex is used only when it is installed and signed in, its usage window is
not used up, and bwrap can hide the files of the never-stage list from it.
First it checks the git hooks of a run in this worktree that was killed
before its own check, and exits 5 when they changed; a run that is still
going is left alone.

`run` runs `codex exec` in the task's worktree, inside Codex's own sandbox
(writes in the worktree only, no network, no /tmp) and inside an outer bwrap
(astra_mask.py) with a read-only root and git dir, a private /tmp, home's
other folders hidden and the secrets of the never-stage list masked, with an
allowlisted environment (no tokens). Codex cannot write .git, so the runner
commits what it built through the kit's git hooks, running nothing the repo
controls (astra_git.py). It stages only the paths that changed during the
run, and those an earlier run left uncommitted at the same HEAD; it leaves
out paths on the never-stage list (caches, notes), holds back a changed dot
path, CLAUDE*.md or AGENTS.md in a patch under .astra/ (git-ignored ones
too), and refuses when a changed path is a secret, an added line says
gitleaks:allow, or Codex changed where git hooks come from. A run whose only
changes are held back exits 0 with nothing committed. A repo with
submodules, or with a git config file inside the worktree, stays on Opus. A
run that was killed before that check leaves a marker in ~/.claude/state;
the next `status` or `run` in that worktree checks it first. A planner's
plan.md is a workflow note: it is checked, not committed. Exit codes: 0
committed (or planned); 3 unavailable, the work goes to Opus; 4 no change,
timed out, Codex failed or a run is still going here (do not switch models);
5 refused [astra.never-stage], [astra.gitleaks-allow] or [astra.git-hook];
75 Codex's error event says the ChatGPT usage limit was hit (continue on
Opus from the printed commit).

`built-by` prints the pull request's Built by line for base..HEAD.

`agents-md` writes AGENTS.md from CLAUDE.md, the way Codex reads the kit's
rules. Stdlib only.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True  # leave no __pycache__ beside the skill

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import astra_mask  # noqa: E402
from astra_git import (  # noqa: E402
    PATCH_FLAGS,
    SPEC,
    built_by,
    changed_since,
    dirty,
    disarm,
    fresh_astra,
    git,
    git_out,
    held,
    hold_back,
    hook_roots,
    ignored,
    ignored_state,
    literal,
    on_disk,
    pinned,
    read_msg,
    repo_hooks,
    snapshot,
    steering,
)
from astra_mask import never_stage, patterns  # noqa: E402
from astra_status import (  # noqa: E402
    EFFORT,
    MODEL_ID,
    MODEL_NAME,
    agents_md,
    global_pair,
    marker_path,
    markers,
    parse_events,
    read_json,
    reset_time,
    safe_path,
    started,
    state_path,
    status,
    status_line,
    worktree_of,
    write_json,
)

KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
ROLES = ("planner", "builder", "fixer")
SANDBOX = (
    "sandbox_mode=workspace-write",
    "sandbox_workspace_write.network_access=false",
    "sandbox_workspace_write.exclude_slash_tmp=true",
    "sandbox_workspace_write.exclude_tmpdir_env_var=true",
)
FOOTER = (
    "\n\nYou cannot commit; when done, write a conventional commit message "
    "(no AI attribution) to .astra/commit-msg.\n"
)
# What Codex gets from the environment: no tokens or keys (GH_TOKEN, AWS_*).
ENV_KEEP = {
    *("HOME", "PATH", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LANGUAGE"),
    *("TZ", "CODEX_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"),
    *("XDG_STATE_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR"),  # no XDG_RUNTIME_DIR
    *("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"),
    *("http_proxy", "https_proxy", "no_proxy", "all_proxy"),
    *("JAVA_HOME", "GOPATH", "GOROOT", "CARGO_HOME", "RUSTUP_HOME"),
    *("DOTNET_ROOT", "NVM_DIR", "PYENV_ROOT", "VIRTUAL_ENV", "CONDA_PREFIX"),
}
RULE = "astra.never-stage"
RULE_HOOK = "astra.git-hook"
RULE_ALLOW = "astra.gitleaks-allow"
NO_CHANGE = "astra: no change"


# ---------------------------------------------------------------- run


def exclude(wt: str, names: tuple[str, ...]) -> None:
    """Keep untracked runner files out of git, in the shared info/exclude."""
    common = git_out(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
    path = os.path.join(common, "info", "exclude")
    try:
        with open(path, encoding="utf-8") as f:
            have = f.read().splitlines()
    except OSError:
        have = []
    add = [
        f"/{n}"
        for n in names
        if f"/{n}" not in have and not git_out(wt, "ls-files", n.rstrip("/"))
    ]
    if add:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(f"{line}\n" for line in add))


def sandbox_flags() -> list[str]:
    return [x for pair in SANDBOX for x in ("-c", pair)]


def kitlog(reason: str, rule: str = RULE) -> None:
    """One line in the kit's event log; a log that cannot be written is ignored."""
    try:
        sys.path.insert(0, os.path.join(KIT, "hooks"))
        import kitlog as log

        log.log("astra", "block", rule, reason)
    except Exception:
        pass


def secret(path: str) -> str | None:
    """The secret never-stage pattern the path matches."""
    return never_stage(path, patterns()) and never_stage(path, patterns(secret=True))


def settle(
    wt: str, pin: dict, before: dict, runners: tuple[str, ...] = ()
) -> tuple[list[str], list[str], list]:
    """After Codex ran: hold back each changed path held() names, but for a
    secret, which commit() refuses (and never copies into a patch). A path
    that held edits before the run stays uncommitted: the commit would take
    them for Codex's; runners are paths the runner wrote itself before the
    run (a generated AGENTS.md), held back like new files. (the paths to
    commit, the lines to print, the files held in a patch)."""
    changed = changed_since(wt, pin, before)
    hold = [p for p in changed if held(p) and not secret(p)]
    users = {p: v for p, v in before.items() if p not in runners}
    line, kept = hold_back(wt, pin, hold, users) if hold else ("", [])
    rest = [p for p in changed if p not in hold]
    mine = [p for p in rest if p in before]
    lines = [line] if line else []
    if mine:
        lines.append(
            "astra: left uncommitted, they held edits from before the run: "
            + ", ".join(mine[:8])
        )
    return [p for p in rest if p not in mine], lines, kept


def commit(wt: str, pin: dict, changed: list[str]) -> tuple[int, str]:
    """Commit the paths Codex changed, from an index of its own: what the user
    or session left in the worktree or staged stays as it was."""
    for p in changed:
        if hit := secret(p):
            why = f"a changed path matches never-stage pattern '{hit}'"
            kitlog(why)
            return 5, f"astra: refused: {why}; nothing committed [{RULE}]"
    paths = [p for p in changed if not never_stage(p, patterns())]  # notes, caches
    if not paths:
        return 4, NO_CHANGE
    with tempfile.TemporaryDirectory(prefix="astra-") as tmp:
        side = {**pin, "env": dict(pin["env"], GIT_INDEX_FILE=f"{tmp}/index")}
        code, line = commit_from(wt, side, paths)
    if code == 0:  # the user's index follows HEAD for these paths, and only these
        git(wt, "reset", "-q", *SPEC, pin=pin, input=literal(paths))
    return code, line


def commit_from(wt: str, side: dict, paths: list[str]) -> tuple[int, str]:
    git(wt, "read-tree", "HEAD", pin=side)
    git(wt, "add", "-A", *SPEC, pin=side, input=literal(paths))
    out = git_out(wt, "diff", "--cached", "--name-only", "-z", pin=side)
    staged = [p for p in out.split("\0") if p]
    if not staged:
        return 4, NO_CHANGE
    if side["filters"]:
        attrs = git_out(wt, "check-attr", "-z", "filter", "--", *staged, pin=side)
        cells = attrs.split("\0")
        for path, value in zip(cells[0::3], cells[2::3], strict=False):
            if value in side["filters"]:
                return 4, (
                    f"astra: {path} goes through the git filter '{value}', which "
                    "the runner does not run; nothing committed"
                )
    diff = git(wt, "diff", "--cached", "-U0", *PATCH_FLAGS, pin=side, text=False)
    if any(
        ln.startswith(b"+") and not ln.startswith(b"+++") and b"gitleaks:allow" in ln
        for ln in diff.stdout.lower().splitlines()
    ):
        why = "an added line says gitleaks:allow, which hides it from the secret scan"
        kitlog(why, RULE_ALLOW)
        return 5, f"astra: refused: {why}; nothing committed [{RULE_ALLOW}]"
    msg = read_msg(wt)
    if not msg.strip():
        return 4, "astra: no commit message in .astra/commit-msg; changes left in place"
    p = git(wt, "commit", "-q", "-F", "-", pin=side, input=msg)
    if p.returncode != 0:
        why = ((p.stderr or p.stdout).strip().splitlines() or ["no reason"])[0]
        return 4, f"astra: the git hooks refused the commit: {why[:200]}"
    if mine := repo_hooks(wt, side):  # they would run what Codex wrote
        shown = ", ".join(os.path.relpath(h, wt) for h in mine)
        print(
            "astra: the repository's own commit hooks were not run "
            f"({shown}); run them before you push"
        )
    subject = git_out(wt, "log", "-1", "--format=%s", pin=side)
    sha = git_out(wt, "rev-parse", "--short", "HEAD", pin=side)
    return 0, f"astra built: {sha} {subject}"


def carry_path(wt: str) -> str:
    return marker_path(wt).replace("astra-run-", "astra-carry-")


def carried(wt: str, pin: dict) -> tuple[list[str], list[str]]:
    """Paths an earlier run changed and did not commit (a timeout, no
    message): the next run's commit holds them too, but only at the HEAD
    they were left at and as they were left. (those paths, the ones changed
    since: someone else's edit is in them, so they are no longer Codex's)."""
    data = read_json(carry_path(wt))
    paths = data.get("paths")
    if data.get("head") != git_out(wt, "rev-parse", "HEAD", pin=pin):
        return [], []
    if not isinstance(paths, dict):
        return [], []
    same = [p for p, v in paths.items() if on_disk(os.path.join(wt, p)) == v]
    return same, [p for p in paths if p not in same]


def carry(wt: str, pin: dict, paths: list[str] | None) -> None:
    """Record the paths left uncommitted, as they are now; None clears them
    (the run committed, or was refused: its files are nobody's to commit
    without a review)."""
    if paths is None:
        with contextlib.suppress(OSError):
            os.unlink(carry_path(wt))
    elif paths:
        head = git_out(wt, "rev-parse", "HEAD", pin=pin)
        seen = {p: on_disk(os.path.join(wt, p)) for p in sorted(paths)}
        write_json(carry_path(wt), {"worktree": wt, "head": head, "paths": seen})


def hooks_changed(
    before: dict, roots: list[str], wt: str, dotgit: bytes | None, who: str
) -> str | None:
    """Disarm what changed where git hooks come from; the refusal line."""
    after = snapshot(roots)
    changed = sorted(
        p for p in set(before) | set(after) if before.get(p) != after.get(p)
    )
    if not changed:
        return None
    disarm(changed, wt, dotgit)
    shown = ", ".join(os.path.relpath(p, wt) for p in changed[:5])
    kitlog(f"{who} changed a git hook path", RULE_HOOK)
    return (
        f"astra: refused: {who} changed where git hooks or the secret scan's "
        f"settings come from ({shown}); nothing committed, disarmed [{RULE_HOOK}]"
    )


def leftover(start: str) -> str | None:
    """A run in this worktree that was killed before its hook check: check
    the hooks against what it saw before Codex ran. Runs before any git
    command in the worktree; the refusal line, or None. A run that is still
    going is not touched (markers() leaves it out)."""
    refused = None
    for path, m in markers(start):
        before = {p: tuple(v) for p, v in (m.get("hooks") or {}).items()}
        dotgit = base64.b64decode(m["dotgit"]) if m.get("dotgit") else None
        wt = m["worktree"]
        line = hooks_changed(before, m.get("roots") or [], wt, dotgit, "a stopped run")
        os.unlink(path)
        if isinstance(m.get("files"), dict):  # what it changed, as after a run
            pin = pinned(wt)
            rest, lines, _ = settle(wt, pin, m["files"])
            for ln in lines:  # stderr: status --json prints one object
                print(ln, file=sys.stderr)
            carry(wt, pin, None if line else rest)
        refused = refused or line
    return refused


def patch_id(wt: str, pin: dict) -> str:
    """HEAD's patch id, which a rebase keeps (the ship skill reads it)."""
    show = git(wt, "log", "-1", "-p", *PATCH_FLAGS, "HEAD", pin=pin).stdout
    p = git(wt, "patch-id", "--stable", pin=pin, input=show)
    return p.stdout.split(" ")[0] if p.returncode == 0 else ""


def digest(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def cmd_run(a: argparse.Namespace) -> int:
    if line := leftover(a.worktree or os.getcwd()):  # whether Codex is up or not
        print(line)
        return 5
    wt = git_out(a.worktree or os.getcwd(), "rev-parse", "--show-toplevel")
    if not wt:
        print("astra: not inside a git worktree")
        return 2
    st = status(wt)  # submodules, a git config in the worktree, .astra/
    if not st["available"]:
        print(f"fallback: Opus: {st['reason']}")
        return 3
    if markers(wt, live=True):
        print("astra: a run is still going in this worktree; nothing started")
        return 4
    try:
        with open(a.prompt_file, encoding="utf-8") as f:
            prompt = f.read()
    except OSError as e:
        print(f"astra: cannot read the prompt file ({e.strerror})")
        return 2
    for src, dst, root in (
        (os.path.join(wt, "CLAUDE.md"), os.path.join(wt, "AGENTS.md"), wt),
        (*global_pair(), None),
    ):
        code, word = agents_md(src, dst, root=root)
        if code:
            print(f"astra: {dst}: {word}")
    exclude(wt, ("AGENTS.md", ".astra/"))
    fresh_astra(wt)
    tmp = os.path.join(wt, ".astra", "tmp")  # Codex's sandbox leaves /tmp read-only
    os.makedirs(tmp)
    before = git_out(wt, "rev-parse", "HEAD")
    branch = git_out(wt, "branch", "--show-current")
    pin, roots = pinned(wt), hook_roots(wt)
    hooks_before, files_before = snapshot(roots), dirty(wt, pin)
    pair = os.path.join(wt, "CLAUDE.md"), os.path.join(wt, "AGENTS.md")
    # The AGENTS.md the runner just wrote holds no one's edits.
    gen = () if agents_md(*pair, check=True, root=wt)[0] else ("AGENTS.md",)
    ignored_before = ignored_state(wt, pin)
    again, stale = carried(wt, pin)
    for p in again:  # an earlier run's uncommitted paths count as changed
        files_before.pop(p, None)
    if stale:
        print(
            "astra: changed since the last run left them, so not committed as "
            f"Codex's: {', '.join(stale[:8])}"
        )
    dotgit = None
    if os.path.isfile(os.path.join(wt, ".git")):
        with open(os.path.join(wt, ".git"), "rb") as f:
            dotgit = f.read()
    marker = marker_path(wt)
    write_json(
        marker,
        {
            "worktree": wt,
            "pid": os.getpid(),
            "started": started(os.getpid()),
            "roots": roots,
            "hooks": hooks_before,
            "dotgit": base64.b64encode(dotgit).decode() if dotgit else None,
            "files": files_before,
        },
    )
    # A planner's fix pass may answer every item in changes.md alone.
    folder = os.path.dirname(os.path.abspath(a.prompt_file))
    notes = [os.path.join(folder, n) for n in ("plan.md", "changes.md")]
    notes_before = [digest(n) for n in notes]
    codex_home = os.path.dirname(global_pair()[1])
    effort, model = a.effort or EFFORT.get(a.role, "high"), a.model or MODEL_ID
    # Read-only to Codex: ignored settings, and the held kind of file that
    # held the user's edits before the run (hold_back could not put it back).
    ro = [*ignored(wt, pin), *(p for p in files_before if held(p) and p not in gen)]
    keep = tuple(dict.fromkeys(os.path.join(wt, p) for p in ro))
    argv = [
        st["bwrap"],
        *astra_mask.outer_args(wt, st["codex"], codex_home, keep),
        "--",
        st["codex"],
        "exec",
        "-C",
        wt,
        *sandbox_flags(),
        "-c",
        "approval_policy=never",
        "-c",
        f"model_reasoning_effort={effort}",
        *("-m", model),
        "--json",
        "-",
    ]
    start, timed_out = time.time(), False
    try:
        p = subprocess.run(
            argv,
            input=prompt + FOOTER,
            capture_output=True,
            text=True,
            timeout=a.timeout,
            cwd=wt,
            env={
                **{k: v for k, v in os.environ.items() if k in ENV_KEEP},
                **{k: v for k, v in os.environ.items() if k.startswith("LC_")},
                "TMPDIR": tmp,
            },
        )
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:

        def text(b):
            return b.decode(errors="replace") if isinstance(b, bytes) else b or ""

        out, err, rc, timed_out = text(e.stdout), text(e.stderr), -1, True
    tokens, limits, used_up = parse_events(out)
    used_up = used_up and rc != 0 and not timed_out
    if limits:
        write_json(
            state_path("astra-usage.json"), {"time": time.time(), "rate_limits": limits}
        )
    if used_up:
        write_json(state_path("astra-limit.json"), {"until": reset_time(limits)})
    print(f"astra tokens: in {tokens['in']}, out {tokens['out']}")
    refused = hooks_changed(hooks_before, roots, wt, dotgit, "Codex")
    with contextlib.suppress(OSError):
        os.unlink(marker)
    rest, lines, kept = settle(wt, pin, files_before, gen)
    ignored_after = ignored_state(wt, pin)
    odd = sorted(
        p
        for p in {*ignored_before, *ignored_after}
        if ignored_before.get(p) != ignored_after.get(p)
        and not steering(p)
        and not never_stage(p, patterns())
    )
    if odd:
        lines.append(
            "astra: Codex changed git-ignored files that no commit or diff "
            "shows; read them before the project's checks run them: "
            + ", ".join(odd[:8])
            + (f" and {len(odd) - 8} more" if len(odd) > 8 else "")
        )
    for ln in lines:
        print(ln)
    if refused:
        code, line = 5, refused
    elif timed_out:
        code, line = 4, "astra: timed out"
    elif used_up:
        left = (
            " (its uncommitted changes are in the worktree)"
            if git_out(wt, "status", "--porcelain", pin=pin)
            else ""
        )
        code = 75
        line = (
            "fallback: Opus: ChatGPT usage window used up; continue from "
            f"{git_out(wt, 'rev-parse', '--short', 'HEAD', pin=pin)}{left}"
        )
    elif rc != 0:
        why = (err.strip().splitlines() or [""])[-1][:200]
        code, line = 4, f"astra: codex failed (exit {rc}) {why}".rstrip()
    elif a.role == "planner":  # the plan is a workflow note: written, not committed
        wrote = [n for n, d in zip(notes, notes_before, strict=True) if digest(n) != d]
        code = 0 if wrote else 4
        line = (
            f"astra planned: {', '.join(wrote)}"
            if wrote
            else f"astra: the plan was not written: {notes[0]}"
        )
    else:
        code, line = commit(wt, pin, rest)
        if (
            code == 4
            and line == NO_CHANGE
            and any(ln.startswith("astra: held back") for ln in lines)
        ):
            code, line = 0, "astra built: nothing to commit; all of it is held back"
    if a.role != "planner":
        left = dirty(wt, pin)
        done = code in (0, 5)  # a refused run's files wait for a review
        carry(wt, pin, None if done else [p for p in rest if p in left])
    row = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "role": a.role,
        "worktree": wt,
        "branch": branch,
        "model": MODEL_NAME if model == MODEL_ID else model,
        "effort": effort,
        "head_before": before,
        "head_after": (after := git_out(wt, "rev-parse", "HEAD", pin=pin)),
        "patch_id": patch_id(wt, pin) if code == 0 and after != before else "",
        "held": kept,
        "tokens": tokens,
        "seconds": round(time.time() - start, 1),
        "exit": code,
    }
    os.makedirs(os.path.dirname(state_path("x")), exist_ok=True)
    with open(state_path("astra-runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    print(line)
    return code


def cmd_status(a: argparse.Namespace) -> int:
    """A killed run's hooks are checked first: the session runs status before
    any planner, builder or fixer, on Codex or on Opus."""
    refused = leftover(a.worktree or os.getcwd())
    st = status(worktree_of(a.worktree or os.getcwd()))
    if a.json:
        print(json.dumps({**st, "refused": refused}))
    else:
        print(refused or status_line(st))
        if st["usage"] and not refused:
            print(f"astra usage: {st['usage']}")
    return 5 if refused else 0 if st["available"] else 3


def cmd_built_by(a: argparse.Namespace) -> int:
    if not git_out(os.getcwd(), "rev-parse", "--verify", "-q", f"{a.base}^{{commit}}"):
        print(f"astra: no such base: {a.base}")
        return 2
    rows = []
    with contextlib.suppress(OSError), open(state_path("astra-runs.jsonl")) as f:
        for ln in f:
            with contextlib.suppress(ValueError):
                rows.append(json.loads(ln))
    print(built_by(os.getcwd(), a.base, [r for r in rows if isinstance(r, dict)]))
    return 0


def cmd_agents(a: argparse.Namespace) -> int:
    if a.globally:
        src, dst = global_pair()
    else:
        d = a.dir or git_out(os.getcwd(), "rev-parse", "--show-toplevel") or "."
        src, dst = os.path.join(d, "CLAUDE.md"), os.path.join(d, "AGENTS.md")
    code, word = agents_md(src, dst, a.check, root=None if a.globally else d)
    print(f"{dst}: {word}")
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="can Codex take the work")
    s.add_argument("--json", action="store_true")
    s.add_argument("--worktree")
    r = sub.add_parser("run", help="run one role on Codex and commit its work")
    r.add_argument("--role", choices=ROLES, required=True)
    r.add_argument("--prompt-file", required=True)
    r.add_argument("--worktree")
    r.add_argument(  # default: EFFORT, xhigh for the builder, else high
        "--effort", choices=("minimal", "low", "medium", "high", "xhigh")
    )
    r.add_argument("--model")
    # Under the 2-hour limit of a background Bash command, so the runner
    # ends by itself and still checks the hooks.
    r.add_argument("--timeout", type=int, default=7000)
    b = sub.add_parser("built-by", help="the pull request's Built by line")
    b.add_argument("--base", required=True)
    g = sub.add_parser("agents-md", help="write AGENTS.md from CLAUDE.md")
    g.add_argument("--check", action="store_true")
    g.add_argument("--dir")
    g.add_argument("--global", dest="globally", action="store_true")
    a = ap.parse_args(argv)
    # Before any git, bwrap or codex runs: nothing Codex planted on PATH.
    os.environ["PATH"] = safe_path(getattr(a, "worktree", None) or os.getcwd())
    cmds = {"status": cmd_status, "run": cmd_run, "built-by": cmd_built_by}
    return {**cmds, "agents-md": cmd_agents}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
