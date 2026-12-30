"""`ship.py combined`: the open stack of pull requests merged on a throwaway
branch from the release branch and checked together, and the gate that holds
a release until that passed on its head.

Everything happens in a temporary worktree that is removed afterwards. The
throwaway branch never leaves this machine.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from ship_base import *
from ship_checks import off_checks
from ship_judged import MAX_TEXT_FILE, base_blob

CHECKS_LINE = re.compile(r"^[*_]*checks[*_]*\s*:[*_]*\s*(.+)$", re.I)
# Nothing but commands in backticks after the colon, so prose is never run.
ONLY_SPANS = re.compile(r"^(?:`[^`]+`[\s,]*)+\.?$")
TAIL = 20
KIT_CHECK = "install into a temporary HOME and probe every hook"
NO_CHECKS = (
    "no checks to run: add a `Checks:` line naming the commands to the "
    "project's CLAUDE.md"
)
# The temp directory of a run names its process: a run that was killed is
# told from one still going by that number.
TMP_DIR = re.compile(r"^ship-combined-(\d+)-")
MERGER = ("-c", "user.name=ship-combined", "-c", "user.email=ship-combined@localhost")


class Refused(Exception):
    """`combined` stops: (exit code, reason)."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


# ---------------------------------------------------------------- the gate


def combined_gate(repo, pr, release, base):
    """A release waits for a passed `ship.py combined` on its current head."""
    if not release["stop"]:
        if release["state"] == "pass":
            return gate("combined", "pass", "not a release")
        return gate("combined", "skip", "the release gate could not tell")
    where = off_checks(repo, base).get("combined test")
    if where:
        return gate("combined", "pass", f"off: {where}")
    head = pr.get("headRefOid") or ""
    for path in sorted((repo.root / "docs" / "uat").glob("combined-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("result") != "pass":
            continue
        prs = data.get("prs")
        if not isinstance(prs, list) or not all(isinstance(p, dict) for p in prs):
            continue
        shas = [data.get("release_sha"), *(p.get("sha") for p in prs)]
        if head and head in shas:
            detail = f"ship.py combined passed on {short(head)} (docs/uat/{path.name})"
            return gate("combined", "pass", detail)
    detail = f"ship.py combined has not passed on {short(head)}: run it first"
    return gate("combined", "fail", detail, stop=True)


# ---------------------------------------------------------------- the stack


def open_prs(repo):
    """Read the whole connection. A partial list could pass a broken stack."""
    query = """
    query($owner: String!, $name: String!, $endCursor: String) {
      repository(owner: $owner, name: $name) {
        pullRequests(states: [OPEN], first: 100, after: $endCursor) {
          totalCount
          pageInfo { hasNextPage endCursor }
          nodes {
            number headRefName baseRefName headRefOid isCrossRepository isDraft
            author { login }
          }
        }
      }
    }"""
    rc, out, err = repo.gh(
        "api", "graphql", "--paginate", "--slurp",
        "-F", "owner={owner}", "-F", "name={repo}", "-f", f"query={query}",
    )  # fmt: skip
    if rc:
        raise Refused(EXIT_TOOL, f"gh api graphql failed: {said(err or out, rc)}")
    try:
        pages = json.loads(out)
        if (
            not pages
            or not isinstance(pages, list)
            or any("errors" in p for p in pages)
        ):
            raise ValueError
        parts = [p["data"]["repository"]["pullRequests"] for p in pages]
        prs = [pr for part in parts for pr in part["nodes"]]
        for pr in prs:
            if not (
                isinstance(pr["number"], int)
                and isinstance(pr["isCrossRepository"], bool)
                and all(
                    isinstance(pr[k], str) and pr[k]
                    for k in ("baseRefName", "headRefName", "headRefOid")
                )
            ):
                raise ValueError
        numbers = {pr["number"] for pr in prs}
        if len(numbers) != len(prs) or any(p["totalCount"] != len(prs) for p in parts):
            raise Refused(EXIT_TOOL, "incomplete list of open pull requests: try again")
    except (KeyError, TypeError, ValueError):
        raise Refused(EXIT_TOOL, "gh api graphql gave an unreadable answer") from None
    return prs


def find_release(repo, prs, asked):
    """The branch the stack stands on: --release, else down from this branch
    through the pull requests it heads, to a release line, the default branch
    or a branch no open pull request heads."""
    if asked:
        return asked
    default = repo.default_branch() or (repo.info().get("defaultBranchRef") or {}).get(
        "name"
    )
    if repo.branch in {default, *MAINLINES}:
        raise Refused(
            EXIT_TOOL,
            f"{repo.branch} heads no stack: name the release branch with "
            "--release BRANCH",
        )
    by_head = {p.get("headRefName"): p for p in prs if not p.get("isCrossRepository")}
    if repo.branch not in by_head and not RELEASE_LINE.match(repo.branch):
        raise Refused(
            EXIT_TOOL,
            f"{repo.branch} heads no open pull request: name the release branch "
            "with --release BRANCH",
        )
    branch, seen = repo.branch, set()
    while branch in by_head and branch not in seen:
        if branch == default or RELEASE_LINE.match(branch):
            break
        seen.add(branch)
        branch = by_head[branch].get("baseRefName") or branch
    return branch


def author(pr):
    return (pr.get("author") or {}).get("login") or "someone else"


def stack(prs, release):
    """Every open pull request above the release, by depth then by number."""
    by_base = {}
    for pr in prs:
        by_base.setdefault(pr["baseRefName"], []).append(pr)
    order, level = [], {release}
    while level:
        current = [pr for base in level for pr in by_base.pop(base, ())]
        order.extend(sorted(current, key=lambda p: p["number"]))
        # A fork's head is distinct from a same-named branch in this repository.
        level = {p["headRefName"] for p in current if not p["isCrossRepository"]}
    return order


# ---------------------------------------------------------------- the checks


def check_commands(files):
    """The commands of the `Checks:` lines in [(file, text)]: each code span.

    A `Checks:` line with anything else after the colon is refused by its place:
    a sentence that mentions a command must not run it.
    """
    found = []
    for rel, text in files:
        for number, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
            line = LINE_LEAD.sub("", raw.strip(), count=1)
            m = CHECKS_LINE.match(line)
            if not m:
                continue
            rest = m.group(1).removesuffix("-->").strip()
            if not ONLY_SPANS.match(rest):
                raise Refused(
                    EXIT_FAIL,
                    f"{rel}:{number} is a `Checks:` line with more than commands "
                    "in backticks: put each command in backticks and nothing else",
                )
            found += [c.strip() for c in re.findall(r"`([^`]+)`", rest)]
    return [c for c in found if c]


def detect(work):
    """The usual test commands of a project that has no `Checks:` line."""
    found = []
    try:
        scripts = json.loads((work / "package.json").read_text()).get("scripts")
        if isinstance(scripts, dict) and scripts.get("test"):
            found.append("npm test")
    except (OSError, ValueError, AttributeError):
        pass
    if (
        any((work / n).is_file() for n in ("pyproject.toml", "pytest.ini"))
        or (work / "tests").is_dir()
    ):
        found.append("python3 -m pytest -q")
    try:
        if re.search(r"^test\s*:", (work / "Makefile").read_text(), re.M):
            found.append("make test")
    except OSError:
        pass
    return found


def release_checks(repo, ref):
    files = []
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        data = base_blob(repo, f"{ref}:{rel}")
        if data is not None and len(data) <= MAX_TEXT_FILE:
            files.append((rel, data.decode("utf-8", "replace")))
    return check_commands(files)


def call(cmd, cwd, timeout, env=None):
    """(exit code, output) of a command, never raising."""
    try:
        done = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return 127, f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]} gave no answer within {timeout:g} s"
    return done.returncode, done.stdout


def kit_home(tmp):
    """A fresh temporary HOME and the environment that points everything into it."""
    home = Path(tempfile.mkdtemp(prefix="home-", dir=tmp))
    env = dict(os.environ)
    env.pop("PIPELINEKIT_LOG", None)
    env.update(
        HOME=str(home),
        CLAUDE_HOME=str(home / ".claude"),
        GIT_CONFIG_GLOBAL=str(home / ".gitconfig"),
        XDG_CONFIG_HOME=str(home / ".config"),
        GIT_CONFIG_NOSYSTEM="1",
        PIPELINEKIT_GIT_HOOKS="1",
        PIPELINEKIT_STATE_DIR=str(home / "state"),
        USER_NAME="ship-combined",
        USER_EMAIL="ship-combined@localhost",
    )
    return home, env


def run_checks(work, commands, kit, tmp, timeout):
    """(the check that failed, its last output lines), or None when all passed."""
    home, env = kit_home(tmp) if kit else (None, None)
    try:
        for command in commands:
            rc, out = call(shlex.split(command), work, timeout, env)
            if rc:
                return command, out
        if kit:
            for label, cmd in (
                ("install.sh", ["bash", "scripts/install.sh", "--no-serena"]),
                (
                    "check.py",
                    [sys.executable, str(home / ".claude/skills/kit/check.py"),
                     "--no-remote"],
                ),
            ):  # fmt: skip
                rc, out = call(cmd, work, timeout, env)
                if rc:
                    return f"{KIT_CHECK} ({label})", out
    finally:
        if home is not None:
            shutil.rmtree(home, ignore_errors=True)
    return None


def is_kit(work):
    return (work / "scripts/install.sh").is_file() and (
        work / "claude/skills/kit/check.py"
    ).is_file()


# ---------------------------------------------------------------- merging


def clean(work):
    """Drop what the checks wrote (build output, caches): a pull request that
    adds one of those paths would not merge, and a later check would see it."""
    rc, out = call(["git", "clean", "-q", "-ffdx"], work, 120)
    if rc:
        raise Refused(EXIT_TOOL, f"git clean failed: {git_said(out, rc)}")


def merge_one(work, remote, pr):
    """Merge one pull request into the worktree; Refused when it cannot."""
    n, head = pr.get("number"), pr.get("headRefName")
    clean(work)
    rc, out = call(["git", "fetch", "-q", remote, f"refs/pull/{n}/head"], work, 120)
    if rc:
        raise Refused(EXIT_TOOL, f"could not fetch #{n}: {git_said(out, rc)}")
    rc, sha = call(["git", "rev-parse", "FETCH_HEAD"], work, 30)
    if rc or sha.strip() != pr.get("headRefOid"):
        raise Refused(EXIT_FAIL, f"#{n} moved while combining: run combined again")
    rc, out = call(
        ["git", *MERGER, "merge", "-q", "--no-ff", "--no-edit", sha.strip()], work, 300
    )
    if not rc:
        return
    _, files = call(["git", "diff", "--name-only", "--diff-filter=U"], work, 30)
    call(["git", "merge", "--abort"], work, 30)
    names = ", ".join(files.split())
    if names:
        reason = f"#{n} ({head}) conflicts with the stack below it: {names}"
        raise Refused(EXIT_FAIL, reason)
    raise Refused(EXIT_FAIL, f"merging #{n} ({head}) failed: {git_said(out, rc)}")


def culprit(work, remote, release_sha, prs, commands, kit, tmp, timeout):
    """Merge again one by one and check after each: the first that fails.

    Up to len(prs) + 1 more runs of every check, so a failed `combined` can
    take that many times as long as a passed one.
    """
    rc, out = call(["git", "reset", "-q", "--hard", release_sha], work, 60)
    if rc:
        raise Refused(EXIT_TOOL, f"git reset failed: {git_said(out, rc)}")
    clean(work)
    if run_checks(work, commands, kit, tmp, timeout):
        return None
    for pr in prs:
        merge_one(work, remote, pr)
        if run_checks(work, commands, kit, tmp, timeout):
            return pr
    return prs[-1] if prs else None


def write_record(repo, release, release_sha, prs, commands, result):
    path = repo.root / "docs" / "uat" / f"combined-{slug(release)}.json"
    data = {
        "schema": SCHEMA,
        "release": release,
        "release_sha": release_sha,
        "result": result,
        "prs": [
            {
                "number": p.get("number"),
                "head": p.get("headRefName"),
                "sha": p.get("headRefOid"),
            }
            for p in prs
        ],  # fmt: skip
        "checks": commands,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    ensure_ignored(repo)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it runs, as another user
    return True


def clear_stale(repo):
    """Remove what a killed run left: its worktree, its temp directory and its
    `ship-combined/*` branch. The worktree of a run still going stays.

    ponytail: a reused process number keeps a dead run's leftovers one run
    longer; a lock file would settle that.
    """
    _, out, _ = repo.try_git("worktree", "list", "--porcelain")
    live = set()
    for block in out.split("\n\n"):
        fields = dict((line + " ").split(" ", 1) for line in block.splitlines())
        branch = fields.get("branch", "").strip().removeprefix("refs/heads/")
        if not branch.startswith("ship-combined/"):
            continue
        path = Path(fields.get("worktree", "").strip())
        m = TMP_DIR.match(path.parent.name)
        if path.exists() and (not m or alive(int(m.group(1)))):
            live.add(branch)
        elif m:
            shutil.rmtree(path.parent, ignore_errors=True)
    repo.try_git("worktree", "prune")
    _, out, _ = repo.try_git(
        "for-each-ref", "--format=%(refname:short)", "refs/heads/ship-combined/"
    )
    for branch in out.splitlines():
        if branch not in live:
            repo.try_git("branch", "-D", branch)


def combine(repo, args, tmp):
    """Build and check the stack in `tmp`; the last line of the report."""
    clear_stale(repo)
    if repo.dirty():
        raise Refused(EXIT_FAIL, "tracked files have uncommitted changes; commit first")
    prs = open_prs(repo)
    release = find_release(repo, prs, args.release or "")
    ref = f"refs/remotes/{repo.remote}/{release}"
    rc, _, err = repo.try_git(
        "fetch", "-q", repo.remote, f"+refs/heads/{release}:{ref}"
    )
    if rc:
        raise Refused(EXIT_TOOL, f"could not fetch {release}: {git_said(err, rc)}")
    release_sha = repo.git("rev-parse", ref)
    order = stack(prs, release)
    for pr in order:
        draft = ", draft" if pr.get("isDraft") else ""
        fork = ", fork" if pr["isCrossRepository"] else ""
        print(f"to merge: #{pr.get('number')} ({pr.get('headRefName')}) "
              f"by {author(pr)}{draft}{fork}")  # fmt: skip
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    branch = f"ship-combined/{slug(release)}-{stamp}"
    work = Path(tmp) / "work"
    rc, _, err = repo.try_git("worktree", "add", "-q", "-b", branch, str(work), ref)
    if rc:
        raise Refused(EXIT_TOOL, f"could not make the worktree: {git_said(err, rc)}")
    try:
        commands = release_checks(repo, ref) or detect(work)
        kit = is_kit(work)
        if not commands and not kit:
            raise Refused(EXIT_FAIL, NO_CHECKS)
        result = "fail"
        try:
            for pr in order:
                merge_one(work, repo.remote, pr)
                print(f"merged #{pr.get('number')} ({pr.get('headRefName')})")
            kit = kit or is_kit(work)
            failed = run_checks(work, commands, kit, tmp, args.timeout)
            if failed:
                command, out = failed
                for line in out.rstrip().splitlines()[-TAIL:]:
                    print(f"  {line}")
                pr = None
                if order:  # without one the release is what failed
                    pr = culprit(
                        work, repo.remote, release_sha, order, commands, kit, tmp,
                        args.timeout,
                    )  # fmt: skip
                where = (
                    f"after merging #{pr.get('number')} ({pr.get('headRefName')})"
                    if pr
                    else f"on {release} itself"
                )
                raise Refused(EXIT_FAIL, f"check failed {where}: {command}")
            result = "pass"
        finally:
            shown = [*commands, *([KIT_CHECK] if kit else [])]
            write_record(repo, release, release_sha, order, shown, result)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        repo.try_git("worktree", "prune")
        repo.try_git("branch", "-D", branch)
    return (
        f"Combined: {release} + {count(len(order), 'PR')} passed ({', '.join(shown)})."
    )


def cmd_combined(args, repo):
    tmp = tempfile.mkdtemp(prefix=f"ship-combined-{os.getpid()}-")
    try:
        line = combine(repo, args, tmp)
    except Refused as exc:
        print(f"Not combined: {exc.reason.rstrip('.')}.")
        return exc.code
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(line)
    return 0
