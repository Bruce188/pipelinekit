"""How astra.py commits what Codex built, replays the repository's own commit
hooks on that commit once the session read them, and names the model that
built a branch. Stdlib only.
"""

from __future__ import annotations

import base64
import os
import shutil
import stat
import sys
import tempfile
import time

from astra_git import (
    PATCH_FLAGS,
    SPEC,
    changed_since,
    dirty,
    emit,
    git,
    git_out,
    held,
    hold_back,
    is_behind,
    linked_settings,
    literal,
    read_msg,
    repo_hooks,
    show_paths,
    side_index,
    steering,
    under,
    unlisted,
)
from astra_mask import claude_home, never_stage, patterns

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))  # claude/ in the repo, ~/.claude
RULE = "astra.never-stage"
RULE_ALLOW = "astra.gitleaks-allow"
RULE_CODEX = "astra.codex-config"
RULE_HOLD = "astra.hold-back"
NO_CHANGE = "astra: no change"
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
    failed). Whether it worked is for active_settings() to say."""
    changed = changed_since(wt, pin, before)
    old = {p for p in changed if p in was_ignored and p not in before}
    links = linked_settings(wt, pin)
    hold = [
        p
        for p in changed
        if (held(p) or is_behind(p, links)) and not secret(p) and p not in old
    ]
    users = {p: v for p, v in before.items() if p not in runners}
    line, kept = hold_back(wt, pin, hold, users) if hold else ("", {})
    rest = [p for p in changed if p not in hold]
    mine = [p for p in rest if p in before or p in old]
    lines = [line] if line else []
    if unpatched := pin.get("unpatched"):
        lines.append("astra: left on disk, in no patch: " + show_paths(unpatched))
    if mine:
        lines.append(
            "astra: left uncommitted, they held edits or were git-ignored before "
            "the run: " + show_paths(mine)
        )
    ready, skipped = [], {}
    for p in rest:
        if p in mine:
            continue
        folder = nested_repo(wt, p)
        if folder and not secret(p):
            skipped[p] = skipped[folder + "/"] = None
        else:
            ready.append(p)
    if skipped:
        lines.append(
            "astra: left uncommitted with a nested repository: " + show_paths(skipped)
        )
    return ready, lines, kept


def nested_repo(wt: str, name: str) -> str:
    rel = ""
    for part in name.split("/"):
        rel = os.path.join(rel, part)
        path = os.path.join(wt, rel)
        if os.path.islink(path) or not os.path.isdir(path):
            break
        if os.path.lexists(os.path.join(path, ".git")):
            return rel
    return ""


def active_settings(
    wt: str,
    pin: dict,
    before: dict,
    runners: tuple[str, ...] = (),
    was_ignored: set | dict = frozenset(),
    known: set | list = frozenset(),
) -> dict:
    """The one check that settle() left no file of Codex's that something
    reads as settings: each path that is still on the disk, or in a folder
    that cannot be searched, and why. .githooks/ is active_hooks()'s, .astra/
    the runner's. known: git's warnings from before the run."""
    left, links = {}, linked_settings(wt, pin)
    for path, now in dirty(wt, pin).items():
        if now is None or before.get(path, "") == now or secret(path):
            continue
        if any(under(path.rstrip("/"), d) for d in (".githooks", ".astra")):
            continue
        if path.endswith("/") or (path in before and path not in runners):
            # A nested repository, or your own file.
            active = steering(path) or is_behind(path, links)
        else:
            old = path in was_ignored and path not in before
            active = (held(path) or is_behind(path, links)) and not old
        if active:
            left[path] = pin.get("stuck", {}).get(path, "")
    for folder in unlisted(pin, known):
        path = os.path.join(wt, folder)
        if steering(folder) and os.path.isdir(path) and not os.access(path, os.X_OK):
            left[folder] = "cannot be checked"
    return left


def refuse_secret(changed: list[str]) -> str:
    for p in changed:
        if hit := secret(p):
            why = f"a changed path matches never-stage pattern '{hit}'"
            kitlog(why)
            return f"astra: refused: {why}; nothing committed [{RULE}]"
    return ""


def commit(wt: str, pin: dict, changed: list[str]) -> tuple[int, str]:
    """Commit the paths Codex changed, from an index of its own: what the user
    or session left in the worktree or staged stays as it was."""
    if reason := refuse_secret(changed):
        return 5, reason
    paths = [p for p in changed if not never_stage(p, patterns())]  # notes, caches
    if not paths:
        return 4, NO_CHANGE
    try:
        with side_index(pin) as side:
            code, line = commit_from(wt, side, paths)
    except OSError as e:
        return 4, f"astra: cannot make an index ({e.strerror}); nothing committed"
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
    # A tracked file turned into a folder. Stage just its deletion here.
    folders = [
        p
        for p in paths
        if not os.path.islink(os.path.join(wt, p))
        and os.path.isdir(os.path.join(wt, p))
    ]
    if folders:
        removed = git(
            wt,
            "update-index",
            "--force-remove",
            "-z",
            "--stdin",
            pin=side,
            text=False,
            input=b"".join(os.fsencode(p) + b"\0" for p in folders),
        )
        if removed.returncode:
            return failed("update-index", removed)
    leaves = [p for p in paths if p not in folders]
    if (
        leaves
        and (
            p := git(wt, "add", "-A", *SPEC, pin=side, input=literal(leaves))
        ).returncode
    ):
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
        shown = show_paths(os.path.relpath(h, wt) for h in mine)
        emit(
            "astra: the repository's own commit hooks were not run "
            f"({shown}); read them and the files they load, then run "
            f"astra.py hooks --commit {sha} "
            "before you push"
        )
    subject = git_out(wt, "log", "-1", "--format=%s", pin=side)
    return 0, f"astra built: {sha} {subject}"


def codex_configs(home: str) -> dict:
    """What the next codex run reads from Codex's home, which Codex can write:
    each top-level *.toml (notify, mcp_servers, a provider's base_url) and
    CODEX_STEER, folders walked. Path: bytes in base64, 'link:<target>',
    'dir', 'other' or 'unreadable'; '.' for a home that cannot be listed."""
    seen: dict = {}

    def note(rel: str) -> list[str]:
        path = os.path.join(home, rel)
        mode = os.lstat(path).st_mode
        if stat.S_ISLNK(mode):
            seen[rel] = "link:" + os.readlink(path)
        elif stat.S_ISREG(mode):
            with open(path, "rb") as f:
                seen[rel] = base64.b64encode(f.read()).decode("ascii")
        elif stat.S_ISDIR(mode):
            names = os.listdir(path)
            seen[rel] = "dir"
            return [f"{rel}/{n}" for n in names]
        else:
            seen[rel] = "other"
        return []

    try:
        names = os.listdir(home)
    except FileNotFoundError:
        return {}
    except OSError:
        return {".": "unreadable"}
    todo = [n for n in names if n.endswith(".toml") or n in CODEX_STEER]
    while todo:  # no recursion: Codex chooses how deep the folders go
        rel = todo.pop()
        try:
            todo += note(rel)
        except FileNotFoundError:
            continue
        except OSError:
            seen[rel] = "unreadable"
    return seen


def configs_changed(before: dict, home: str, who: str) -> tuple[str | None, dict]:
    """Put Codex's config back as it was before the run: the refusal line
    when some of it changed, and what could not be put back with the reason.
    What is there now is copied first to a folder under ~/.claude/state that
    the line names: after a killed run it may be a change you made since."""
    after = codex_configs(home)

    def differ(now: dict) -> list[str]:
        return sorted(n for n in {*before, *now} if before.get(n) != now.get(n))

    changed = differ(after)
    if not changed:
        return None, {}
    why: dict = {}

    def step(name: str, do) -> None:
        try:
            do()
        except (OSError, RecursionError) as e:
            why.setdefault(name, getattr(e, "strerror", None) or str(e))

    def blocked(name: str) -> bool:  # what cannot be read is not removed
        return any(name == n or name.startswith(n + "/") or n == "." for n in why)

    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    keep = os.path.join(claude_home(), "state", f"astra-codex-config-{stamp}")

    def copy(name: str, data: str) -> None:
        os.makedirs(os.path.dirname(os.path.join(keep, name)), exist_ok=True)
        with open(os.path.join(keep, name), "wb") as f:
            f.write(base64.b64decode(data))

    def remove(name: str) -> None:
        path = os.path.join(home, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.unlink(path)

    def put(name: str, old: str) -> None:
        path = os.path.join(home, name)
        if old == "dir":
            os.makedirs(path, exist_ok=True)
        elif old.startswith("link:"):
            os.symlink(old[5:], path)
        else:
            with open(path, "wb") as f:
                f.write(base64.b64decode(old))

    for name in changed:
        now = after.get(name)
        if now == "unreadable":
            why[name] = "cannot be read"
        elif now and now not in ("dir", "other") and not now.startswith("link:"):
            step(name, lambda name=name, now=now: copy(name, now))
    # The top-most changed paths go first (a folder takes what is in it),
    # then the old ones come back, parents before what is in them.
    for name in changed:
        inside = any(name.startswith(c + "/") for c in changed)
        holds = any(n.startswith(name + "/") for n in why)
        if not inside and not holds and not blocked(name):
            step(name, lambda name=name: remove(name))
    for name in changed:
        old = before.get(name)
        if old and old not in ("other", "unreadable") and not blocked(name):
            step(name, lambda name=name, old=old: put(name, old))
    kitlog(f"{who} changed Codex's config", RULE_CODEX)
    left = {}
    for name in differ(codex_configs(home)):
        reasons = [w for n, w in why.items() if n == "." or under(name, n)]
        left[name] = reasons[0] if reasons else ""
    saved = f"what was there is kept in {keep}" if os.path.isdir(keep) else ""
    if left:
        result = f"could not be put back and is still active: {reasons_of(left)}"
    else:
        result = "put back as it was"
    return (
        f"astra: refused: {who} changed Codex's config ({show_paths(changed)}); "
        f"{result}{'; ' + saved if saved else ''}; nothing committed [{RULE_CODEX}]"
    ), left


def reasons_of(left: dict, top: str = "") -> str:
    """Paths with why each is left: 'a (Permission denied), b'."""
    return show_paths(
        (os.path.relpath(p, top) if top else p) + (f" ({w})" if w else "")
        for p, w in left.items()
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
