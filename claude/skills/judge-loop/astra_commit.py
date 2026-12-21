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
from astra_mask import never_stage, patterns

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
RULE = "astra.never-stage"
RULE_ALLOW = "astra.gitleaks-allow"
RULE_CODEX = "astra.codex-config"
NO_CHANGE = "astra: no change"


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
) -> tuple[list[str], list[str], dict]:
    """After Codex ran: hold back each changed path held() names, but for a
    secret, which commit() refuses (and never copies into a patch). A path
    that held edits before the run stays uncommitted: the commit would take
    them for Codex's; runners are paths the runner wrote itself before the
    run (a generated AGENTS.md), held back like new files. (the paths to
    commit, the lines to print, the files held in a patch with their blobs)."""
    changed = changed_since(wt, pin, before)
    hold = [p for p in changed if held(p) and not secret(p)]
    users = {p: v for p, v in before.items() if p not in runners}
    line, kept = hold_back(wt, pin, hold, users) if hold else ("", {})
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
    """Each *.toml in Codex's home, which Codex writes and the next codex run
    reads (notify, mcp_servers, a provider's base_url): its bytes in base64,
    a link's target, or 'other'."""
    seen = {}
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(home)):
            path = os.path.join(home, name)
            if not name.endswith(".toml"):
                continue
            if os.path.islink(path):
                seen[name] = "link:" + os.readlink(path)
            elif os.path.isfile(path):
                with open(path, "rb") as f:
                    seen[name] = base64.b64encode(f.read()).decode()
            else:
                seen[name] = "other"
    return seen


def configs_changed(before: dict, home: str, who: str) -> str | None:
    """Put Codex's config files back as they were before the run; the
    refusal line when one changed."""
    after = codex_configs(home)
    changed = sorted(n for n in {*before, *after} if before.get(n) != after.get(n))
    for name in changed:
        path, old = os.path.join(home, name), before.get(name)
        with contextlib.suppress(OSError):
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            elif os.path.lexists(path):
                os.unlink(path)
            if old and old.startswith("link:"):
                os.symlink(old[5:], path)
            elif old and old != "other":
                with open(path, "wb") as f:
                    f.write(base64.b64decode(old))
    if not changed:
        return None
    kitlog(f"{who} changed Codex's config", RULE_CODEX)
    return (
        f"astra: refused: {who} changed Codex's config ({', '.join(changed)}); "
        f"put back as it was, nothing committed [{RULE_CODEX}]"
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


def built_by(cwd: str, base: str, rows: list[dict]) -> str:
    """The Built by line of a pull request: the branch's commits in
    base..HEAD against the runs that committed on this branch, by SHA or by
    the patch id a rebase keeps. A commit the session made of a held patch
    is Astra's when every file it changes holds the blob Codex wrote."""
    branch = git_out(cwd, "branch", "--show-current")
    ran = [
        r
        for r in rows
        if r.get("exit") == 0
        and r.get("role") != "planner"
        and r.get("branch") == branch
    ]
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
        if isinstance(r.get("held"), dict)
        for p, b in r["held"].items()
    }
    found, opus = [], False
    for c in commits:
        r = next(
            (
                r
                for r in rows
                if r.get("head_after") == c
                or (r.get("patch_id") and r.get("patch_id") == ids.get(c))
            ),
            None,
        )
        if r:
            found.append(r)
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
