"""`ship.py export` and `ship.py import`: a branch's records between two machines.

A cloud session judges and tests a branch; the machine that merges checks what
came back and merges. The records travel as one commit without the project's
files, on a ref of its own on the same remote (refs/pipelinekit/records/...),
so no branch and no pull request ever holds them. Where a remote takes branches
only, `--as-branch` uses a branch of its own with the same commit.

What stands for the sender: only an account with write access can put a ref on
the remote. The import reads that ref by its fixed name, on that remote, and
nothing else: no file, no address, no pull request. It also asks GitHub whether
the account the record names can write there now.

Nothing here runs or prints a judge's text. `import` writes to docs/loops/ and
docs/uat/ only, moves what it replaces aside, and puts everything back when
loop.py cannot read the result.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import ship_rest
from ship_base import *
from ship_behind import is_branch_name, pick_base
from ship_judged import clean as show
from ship_judged import show_branch, tracked_loops
from ship_private import Hider, left
from ship_records import (
    COMBINED,
    COMMIT,
    LOGIN,
    NAMES,
    NOTES,
    STAMP,
    STATE,
    TESTED,
    Refused,
    check_combined,
    digest,
    dump,
    fixed_texts,
    join_rounds,
    limit_of,
    local_loop,
    local_rounds,
    loop_commit,
    loop_folder,
    newer_loop,
    pack,
    stamp_of,
    unpack,
)
from ship_withheld import report

GUARD = Path(__file__).resolve().parents[2] / "hooks" / "pr_merge_guard.py"
LOOP = Path(__file__).resolve().parents[1] / "judge-loop" / "loop.py"
REF = "refs/pipelinekit/records/"
# A branch of a cloud session starts with claude/.
BRANCH_REF = "refs/heads/claude/pipelinekit-records-"
FETCHED = "refs/pipelinekit/fetched/"
SENT = "refs/pipelinekit/sent/"  # here only: the last record this checkout sent
WRITE = ("admin", "maintain", "write")
MAX_MERGES = 200
GIT_TIMEOUT = 300
# In the environment, where it wins over every setting: the name and the address
# of whoever works here stay out of the commit.
SENDER = {
    f"GIT_{who}_{what}": value
    for who in ("AUTHOR", "COMMITTER")
    for what, value in (
        ("NAME", "pipelinekit"),
        ("EMAIL", "records@pipelinekit.invalid"),
    )
}
SENDER["TZ"] = "UTC0"  # the hour of a commit names a time zone


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def in_cloud():
    return os.environ.get("CLAUDE_CODE_REMOTE", "").lower() == "true"


def raw_git(repo, *args, data=None):
    """(exit code, stdout as bytes, stderr) of a git command."""
    try:
        p = subprocess.run(
            ["git", *args],
            cwd=repo.root,
            input=data,
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
            env={**os.environ, **SENDER, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        return 124, b"", f"git gave no answer within {GIT_TIMEOUT} s"
    except OSError as exc:
        return 126, b"", str(exc.strerror or exc)
    return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")


def git_out(repo, what, *args, data=None):
    rc, out, err = raw_git(repo, *args, data=data)
    if rc:
        raise Refused(f"git could not {what}: {show(git_said(err, rc))}")
    return out


# ---------------------------------------------------------------- GitHub


def load_guard():
    """The pre-push guard: it tells which GitHub repository a remote is."""
    spec = importlib.util.spec_from_file_location("pr_merge_guard", GUARD)
    if not (spec and GUARD.is_file()):
        raise Refused("the hook pr_merge_guard.py is missing: install the kit again")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Hub:
    """The GitHub repository of the remote, asked with `gh api` only."""

    def __init__(self, repo):
        self.repo = repo
        rc, url, _ = repo.try_git("config", "--get", f"remote.{repo.remote}.url")
        if rc or not url:
            raise Refused(f"there is no remote {show(repo.remote, 40)} to use")
        found, _ = load_guard().resolve(url, os.environ.get("GH_HOST", ""))
        if not found:
            raise Refused(
                f"the remote {show(repo.remote, 40)} is not a GitHub repository, so "
                "nobody can say who may write to it"
            )
        self.host, _, self.name = found.partition("/")
        data = self.get("")
        full, number = data.get("full_name"), data.get("id")
        if not isinstance(full, str) or type(number) is not int:
            raise Refused(f"GitHub gave no clear answer about {self.name}")
        self.identity = {"id": number, "name": full}
        where = repo.info().get("nameWithOwner")
        if str(where).lower() != full.lower():
            raise Refused(
                f"the branch's remote is {full}, the pull requests are in "
                f"{show(where, 100)}: a record counts in its own repository only"
            )

    def ask(self, path):
        """(the JSON answer, error)."""
        host = [] if self.host == "github.com" else ["--hostname", self.host]
        tail = f"/{path}" if path else ""
        rc, out, err = ship_rest.run_gh(
            ["api", *host, f"repos/{self.name}{tail}"], self.repo.root, 60
        )
        if rc:
            return None, show(said(err or out, rc))
        try:
            return json.loads(out), ""
        except ValueError:
            return None, "an answer that is not JSON"

    def get(self, path):
        data, error = self.ask(path)
        if error or not isinstance(data, dict):
            raise Refused(f"GitHub did not answer about {self.name}: {error or 'data'}")
        return data

    def writes(self, login):
        """Refused unless this account can write to the repository now."""
        if not LOGIN.fullmatch(login or ""):
            raise Refused("it names no GitHub account")
        data, error = self.ask(f"collaborators/{login}/permission")
        if error:
            raise Refused(
                f"GitHub did not say whether {login} can write to "
                f"{self.identity['name']}: {error}"
            )
        user = data.get("user") if isinstance(data, dict) else None
        named = user.get("login") if isinstance(user, dict) else None
        if not isinstance(named, str) or named.lower() != login.lower():
            raise Refused(f"GitHub gave no clear answer about the account {login}")
        if data.get("permission") not in WRITE:
            raise Refused(f"{login} has no write access to {self.identity['name']}")

    def pushed_by(self, branch, sha, login):
        """Refused unless GitHub says that `login` pushed `sha` to `branch`: for
        a branch it keeps who did, for another ref it does not."""
        data, error = self.ask(f"activity?ref=refs/heads/{branch}&per_page=1")
        last = data[0] if isinstance(data, list) and data else {}
        actor = (last.get("actor") or {}).get("login") if not error else None
        if last.get("after") != sha or not isinstance(actor, str):
            raise Refused(
                "GitHub did not say who pushed the record's branch"
                + (f": {error}" if error else "; try again in a minute")
            )
        if actor.lower() != login.lower():
            raise Refused(
                f"it names {login}, but {show(actor, 40)} pushed it: it is not clear "
                "whose it is"
            )


# ---------------------------------------------------------------- the ref


def key_of(branch):
    """A ref part for a branch: two branches never share one."""
    return f"{slug(branch)[:80]}-{digest(branch.encode())[:12]}"


def refs_of(branch):
    key = key_of(branch)
    return REF + key, BRANCH_REF + key


def fetch(repo, branch):
    """(ref on the remote, commit) of the branch's records there, or ('', '')."""
    found = []
    refs = refs_of(branch)
    out = git_out(repo, "ask the remote", "ls-remote", repo.remote, *refs)
    listed = {}
    for line in out.decode("utf-8", "replace").splitlines():
        sha, _, name = line.partition("\t")
        listed[name] = sha
    for ref in refs:
        if ref not in listed:
            continue
        here = FETCHED + ("ref" if ref.startswith(REF) else "branch") + key_of(branch)
        git_out(
            repo, "fetch the record", "fetch", "-q", "--no-tags",
            "--no-recurse-submodules", "--no-write-fetch-head",
            repo.remote, f"+{ref}:{here}",
        )  # fmt: skip
        rc, sha, _ = repo.try_git("rev-parse", "-q", "--verify", f"{here}^{{commit}}")
        if rc or not COMMIT.fullmatch(sha):
            raise Refused("the record on the remote is not a commit")
        found.append((ref, sha))
    if len(found) == 2:
        # Both ways were used: the one that goes on from the other counts.
        (_, a), (_, b) = found
        if a != b and not (before(repo, a, b) or before(repo, b, a)):
            raise Refused(
                "the remote has two records of this branch, a ref and a branch, and "
                f"neither goes on from the other: delete one ({refs[0]} or {refs[1]})"
            )
        return found[1] if before(repo, a, b) else found[0]
    return found[0] if found else ("", "")


def before(repo, older, newer):
    """`older` is a real ancestor of `newer`; False when git cannot say."""
    if older == newer or not (COMMIT.fullmatch(older) and COMMIT.fullmatch(newer)):
        return False
    return repo.try_git("merge-base", "--is-ancestor", older, newer)[0] == 0


def read_set(repo, sha):
    """{name: bytes} of the record commit. Only plain files with the names and
    the sizes a record has; nothing is checked out."""
    out = git_out(repo, "read the record", "ls-tree", "-z", "-l", "--full-tree", sha)
    files = {}
    for row in out.split(b"\0"):
        if not row:
            continue
        head, _, name = row.partition(b"\t")
        mode, kind, blob, size = head.decode("ascii", "replace").split()
        name = name.decode("utf-8", "replace")
        if name not in NAMES:
            raise Refused(f"it holds a file no record has: {show(name, 60)}")
        if kind != "blob" or mode != "100644":
            raise Refused(f"{name} in it is not a plain file")
        if int(size) > limit_of(name):
            raise Refused(f"{name} in it is too large")
        files[name] = git_out(repo, "read the record", "cat-file", "blob", blob)
    return files


def write_set(repo, files, parent):
    """The record commit; no index, no worktree and no branch is touched."""
    rows = []
    for name, data in sorted(files.items()):
        out = git_out(repo, "store the record", "hash-object", "-w", "--stdin",
                      data=data)  # fmt: skip
        rows.append(f"100644 blob {out.decode().strip()}\t{name}\n")
    tree = git_out(repo, "store the record", "mktree", data="".join(rows).encode())
    parents = ["-p", parent] if parent else []
    out = git_out(
        repo, "store the record", "commit-tree", tree.decode().strip(),
        *parents, "-m", "chore: records of a judged branch",
    )  # fmt: skip
    return out.decode().strip()


# ---------------------------------------------------------------- commits


def only_base_merged(repo, older, newer, base):
    """'' when `newer` is `older`, or `older` with nothing but the base merged in
    since; else why not. A merge counts only when git makes the same tree again:
    one resolved by hand holds work nobody judged."""
    at = newer
    for _ in range(MAX_MERGES):
        if at == older:
            return ""
        rc, row, err = repo.try_git("rev-list", "--parents", "-n", "1", at, "--")
        if rc:
            return f"git cannot read {short(at)}: {show(git_said(err, rc))}"
        parents = row.split()[1:]
        if not before(repo, older, at):
            return f"{short(older)} is not in the history of {short(newer)}"
        if len(parents) != 2:
            return f"{short(at)} came after {short(older)} and is not a merge"
        first, other = parents
        tip = f"refs/remotes/{repo.remote}/{base}"
        if repo.try_git("merge-base", "--is-ancestor", other, tip)[0]:
            return f"{short(at)} merges something else than {show_branch(base)}"
        rc, tree, _ = repo.try_git("merge-tree", "--write-tree", first, other)
        if rc > 1 or rc < 0:
            return "this git cannot check a merge (it needs git 2.38 or newer)"
        if rc or tree.split()[0] != repo.git("rev-parse", f"{at}^{{tree}}"):
            return f"the merge {short(at)} holds changes of its own"
        at = first
    return f"more than {MAX_MERGES} merges since {short(older)}"


def base_of(repo, asked, cmd):
    """The base the pull request goes to, fetched. Never the record's word: a
    record that names its own base could call any commit a merge of the base."""
    pr = repo.pr()
    if pr and pr.get("isCrossRepository"):
        raise Refused("the pull request comes from a fork: its records do not count")
    base, _, error = pick_base(repo, pr, asked, cmd)
    if error or not is_branch_name(base):
        raise Refused(error or "the base branch is not known: add --base BRANCH")
    ref = f"+refs/heads/{base}:refs/remotes/{repo.remote}/{base}"
    git_out(repo, f"fetch {show_branch(base)}", "fetch", "-q", repo.remote, ref)
    return base


def on_a_work_branch(repo):
    if repo.branch in {repo.default_branch(), "main", "master"}:
        raise Refused(
            f"{show_branch(repo.branch)} is checked out: check out the branch of the "
            "pull request first"
        )
    if not is_branch_name(repo.branch):
        raise Refused("the branch name is not a plain one: rename the branch")


def out_of_git(repo):
    """Records stay out of the branch: nothing of them is tracked, and the
    folders are kept out of git."""
    rc, out, err = tracked_loops(repo, repo.root)
    if rc:
        raise Refused(f"git ls-files failed: {show(git_said(err or out, rc))}")
    if out or tracked_tests(repo):
        raise Refused(
            "the branch tracks files under docs/loops or docs/uat: a record is never "
            "part of a branch (git rm -r --cached on them, then commit)"
        )
    for rel in ("docs", "docs/loops", "docs/uat"):
        if os.path.islink(repo.root / rel):
            raise Refused(f"{rel} is a link: replace it with a plain folder")
    folder = loop_folder(repo)
    for path in (folder.parent, folder):
        if os.path.islink(path):
            raise Refused("the loop's folder is a link: replace it with a plain one")


def exclude_records(repo):
    for folder in ("docs/uat/", "docs/loops/"):
        problem = ensure_ignored(repo, folder)
        if problem:
            raise Refused(problem)
        if repo.try_git("check-ignore", "-q", folder)[0]:
            raise Refused(
                f"git does not ignore {folder}: check the project's .gitignore"
            )


def tracked_tests(repo):
    return repo.try_git("ls-files", "-z", "--", ":(icase)docs/uat/*.json")[1]


# ---------------------------------------------------------------- export


def export(args, repo):
    on_a_work_branch(repo)
    out_of_git(repo)
    exclude_records(repo)
    hub = Hub(repo)
    login = repo.user()
    hub.writes(login)
    base = base_of(repo, args.base or "", "export")
    tip = git_out(
        repo, "ask the remote", "ls-remote", repo.remote, f"refs/heads/{repo.branch}"
    )
    if tip.decode().split("\t")[0] != repo.head:
        raise Refused(
            f"{short(repo.head)} is not the tip of the branch on "
            f"{show(repo.remote, 40)}: push the branch first"
        )
    hider = Hider(repo.root, keep=(login, *hub.identity["name"].split("/")))
    try:
        files, _ = pack(repo, hider, hub.identity, base, login, now(), in_cloud())
        # The same reading the other machine does: what it would refuse stays here.
        m, st, tests, combined = unpack(files, hub.identity, repo.branch)
        fits(repo, m, st, tests, base)
    except Refused as exc:
        if hider.withheld:
            named = ", ".join(dict.fromkeys(field for field, *_ in hider.withheld))
            raise Refused(f"{exc} (withheld fields: {named})") from None
        raise
    for line in report(hider.withheld, files):
        print(line)
    public = fixed_texts(repo, st, combined) | {base}
    for name, data in files.items():
        what = left(name, data, public, hider)
        if what:
            raise Refused(f"{name} would still hold {what}: nothing was sent")
    ref, old = fetch(repo, repo.branch)
    if old:
        not_older(repo, old, hub, st, tests, hider)
    target = refs_of(repo.branch)[1 if args.as_branch else 0]
    if ref and ref != target:
        raise Refused(
            f"the records of this branch are at {ref} on the remote: export them the "
            "same way as before, or delete that ref first"
        )
    sha = write_set(repo, files, old)
    rc, _, err = raw_git(repo, "push", "-q", repo.remote, f"{sha}:{target}")
    if rc:
        way = (
            ""
            if args.as_branch
            else ". A remote that takes branches only: ship.py export --as-branch"
        )
        raise Refused(f"the push was refused: {show(git_said(err, rc))}{way}")
    repo.try_git("update-ref", SENT + key_of(repo.branch), sha)
    held = [w for w, n in (("judge loop", STATE), ("test record", TESTED),
                           ("combined test", COMBINED)) if n in files]  # fmt: skip
    print(f"Record: {target} at {short(sha)}, for {short(m['commit'])}")
    for name, what in ((STATE, "judge loop"), (TESTED, "test record")):
        if name not in files:
            print(f"Note: this checkout has no {what} of the branch: none was sent.")
    print(
        f"Exported: {', '.join(held)} of {show_branch(repo.branch)}. On the machine "
        "that merges: check out the branch, git pull, ship.py import."
    )
    return 0


def not_older(repo, sha, hub, st, tests, hider):
    """What is on the remote already is not newer than what would replace it."""
    try:
        _, was, rounds, _ = unpack(read_set(repo, sha), hub.identity, repo.branch)
    except Refused as exc:
        raise Refused(
            f"the record on the remote cannot be read ({exc}): delete it first"
        ) from None
    step = "import it here first (ship.py import)"
    if (was and not st) or (rounds and not tests):
        raise Refused(f"the record on the remote holds more than this one: {step}")
    # What this checkout sent or took itself is older than what it holds now:
    # follow-ups filed and items settled since add no round.
    mine = local_loop(repo) or {}
    known = {(mine.get(STAMP) or {}).get("record")}
    sent = SENT + key_of(repo.branch)
    known.add(repo.try_git("rev-parse", "-q", "--verify", sent)[1])
    own = sha in known and was and st and was["rounds"] == st["rounds"]
    try:
        if was and not own:
            newer_loop(was, st, hider, lambda a, b: before(repo, a, b))
        if rounds:
            joined = join_rounds(
                rounds["rounds"], tests["rounds"], hider,
                lambda a, b: before(repo, a, b),
            )  # fmt: skip
            if len(joined) > len(tests["rounds"]):
                raise Refused("the test record on the remote has rounds this one lacks")
    except Refused as exc:
        raise Refused(f"on the remote, {exc}: {step}") from None


def fits(repo, m, st, tests, base):
    """The record is for this commit, or an earlier one with only the base
    merged in since; so is each record in it."""
    if m["base"] != base:
        raise Refused(
            f"it was made against {show_branch(show(m['base']))}, the pull request "
            f"goes to {show_branch(base)}"
        )
    asked = [("it", m["commit"], repo.head)]
    if st:
        asked.append(("its judge loop", loop_commit(st), m["commit"]))
    if tests:
        last = tests["rounds"][-1]["commit"]
        asked.append(("its test record", last, m["commit"]))
    for what, sha, head in asked:
        if sha == head:
            continue
        if repo.try_git("cat-file", "-e", f"{sha}^{{commit}}")[0]:
            raise Refused(
                f"{what} is for {short(sha)}, a commit this checkout does not have: "
                "git pull, then again"
            )
        why = only_base_merged(repo, sha, head, base)
        if why:
            raise Refused(f"{what} is for {short(sha)}, not for {short(head)}: {why}")


# ---------------------------------------------------------------- import


def aside(path):
    """Move what an import replaces next to it, under the next free number, as
    the judge loop does; no gate reads those names."""
    n = 1
    while os.path.lexists(path.with_name(f"{path.name}.{n}")):
        n += 1
    target = path.with_name(f"{path.name}.{n}")
    os.replace(path, target)
    return target


class Writes:
    """The files an import wrote and moved, so that all of it can be undone."""

    def __init__(self):
        self.done = []
        self.exclusion = None

    def exclude(self, repo):
        path = repo.root / repo.git("rev-parse", "--git-path", "info/exclude")
        old = path.read_bytes() if path.exists() else None
        try:
            exclude_records(repo)
        finally:
            current = path.read_bytes() if path.exists() else None
            if current != old:
                self.exclusion = path, old, current

    def move(self, path):
        target = aside(path)
        self.done.append((path, target))
        return target

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as fh:
            self.done.append((path, None))
            fh.write(data)

    def undo(self):
        for path, moved in reversed(self.done):
            with contextlib.suppress(OSError):
                if moved is None:
                    os.unlink(path)
                    continue
                if path.is_dir() and not path.is_symlink():
                    for sub in sorted(path.rglob("*"), reverse=True):
                        if sub.is_dir():
                            sub.rmdir()
                    path.rmdir()
                os.replace(moved, path)
        if self.exclusion:
            path, old, current = self.exclusion
            with contextlib.suppress(OSError):
                if path.read_bytes() == current:
                    if old is None:
                        path.unlink()
                    else:
                        path.write_bytes(old)


def rolled_back(repo, sha, data):
    """Refused when this machine imported a later record than `sha` before."""
    stamp = data.get(STAMP) if isinstance(data, dict) else None
    had = stamp.get("record") if isinstance(stamp, dict) else None
    if not isinstance(had, str) or had == sha:
        return
    if not before(repo, had, sha):
        raise Refused(
            f"this checkout already has the record {short(had)}, and {short(sha)} "
            "does not go on from it: an older record never replaces a newer one"
        )


def untouched(repo, data):
    """This loop is an import nobody changed since: it holds what its record on
    the remote held, so a record that goes on from that one is newer."""
    had = (data.get(STAMP) or {}).get("record")
    if not (isinstance(had, str) and COMMIT.fullmatch(had)):
        return False
    try:
        was = json.loads(read_set(repo, had)[STATE])
    except (Refused, KeyError, ValueError):
        return False
    return {k: v for k, v in data.items() if k != STAMP} == was


def loop_reads(repo):
    """'' when loop.py reads the imported loop, else what it said."""
    if not LOOP.is_file():
        return "the judge-loop skill is not installed next to ship"
    name = slug(repo.branch)
    cmd = [sys.executable, str(LOOP), "status", "--json", "--kind", "build"]
    rc, out, err = run([*cmd, "--name", name], cwd=repo.root, timeout=120)
    return "" if not rc else show(said((err or out).splitlines()[-1:] and
                                       (err or out).splitlines()[-1], rc))  # fmt: skip


def bring(args, repo):
    on_a_work_branch(repo)
    out_of_git(repo)
    hub = Hub(repo)
    base = base_of(repo, args.base or "", "import")
    ref, sha = fetch(repo, repo.branch)
    if not sha:
        raise Refused(
            f"there is no record of {show_branch(repo.branch)} on "
            f"{show(repo.remote, 40)}: ship.py export makes one"
        )
    m, st, tests, combined = unpack(files := read_set(repo, sha), hub.identity,
                                    repo.branch)  # fmt: skip
    if ref.startswith("refs/heads/"):
        hub.pushed_by(ref[len("refs/heads/") :], sha, m["account"])
    hub.writes(m["account"])
    fits(repo, m, st, tests, base)
    # Every check is done before the first file changes.
    hider = Hider(repo.root, keep=(m["account"],))
    stamp = stamp_of(m, sha, now())

    def older(a, b):
        return before(repo, a, b)

    old, mine = local_loop(repo), local_rounds(repo)
    take_loop = bool(st)
    if st and old is not None:
        rolled_back(repo, sha, old)
        if untouched(repo, old):  # a later export of the same loop
            take_loop = {k: v for k, v in old.items() if k != STAMP} != st
        else:
            take_loop = newer_loop(old, st, hider, older) == "newer"
    rounds = None
    if tests:
        rounds = tests["rounds"]
        if mine is not None:
            rolled_back(repo, sha, mine)
            had = mine.get("rounds")
            if not isinstance(had, list) or mine.get("branch") != repo.branch:
                raise Refused("the test record here cannot be read: move it away")
            rounds = join_rounds(had, rounds, hider, older)
            rounds = None if len(rounds) == len(had) else rounds
    writes, moved = Writes(), []
    try:
        writes.exclude(repo)
        if take_loop:
            folder = loop_folder(repo)
            if os.path.lexists(folder):
                moved.append(writes.move(folder))
            for name, rel in NOTES.items():
                if name in files:
                    writes.write(folder / rel, files[name])
            writes.write(folder / STATE, dump({**st, STAMP: stamp}))
            why = loop_reads(repo)
            if why:
                raise Refused(f"loop.py cannot read the judge loop in it: {why}")
        if rounds is not None:
            if mine is not None:
                moved.append(writes.move(repo.record_file))
            data = {"schema": SCHEMA, "branch": repo.branch, "rounds": rounds}
            writes.write(repo.record_file, dump({**data, STAMP: stamp}))
        if combined:
            moved += put_combined(repo, combined, stamp, writes)
    except OSError as exc:
        writes.undo()
        raise Refused(f"it could not be written: {exc.strerror or exc}") from None
    except BaseException:
        writes.undo()
        raise
    return told(repo, m, sha, st, tests, take_loop, rounds, moved)


def put_combined(repo, combined, stamp, writes):
    """Store the combined test's record; one that is here and passed on another
    commit is moved aside, one on this commit stays."""
    check_combined(combined, repo.head)
    path = repo.root / "docs" / "uat" / f"combined-{slug(combined['release'])}.json"
    moved = []
    if os.path.lexists(path):
        try:
            here = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            here = {}
        if not isinstance(here, dict) or not before(
            repo, str(here.get("release_sha")), str(combined.get("release_sha"))
        ):
            print(f"Kept: docs/uat/{path.name}, it is as new as the one in the record.")
            return []
        moved.append(writes.move(path))
    writes.write(path, dump({**combined, STAMP: stamp}))
    return moved


def told(repo, m, sha, st, tests, take_loop, rounds, moved):
    who = f"{m['account']}, {m['made_in']}, {m['exported_at']}"
    print(f"Record: {short(sha)} for {short(m['commit'])}, from {who}")
    if st:
        n = count(len(st["rounds"]), "round")
        kept = "" if take_loop else ", here already"
        print(f"Judge loop: {st['outcome']}, {n}, on {short(loop_commit(st))}{kept}")
    else:
        print("Judge loop: none in the record")
    if tests:
        last = tests["rounds"][-1]
        kept = "" if rounds is not None else ", here already"
        n = count(len(tests["rounds"]), "round")
        print(f"Test: {last['result']}, {n}, on {short(last['commit'])}{kept}")
    else:
        print("Test: none in the record")
    for path in moved:
        print(f"Moved aside: {path.relative_to(repo.root).as_posix()}")
    if take_loop or rounds is not None:
        print("Imported. The merge gates read it like a local one: ship.py status.")
    else:
        print("Nothing to import: this checkout has all of it.")
    return 0


# ---------------------------------------------------------------- commands


def cmd_export(args, repo):
    try:
        return export(args, repo)
    except Refused as exc:
        print(f"Not exported: {str(exc).rstrip('.')}.")
        return EXIT_FAIL


def cmd_import(args, repo):
    try:
        return bring(args, repo)
    except Refused as exc:
        print(f"Not imported: {str(exc).rstrip('.')}. Nothing was changed.")
        return EXIT_FAIL


def add_commands(sub, branch_name):
    """`export` and `import` for the parser of ship.py."""
    out = sub.add_parser(
        "export",
        help="put the judge loop and the test record of this branch on a ref of "
        "its own on the remote, for the machine that merges",
    )
    out.add_argument(
        "--as-branch",
        action="store_true",
        help="use a branch of its own instead, for a remote that takes branches only",
    )
    back = sub.add_parser(
        "import",
        help="check the record another machine exported for this commit and "
        "store it here",
    )
    for cmd in (out, back):
        cmd.add_argument(
            "--base",
            type=branch_name,
            default=None,
            metavar="BRANCH",
            help="the base while there is no pull request",
        )
