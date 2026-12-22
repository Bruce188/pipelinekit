"""How astra.py commits what Codex built, replays the repository's own commit
hooks on that commit once the session read them, and names the model that
built a branch. Stdlib only.
"""

from __future__ import annotations

import base64
import contextlib
import os
import shutil
import sys
import tempfile
import time

from astra_git import (
    PATCH_FLAGS,
    SPEC,
    changed_since,
    git,
    git_out,
    held,
    hold_back,
    literal,
    read_msg,
    repo_hooks,
)
from astra_mask import claude_home, never_stage, patterns

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
RULE = "astra.never-stage"
RULE_ALLOW = "astra.gitleaks-allow"
RULE_CODEX = "astra.codex-config"
RULE_HOLD = "astra.hold-back"
NO_CHANGE = "astra: no change"
HOLD_REFUSED = (
    "astra: refused: a path to hold back for review could not be taken off the "
    "disk and is still in place; nothing committed; read and remove it, the "
    f"next status checks again [{RULE_HOLD}]"
)
# What Codex reads from its home besides the *.toml files: instructions,
# execpolicy rules (commands run outside its sandbox), skills and prompts.
CODEX_STEER = ("AGENTS.md", "AGENTS.override.md", "rules", "skills", "prompts")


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
    wt: str,
    pin: dict,
    before: dict,
    runners: tuple[str, ...] = (),
    was_ignored: set | dict = frozenset(),
) -> tuple[list[str], list[str], dict | None]:
    """After Codex ran: hold back each changed path held() names, but for a
    secret, which commit() refuses (and never copies into a patch). A path
    that held edits before the run, or that git ignored before it (Codex may
    drop an ignore rule: the file is someone's, not new), stays uncommitted;
    runners are paths the runner wrote itself before the run (a generated
    AGENTS.md), held back like new files. (the paths to commit, the lines to
    print, the files held in a patch with their blobs; None when the hold
    failed: the caller refuses the run, HOLD_REFUSED)."""
    changed = changed_since(wt, pin, before)
    old = {p for p in changed if p in was_ignored and p not in before}
    hold = [p for p in changed if held(p) and not secret(p) and p not in old]
    users = {p: v for p, v in before.items() if p not in runners}
    line, kept = hold_back(wt, pin, hold, users) if hold else ("", {})
    if kept is None:
        kitlog("a held-back path could not be taken off the disk", RULE_HOLD)
    rest = [p for p in changed if p not in hold]
    mine = [p for p in rest if p in before or p in old]
    lines = [line] if line else []
    if mine:
        lines.append(
            "astra: left uncommitted, they held edits or were git-ignored before "
            "the run: " + ", ".join(mine[:8])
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
        p = git(wt, "reset", "-q", *SPEC, pin=pin, input=literal(paths))
        if p.returncode:
            line += (
                "; your index was not updated for these paths, so git status "
                "shows them staged as removed: run git reset -- <path>"
            )
    return code, line


def failed(step: str, p) -> tuple[int, str]:
    why = ((p.stderr or "").strip().splitlines() or [f"exit {p.returncode}"])[0]
    return 4, f"astra: git {step} failed ({why[:200]}); nothing committed"


def commit_from(wt: str, side: dict, paths: list[str]) -> tuple[int, str]:
    born = git(wt, "rev-parse", "--verify", "-q", "HEAD", pin=side).returncode == 0
    # An unborn branch starts from an empty index.
    if born and (p := git(wt, "read-tree", "HEAD", pin=side)).returncode:
        return failed("read-tree", p)
    if (p := git(wt, "add", "-A", *SPEC, pin=side, input=literal(paths))).returncode:
        return failed("add", p)
    out = git(wt, "diff", "--cached", "--name-only", "-z", pin=side)
    if out.returncode:
        return failed("diff", out)
    staged = [p for p in out.stdout.split("\0") if p]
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
    if diff.returncode:
        return failed("diff", diff)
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
    sha = git_out(wt, "rev-parse", "--short", "HEAD", pin=side)
    if mine := repo_hooks(wt, side):  # they would run what Codex wrote
        shown = ", ".join(os.path.relpath(h, wt) for h in mine)
        print(
            "astra: the repository's own commit hooks were not run "
            f"({shown}); read them, then run astra.py hooks --commit {sha} "
            "before you push"
        )
    subject = git_out(wt, "log", "-1", "--format=%s", pin=side)
    return 0, f"astra built: {sha} {subject}"


def codex_configs(home: str) -> dict:
    """What the next codex run reads from Codex's home, which Codex can write:
    each top-level *.toml (notify, mcp_servers, a provider's base_url) and
    CODEX_STEER, folders walked. Path: bytes in base64, 'link:<target>',
    'dir' or 'other'."""
    seen: dict = {}

    def note(rel: str) -> None:
        path = os.path.join(home, rel)
        if os.path.islink(path):
            seen[rel] = "link:" + os.readlink(path)
        elif os.path.isfile(path):
            with open(path, "rb") as f:
                seen[rel] = base64.b64encode(f.read()).decode()
        elif os.path.isdir(path):
            seen[rel] = "dir"
            for name in sorted(os.listdir(path)):
                note(f"{rel}/{name}")
        elif os.path.lexists(path):
            seen[rel] = "other"

    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(home)):
            if name.endswith(".toml") or name in CODEX_STEER:
                note(name)
    return seen


def configs_changed(before: dict, home: str, who: str) -> str | None:
    """Put Codex's config back as it was before the run; the refusal line
    when some of it changed. What is there now is copied first to a folder
    under ~/.claude/state that the line names: after a killed run it may be
    a change you made since."""
    after = codex_configs(home)
    changed = sorted(n for n in {*before, *after} if before.get(n) != after.get(n))
    if not changed:
        return None
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    keep = os.path.join(claude_home(), "state", f"astra-codex-config-{stamp}")
    for name in changed:
        now = after.get(name)
        if now and now not in ("dir", "other") and not now.startswith("link:"):
            with contextlib.suppress(OSError):
                os.makedirs(os.path.dirname(os.path.join(keep, name)), exist_ok=True)
                with open(os.path.join(keep, name), "wb") as f:
                    f.write(base64.b64decode(now))
    # The top-most changed paths go first (a folder takes what is in it),
    # then the old ones come back, parents before what is in them.
    for name in changed:
        if any(name.startswith(c + "/") for c in changed):
            continue
        path = os.path.join(home, name)
        with contextlib.suppress(OSError):
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            elif os.path.lexists(path):
                os.unlink(path)
    for name in changed:
        path, old = os.path.join(home, name), before.get(name)
        with contextlib.suppress(OSError):
            if old == "dir":
                os.makedirs(path, exist_ok=True)
            elif old and old.startswith("link:"):
                os.symlink(old[5:], path)
            elif old and old != "other":
                with open(path, "wb") as f:
                    f.write(base64.b64decode(old))
    kitlog(f"{who} changed Codex's config", RULE_CODEX)
    shown = ", ".join(changed[:8]) + (", ..." if len(changed) > 8 else "")
    saved = f"; what was there is kept in {keep}" if os.path.isdir(keep) else ""
    return (
        f"astra: refused: {who} changed Codex's config ({shown}); put back as it "
        f"was{saved}; nothing committed [{RULE_CODEX}]"
    )


def replay_hooks(wt: str, rev: str) -> tuple[int, str]:
    """Run the repository's commit hooks on a commit the runner made, as a
    commit of it would: in a throwaway worktree at its parent, with its
    changes staged and its message. Only after the session read the hooks."""
    sha = git_out(wt, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")
    parent = git_out(wt, "rev-parse", "--verify", "-q", f"{sha}^") if sha else ""
    if not parent:
        return 2, f"astra: {rev} is not a commit with a parent"
    msg = git_out(wt, "log", "-1", "--format=%B", sha) + "\n"
    with tempfile.TemporaryDirectory(prefix="astra-hooks-") as tmp:
        side = os.path.join(tmp, "wt")
        if (p := git(wt, "worktree", "add", "-q", "--detach", side, parent)).returncode:
            return failed("worktree add", p)
        try:
            p = git(side, "read-tree", "-m", "-u", parent, sha)
            if p.returncode == 0:  # the commit of it is thrown away with the tree
                p = git(side, "commit", "-q", "-F", "-", input=msg)
        finally:
            git(wt, "worktree", "remove", "--force", side)
    if p.returncode:
        why = ((p.stderr or p.stdout).strip().splitlines() or ["no reason"])[0]
        return 1, f"astra: the repository's hooks refused {sha[:12]}: {why[:200]}"
    return 0, f"astra: the repository's hooks passed on {sha[:12]}"


def repo_id(cwd: str) -> str:
    """The repository a run belongs to: its common git dir, which every
    worktree and every branch name of the repository shares."""
    common = git_out(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(common) if common else ""


def built_by(cwd: str, base: str, rows: list[dict]) -> str:
    """The Built by line of a pull request: the branch's commits in
    base..HEAD against the runs that committed, by SHA (any run) or by the
    patch id a rebase or cherry-pick keeps (a run in this repository; a row
    from before rows named it: on this branch). A run on this branch wins a
    tie. A commit the session made of a held patch is Astra's when every
    file it changes holds the blob Codex wrote in this repository."""
    branch, repo = git_out(cwd, "branch", "--show-current"), repo_id(cwd)

    def here(r: dict) -> bool:
        return r["repo"] == repo if r.get("repo") else r.get("branch") == branch

    ran = [r for r in rows if r.get("exit") == 0 and r.get("role") != "planner"]
    rows = [r for r in ran if r.get("head_after") != r.get("head_before")]
    commits = git_out(cwd, "log", "--no-merges", "--format=%H", f"{base}..HEAD").split()
    log = git(cwd, "log", "-p", "--no-merges", *PATCH_FLAGS, f"{base}..HEAD").stdout
    ids = {}
    for line in git(cwd, "patch-id", "--stable", input=log).stdout.splitlines():
        pid, _, sha = line.partition(" ")
        ids[sha] = pid
    blobs = {
        (p, b): r
        for r in ran
        if isinstance(r.get("held"), dict) and here(r)
        for p, b in r["held"].items()
    }
    found, opus = [], False
    for c in commits:
        hits = [r for r in rows if r.get("head_after") == c] or [
            r
            for r in rows
            if here(r) and r.get("patch_id") and r.get("patch_id") == ids.get(c)
        ]
        if hits:
            found.append(next((r for r in hits if r.get("branch") == branch), hits[0]))
            continue
        tree = ("diff-tree", "-r", "-z", "--no-commit-id", "--no-renames")
        raw = git(cwd, *tree, "--no-abbrev", c).stdout.split("\0")
        pairs = [
            (p, m.split()[3]) for m, p in zip(raw[0::2], raw[1::2], strict=False) if m
        ]
        mine = [blobs.get(pair) for pair in pairs]
        if pairs and all(mine):
            found += mine
        else:
            opus = True
    labels = dict.fromkeys(
        f"{r.get('model')} through Codex ({r.get('effort')} effort)" for r in found
    )
    if not labels:
        return "Built by: Claude Opus"
    return f"Built by: {', '.join(labels)}{' and Claude Opus' if opus else ''}"
