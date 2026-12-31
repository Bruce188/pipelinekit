"""Check the worktrees and merge each pull request's base into its head."""

from __future__ import annotations

import os
import shlex
import shutil
import tempfile
from contextlib import suppress

from ship_base import short
from ship_behind import plain
from ship_stack_read import Stop, commits, git, holds, name, pr_by_number, sha, why

ZERO = "0" * 40


class Failed(Exception):
    """A step failed; the caller adds the branch, what is left and the rerun."""

    def __init__(self, text, by_hand=False, aborted=False):
        super().__init__(text)
        self.text = text
        self.by_hand = by_hand
        self.aborted = aborted


# ---------------------------------------------------------------- worktrees


def worktree_argument(path):
    """Keep control characters off the terminal and preserve the path in Bash."""
    if path.isprintable():
        return shlex.quote(path)
    escaped = "".join(
        chr(b) if 32 <= b < 127 and chr(b) not in "'\\" else f"\\{b:03o}"
        for b in os.fsencode(path)
    )
    return f"$'{escaped}'"


def checked_out(cwd, branches):
    """Map stack branches to worktrees, refusing missing folders."""
    rc, out, err = git("worktree", "list", "--porcelain", "-z", cwd=cwd, paths=True)
    if rc:
        raise Stop(f"git worktree list failed: {why(err, rc)}", 2)
    trees = {}
    for record in out.split("\0\0"):
        tree, *fields = record.split("\0")
        if not tree.startswith("worktree "):
            continue
        path = tree.removeprefix("worktree ")
        for field in fields:
            if not field.startswith("branch refs/heads/"):
                continue
            branch = field.removeprefix("branch refs/heads/")
            if branch not in branches:
                continue
            if not os.path.isdir(path):
                quoted = worktree_argument(path)
                folder = path if path.isprintable() else quoted
                command = f"git worktree remove {quoted}"
                if any(f.partition(" ")[0] == "locked" for f in fields):
                    command = f"git worktree unlock {quoted} && {command}"
                raise Stop(
                    f"{name(branch)} is checked out in missing folder {folder}. "
                    "If temporarily unavailable, restore the folder "
                    "or remount the drive. "
                    f"If deleted for good, run {command}. "
                    "Then run the update again."
                )
            trees[branch] = path
    return trees


def dirty(path):
    rc, out, _ = git("status", "--porcelain", "--untracked-files=no", cwd=path)
    return rc != 0 or bool(out)


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def busy(repo, branch):
    """A rebase or bisect of `branch` going on in some worktree, else ''."""
    rc, common, err = git(
        "rev-parse", "--path-format=absolute", "--git-common-dir", cwd=repo.cwd
    )
    if rc:
        raise Stop(f"git rev-parse --git-common-dir failed: {why(err, rc)}")
    gitdirs = [common]
    extra = os.path.join(common, "worktrees")
    if os.path.isdir(extra):
        gitdirs += [os.path.join(extra, x) for x in sorted(os.listdir(extra))]
    for gd in gitdirs:
        where = os.path.dirname(read_text(os.path.join(gd, "gitdir"))) or (
            os.path.dirname(common)
        )
        for sub in ("rebase-merge", "rebase-apply"):
            if read_text(os.path.join(gd, sub, "head-name")) == f"refs/heads/{branch}":
                return f"a rebase of {name(branch)} is going on in {where}"
        if read_text(os.path.join(gd, "BISECT_START")) == branch:
            return f"a bisect started on {name(branch)} is going on in {where}"
    return ""


def merging(path):
    """A merge, cherry-pick or revert waiting to be finished in `path`, else ''."""
    for ref in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if sha(ref, path):
            return ref.split("_")[0].lower().replace("cherry", "cherry-pick")
    return ""


# ---------------------------------------------------------------- checks


def held(repo, base_tip, head):
    """`base_tip` holds the local or the remote-tracking tip of `head`."""
    return any(holds(repo.cwd, base_tip, t) for t in repo.tips(head) if t)


def wrong_direction(repo, pr):
    n, head, base = pr["number"], name(pr["head"]), name(pr["base"])
    text = (
        f"wrong direction: {base} already holds {head}, the head of pull request #{n} "
        f"({head} into {base}). "
    )
    remote = f"{name(repo.remote)}/{base}"
    if held(repo, repo.tips(pr["base"])[1], pr["head"]):
        return text + (
            f"{remote} holds it too, so GitHub closes #{n} as merged: handle it there"
        )
    if plain(repo.remote, pr["base"]):
        how = f" (git branch -f {base} {remote}, or git reset --keep {remote} on it)"
    else:
        how = ""
    return text + (
        f"Pushing {base} would make GitHub close #{n} as merged. A stack is updated "
        f"by merging each base into the branch built on it: reset {base} to "
        f"{remote}{how} when it holds no other work, then run this again"
    )


def own_commits(repo, head, base_tip):
    """Commits on the local `head` not on its remote branch nor in its base."""
    local, tracking = repo.tips(head)
    if not local:
        return 0
    args = ["rev-list", "--count", "--no-merges", local, f"^{base_tip}"]
    if tracking:
        args.append(f"^{tracking}")
    rc, out, err = git(*args, cwd=repo.cwd)
    if rc or not out.isdigit():
        raise Stop(
            f"git could not count the commits of {name(head)}: {why(err, rc)}; "
            "nothing was changed"
        )
    return int(out)


def preflight(repo, pairs, trees):
    """Everything that can be refused before a branch moves."""
    bottom = repo.bottom
    local, tracking = repo.tips(bottom)
    if not tracking:
        raise Stop(
            f"{name(bottom)}, the bottom of the stack, is not on {name(repo.remote)}; "
            "nothing was changed"
        )
    if local and local != tracking:
        rc, out, _ = git("rev-list", "--count", local, f"^{tracking}", cwd=repo.cwd)
        if rc == 0 and out.isdigit() and int(out):
            print(
                f"Note: {name(bottom)} has {commits(int(out))} not on "
                f"{name(repo.remote)}/{name(bottom)}; they are left out, the stack "
                f"is merged with {name(repo.remote)}/{name(bottom)}"
            )
    for pr in pairs:
        head = pr["head"]
        local, tracking = repo.tips(head)
        if not local and not tracking:
            raise Stop(
                f"{name(head)} is neither a local branch nor on "
                f"{name(repo.remote)}; nothing was changed"
            )
        if local and tracking and not holds(repo.cwd, local, tracking):
            state = "behind" if holds(repo.cwd, tracking, local) else "diverged from"
            raise Stop(
                f"{name(head)} is {state} {name(repo.remote)}/{name(head)}: bring it "
                "up to date with its remote branch first (no force push), then run "
                "this again; nothing was changed"
            )
        doing = busy(repo, head)
        if doing:
            raise Stop(f"{doing}: finish or abort it first; nothing was changed")
        path = trees.get(head)
        if path and (dirty(path) or merging(path)):
            raise Stop(
                f"{name(head)} is checked out in {path} with uncommitted changes "
                "or an unfinished merge: commit or stash them there, then run this "
                "again; nothing was changed"
            )
        if held(repo, repo.tip(pr["base"]), head):
            raise Stop(wrong_direction(repo, pr) + "; nothing was changed")
    for pr in pairs:
        repo.own[pr["head"]] = own_commits(repo, pr["head"], repo.tip(pr["base"]))


# ---------------------------------------------------------------- one merge


def merge_in(path, message, commit, *, temporary=False):
    """Merge `commit` into the branch or detached HEAD of `path`; the new commit."""
    rc, out, err = git("merge", "--no-ff", "--no-edit", "-m", message, commit, cwd=path)
    if rc == 0:
        return sha("HEAD", path)
    _, files, _ = git("diff", "--name-only", "--diff-filter=U", cwd=path)
    if files.strip():
        listed = [name(f) for f in files.splitlines()]
        more = f" and {len(listed) - 10} more" if len(listed) > 10 else ""
        reason = f"conflicts in {', '.join(listed[:10])}{more}"
    else:
        reason = f"git merge failed: {why(err or out, rc)}"
    if temporary:
        raise Failed(reason, by_hand=bool(files.strip()))
    try:
        abort_rc, _, abort_err = git("merge", "--abort", cwd=path)
        pending = sha("MERGE_HEAD", path)
    except (Stop, OSError) as error:
        raise Failed(
            f"{reason}; could not verify the merge state in {path}: {error}"
        ) from None
    if pending:
        raise Failed(f"{reason}; a merge is still in progress in {path}")
    if abort_rc:
        raise Failed(
            f"{reason}; git merge --abort failed in {path}: {why(abort_err, abort_rc)}"
        )
    raise Failed(reason, by_hand=True, aborted=True)


def check_worktree(path, head, head_tip):
    """The worktree still has `head` checked out at `head_tip`, clean."""
    rc, ref, _ = git("symbolic-ref", "--quiet", "HEAD", cwd=path)
    if rc or ref != f"refs/heads/{head}":
        raise Failed(f"{path} no longer has {name(head)} checked out")
    if sha("HEAD", path) != head_tip:
        raise Failed(f"{name(head)} moved in {path} during the run")
    if dirty(path) or merging(path):
        raise Failed(f"{path} has uncommitted changes or an unfinished merge")


def merge_step(repo, pr, trees):
    head, base = pr["head"], pr["base"]
    head_local, head_tracking = repo.tips(head)
    head_tip, base_tip = head_local or head_tracking, repo.tip(base)
    where = repo.ref_name(base)
    message = (
        f"Merge branch '{base}' into {head}"
        if where == base
        else f"Merge remote-tracking branch '{where}' into {head}"
    )
    path = trees.get(head)
    if path:
        check_worktree(path, head, head_tip)
        return merge_in(path, message, base_tip)
    tmp = tempfile.mkdtemp(prefix="ship-stack-")
    try:
        rc, _, err = git(
            "worktree", "add", "--quiet", "--detach", tmp, head_tip, cwd=repo.cwd
        )
        if rc:
            raise Failed(f"a temporary worktree could not be made: {why(err, rc)}")
        new = merge_in(tmp, message, base_tip, temporary=True)
        doing = busy(repo, head) or (
            f"{name(head)} was checked out in a worktree during the run"
            if head in checked_out(repo.cwd, {head})
            else ""
        )
        if doing:
            raise Failed(f"{doing}; the branch was left as it was")
        rc, _, err = git(
            "update-ref",
            "-m",
            f"ship_stack: merge {base}",
            f"refs/heads/{head}",
            new,
            head_local or ZERO,
            cwd=repo.cwd,
        )
        if rc:
            reason = f"git could not update {name(head)}"
            try:
                current = sha(f"refs/heads/{head}", repo.cwd)
            except (Stop, OSError):
                raise Failed(f"{reason}: {why(err, rc)}") from None
            if current == new:
                reason = f"git reported a failure although {name(head)} is at the merge"
            elif current == head_local:
                reason += ", it was left as it was"
            elif current:
                reason = "the branch moved during the merge and was left as it was"
            raise Failed(f"{reason}: {why(err, rc)}")
        return new
    finally:
        cleanup(repo.cwd, tmp)


def cleanup(cwd, tmp):
    """Retry after discarding our detached tree, preserving the merge result."""

    def remove():
        try:
            rc, _, err = git("worktree", "remove", tmp, cwd=cwd)
            return why(err, rc) if rc else ""
        except OSError as error:
            return why(str(error), 1)

    reason = remove()
    with suppress(OSError):
        shutil.rmtree(tmp)
    if not reason or not (reason := remove()):
        return

    path = shlex.quote(tmp)
    status = "may still be registered"
    command = f"git worktree remove {path}"
    try:
        rc, out, _ = git("worktree", "list", "--porcelain", "-z", cwd=cwd)
        if not rc:
            for record in out.split("\0\0"):
                tree, *fields = record.split("\0")
                if tree.startswith("worktree ") and os.path.realpath(
                    tree.removeprefix("worktree ")
                ) == os.path.realpath(tmp):
                    status = "is still registered"
                    if any(field.split(" ")[0] == "locked" for field in fields):
                        command = f"git worktree unlock {path} && {command}"
                    break
            else:
                return
    except OSError:
        pass
    if " -f" in reason or "--f" in reason or "prune" in reason:
        reason = "git worktree remove failed"
    advice = f"Remove it with: {command}"
    if os.path.lexists(tmp):
        advice = f"Delete the folder {path} first, then run: {command}"
    print(f"Note: the temporary worktree {path} {status}: {reason}. {advice}")


def step(repo, pr, trees):
    n, head, base = pr["number"], pr["head"], pr["base"]
    again = pr_by_number(n, repo)
    if (again["state"], again["head"], again["base"], again["cross"]) != (
        "OPEN",
        head,
        base,
        False,
    ):
        now = (
            f"{name(again['head'])} into {name(again['base'])}, "
            f"{again['state'].lower()}"
        )
        raise Failed(
            f"pull request #{n} changed on GitHub since the stack was read (now: {now})"
        )
    head_tip, base_tip = repo.tip(head), repo.tip(base)
    if held(repo, base_tip, head):
        raise Failed(wrong_direction(repo, pr))
    if holds(repo.cwd, head_tip, base_tip):
        print(f"{name(head)} (#{n}): up to date with {name(base)}")
        return
    new = merge_step(repo, pr, trees)
    print(
        f"{name(head)} (#{n}): merged {name(repo.ref_name(base))} "
        f"({short(head_tip)} -> {short(new)})"
    )
