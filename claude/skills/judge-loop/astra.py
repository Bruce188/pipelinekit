#!/usr/bin/env python3
"""Run the judge loop's planner, builder or fixer on GPT-6.3 Astra through Codex.

  astra.py status [--json] [--wait] [--worktree DIR] [--base BRANCH]
  astra.py run --role planner|builder|fixer --prompt-file F [--worktree DIR]
               [--effort E (xhigh for the builder, else high)] [--model M]
               [--timeout SECONDS (7000)] [--base BRANCH]
  astra.py hooks --commit SHA [--worktree DIR]
  astra.py built-by --base REF
  astra.py agents-md [--check] [--dir DIR] [--global]

The planner, builder and fixer run here. `status` exits 0 when Codex can take
the work, 6 when it must wait for a reset, and 3 for the Opus fallback.
At the usage limit the work goes to Opus; `Codex at limit: wait` on the
project's base branch makes it wait for the reset instead.
`status --wait` waits up to an hour before rechecking.
Codex is used only when it is installed and signed in, its usage window is
not used up, and bwrap can hide the files of the never-stage list from it.
First it checks the git hooks and Codex's config of a run in this worktree
that was killed before its own check, and exits 5 when they changed; a run
that is still going is left alone.

`run` runs `codex exec` in the task's worktree, inside Codex's own sandbox
(writes in the worktree only, no network, no /tmp) and inside an outer bwrap
(astra_mask.py) with a read-only root, git dir and .git file, a private
/tmp, home's other folders hidden, the secrets of the never-stage list
masked and the files that held edits before the run read-only, with an
allowlisted environment (no tokens). The prompt is the kit agent's role file
and the brief. Codex cannot write .git, so the runner commits what it built
through the kit's git hooks, running nothing the repo controls
(astra_git.py, astra_commit.py). It stages only the paths that changed
during the run; it leaves out paths on the never-stage list (caches, notes),
holds back a changed dot path, CLAUDE*.md or AGENTS.md in a patch under
.astra/ (git-ignored ones too), and refuses when a changed path is a secret,
an added line says gitleaks:allow, Codex changed where git hooks come
from or its config in Codex's home (put back, the changed copies kept), or
a path to hold back could not be taken off the disk. After all that one
check (secure()) looks whether each such hook and settings file is gone or
inert, also once a closed folder is opened again; what is not is named as
still active, and status and run refuse until it is dealt with. A path git ignored
before the run is never committed, and a commit or staged change made by
someone else while Codex ran stops the commit (exit 4). One run at a time
holds a worktree's lock. A run that does not commit
leaves its files for the session to review; no later run commits them. A
run whose only changes are held back exits 0 with nothing committed. A repo
with submodules, or with a git config file inside the worktree, stays on
Opus, and so does a machine where bwrap cannot set up the run's mounts. A
run that was killed before its checks, or left something active or a folder
nobody can list, leaves a marker in ~/.claude/state;
the next `status` or `run` in that worktree checks it first. A planner's
plan.md is a workflow note: it is checked, not committed. Exit codes: 0
committed (or planned); 3 unavailable, the work goes to Opus; 4 no change,
timed out, Codex failed or a run is still going here (do not switch models);
5 refused [astra.never-stage], [astra.gitleaks-allow], [astra.git-hook],
[astra.codex-config] or [astra.hold-back]; 6 waiting for Codex (retry the
same brief after reset); 75 limit reached mid-run with the Opus fallback.

`hooks` runs the repository's own commit hooks on a commit the runner made,
as a commit of it would (run it once you read the hooks and the files they load).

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
import re
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True  # leave no __pycache__ beside the skill

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import astra_mask  # noqa: E402
from astra_commit import (  # noqa: E402
    NO_CHANGE,
    RULE_HOLD,
    active_settings,
    built_by,
    codex_configs,
    commit,
    configs_changed,
    kitlog,
    reasons_of,
    refuse_secret,
    replay_hooks,
    repo_id,
    settle,
)
from astra_git import (  # noqa: E402
    PATCH_FLAGS,
    action,
    active_hooks,
    advise,
    baseline,
    dirty,
    disarm,
    display,
    emit,
    fresh_astra,
    git,
    git_out,
    hook_roots,
    ignored,
    ignored_state,
    instructions,
    pinned,
    scan_notes,
    show_paths,
    snapshot,
    steering,
    unchecked,
    under,
    unsure,
    write_astra,
)
from astra_mask import never_stage, patterns  # noqa: E402
from astra_status import (  # noqa: E402
    EFFORT,
    MODEL_ID,
    MODEL_NAME,
    ON_ASTRA,
    WAIT,
    agents_md,
    codex_home,
    global_pair,
    limit_time,
    lock,
    marker_path,
    markers,
    parse_events,
    record_limit,
    rollout_limits,
    safe_path,
    setup_path,
    should_wait,
    started,
    state_path,
    status,
    status_line,
    wait_path,
    waiting_lines,
    worktree_of,
    write_json,
)

KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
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
RULE_HOOK = "astra.git-hook"
REFUSED = "astra: refused: "
# The brief is the kit agent's; its role file is read here, since the outer
# bwrap hides ~/.claude from Codex.
FOLLOW = re.compile(r"^Read `[^`]*` and follow it as your instructions\.\s*$")
ROLE_NOTE = (
    "You run in a sandbox with no network, and git's own folder is read-only: "
    "you cannot fetch, merge, rebase or commit; skip those steps, the session "
    "does them. Where the instructions below say to commit, write the commit "
    "message as the last line of this prompt says. Your role instructions:\n\n"
)


# ---------------------------------------------------------------- run


def exclude(wt: str, names: tuple[str, ...]) -> None:
    """Keep untracked runner files out of git, in the shared info/exclude."""
    common = git_out(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
    path = os.path.join(common, "info", "exclude")
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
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
        with open(path, "a", encoding="utf-8", errors="surrogateescape") as f:
            f.write("".join(f"{line}\n" for line in add))


def sandbox_flags() -> list[str]:
    return [x for pair in SANDBOX for x in ("-c", pair)]


def drop(path: str) -> None:
    """Remove a file of the kit's state."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        emit(f"astra: cannot remove {path}: {e.strerror}", file=sys.stderr)


def secure(
    marker: str, m: dict, who: str, pin: dict
) -> tuple[str, list[str], list[str], dict | None]:
    """After a run (who left the files; m is what was there before it):
    disarm the git hooks that changed, put Codex's config back, hold back the
    dot paths, and then check in this one place that each of these files is
    really gone or inert. The refusal line names what is not; the marker
    stays, with only that left to check, until a later status finds it dealt
    with. (the refusal or '', the paths to commit, the lines to print, the
    files held with their blobs). With an empty pin (filled in here) no git
    ran in the worktree yet, and none does while its .git file is not the old
    one."""
    wt, roots = m["worktree"], m.get("roots") or []
    before = {p: tuple(v) for p, v in (m.get("hooks") or {}).items()}
    dotgit = base64.b64decode(m["dotgit"]) if m.get("dotgit") else None
    local = os.path.join(wt, ".githooks")
    rest: list[str] = []
    lines: list[str] = []
    kept: dict | None = {}
    refusals, config, settings, fresh = [], {}, {}, set()

    # .githooks/ goes through the dot paths' patch first, unless it is where
    # git itself looks.
    skip = "" if local in roots else local
    links: dict = {}
    changed, acted, why = disarm(before, roots, dotgit, skip, links)
    if isinstance(m.get("codex_cfg"), dict) and m.get("codex_home"):
        line, config = configs_changed(m["codex_cfg"], m["codex_home"], who)
        refusals += [line] if line else []
    was = set(m.get("ignored") or ())
    known = m.get("incomplete") or []
    settled = bool(pin) or not (roots and roots[0] in why)
    if settled and isinstance(m.get("files"), dict):
        if not pin:
            pin.update(pinned(wt))
        mine = (m["files"], tuple(m.get("runners") or ()), was)
        rest, lines, kept = settle(wt, pin, *mine)
        settings = active_settings(wt, pin, *mine, known)
        blocked = dict.fromkeys(pin.get("blocked", {}), "unsafe replacement")
        settings = {
            **blocked,
            **{
                p: why
                for p, why in settings.items()
                if not any(under(p.rstrip("/"), q) for q in blocked)
            },
        }
        fresh = pin.get("incomplete", set()).difference(known)
    _, also, why_not = disarm(before, roots, dotgit, links=links)
    after = snapshot(roots)
    hooks = active_hooks(before, after, roots, {**why, **why_not})
    # Git cannot put empty folders in the held patch. Name new subtrees
    # even when none of their entries can run as a hook.
    folders = {
        p
        for p, state in after.items()
        if state == ("dir",) and p not in before and p not in roots and p != local
    }
    deferred = {
        p
        for p in folders
        if any(under(q, p) and unsure(after[q]) for q in hooks if q in after)
    }
    review = {
        path: ""
        for path in sorted(folders)
        if path not in hooks
        and path not in deferred
        and os.path.dirname(path) not in folders
    }
    patch_access = pin.get("patch_access", "")
    if review:
        shown, advice = advise(review, after, wt, kept, patch_access)
        details = reasons_of(shown, wt)
        lines.append(f"astra: hook folder left for review: {details}; {advice}")

    # A retry names only what it had to disarm: the rest was said before.
    named = sorted({*(acted if m.get("retry") else changed), *also})
    if links:
        targets = [f"{os.path.relpath(p, wt)} -> {t}" for p, t in links.items()]
        note = "astra: disarmed hook links: " + show_paths(targets)
        if len(links) > 5:
            name = f"hook-links-{time.time_ns()}.txt"
            try:
                data = "".join(display(t) + "\n" for t in targets)
                write_astra(wt, name, data.encode())
                note += f"; full list in .astra/{name}"
            except OSError as e:
                note += f"; cannot save full list ({e.strerror})"
        lines.append(note)
    if hooks:
        for path in hooks:
            if os.path.relpath(path, wt) in pin.get("blocked", {}):
                hooks[path] = "unsafe replacement"
        shown, advice = advise(hooks, after, wt, kept, patch_access)
        details = reasons_of(shown, wt)
        refusals.insert(
            0,
            f"astra: refused: cannot check git hooks or make them inert, so take "
            f"them as still active: {details}; nothing committed; "
            f"{advice} "
            f"[{RULE_HOOK}]",
        )
    elif named:
        shown = show_paths(os.path.relpath(p, wt) for p in named)
        refusals.insert(
            0,
            f"astra: refused: {who} changed where git hooks or the secret scan's "
            f"settings come from ({shown}); nothing committed, disarmed [{RULE_HOOK}]",
        )
    if hooks or named:
        kitlog(f"{who} changed a git hook path", RULE_HOOK)
    if (refusals or settings or kept is None) and (reason := refuse_secret(rest)):
        refusals.append(reason)
    if settings or kept is None:
        kitlog("a held-back path could not be taken off the disk", RULE_HOLD)
        if kept is None:
            for path in pin.get("hold_paths", ()):
                settings.setdefault(path, "")
        shown, advice = instructions(
            {
                p: action(os.path.join(wt, p), why, kept, p, patch_access=patch_access)
                for p, why in settings.items()
            }
        )
        refusals.append(
            "astra: refused: a path to hold back for review could not be taken "
            "off the disk and is still active: "
            f"{reasons_of(shown) or 'see the line above'}; nothing committed; "
            f"{advice} [{RULE_HOLD}]"
        )

    left = {k: m.get(k) for k in ("worktree", "pid", "started")}
    if hooks:
        now = baseline(before, after, hooks)
        for folder in deferred:
            now.pop(folder, None)
        left.update(roots=roots, hooks=now, dotgit=m.get("dotgit"))
    if config:
        now = baseline(m["codex_cfg"], codex_configs(m["codex_home"]), config)
        left.update(codex_home=m["codex_home"], codex_cfg=now)
    if settings or kept is None or fresh or not settled:
        keys = ("files", "runners", "ignored", "incomplete")
        left.update({k: m.get(k) for k in keys})
    if len(left) > 3:
        write_json(marker, {**left, "retry": True})
    else:
        drop(marker)
    # One line, as every other diagnostic is.
    more_too = [r.removeprefix(REFUSED) for r in refusals[1:]]
    return "; also: ".join(refusals[:1] + more_too), rest, lines, kept


def closed(wt: str) -> str:
    """The refusal when nothing in the worktree can be checked, as Codex
    closed its top folder; the marker stays."""
    if os.access(wt, os.R_OK | os.X_OK):
        return ""
    kitlog("the worktree cannot be opened after a run", RULE_HOOK)
    return (
        f"{REFUSED}cannot open the worktree {wt} after a run, so take its git "
        "hooks and settings as still active and the run's work as uncommitted; "
        "nothing committed; open the folder (chmod u+rwx), then run status "
        f"[{RULE_HOOK}]"
    )


def scan_warning(pin: dict) -> str:
    warning = show_paths(sorted(pin["incomplete"]), "; ")
    if "could not open directory" in warning:
        warning += "; restore folder access (chmod u+rwx) and run status"
    return warning


def leftover(start: str) -> str | None:
    """A run in this worktree that was killed before its checks, or whose
    checks left something active: check it against what it saw before Codex
    ran (secure()). Runs before any git command in the worktree; the refusal
    line, or None. What changed since it started is someone's, maybe yours:
    dot paths are held in a patch, the rest is named for review, and nothing
    is committed. A run that is still going is not touched (markers() leaves
    it out)."""
    refused = None
    for path, m in markers(start):
        if line := closed(m["worktree"]):
            refused = refused or line
            continue
        pin: dict = {}
        line, rest, lines, _ = secure(path, m, "a stopped run", pin)
        scan_notes(pin)
        if pin.get("incomplete"):
            warnings = scan_warning(pin)
            if line:
                lines.append(warnings)
            line = line or (
                "astra: incomplete worktree scan after a stopped run: " + warnings
            )
        if rest:
            lines.append(
                "astra: left uncommitted for review, changed since a stopped "
                f"run started (by it or by you): {show_paths(rest)}"
            )
        for ln in lines:  # stderr: status --json prints one object
            emit(ln, file=sys.stderr)
        refused = refused or line or None
    return refused


def prompt_for(role: str, brief: str) -> str:
    """The brief with the kit agent's role instructions before it, and
    without the fallback's line that sends it to read them."""
    agent = "kit-planner" if role == "planner" else "kit-builder"
    try:
        with open(
            os.path.join(KIT, "agents", f"{agent}.md"),
            encoding="utf-8",
            errors="surrogateescape",
        ) as f:
            text = f.read()
    except OSError:
        text = ""
    if text.startswith("---\n"):
        text = text.split("\n---\n", 1)[-1]
    lines = [ln for ln in brief.splitlines(keepends=True) if not FOLLOW.match(ln)]
    role_part = ROLE_NOTE + text.strip() + "\n\nYour brief:\n\n" if text else ""
    return role_part + "".join(lines) + FOOTER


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


def setup_fails(outer: list[str], wt: str) -> str:
    """Why the outer bwrap cannot set up the run's own mounts in this
    worktree, '' when it can: checked before Codex starts, so the run falls
    back to Opus rather than fails. status says so for a day, for this
    worktree only; the next run probes again."""
    try:
        p = subprocess.run(
            [*outer, "--", "true"],
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=120,
        )
        why = "" if p.returncode == 0 else (p.stderr.strip().splitlines() or [""])[0]
        why = why or (f"exit {p.returncode}" if p.returncode else "")
    except (OSError, subprocess.TimeoutExpired) as e:
        why = type(e).__name__
    path = setup_path(wt)
    if not why:
        drop(path)
        return ""
    why = f"bwrap cannot set up the run's sandbox here ({why[:120]})"
    write_json(path, {"until": time.time() + 86400, "reason": why})
    return why


def index_state(wt: str, pin: dict | None = None) -> str:
    """HEAD and what the index stages: Codex can change neither (the git dir
    is read-only to it), so a change during the run is someone else's."""
    head = git_out(wt, "rev-parse", "-q", "--verify", "HEAD", pin=pin)
    staged = git(wt, "ls-files", "-s", "-z", pin=pin).stdout
    return head + hashlib.sha256(os.fsencode(staged)).hexdigest()


STILL_GOING = "astra: a run is still going in this worktree; nothing started"


def mark_waiting(job: dict, limit: dict) -> tuple[int, str]:
    if not os.path.isfile(job["prompt_file"]):
        return 2, "astra: cannot wait without a prompt file"
    write_json(
        wait_path(job),
        {**job, "until": limit["until"], "estimated": limit.get("estimated", False)},
    )
    return WAIT, (
        f"astra: {job['role']} waiting for Codex ({limit_time(limit)}); "
        "resume on Astra with the same brief"
    )


def cmd_run(a: argparse.Namespace) -> int:
    """Holds the worktree's lock from before the killed-run check to the
    end, so two runs never prepare, run or commit in it at once."""
    top = worktree_of(a.worktree or os.getcwd())
    if top and lock(top) is None:
        emit(STILL_GOING)
        return 4
    if line := leftover(a.worktree or os.getcwd()):  # whether Codex is up or not
        emit(line)
        return 5
    wt = git_out(a.worktree or os.getcwd(), "rev-parse", "--show-toplevel")
    if not wt:
        emit("astra: not inside a git worktree")
        return 2
    st = status(wt, a.base)
    if st["setting_note"]:
        emit(f"astra: {st['setting_note']}", file=sys.stderr)
    branch = git_out(wt, "branch", "--show-current")
    job = dict(
        worktree=wt,
        branch=branch,
        role=a.role,
        prompt_file=os.path.abspath(a.prompt_file),
    )
    if should_wait(st):
        code, line = mark_waiting(job, st)
        emit(line)
        return code
    drop(wait_path(job))
    if not st["available"]:
        emit(f"fallback: Opus: {st['reason']}")
        return 3
    if markers(wt, live=True):
        emit(STILL_GOING)
        return 4
    try:
        with open(a.prompt_file, encoding="utf-8") as f:
            prompt = f.read()
    except UnicodeDecodeError:
        emit(f"astra: cannot read the prompt file {a.prompt_file} (invalid UTF-8)")
        return 2
    except OSError as e:
        emit(f"astra: cannot read the prompt file {a.prompt_file} ({e.strerror})")
        return 2
    for src, dst, root in (
        (os.path.join(wt, "CLAUDE.md"), os.path.join(wt, "AGENTS.md"), wt),
        (*global_pair(), None),
    ):
        code, word = agents_md(src, dst, root=root)
        if code:
            emit(f"astra: {dst}: {word}")
    exclude(wt, ("AGENTS.md", ".astra/"))
    inherited = os.environ.get("TMPDIR")
    why = ""
    if inherited and under(os.path.realpath(inherited), os.path.realpath(wt)):
        why = "inherited TMPDIR is in the worktree"  # Codex could remove it
    elif inherited and not (
        os.path.isdir(inherited) and os.access(inherited, os.W_OK | os.X_OK)
    ):
        why = "cannot write to inherited TMPDIR"
    if why:
        emit(f"astra: {why}; using a fallback", file=sys.stderr)
        del os.environ["TMPDIR"]
        tempfile.tempdir = None
    tmp = os.path.join(wt, ".astra", "tmp")
    try:
        fresh_astra(wt)
        os.makedirs(tmp, exist_ok=True)
    except OSError as e:
        emit(f"astra: cannot prepare .astra/: {e}")
        return 5
    before = git_out(wt, "rev-parse", "HEAD")
    pin, roots = pinned(wt), hook_roots(wt)
    hooks_before, files_before = snapshot(roots), dirty(wt, pin)
    if problem := unchecked(hooks_before):
        scan_notes(pin)
        emit(f"astra: refused: {problem}")
        return 5
    pair = os.path.join(wt, "CLAUDE.md"), os.path.join(wt, "AGENTS.md")
    # The AGENTS.md the runner just wrote holds no one's edits.
    gen = () if agents_md(*pair, check=True, root=wt)[0] else ("AGENTS.md",)
    ignored_before = ignored_state(wt, pin)
    dotgit = None
    if os.path.isfile(os.path.join(wt, ".git")):
        with open(os.path.join(wt, ".git"), "rb") as f:
            dotgit = f.read()
    # A planner's fix pass may answer every item in changes.md alone.
    folder = os.path.dirname(os.path.abspath(a.prompt_file))
    notes = [os.path.join(folder, n) for n in ("plan.md", "changes.md")]
    notes_before = [digest(n) for n in notes]
    ch = codex_home()
    effort, model = a.effort or EFFORT.get(a.role, "high"), a.model or MODEL_ID
    # Read-only to Codex: ignored settings, and every file that held edits
    # before the run (the user's work: the commit leaves them out anyway).
    # ponytail: one bind per file; thousands of untracked files could pass
    # bwrap's argument limit, and the setup probe then keeps the run on Opus.
    ro = [*ignored(wt, pin), *(p for p in files_before if p not in gen)]
    keep = tuple(dict.fromkeys(os.path.join(wt, p) for p in ro))
    outer = [st["bwrap"], *astra_mask.outer_args(wt, st["codex"], ch, keep)]
    if why := setup_fails(outer, wt):
        scan_notes(pin)
        emit(f"fallback: Opus: {why}")
        return 3
    marker = marker_path(wt)
    cfg_before = codex_configs(ch)
    saw = {
        "worktree": wt,
        "pid": os.getpid(),
        "started": started(os.getpid()),
        "roots": roots,
        "hooks": hooks_before,
        "dotgit": base64.b64encode(dotgit).decode("ascii") if dotgit else None,
        "files": files_before,
        "codex_home": ch,
        "codex_cfg": cfg_before,
        "runners": list(gen),
        # ponytail: every ignored path; megabytes with a big node_modules.
        "ignored": sorted(ignored_before),
        "incomplete": sorted(pin.get("incomplete", ())),
    }
    write_json(marker, saw)
    repo = repo_id(wt)
    index_before = index_state(wt, pin)
    argv = [
        *outer,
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
            input=prompt_for(a.role, prompt),
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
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
            return (
                b.decode("utf-8", "surrogateescape")
                if isinstance(b, bytes)
                else b or ""
            )

        out, err, rc, timed_out = text(e.stdout), text(e.stderr), -1, True
    tokens, limits, used_up, reset = parse_events(out)
    used_up = used_up and rc != 0 and not timed_out
    limits = limits or rollout_limits(ch, start - 2)
    if limits:
        write_json(
            state_path("astra-usage.json"), {"time": time.time(), "rate_limits": limits}
        )
    if used_up:
        limit = record_limit(limits, reset)
    emit(f"astra tokens: in {tokens['in']}, out {tokens['out']}")
    if line := closed(wt):
        scan_notes(pin)
        emit(line)
        return 5
    msg = os.path.join(wt, ".astra", "commit-msg")
    if (
        not os.path.islink(os.path.dirname(msg))
        and not os.path.islink(msg)
        and os.path.isfile(msg)
        and not os.access(msg, os.R_OK)
    ):
        emit("astra: cannot read .astra/commit-msg", file=sys.stderr)
    others = index_state(wt, pin) != index_before
    refused, rest, lines, kept = secure(marker, saw, "Codex", pin)
    ignored_after = ignored_state(wt, pin)
    scan_notes(pin)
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
            "shows; read them before the project's checks run them: " + show_paths(odd)
        )
    if pin.get("incomplete"):
        warning = scan_warning(pin)
        lines.append(f"astra: incomplete worktree scan: {warning}")
    for ln in lines:
        emit(ln)
    if refused:
        code, line = 5, refused
    elif pin.get("incomplete"):
        code, line = 4, "astra: could not check the whole worktree; nothing committed"
    elif others:
        code = 4
        line = (
            "astra: HEAD or the index changed while Codex ran, so someone else "
            "worked in this worktree; nothing committed"
        )
    elif timed_out:
        code, line = 4, "astra: timed out"
    elif used_up and st["at_limit"] == "wait":
        code, line = mark_waiting(job, limit)
    elif used_up:
        left = " (its uncommitted changes are in the worktree)" if rest else ""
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
            f"astra planned: {show_paths(wrote)}"
            if wrote
            else f"astra: the plan was not written: {notes[0]}"
        )
    else:
        code, line = commit(wt, pin, rest)
        if (
            code == 4
            and line == NO_CHANGE
            and any(
                ln.startswith(("astra: held back", "astra: left on disk, in no patch"))
                for ln in lines
            )
        ):
            code, line = 0, "astra built: nothing to commit; all of it is held back"
    if a.role == "planner" and code == 0:  # the plan notes were named above
        mine = {os.path.realpath(n) for n in notes}
        rest = [p for p in rest if os.path.realpath(os.path.join(wt, p)) not in mine]
    if rest and (code != 0 or a.role == "planner"):  # no later run commits them
        emit(
            "astra: left uncommitted for review, commit them or move them out before "
            f"the next run: {show_paths(rest)}"
        )
    row = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "role": a.role,
        "worktree": wt,
        "repo": repo,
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
    with open(
        state_path("astra-runs.jsonl"), "a", encoding="utf-8", errors="surrogateescape"
    ) as f:
        f.write(json.dumps(row) + "\n")
    emit(line)
    return code


def probe(a: argparse.Namespace) -> tuple[dict, str | None]:
    """Check stopped runs before probing Codex, including after a wait."""
    top = worktree_of(a.worktree or os.getcwd())
    # A run holding the lock is going: its marker is not a stopped run's.
    fd = lock(top) if top else None
    try:
        refused = leftover(a.worktree or os.getcwd()) if fd is not None else None
        # git does not run in a worktree whose .git file may be Codex's.
        return status(None if refused else top, a.base), refused
    finally:
        if fd is not None:
            os.close(fd)


def cmd_status(a: argparse.Namespace) -> int:
    st, refused = probe(a)
    if a.wait and not refused and should_wait(st):
        # A weekly reset can outlast the session. Leave the worktree unlocked
        # and wake well before the background command's two-hour timeout.
        time.sleep(min(3600, max(0, st["until"] - time.time())))
        st, refused = probe(a)
    if a.json:
        emit(json.dumps({**st, "refused": refused}))
    else:
        emit(refused or status_line(st))
        if not refused:
            if st["setting_note"]:
                emit(f"astra: {st['setting_note']}")
            for line in waiting_lines(st):
                emit(f"astra: {line}")
        if st["setup"] and not refused:
            emit(
                f"astra: the last run here fell back to Opus: {st['setup']}; "
                "the next run tries again"
            )
        if st["usage"] and not refused:
            emit(f"astra usage: {st['usage']}")
    if refused:
        return 5
    if should_wait(st):
        return WAIT
    return 0 if st["available"] else 3


def cmd_built_by(a: argparse.Namespace) -> int:
    if not git_out(os.getcwd(), "rev-parse", "--verify", "-q", f"{a.base}^{{commit}}"):
        emit(f"astra: no such base: {a.base}")
        return 2
    rows = []
    history = state_path("astra-runs.jsonl")
    with (
        contextlib.suppress(OSError),
        open(history, encoding="utf-8", errors="surrogateescape") as f,
    ):
        for ln in f:
            with contextlib.suppress(ValueError):
                rows.append(json.loads(ln))
    emit(built_by(os.getcwd(), a.base, [r for r in rows if isinstance(r, dict)]))
    return 0


def cmd_hooks(a: argparse.Namespace) -> int:
    wt = git_out(a.worktree or os.getcwd(), "rev-parse", "--show-toplevel")
    if wt and (problem := unchecked(snapshot(hook_roots(wt)))):
        emit(f"astra: refused: {problem}")
        return 5
    code, line = replay_hooks(wt or ".", a.commit)
    emit(line)
    return code


def cmd_agents(a: argparse.Namespace) -> int:
    if a.globally:
        src, dst = global_pair()
    else:
        d = a.dir or git_out(os.getcwd(), "rev-parse", "--show-toplevel") or "."
        src, dst = os.path.join(d, "CLAUDE.md"), os.path.join(d, "AGENTS.md")
    code, word = agents_md(src, dst, a.check, root=None if a.globally else d)
    emit(f"{dst}: {word}")
    return code


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        super().error(display(message))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a name the encoding cannot hold
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    ap = Parser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="can Codex take the work")
    s.add_argument("--json", action="store_true")
    s.add_argument("--wait", action="store_true", help="wait up to an hour for reset")
    s.add_argument("--base", help="base branch for project settings")
    s.add_argument("--worktree")
    r = sub.add_parser("run", help="run one role on Codex and commit its work")
    r.add_argument("--role", choices=ON_ASTRA, required=True)
    r.add_argument("--base", help="base branch for project settings")
    r.add_argument("--prompt-file", required=True)
    r.add_argument("--worktree")
    r.add_argument(  # default: EFFORT, xhigh for the builder, else high
        "--effort", choices=("minimal", "low", "medium", "high", "xhigh")
    )
    r.add_argument("--model")
    # Under the 2-hour limit of a background Bash command, so the runner
    # ends by itself and still checks the hooks.
    r.add_argument("--timeout", type=int, default=7000)
    h = sub.add_parser("hooks", help="run the repo's commit hooks on a commit")
    h.add_argument("--commit", required=True)
    h.add_argument("--worktree")
    b = sub.add_parser("built-by", help="the pull request's Built by line")
    b.add_argument("--base", required=True)
    g = sub.add_parser("agents-md", help="write AGENTS.md from CLAUDE.md")
    g.add_argument("--check", action="store_true")
    g.add_argument("--dir")
    g.add_argument("--global", dest="globally", action="store_true")
    a = ap.parse_args(argv)
    where = getattr(a, "worktree", None) or getattr(a, "dir", None)
    if where and not (os.path.isdir(where) and os.access(where, os.X_OK)):
        for _, m in markers(where):
            if line := closed(m["worktree"]):
                emit(line)
                return 5
        emit(f"astra: no such folder, or it cannot be opened: {where}")
        return 2
    # Before any git, bwrap or codex runs: nothing Codex planted on PATH.
    os.environ["PATH"] = safe_path(getattr(a, "worktree", None) or os.getcwd())
    cmds = {"status": cmd_status, "run": cmd_run, "built-by": cmd_built_by}
    return {**cmds, "hooks": cmd_hooks, "agents-md": cmd_agents}[a.cmd](a)


if __name__ == "__main__":
    # Python chooses the codec for argv, environment and filesystem paths
    # at startup. Keep those paths consistent with UTF-8 from Git and JSON.
    if not sys.flags.utf8_mode and sys.getfilesystemencoding() != "utf-8":
        os.execv(sys.executable, [sys.executable, "-X", "utf8", *sys.argv])
    raise SystemExit(main())
