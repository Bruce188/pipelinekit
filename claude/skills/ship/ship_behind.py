"""The up-to-date gate: is the branch behind the base its pull request targets?

ship.py never brings a branch up to date itself: no rebase, no merge, no push.
It names the base, how many commits the branch lacks and the next command: a
rebase for a branch that is not shared, a merge for a shared one, with the
reason it is shared, and never a force push. A branch is shared once it is on
the remote, has an open pull request, or has a judge result on one of its
commits; an upstream on the base does not count. Names reach a printed
command only when they are plain (show_branch): a branch name may hold "$(",
";" or a backtick, which a pasted command would run.
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import argparse
import json
import re

from ship_base import *
from ship_judged import (
    COMMIT,
    MAX_STATE,
    PLAIN_BRANCH,
    clean,
    linked,
    read_plain,
    show_branch,
)

SHALLOW_REPAIR = "this clone is shallow. Run git fetch --unshallow"
NAME = "up-to-date"
# What git refuses in a branch name (git check-ref-format), and a leading "-".
BAD_NAME = re.compile(
    r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|//|^[-/.]|[/.]$|/\.|\.lock$|\.lock/"
)
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
NOT_PLAIN = (
    "(a name here holds characters ship.py does not print in a command: "
    "letters, digits and . _ / + @ - only, at most 80)"
)


def another(cmd):
    return f"another base: ship.py {cmd} --base BRANCH"


def plain(*names):
    return all(PLAIN_BRANCH.fullmatch(name or "") for name in names)


def is_branch_name(text):
    return bool(text) and text != "@" and not BAD_NAME.search(text)


def shown(text):
    """A name as it may be printed: control characters replaced, at most 80."""
    return repr(CONTROL.sub("?", text)[:80])


def branch_name(text):
    """The argparse type of --base: a branch name git would accept."""
    if not is_branch_name(text):
        raise argparse.ArgumentTypeError(
            f"{shown(text)} is not a branch name; name the branch the pull request "
            "targets, for example --base main"
        )
    return text


def why(err, rc):
    """A git error on one line of characters that show."""
    return clean(git_said(err, rc))


def target_name(repo, base):
    """`remote/base` as it may be printed in a command, else "the base"."""
    return f"{repo.remote}/{base}" if plain(repo.remote, base) else "the base"


def default_base(repo):
    """(the default branch, why it could not be told)."""
    try:
        info = repo.info() or {}
        failed = f"{gh_name('repo view')} names no default branch"
        ref = info.get("defaultBranchRef") if isinstance(info, dict) else None
        base = ref.get("name") if isinstance(ref, dict) else ""
    except ToolError as exc:
        base, failed = "", clean(exc)
    if not isinstance(base, str) or not is_branch_name(base):
        base = repo.default_branch()
    return base, ("" if base else failed)


def pick_base(repo, pr, asked, cmd="status"):
    """(base, hints, error): the pull request's base first, then --base, then
    the base `gh pr create` would take, then the default branch."""
    if pr:
        base = pr.get("baseRefName") or ""
        if not isinstance(base, str) or not is_branch_name(base):
            return (
                "",
                [],
                (
                    f"the pull request's base {shown(str(base))} is not a branch name: "
                    "look at it on GitHub"
                ),
            )
        if asked and asked != base:
            hint = (
                f"the pull request targets {show_branch(base)}; "
                f"--base {show_branch(asked)} is not used"
            )
            return base, [hint], ""
        return base, [], ""
    if asked:
        hint = f"no pull request yet: compared with {show_branch(asked)}, from --base"
        return asked, [hint], ""
    key = f"branch.{repo.branch}.gh-merge-base"
    say = f"branch.{show_branch(repo.branch)}.gh-merge-base"
    rc, out, err = repo.try_git("config", "--get", key)
    if rc not in (0, 1):
        return "", [], f"could not read {say}: {why(err, rc)}"
    hints = []
    if rc == 0 and is_branch_name(out):
        hint = (
            f"no pull request yet: compared with {show_branch(out)}, from {say}; "
            f"{another(cmd)}"
        )
        return out, [hint], ""
    if rc == 0:
        hints.append(f"{say} holds {shown(out)}, not a branch name: ignored")
    base, failed = default_base(repo)
    if not base:
        return (
            "",
            hints,
            f"could not tell the base branch ({failed}): "
            f"name it with ship.py {cmd} --base BRANCH",
        )
    hints.append(
        f"no pull request yet: compared with {show_branch(base)}, the default "
        f"branch; {another(cmd)}"
    )
    return base, hints, ""


def judged_at(repo):
    """The first commit of the branch its build loop record names, short, or ''.

    The judge results cite that commit, so a rebase would void them."""
    name = slug(repo.branch)
    if linked(repo.root, name):
        return ""
    path = repo.root / "docs" / "loops" / name / "build" / "state.json"
    data = read_plain(path, MAX_STATE)
    if not data:
        return ""
    try:
        st = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return ""
    if not isinstance(st, dict) or st.get("kind") != "build":
        return ""
    if st.get("branch") != repo.branch:
        return ""
    rounds = st.get("rounds") if isinstance(st.get("rounds"), list) else []
    pending = st.get("pending") if isinstance(st.get("pending"), dict) else {}
    cited = [st.get("commit"), pending.get("commit")]
    cited += [rnd.get("commit") for rnd in rounds if isinstance(rnd, dict)]
    shas = [c for c in cited if isinstance(c, str) and COMMIT.fullmatch(c)]
    return next(
        (
            sha[:7]
            for sha in dict.fromkeys(shas)
            if repo.try_git("merge-base", "--is-ancestor", sha, "HEAD")[0] == 0
        ),
        "",
    )


def open_pr(number):
    return f"open pull request #{number}"


def on_remote(repo, branch, base):
    """(why the branch is on a remote, '' when it is not; error), from what this
    clone knows: a remote branch of the same name on any remote, an upstream of
    the same name, or an upstream of another name, not the base, on a real
    remote (not ".") whose ref holds a commit of the branch not in the base
    (`git push -u origin feat:other`). A stacked branch that only tracks its
    parent does not count once the parent is in the base."""
    rc, out, err = repo.try_git(
        "for-each-ref", "--count=1", "--format=%(refname)", f"refs/remotes/*/{branch}"
    )
    if rc:
        return "", why(err, rc)
    if out:
        remote = out.removeprefix("refs/remotes/").removesuffix(f"/{branch}")
        return f"pushed to {show_branch(remote)}", ""
    rc, out, err = repo.try_git("config", "--get", f"branch.{branch}.merge")
    if rc not in (0, 1):
        return "", why(err, rc)
    upstream = out.removeprefix("refs/heads/") if rc == 0 else ""
    if upstream == branch:
        return f"pushed to {show_branch(repo.remote)}", ""
    if not upstream or upstream == base:
        return "", ""
    rc, remote, err = repo.try_git("config", "--get", f"branch.{branch}.remote")
    if rc not in (0, 1):
        return "", why(err, rc)
    if rc or remote in ("", "."):
        return "", ""
    ref = f"refs/remotes/{remote}/{upstream}"
    rc, _, err = repo.try_git("rev-parse", "--verify", "-q", ref)
    if rc not in (0, 1):
        return "", why(err, rc)
    if rc:
        return "", ""
    rc, fork, err = repo.try_git("merge-base", ref, "HEAD")
    if rc not in (0, 1):
        return "", why(err, rc)
    if rc:
        return "", ""
    base_ref = f"refs/remotes/{repo.remote}/{base}"
    rc, n, err = repo.try_git("rev-list", "--count", fork, f"^{base_ref}")
    if rc or not n.isdigit():
        return "", why(err, rc)
    if int(n):
        return f"pushed to {show_branch(remote)} as {show_branch(upstream)}", ""
    return "", ""


def shared(repo, pr, base=""):
    """(why the branch is shared, '' when it is not; error).

    A branch is shared once it is on a remote, has an open pull request, or
    has a judge result on one of its commits. An upstream on the base does not
    count: `git switch -c feat origin/main` sets origin/main as the upstream.
    On a remote: what on_remote() finds, or a branch of the same name only on
    the remote."""
    if pr and (pr.get("state") or "OPEN") == "OPEN":
        return open_pr(pr.get("number")), ""
    reason, error = on_remote(repo, repo.branch, base)
    if reason or error:
        return reason, error
    sha = judged_at(repo)
    if sha:
        return f"judged at {sha}", ""
    ref = f"refs/heads/{repo.branch}"
    rc, out, err = repo.try_git("ls-remote", "--heads", repo.remote, ref)
    if rc:
        return "", f"git ls-remote {show_branch(repo.remote)}: {why(err, rc)}"
    found = any(row.split("\t", 1)[-1] == ref for row in out.splitlines())
    return (f"pushed to {show_branch(repo.remote)}" if found else ""), ""


def next_step(repo, base, reason):
    """The command that brings the branch up to date; never a force push.
    When a name in it is not plain, the step in words: no command.

    `reason`: why the branch is shared, or '' when it is not."""
    target = target_name(repo, base)
    if reason:
        if not plain(repo.remote, base):
            return (
                f"the branch is shared ({reason}): merge the base into it (no "
                f"rebase, no force push), run the tests again, then push {NOT_PLAIN}"
            )
        return (
            f"the branch is shared ({reason}): git merge {target} (no rebase, "
            "no force push), run the tests again, then push"
        )
    if not plain(repo.remote, base, repo.branch):
        return (
            "the branch is not shared: rebase onto the base, run the tests again, "
            f"then push {NOT_PLAIN}"
        )
    return (
        f"the branch is not shared: git rebase {target}, run the tests again, "
        f"then git push -u {repo.remote} {repo.branch}"
    )


def conflict_detail(repo, base, reason):
    """A conflict GitHub reports: merge, with why the branch is shared."""
    target = target_name(repo, base)
    because = f"the branch is shared ({reason}): " if reason else ""
    merge, words = f"git merge {target}", ""
    if not plain(repo.remote, base):
        merge, words = "merge the base into the branch", f" {NOT_PLAIN}"
    return (
        f"conflicts with {target}: {because}{merge}, resolve the conflicts and "
        f"say so in the pull request, run the tests again, then push{words}"
    )


def github_behind(repo, base, reason):
    target = target_name(repo, base)
    return f"behind {target}, GitHub says: {next_step(repo, base, reason)}"


# After a git error that may pass: the step that shows whether it did.
RETRY = "; check the remote, then run ship.py status again"


def check_base(repo, pr, asked="", cmd="status"):
    """(the up-to-date gate, True when it failed because the branch is behind
    or in conflict; False when it passed or the base could not be checked)."""
    base, hints, error = pick_base(repo, pr, asked, cmd)
    if error:
        return gate(NAME, "fail", error, hints=hints), False
    if base == repo.branch:
        itself = f"{show_branch(base)} is the base branch itself"
        return gate(NAME, "skip", itself), False
    target = target_name(repo, base)
    ref = f"refs/remotes/{repo.remote}/{base}"

    def failed(detail, behind=False):
        return gate(NAME, "fail", detail, hints=hints), behind

    rc, _, err = repo.try_git("fetch", "-q", repo.remote, f"+refs/heads/{base}:{ref}")
    if rc:
        return failed(
            f"could not fetch {show_branch(base)} from {show_branch(repo.remote)}: "
            f"{why(err, rc)}; check the "
            "base and the remote, then run ship.py status again"
        )
    if repo.try_git("rev-parse", "--is-shallow-repository")[:2] == (0, "true"):
        return failed(SHALLOW_REPAIR)
    reason, error = shared(repo, pr, base)
    if error:
        name = show_branch(repo.branch)
        return failed(f"could not tell whether {name} is shared: {error}{RETRY}")
    state = (pr or {}).get("mergeStateStatus") or ""
    if pr and (pr.get("mergeable") == "CONFLICTING" or state == "DIRTY"):
        return failed(conflict_detail(repo, base, reason), True)
    rc, _, err = repo.try_git("merge-base", "--is-ancestor", ref, "HEAD")
    if rc == 1:
        rc, n, err = repo.try_git("rev-list", "--count", f"HEAD..{ref}")
        if rc or not n.isdigit():
            detail = f"behind {target}, could not count the commits: {why(err, rc)}"
            return failed(detail + RETRY, True)
        behind = count(int(n), "commit")
        step = next_step(repo, base, reason)
        return failed(f"{behind} behind {target}: {step}", True)
    if rc:
        return failed(f"could not compare with {target}: {why(err, rc)}{RETRY}")
    if state == "BEHIND":
        return failed(github_behind(repo, base, reason), True)
    return gate(NAME, "pass", f"contains the tip of {target}", hints=hints), False


def base_gate(repo, pr, asked=""):
    return check_base(repo, pr, asked)[0]


def behind_refusal(repo, asked=""):
    """Why a pass cannot be recorded, or ''. Behind or in conflict: the test
    runs again after the update. The base could not be checked: the test still
    counts, and record runs again once the base can be checked."""
    found, behind = check_base(repo, repo.pr(), asked, "record")
    if found["state"] != "fail":
        return ""
    hints = "".join(f"; {hint}" for hint in found["hints"])
    if behind:
        return f"{found['detail']}; after that, run the acceptance test again{hints}"
    return (
        f"the base could not be checked: {found['detail']}; once it can, "
        f"run record again (the test still counts){hints}"
    )
