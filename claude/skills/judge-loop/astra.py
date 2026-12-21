#!/usr/bin/env python3
"""Run the judge loop's planner, builder or fixer on GPT-6.3 Astra through Codex.

  astra.py status [--json] [--worktree DIR]
  astra.py run --role planner|builder|fixer --prompt-file F [--worktree DIR]
               [--effort high] [--model M] [--timeout SECONDS (7000)]
  astra.py built-by --base REF
  astra.py agents-md [--check] [--dir DIR] [--global]

`status` exits 0 when Codex can take the work and 3 when the work stays on
Opus, with the reason on one line (astra_status.py). Codex is used only when
it is installed and signed in, its usage window is not used up, and bwrap can
hide the files of the never-stage list from it. First it checks the git hooks
of a run in this worktree that was killed before its own check, and exits 5
when they changed.

`run` runs `codex exec` in the task's worktree, inside Codex's own sandbox
(writes in the worktree only, no network, no /tmp) and inside an outer bwrap
(astra_mask.py) with a read-only root and git dir, a private /tmp, home's
other folders hidden and the secrets of the never-stage list masked, with an
allowlisted environment (no tokens). Codex cannot write .git, so the runner
commits what it built through the kit's git hooks, running nothing the repo
controls (astra_git.py). It stages only the paths that changed during the
run, and those an earlier run left uncommitted; it leaves out paths on the
never-stage list (caches, notes), holds back a changed dot path or CLAUDE.md
in a patch under .astra/, and refuses when a changed path is a secret, an
added line says gitleaks:allow, or Codex changed where git hooks come from.
A repo with submodules stays on Opus. A run that was killed before that check
leaves a marker in ~/.claude/state; the next `status` or `run` in that
worktree checks it first.
A planner's plan.md is a workflow note: it is checked, not committed.
Exit codes: 0 committed (or planned); 3 unavailable, the work goes to Opus;
4 no change, timed out or Codex failed (do not switch models); 5 refused
[astra.never-stage], [astra.gitleaks-allow] or [astra.git-hook]; 75 Codex's
error event says the ChatGPT usage limit was hit (continue on Opus from the
printed commit).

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
    has_submodules,
    held,
    hold_back,
    hook_roots,
    literal,
    pinned,
    read_msg,
    snapshot,
)
from astra_mask import never_stage, patterns  # noqa: E402
from astra_status import (  # noqa: E402
    MODEL_NAME,
    agents_md,
    global_pair,
    marker_path,
    markers,
    read_json,
    state_path,
    status,
    status_line,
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
LIMIT_TEXT = re.compile(r"usage[ _-]?limit", re.I)  # only in Codex's error events
LIMIT_HOURS = 5  # a used-up window without a reported reset time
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


def parse_events(text: str) -> tuple[dict, dict | None, bool]:
    """Token totals, the last usage window Codex reported, and whether one of
    its error events says the usage limit was hit. Only an error event counts:
    the rate_limits of a token_count event or a command's output never do."""
    tokens = {"in": 0, "out": 0, "cached": 0}
    limits, used_up = None, False

    def find(obj):
        nonlocal limits
        if isinstance(obj, dict):
            if isinstance(obj.get("rate_limits"), dict):
                limits = obj["rate_limits"]
            for v in obj.values():
                find(v)
        elif isinstance(obj, list):
            for v in obj:
                find(v)

    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        find(ev)
        if ev.get("type") in ("error", "turn.failed"):
            err = ev.get("error") if isinstance(ev.get("error"), dict) else ev
            said = " ".join(
                str(err.get(k, "")) for k in ("message", "code", "codex_error_info")
            )
            used_up = used_up or bool(LIMIT_TEXT.search(said))
        if ev.get("type") == "turn.completed":
            u = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
            for key, name in (
                ("in", "input_tokens"),
                ("out", "output_tokens"),
                ("cached", "cached_input_tokens"),
            ):
                if isinstance(u.get(name), int):
                    tokens[key] += u[name]
    return tokens, limits, used_up


def reset_time(limits: dict | None) -> float:
    """When the used-up window resets: the latest reset of the windows at
    100%, else LIMIT_HOURS from now."""
    times = [
        w["resets_at"]
        for w in (limits or {}).values()
        if isinstance(w, dict)
        and isinstance(w.get("used_percent"), (int, float))
        and w["used_percent"] >= 100
        and isinstance(w.get("resets_at"), (int, float))
    ]
    now = time.time()
    return max(times) if times and max(times) > now else now + LIMIT_HOURS * 3600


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


def settle(wt: str, pin: dict, before: dict) -> tuple[list[str], str]:
    """After Codex ran: hold back each changed path held() names, but for a
    secret, which commit() refuses (and never copies into a patch). The other
    changed paths, and the held line or ''."""
    changed = changed_since(wt, pin, before)
    hold = [p for p in changed if held(p) and not secret(p)]
    line = hold_back(wt, pin, hold) if hold else ""
    return [p for p in changed if p not in hold], line


def commit(wt: str, pin: dict, changed: list[str]) -> tuple[int, str]:
    """Commit the paths Codex changed. What the user or session left in the
    worktree stays out, and so does what was staged before the run."""
    for p in changed:
        if hit := secret(p):
            why = f"a changed path matches never-stage pattern '{hit}'"
            kitlog(why)
            return 5, f"astra: refused: {why}; nothing committed [{RULE}]"
    paths = [p for p in changed if not never_stage(p, patterns())]  # notes, caches
    if not paths:
        return 4, "astra: no change"
    git(wt, "add", "-A", *SPEC, pin=pin, input=literal(paths))
    out = git_out(wt, "diff", "--cached", "--name-only", "-z", pin=pin)
    staged = [p for p in out.split("\0") if p]
    # ponytail: what was staged before the run is unstaged, not committed;
    # its content stays in the worktree.
    if others := [p for p in staged if p not in paths]:
        git(wt, "reset", "-q", *SPEC, pin=pin, input=literal(others))
    staged = [p for p in staged if p in paths]
    if not staged:
        return 4, "astra: no change"

    def drop() -> None:
        git(wt, "reset", "-q", *SPEC, pin=pin, input=literal(staged))

    if pin["filters"]:
        attrs = git_out(wt, "check-attr", "-z", "filter", "--", *staged, pin=pin)
        cells = attrs.split("\0")
        for path, value in zip(cells[0::3], cells[2::3], strict=False):
            if value in pin["filters"]:
                drop()
                return 4, (
                    f"astra: {path} goes through the git filter '{value}', which "
                    "the runner does not run; nothing committed"
                )
    diff = git(wt, "diff", "--cached", "-U0", *PATCH_FLAGS, pin=pin, text=False)
    if any(
        ln.startswith(b"+") and not ln.startswith(b"+++") and b"gitleaks:allow" in ln
        for ln in diff.stdout.lower().splitlines()
    ):
        drop()
        why = "an added line says gitleaks:allow, which hides it from the secret scan"
        kitlog(why, RULE_ALLOW)
        return 5, f"astra: refused: {why}; nothing committed [{RULE_ALLOW}]"
    msg = read_msg(wt)
    if not msg.strip():
        return 4, "astra: no commit message in .astra/commit-msg; changes left staged"
    p = git(wt, "commit", "-q", "-F", "-", pin=pin, input=msg)
    if p.returncode != 0:
        why = ((p.stderr or p.stdout).strip().splitlines() or ["no reason"])[0]
        return 4, f"astra: the git hooks refused the commit: {why[:200]}"
    subject = git_out(wt, "log", "-1", "--format=%s", pin=pin)
    sha = git_out(wt, "rev-parse", "--short", "HEAD", pin=pin)
    return 0, f"astra built: {sha} {subject}"


def carry_path(wt: str) -> str:
    return marker_path(wt).replace("astra-run-", "astra-carry-")


def carried(wt: str) -> list[str]:
    """Paths an earlier run changed and did not commit (a timeout, no
    message, a refused commit): the next run's commit holds them too."""
    paths = read_json(carry_path(wt)).get("paths")
    return [p for p in paths if isinstance(p, str)] if isinstance(paths, list) else []


def carry(wt: str, paths: list[str] | None) -> None:
    """Add to the carried paths; None clears them (the run committed)."""
    if paths is None:
        with contextlib.suppress(OSError):
            os.unlink(carry_path(wt))
    elif paths:
        keep = sorted({*carried(wt), *paths})
        write_json(carry_path(wt), {"worktree": wt, "paths": keep})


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
    command in the worktree; the refusal line, or None."""
    refused = None
    for path, m in markers(start):
        before = {p: tuple(v) for p, v in (m.get("hooks") or {}).items()}
        dotgit = base64.b64decode(m["dotgit"]) if m.get("dotgit") else None
        wt = m["worktree"]
        line = hooks_changed(before, m.get("roots") or [], wt, dotgit, "a stopped run")
        os.unlink(path)
        if isinstance(m.get("files"), dict):  # what it changed, as after a run
            rest, held_line = settle(wt, pinned(wt), m["files"])
            if held_line:
                print(held_line)
            carry(wt, rest)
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
    st = status()
    if not st["available"]:
        print(f"fallback: Opus: {st['reason']}")
        return 3
    wt = git_out(a.worktree or os.getcwd(), "rev-parse", "--show-toplevel")
    if not wt:
        print("astra: not inside a git worktree")
        return 2
    if has_submodules(wt):  # git would run code from a submodule's git dir
        print("fallback: Opus: the repository has submodules")
        return 3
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
    for p in carried(wt):  # an earlier run's uncommitted paths count as changed
        files_before.pop(p, None)
    dotgit = None
    if os.path.isfile(os.path.join(wt, ".git")):
        with open(os.path.join(wt, ".git"), "rb") as f:
            dotgit = f.read()
    marker = marker_path(wt)
    write_json(
        marker,
        {
            "worktree": wt,
            "roots": roots,
            "hooks": hooks_before,
            "dotgit": base64.b64encode(dotgit).decode() if dotgit else None,
            "files": files_before,
        },
    )
    plan = os.path.join(os.path.dirname(os.path.abspath(a.prompt_file)), "plan.md")
    plan_before = digest(plan)
    codex_home = os.path.dirname(global_pair()[1])
    argv = [
        "bwrap",
        *astra_mask.outer_args(wt, st["codex"], codex_home),
        "--",
        st["codex"],
        "exec",
        "-C",
        wt,
        *sandbox_flags(),
        "-c",
        "approval_policy=never",
        "-c",
        f"model_reasoning_effort={a.effort}",
        *(["-m", a.model] if a.model else []),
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
    rest, held_line = settle(wt, pin, files_before)
    if held_line:
        print(held_line)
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
        changed_plan = digest(plan) not in (None, plan_before)
        code = 0 if changed_plan else 4
        line = (
            f"astra planned: {plan}"
            if changed_plan
            else f"astra: the plan was not written: {plan}"
        )
    else:
        code, line = commit(wt, pin, rest)
    if a.role != "planner":
        left = dirty(wt, pin)
        carry(wt, None if code == 0 else [p for p in rest if p in left])
    row = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "role": a.role,
        "worktree": wt,
        "branch": branch,
        "model": a.model or MODEL_NAME,
        "effort": a.effort,
        "head_before": before,
        "head_after": git_out(wt, "rev-parse", "HEAD", pin=pin),
        "patch_id": patch_id(wt, pin) if code == 0 and a.role != "planner" else "",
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
    st = status()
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
    r.add_argument(
        "--effort",
        default="high",
        choices=("minimal", "low", "medium", "high", "xhigh"),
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
    cmds = {"status": cmd_status, "run": cmd_run, "built-by": cmd_built_by}
    return {**cmds, "agents-md": cmd_agents}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
