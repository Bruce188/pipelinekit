"""ship_stack.py update: bring a stack of pull requests up to date, bottom-up.

Each test builds a throwaway stack (main <- feat/a <- feat/b <- feat/c). The
remote's URL is a GitHub one (git@github.com:acme/widgets.git), rewritten by
url.insteadOf to a local bare repository, and a fake gh on PATH answers from a
JSON file, with head commits read from that bare repository.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SHIP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHIP_DIR))
import ship_stack  # noqa: E402
import ship_stack_merge  # noqa: E402
import ship_stack_push  # noqa: E402
import ship_stack_read  # noqa: E402

COMMIT_MSG = SHIP_DIR.parents[1] / "git-hooks" / "commit-msg"
URL = "git@github.com:acme/widgets.git"
REPO = "github.com/acme/widgets"

FAKE_GH = r"""#!/usr/bin/env python3
import json
import os
import subprocess
import sys

d = os.environ["FAKE_GH_DIR"]
args = sys.argv[1:]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\n")
if os.path.exists(os.path.join(d, "fail")):
    sys.exit("gh: could not connect to api.github.com")
bad = os.path.join(d, "garbage")
if os.path.exists(bad) and open(bad).read().strip() == " ".join(args[:2]):
    print("not json")
    sys.exit()
with open(os.path.join(d, "prs.json")) as f:
    prs = json.load(f)


def opt(name):
    return args[args.index(name) + 1] if name in args else None


def oid(branch):
    p = subprocess.run(
        ["git", "--git-dir", os.environ["FAKE_GH_ORIGIN"], "rev-parse",
         "--verify", "--quiet", "refs/heads/" + branch],
        capture_output=True, text=True)
    return p.stdout.strip() or "0" * 40


def shown(pr):
    pr = dict(pr, headRefOid=oid(pr["headRefName"]))
    return {k: pr[k] for k in opt("--json").split(",") if k in pr}


if args[:2] == ["repo", "view"]:
    p = os.path.join(d, "default")
    name = open(p).read().strip() if os.path.exists(p) else "main"
    print(json.dumps({"defaultBranchRef": {"name": name}}))
elif args[:2] == ["pr", "view"]:
    found = [pr for pr in prs if str(pr["number"]) == args[2]]
    if not found:
        sys.exit("no pull requests found")
    print(json.dumps(shown(found[0])))
elif args[:2] == ["pr", "list"]:
    found = [pr for pr in prs if pr["state"] == "OPEN"]
    if opt("--head"):
        found = [pr for pr in found if pr["headRefName"] == opt("--head")]
    if opt("--base"):
        found = [pr for pr in found if pr["baseRefName"] == opt("--base")]
    print(json.dumps([shown(pr) for pr in found[:int(opt("--limit"))]]))
else:
    sys.exit("fake gh: unexpected call " + " ".join(args))
"""

STACK = ("feat/a", "feat/b", "feat/c")
BASES = ("main",) + STACK[:-1]


def pr(number, head, base, state="OPEN", cross=False):
    return {
        "number": number,
        "state": state,
        "headRefName": head,
        "baseRefName": base,
        "isCrossRepository": cross,
    }


PRS = [pr(1, "feat/a", "main"), pr(2, "feat/b", "feat/a"), pr(3, "feat/c", "feat/b")]


def git(cwd, *args, check=True):
    p = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    if check and p.returncode:
        raise AssertionError(f"git {' '.join(args)}: {p.stderr}")
    return p.stdout.strip()


def write(repo, name, text, message):
    Path(repo, name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", message)


class Stack:
    """A work clone with main <- feat/a <- feat/b <- feat/c pushed to origin."""

    def __init__(self, tmp, monkeypatch):
        self.tmp = tmp
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.gh = tmp / "gh"
        self.gh.mkdir()
        self.set_prs(PRS)
        self.origin = tmp / "origin.git"
        for key, value in {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@e",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@e",
            "FAKE_GH_DIR": str(self.gh),
            "FAKE_GH_ORIGIN": str(self.origin),
            "PIPELINEKIT_STATE_DIR": str(tmp / "state"),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        }.items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("GH_HOST", raising=False)
        git(tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.work = tmp / "work"
        git(tmp, "init", "-q", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", URL)
        git(self.work, "config", f"url.{self.origin}.insteadOf", URL)
        write(self.work, "base.txt", "base\n", "feat: base")
        for parent, branch in zip(BASES, STACK):  # noqa: B905
            git(self.work, "switch", "-q", "-c", branch, parent)
            name = branch.split("/")[1] + ".txt"
            write(self.work, name, branch + "\n", f"feat: add {name}")
        git(self.work, "switch", "-q", "main")
        git(self.work, "push", "-q", "origin", "main", *STACK)
        monkeypatch.chdir(self.work)

    def set_prs(self, prs):
        (self.gh / "prs.json").write_text(json.dumps(prs))

    def calls(self):
        f = self.gh / "calls.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def fix_on_main(self, name="fix.txt", text="fix\n"):
        write(self.work, name, text, "fix: on main")
        git(self.work, "push", "-q", "origin", "main")

    def sha(self, ref):
        return git(self.work, "rev-parse", ref)

    def on_origin(self, branch):
        return git(
            self.work, "ls-remote", str(self.origin), f"refs/heads/{branch}"
        ).split()[0]

    def refs(self):
        # git 2.48+ adds refs/remotes/<remote>/HEAD on fetch
        # (remote.<name>.followRemoteHEAD); that is not a change the command made.
        out = git(self.work, "for-each-ref", "--format=%(refname) %(objectname)")
        return "\n".join(
            r
            for r in out.splitlines()
            if not (r.startswith("refs/remotes/") and r.split()[0].endswith("/HEAD"))
        )

    def heads(self):
        return [r for r in self.refs().splitlines() if r.startswith("refs/heads/")]

    def holds(self, tip, ancestor):
        p = subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, tip], cwd=self.work
        )
        return p.returncode == 0

    def worktrees(self):
        out = git(self.work, "worktree", "list", "--porcelain")
        return [x for x in out.splitlines() if x.startswith("worktree ")]

    def pushed(self):
        return {b: self.on_origin(b) for b in STACK}


@pytest.fixture
def st(tmp_path, monkeypatch):
    return Stack(tmp_path, monkeypatch)


def update(capsys, *args):
    rc = ship_stack.main(["update", *args])
    out = capsys.readouterr()
    return rc, out.out + out.err


def repo_of(call):
    """The repository a gh call names."""
    return call[2] if call[:2] == ["repo", "view"] else call[call.index("--repo") + 1]


RERUN = r'Check that, then run python3 .*ship_stack\.py" update feat/c'


def push_lines(out):
    return [line.strip() for line in out.splitlines() if "git push" in line]


def test_merges_each_base_into_its_head_bottom_up(st, capsys):
    st.fix_on_main()
    main = st.sha("main")
    before = {b: st.sha(b) for b in STACK}
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.sha("main") == main
    for base, head in zip(BASES, STACK):  # noqa: B905
        assert st.holds(head, base), f"{head} lacks {base}"
        assert not st.holds(base, head), f"{base} took in {head}: wrong direction"
        assert git(st.work, "log", "-1", "--format=%P", head).split()[0] == before[head]
    assert git(st.work, "log", "-1", "--format=%s", "feat/a") == (
        "Merge remote-tracking branch 'origin/main' into feat/a"
    )
    assert git(st.work, "log", "-1", "--format=%s", "feat/c") == (
        "Merge branch 'feat/b' into feat/c"
    )
    # nothing pushed; the commands to push are printed, bottom-up
    assert st.on_origin("feat/a") == before["feat/a"]
    assert push_lines(out) == [f"git push origin {b}" for b in STACK]
    assert "--force" not in out and "+feat" not in out
    assert len(st.worktrees()) == 1
    assert git(st.work, "branch", "--show-current") == "main"
    # every gh call names the repository of the remote, host included
    assert st.calls()
    assert all(repo_of(c) == REPO for c in st.calls())


def test_the_order_comes_from_the_pull_requests_down_to_a_branch_without_one(
    st, capsys
):
    st.set_prs(PRS[1:])
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert "feat/a <- feat/b (#2) <- feat/c (#3)" in out
    heads = [c[c.index("--head") + 1] for c in st.calls() if "--head" in c]
    assert heads == ["feat/c", "feat/b", "feat/a"]


def test_the_walk_stops_at_the_default_branch_and_leaves_its_pull_request(st, capsys):
    st.fix_on_main()
    git(st.work, "push", "-q", "origin", "main:release/1.0")
    st.set_prs([pr(9, "main", "release/1.0"), *PRS])
    rc, out = update(capsys, "feat/b")
    assert rc == 0, out
    assert "Stack, bottom-up: main <- feat/a (#1) <- feat/b (#2)" in out
    assert st.holds("feat/b", "main")
    assert not st.holds("feat/c", "feat/b")
    heads = [c[c.index("--head") + 1] for c in st.calls() if "--head" in c]
    assert heads == ["feat/b", "feat/a"]
    assert "release/1.0" not in out


def test_the_walk_stops_at_the_head_of_a_release_pull_request(st, capsys):
    git(st.work, "push", "-q", "origin", "main:release/2.0")
    st.set_prs([pr(8, "release/2.0", "main"), pr(1, "feat/a", "release/2.0")])
    rc, out = update(capsys, "feat/a")
    assert rc == 0, out
    assert "Stack, bottom-up: release/2.0 <- feat/a (#1)" in out


@pytest.mark.parametrize(
    "branch, default, want",
    [
        ("main", "main", True),
        ("trunk", "trunk", True),
        ("develop", "main", True),
        ("staging", "main", True),
        ("release/2.0", "main", True),
        ("release-1.4", "main", True),
        ("feat/a", "main", False),
        ("feat/release-notes", "main", False),
        ("fix/main-menu", "main", False),
    ],
)
def test_long_lived_branches_end_the_walk(branch, default, want):
    assert ship_stack_read.long_lived(branch, default) is want


def test_a_long_lived_top_is_refused(st, capsys):
    rc, out = update(capsys, "main")
    assert rc == 1
    assert "main is the default branch" in out
    assert "name it (update <branch>)" in out


def test_a_branch_with_several_open_pull_requests_is_refused(st, capsys):
    st.set_prs([*PRS, pr(4, "feat/b", "main")])
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "feat/b has 2 open pull requests" in out
    assert "#2 into feat/a" in out and "#4 into main" in out
    assert st.refs() == refs


def test_a_remote_that_is_not_on_github_is_refused(st, capsys):
    git(st.work, "remote", "set-url", "origin", str(st.origin))
    rc, out = update(capsys, "feat/c")
    assert rc == 2
    assert "not a GitHub repository" in out
    assert st.calls() == []


def test_gh_host_does_not_move_a_github_com_remote(st, capsys, monkeypatch):
    monkeypatch.setenv("GH_HOST", "ghe.example.com")
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert all(repo_of(c) == REPO for c in st.calls())


def test_current_branch_is_the_default_top(st, capsys):
    st.fix_on_main()
    git(st.work, "switch", "-q", "feat/c")
    rc, out = update(capsys)
    assert rc == 0, out
    assert st.holds("feat/c", "main")
    assert Path(st.work, "fix.txt").exists()


def test_the_merge_message_passes_the_commit_msg_hook(st, capsys, tmp_path):
    st.fix_on_main()
    rc, _ = update(capsys, "feat/c")
    assert rc == 0
    for branch in STACK:
        msg = tmp_path / "msg"
        msg.write_text(git(st.work, "log", "-1", "--format=%B", branch) + "\n")
        p = subprocess.run(
            ["bash", str(COMMIT_MSG), str(msg)],
            cwd=st.work,
            capture_output=True,
            text=True,
        )
        assert p.returncode == 0, p.stderr


def test_the_bottom_is_merged_from_its_remote_branch(st, capsys):
    other = st.tmp / "other"
    git(st.tmp, "clone", "-q", str(st.origin), str(other))
    write(other, "fix.txt", "fix\n", "fix: on main elsewhere")
    git(other, "push", "-q", "origin", "main")
    write(st.work, "local.txt", "local\n", "chore: not pushed")
    local_main = st.sha("main")
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.holds("feat/a", "origin/main")
    assert not st.holds("feat/a", local_main)
    assert "main has 1 commit not on origin/main" in out
    assert st.sha("main") == local_main


def test_wrong_direction_is_refused_and_nothing_changes(st, capsys):
    st.fix_on_main()
    # feat/b already holds feat/c: the swapped merge this command exists to prevent
    git(st.work, "switch", "-q", "feat/b")
    git(st.work, "merge", "-q", "--no-edit", "feat/c")
    git(st.work, "switch", "-q", "main")
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "wrong direction" in out
    assert "feat/b already holds feat/c" in out
    assert "#3" in out
    assert "reset feat/b to origin/feat/b (git branch -f feat/b origin/feat/b" in out
    assert "when it holds no other work" in out
    assert "then run this again" in out
    assert st.refs() == refs
    assert len(st.worktrees()) == 1


def test_a_pull_request_whose_head_is_not_the_branch_asked_for_is_refused(
    st, capsys, monkeypatch
):
    st.fix_on_main()
    real = ship_stack_read.find_pr

    def other(branch, repo):
        found = real(branch, repo)
        return dict(found, head="feat/x") if branch == "feat/b" else found

    monkeypatch.setattr(ship_stack_read, "find_pr", other)
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "feat/x" in out and "#2" in out
    assert st.refs() == refs


def test_a_base_changed_on_github_since_the_order_was_read_stops(
    st, capsys, monkeypatch
):
    st.fix_on_main()
    real = ship_stack_merge.pr_by_number

    def moved(number, repo):
        found = real(number, repo)
        return dict(found, base="feat/z") if number == 1 else found

    monkeypatch.setattr(ship_stack_merge, "pr_by_number", moved)
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "#1" in out and "feat/z" in out
    assert "Stopped at feat/a (#1)" in out
    assert "Left: feat/a, feat/b, feat/c" in out
    assert re.search(RERUN, out)
    assert "Fix that" not in out
    assert st.refs() == refs


def test_a_conflict_stops_on_that_branch_and_lists_what_is_left(st, capsys):
    st.fix_on_main("b.txt", "main's b\n")
    a_before = st.sha("feat/a")
    b_before, c_before = st.sha("feat/b"), st.sha("feat/c")
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1
    assert st.holds("feat/a", "main") and st.sha("feat/a") != a_before
    assert st.sha("feat/b") == b_before and st.sha("feat/c") == c_before
    assert "Stopped at feat/b (#2)" in out
    assert "merging feat/a into it" in out
    assert "b.txt" in out
    assert "Left: feat/b, feat/c" in out
    assert 'ship_stack.py" update feat/c --push' in out
    assert len(st.worktrees()) == 1
    # what merged before the conflict was pushed; the rest was not
    assert st.on_origin("feat/a") == st.sha("feat/a")
    assert st.on_origin("feat/b") == b_before


def resolve_b(st):
    git(st.work, "switch", "-q", "feat/b")
    git(st.work, "merge", "-q", "--no-edit", "feat/a", check=False)
    Path(st.work, "b.txt").write_text("both\n")
    git(st.work, "add", "b.txt")
    git(st.work, "commit", "-q", "--no-edit")


def test_a_rerun_after_resolving_by_hand_continues(st, capsys):
    st.fix_on_main("b.txt", "main's b\n")
    rc, _ = update(capsys, "feat/c")
    assert rc == 1
    a_after = st.sha("feat/a")
    resolve_b(st)
    b_resolved = st.sha("feat/b")
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.sha("feat/a") == a_after
    assert st.sha("feat/b") == b_resolved
    assert st.holds("feat/c", "feat/b")
    assert "feat/a (#1): up to date with main" in out
    assert push_lines(out) == [f"git push origin {b}" for b in STACK]
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out
    assert out.count("up to date") == 3
    assert st.pushed() == {b: st.sha(b) for b in STACK}


def test_a_branch_with_commits_of_its_own_is_not_pushed(st, capsys):
    st.fix_on_main()
    git(st.work, "switch", "-q", "feat/b")
    write(st.work, "draft.txt", "draft\n", "feat: draft, not tested")
    git(st.work, "switch", "-q", "main")
    before = st.pushed()
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert push_lines(out) == ["git push origin feat/a"]
    assert "feat/b has 1 commit of its own" in out and "feat/c" in out
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out
    assert st.on_origin("feat/a") == st.sha("feat/a")
    assert st.on_origin("feat/b") == before["feat/b"]
    assert st.on_origin("feat/c") == before["feat/c"]


def test_a_push_that_would_close_a_pull_request_pushes_nothing(st, capsys):
    st.fix_on_main()
    # fix/x is already in main; its pull request into feat/c is still open, so
    # merging main up the stack would make feat/c hold its head
    git(st.work, "push", "-q", "origin", "main:fix/x")
    st.set_prs([*PRS, pr(5, "fix/x", "feat/c")])
    before = st.pushed()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1
    assert "Nothing was pushed" in out
    assert "#5" in out and "fix/x into feat/c" in out
    assert st.pushed() == before


HANG = (124, "", "git gave no answer within 300 s")
HARD = (128, "", "fatal: unable to read the object store")


def fail_git(monkeypatch, match, answer, phase="finish"):
    """From `phase` on, git calls whose arguments `match` get `answer`."""
    real_run, real_phase, state = ship_stack_read.run, getattr(ship_stack, phase), {}

    def fake_run(cmd, **kwargs):
        if state and cmd[0] == "git" and match(cmd[1:]):
            state["hit"] = True
            return answer
        return real_run(cmd, **kwargs)

    def start(*args):
        state["on"] = True
        return real_phase(*args)

    monkeypatch.setattr(ship_stack_read, "run", fake_run)
    monkeypatch.setattr(ship_stack, phase, start)
    return state


def reads(ref):
    return lambda args: args[0] == "rev-parse" and args[-1].startswith(ref)


def compares(commit):
    return lambda args: args[0] == "merge-base" and args[2] == commit


def assert_stopped(st, rc, out, before, *said):
    assert rc == 1, out
    stop = [line for line in out.splitlines() if line.startswith("STOP:")]
    assert len(stop) == 1 and "Traceback" not in out and "Done." not in out
    for text in said:
        assert text in stop[0]
    assert st.pushed() == before


@pytest.mark.parametrize("answer", [HANG, HARD], ids=["hang", "hard failure"])
@pytest.mark.parametrize(
    "ref",
    [f"refs/heads/{b}" for b in STACK] + [f"refs/remotes/origin/{b}" for b in STACK],
)
def test_a_branch_tip_that_cannot_be_read_stops_the_push(
    st, capsys, monkeypatch, ref, answer
):
    st.fix_on_main()
    before = st.pushed()
    state = fail_git(monkeypatch, reads(ref), answer)
    rc, out = update(capsys, "feat/c", "--push")
    assert state.get("hit")
    why = answer[2].removeprefix("fatal: ")
    assert_stopped(st, rc, out, before, "Nothing was pushed", ref, why)


@pytest.mark.parametrize("answer", [HANG, HARD], ids=["hang", "hard failure"])
def test_a_failed_comparison_with_the_next_stack_head_stops_the_push(
    st, capsys, monkeypatch, answer
):
    st.fix_on_main()
    before = st.pushed()
    # Any comparison in the check: the first is feat/a with the new feat/b.
    state = fail_git(monkeypatch, lambda args: args[0] == "merge-base", answer)
    rc, out = update(capsys, "feat/c", "--push")
    assert state.get("hit")
    why = answer[2].removeprefix("fatal: ")
    assert_stopped(st, rc, out, before, "feat/a", "compare", why)


@pytest.mark.parametrize("answer", [HANG, HARD], ids=["hang", "hard failure"])
@pytest.mark.parametrize("read", [reads, compares], ids=["read", "compare"])
def test_a_pull_request_head_that_cannot_be_checked_stops_the_push(
    st, capsys, monkeypatch, read, answer
):
    st.fix_on_main()
    git(st.work, "switch", "-q", "-c", "fix/x", "main")
    write(st.work, "x.txt", "x\n", "fix: x")
    git(st.work, "push", "-q", "origin", "fix/x")
    st.set_prs([*PRS, pr(5, "fix/x", "feat/c")])
    before = st.pushed()
    state = fail_git(monkeypatch, read(st.sha("fix/x")), answer)
    rc, out = update(capsys, "feat/c", "--push")
    assert state.get("hit")
    why = answer[2].removeprefix("fatal: ")
    assert_stopped(st, rc, out, before, "feat/c", why)


@pytest.mark.parametrize("answer", [HANG, HARD], ids=["hang", "hard failure"])
def test_commits_that_cannot_be_counted_stop_the_push(st, capsys, monkeypatch, answer):
    # A failed count was taken for one commit of the branch's own: the branches
    # below it were pushed and the run ended well.
    st.fix_on_main()
    before, tip = st.pushed(), st.sha("feat/b")
    state = fail_git(
        monkeypatch,
        lambda args: args[0] == "rev-list" and tip in args,
        answer,
        "preflight",
    )
    rc, out = update(capsys, "feat/c", "--push")
    assert state.get("hit")
    why = answer[2].removeprefix("fatal: ")
    assert_stopped(st, rc, out, before, "feat/b", why, "nothing was changed")


@pytest.mark.parametrize("content", ["garbage", "1" * 40], ids=["broken", "no object"])
def test_a_ref_that_is_there_but_unreadable_is_not_taken_for_missing(st, content):
    repo = ship_stack_read.Repo(str(st.work), "origin")
    Path(st.work, ".git", "refs", "heads", "feat", "b").write_text(content + "\n")
    with pytest.raises(ship_stack_read.Stop, match="refs/heads/feat/b"):
        repo.tip("feat/b")


def test_a_ref_that_does_not_exist_is_not_a_failure(st, capsys):
    repo = ship_stack_read.Repo(str(st.work), "origin")
    assert repo.tips("feat/none") == ("", "")
    # feat/b has no local branch, and the head of #5 is not in this clone.
    st.fix_on_main()
    git(st.work, "branch", "-q", "-D", "feat/b")
    other = st.tmp / "other"
    git(st.tmp, "clone", "-q", str(st.origin), str(other))
    git(other, "switch", "-q", "-c", "fork/x")
    write(other, "y.txt", "y\n", "feat: y")
    git(other, "push", "-q", "origin", "fork/x")
    st.set_prs([*PRS, pr(5, "fork/x", "feat/c", cross=True)])
    git(st.work, "config", "--unset-all", "remote.origin.fetch")
    for b in ("main", *STACK):
        spec = f"+refs/heads/{b}:refs/remotes/origin/{b}"
        git(st.work, "config", "--add", "remote.origin.fetch", spec)
    before = st.pushed()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0 and "Done." in out and "STOP" not in out
    assert all(st.pushed()[b] != before[b] for b in STACK)


def test_a_truncated_list_of_open_pull_requests_stops_all_pushes(
    st, capsys, monkeypatch
):
    st.fix_on_main()
    before = st.pushed()
    guard = ship_stack_read.load_guard()
    guard.LIMIT = 2
    monkeypatch.setattr(ship_stack, "load_guard", lambda: guard)
    # Only the last branch has more pull requests than the check can see.
    st.set_prs([*PRS, *(pr(n, f"fix/{n}", "feat/c") for n in (4, 5, 6))])
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1
    assert "STOP: Nothing was pushed:" in out
    assert "feat/c has 2 or more open pull requests" in out
    assert st.pushed() == before


def test_a_branch_checked_out_in_another_worktree_is_merged_there(st, capsys):
    st.fix_on_main()
    wt = st.tmp / "wt-b"
    git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert git(wt, "rev-parse", "HEAD") == st.sha("feat/b")
    assert git(wt, "branch", "--show-current") == "feat/b"
    assert Path(wt, "fix.txt").exists()
    assert git(wt, "status", "--porcelain") == ""
    assert len(st.worktrees()) == 2


def test_a_worktree_switched_during_the_run_is_not_merged_into(st, capsys, monkeypatch):
    st.fix_on_main()
    wt = st.tmp / "wt-b"
    git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    b_before = st.sha("feat/b")
    real = ship_stack_merge.pr_by_number

    def switch(number, repo):
        if number == 2:
            git(wt, "switch", "-q", "--detach")
        return real(number, repo)

    monkeypatch.setattr(ship_stack_merge, "pr_by_number", switch)
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "no longer has feat/b checked out" in out
    assert "Stopped at feat/b (#2)" in out
    assert "Left: feat/b, feat/c" in out
    assert re.search(RERUN, out)
    assert st.sha("feat/b") == b_before
    assert git(wt, "status", "--porcelain") == ""


@pytest.mark.parametrize("answer", [HANG, HARD], ids=["hang", "hard failure"])
def test_an_unreadable_git_common_dir_stops_the_push(st, capsys, monkeypatch, answer):
    st.fix_on_main()
    before = st.pushed()
    state = fail_git(monkeypatch, reads("--git-common-dir"), answer, phase="preflight")
    rc, out = update(capsys, "feat/c", "--push")
    assert state.get("hit")
    why = answer[2].removeprefix("fatal: ")
    assert_stopped(st, rc, out, before, "--git-common-dir", why)


def test_a_rebase_going_on_is_refused_before_anything_changes(st, capsys):
    st.fix_on_main()
    wt = st.tmp / "wt-b"
    git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    git(wt, "rebase", "-q", "--force-rebase", "-x", "false", "HEAD~1", check=False)
    assert git(wt, "branch", "--show-current") == ""
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "a rebase of feat/b is going on" in out
    assert st.refs() == refs


def test_a_dirty_worktree_is_refused_before_anything_changes(st, capsys):
    st.fix_on_main()
    wt = st.tmp / "wt-b"
    git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    Path(wt, "b.txt").write_text("edited\n")
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "uncommitted changes" in out and "feat/b" in out
    assert st.refs() == refs


def test_a_branch_behind_its_remote_branch_is_refused(st, capsys):
    st.fix_on_main()
    other = st.tmp / "other"
    git(st.tmp, "clone", "-q", str(st.origin), str(other))
    git(other, "switch", "-q", "feat/b")
    write(other, "more.txt", "more\n", "feat: more")
    git(other, "push", "-q", "origin", "feat/b")
    heads = st.heads()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "feat/b is behind origin/feat/b" in out
    assert st.heads() == heads


def test_push_is_plain_never_forced(st, capsys, monkeypatch):
    st.fix_on_main()
    calls = []
    real = ship_stack_push.run

    def spy(cmd, *a, **kw):
        if cmd[:2] == ["git", "push"] and not calls:
            gh_before.extend(st.calls())
        if cmd[:2] == ["git", "push"]:
            calls.append(list(cmd))
        return real(cmd, *a, **kw)

    gh_before = []
    monkeypatch.setattr(ship_stack_push, "run", spy)
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out
    assert calls == [["git", "push", "origin", b] for b in STACK]
    # every branch was checked before the first push
    checked = [c[c.index("--base") + 1] for c in gh_before if "--base" in c]
    assert checked == list(STACK)
    assert st.pushed() == {b: st.sha(b) for b in STACK}
    assert "--force" not in out


def test_push_goes_to_origin_only(st, capsys, monkeypatch):
    st.fix_on_main()
    git(st.work, "remote", "rename", "origin", "upstream")
    refs, before = st.refs(), st.pushed()
    pushes = []
    real = ship_stack_push.run

    def spy(cmd, *a, **kw):
        if cmd[:2] == ["git", "push"]:
            pushes.append(list(cmd))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(ship_stack_push, "run", spy)
    rc, out = update(capsys, "feat/c", "--push", "--remote", "upstream")
    assert rc == 1
    assert "pushes to origin only" in out
    assert st.refs() == refs and st.calls() == []
    # without --push the same remote is read and its push commands are printed
    rc, out = update(capsys, "feat/c", "--remote", "upstream")
    assert rc == 0, out
    assert push_lines(out) == [f"git push upstream {b}" for b in STACK]
    assert pushes == [] and st.pushed() == before


def test_up_to_date_stack_changes_nothing(st, capsys):
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 0
    assert st.refs() == refs
    assert out.count("up to date") == 3
    assert "Nothing to push" in out


def test_no_open_pull_request_on_the_top_branch(st, capsys):
    st.set_prs([])
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "no open pull request" in out


def test_gh_failing_is_not_taken_for_the_bottom(st, capsys):
    (st.gh / "fail").write_text("")
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 2
    assert "could not connect" in out
    assert st.refs() == refs


def test_a_name_that_is_not_a_branch_is_refused():
    for argv in (["update", "--", "-x"], ["update", "feat..x"]):
        with pytest.raises(SystemExit) as e:
            ship_stack.main(argv)
        assert e.value.code == 2


def test_the_rerun_command_matches_the_skills_allowed_tools_rule():
    text = (SHIP_DIR / "SKILL.md").read_text(encoding="utf-8")
    (rule,) = re.findall(r"Bash\((python3 \S*ship_stack\.py\" update) \*\)", text)
    prefix = rule.replace("${CLAUDE_SKILL_DIR}", str(SHIP_DIR)) + " "
    for args, options in (
        (SimpleNamespace(push=True, remote="origin"), "--push"),
        (SimpleNamespace(push=False, remote="upstream"), "--remote upstream"),
    ):
        cmd = ship_stack.rerun(args, "feat/c")
        assert cmd == f"{prefix}feat/c {options}"
        assert not re.search(r"[;&|`$<>\n]", cmd[len(prefix) :]), cmd


def other_clone(st):
    other = st.tmp / "other"
    if not other.exists():
        git(st.tmp, "clone", "-q", str(st.origin), str(other))
    return other


def test_a_base_holding_the_heads_remote_branch_is_the_wrong_direction(st, capsys):
    # feat/a took in origin/feat/b (not pushed); feat/b then got a commit of its
    # own, so only the remote-tracking head is in feat/a
    git(st.work, "switch", "-q", "feat/a")
    git(st.work, "merge", "-q", "--no-edit", "origin/feat/b")
    git(st.work, "switch", "-q", "feat/b")
    write(st.work, "more.txt", "more\n", "feat: more")
    git(st.work, "switch", "-q", "main")
    refs = st.refs()
    rc, out = update(capsys, "feat/b")
    assert rc == 1
    assert "wrong direction: feat/a already holds feat/b" in out and "#2" in out
    assert "git push" not in out and "Push them yourself" not in out
    assert st.refs() == refs


def test_a_worktree_whose_folder_is_gone_is_merged_in_a_temporary_one(st, capsys):
    import shutil

    st.fix_on_main()
    wt = st.tmp / "wt-b"
    git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    shutil.rmtree(wt)
    before = st.worktrees()
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.worktrees() == before  # keep the missing worktree registered
    assert "uncommitted changes" not in out
    assert st.holds("feat/b", "main") and st.holds("feat/c", "main")


def test_a_long_lived_branch_in_the_middle_is_the_bottom_and_said(st, capsys):
    git(st.work, "push", "-q", "origin", "feat/a:update-live-docs")
    st.set_prs([pr(1, "update-live-docs", "main"), pr(2, "feat/b", "update-live-docs")])
    rc, out = update(capsys, "feat/b")
    assert rc == 0, out
    assert "Stack, bottom-up: update-live-docs <- feat/b (#2)" in out
    assert (
        "Note: stopped at update-live-docs: it looks long-lived; its pull request "
        "#1 into main and those below are left alone"
    ) in out


def test_a_conflict_in_a_file_name_with_a_space_names_it_once(st, capsys):
    git(st.work, "switch", "-q", "feat/b")
    write(st.work, "my file.txt", "b's\n", "feat: my file")
    git(st.work, "push", "-q", "origin", "feat/b")
    git(st.work, "switch", "-q", "main")
    st.fix_on_main("my file.txt", "main's\n")
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    (stop,) = [line for line in out.splitlines() if line.startswith("STOP:")]
    assert stop.count("my file.txt") == 1 and "conflicts in 'my file.txt'" in stop


def test_a_pull_request_from_a_fork_does_not_shape_the_stack(st, capsys):
    st.fix_on_main()
    st.set_prs([*PRS, pr(9, "feat/c", "main", cross=True)])
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert "main <- feat/a (#1) <- feat/b (#2) <- feat/c (#3)" in out
    assert "#9" not in out


def test_a_fork_pull_request_on_the_bottom_does_not_extend_the_walk(st, capsys):
    git(st.work, "push", "-q", "origin", "main:evil")
    st.set_prs([pr(9, "feat/a", "evil", cross=True), *PRS[1:]])
    before = st.pushed()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out
    assert "Stack, bottom-up: feat/a <- feat/b (#2) <- feat/c (#3)" in out
    assert "evil" not in out and "#9" not in out
    assert st.pushed() == before


def test_a_branch_only_on_the_remote_is_merged_and_created(st, capsys):
    other = other_clone(st)
    git(other, "switch", "-q", "feat/a")
    write(other, "more.txt", "more\n", "feat: more on a")
    git(other, "push", "-q", "origin", "feat/a")
    git(st.work, "branch", "-q", "-D", "feat/a", "feat/b")
    rc, out = update(capsys, "feat/b")
    assert rc == 0, out
    assert st.holds("feat/b", "origin/feat/a")
    assert git(st.work, "log", "-1", "--format=%s", "feat/b") == (
        "Merge remote-tracking branch 'origin/feat/a' into feat/b"
    )
    assert git(st.work, "branch", "--list", "feat/a") == ""
    assert push_lines(out) == ["git push origin feat/b"]


def test_a_branch_diverged_from_its_remote_branch_is_refused(st, capsys):
    other = other_clone(st)
    git(other, "switch", "-q", "feat/b")
    write(other, "more.txt", "more\n", "feat: more")
    git(other, "push", "-q", "origin", "feat/b")
    git(st.work, "switch", "-q", "feat/b")
    write(st.work, "mine.txt", "mine\n", "feat: mine")
    git(st.work, "switch", "-q", "main")
    heads = st.heads()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "feat/b is diverged from origin/feat/b" in out
    assert st.heads() == heads


@pytest.mark.parametrize(
    "first, said",
    [
        (pr(1, "feat/a", "feat/c"), "#1 closes a loop: feat/c is already in"),
        (pr(1, "feat/a", "feat..x"), "#1 has a base that is not a branch name"),
    ],
)
def test_a_chain_that_cannot_be_a_stack_is_refused(st, capsys, first, said):
    st.set_prs([first, *PRS[1:]])
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert said in out
    assert st.refs() == refs


def test_a_stack_deeper_than_the_limit_is_refused(st, capsys, monkeypatch):
    monkeypatch.setattr(ship_stack_read, "DEPTH", 1)
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "more than 1 pull requests in one stack; nothing was changed" in out
    assert st.refs() == refs


def test_a_bottom_not_on_the_remote_is_refused(st, capsys):
    st.set_prs([pr(1, "feat/a", "gone"), *PRS[1:]])
    git(st.work, "branch", "-q", "gone", "main")
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "gone, the bottom of the stack, is not on origin; nothing was changed" in out
    assert st.refs() == refs


def test_a_push_fails_stops_there_and_a_rerun_pushes_the_rest(st, capsys):
    st.fix_on_main()
    hook = st.origin / "hooks" / "pre-receive"
    hook.write_text('#!/bin/sh\n! grep -q " refs/heads/feat/b$"\n')
    hook.chmod(0o755)
    before = st.pushed()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1
    assert "STOP: the push of feat/b to origin failed" in out
    assert "the branches above it were not pushed" in out
    assert "Done." not in out
    assert st.on_origin("feat/a") == st.sha("feat/a") != before["feat/a"]
    assert st.on_origin("feat/b") == before["feat/b"]
    assert st.on_origin("feat/c") == before["feat/c"]
    hook.unlink()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out
    assert st.pushed() == {b: st.sha(b) for b in STACK}


def test_a_fetch_fails_stops_before_anything_changes(st, capsys):
    git(st.work, "config", f"url.{st.tmp / 'missing.git'}.insteadOf", URL)
    git(st.work, "config", "--unset", f"url.{st.origin}.insteadOf")
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "git fetch origin failed" in out and "nothing was changed" in out
    assert st.refs() == refs


def test_a_wrong_direction_shown_only_after_a_merge_stops_and_pushes_nothing(
    st, capsys
):
    # feat/c, not built on feat/b, already landed in main: once main is merged
    # up, feat/b holds feat/c's head
    git(st.work, "switch", "-q", "-C", "feat/c", "main")
    write(st.work, "c2.txt", "c2\n", "feat: c on its own")
    git(st.work, "switch", "-q", "main")
    git(st.work, "merge", "-q", "--ff-only", "feat/c")
    git(st.work, "push", "-q", "-f", "origin", "main", "feat/c")
    before = st.pushed()
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1
    assert st.holds("feat/a", "main")
    assert "Stopped at feat/c (#3): merging feat/b into it: wrong direction" in out
    assert "Nothing was pushed: wrong direction: feat/b already holds feat/c" in out
    assert st.pushed() == before


def test_a_default_branch_other_than_main_is_read_from_gh(st, capsys):
    git(st.work, "branch", "-q", "-m", "main", "trunk")
    git(st.work, "push", "-q", "origin", "trunk")
    (st.gh / "default").write_text("trunk\n")
    st.set_prs([pr(1, "feat/a", "trunk"), *PRS[1:]])
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert "Stack, bottom-up: trunk <- feat/a (#1)" in out
    rc, out = update(capsys, "trunk")
    assert rc == 1 and "trunk is the default branch" in out


def test_an_answer_from_gh_that_cannot_be_read_stops(st, capsys):
    (st.gh / "garbage").write_text("repo view")
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 2
    assert "could not be read" in out
    assert st.refs() == refs


def test_cannot_verify_an_open_pull_request_without_its_head(st, capsys, monkeypatch):
    st.fix_on_main()
    before = st.pushed()
    guard = ship_stack_read.load_guard()
    guard.open_prs = lambda repo, branch: [{"number": 17, "headRefOid": None}]
    monkeypatch.setattr(ship_stack, "load_guard", lambda: guard)
    rc, out = update(capsys, "feat/c", "--push")
    assert_stopped(st, rc, out, before, "feat/a", "head")


def test_forks_cannot_hide_the_local_stack_head(st, capsys):
    st.set_prs([*(pr(i, "feat/c", "main", cross=True) for i in range(10, 30)), *PRS])
    st.fix_on_main()
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.holds("feat/c", "main")
