"""ship_stack.py update: bring a stack of pull requests up to date, bottom-up.

Each test builds a throwaway stack (main <- feat/a <- feat/b <- feat/c) with a
local bare remote and a fake gh on PATH that answers from a JSON file.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SHIP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHIP_DIR))
import ship_stack  # noqa: E402

COMMIT_MSG = SHIP_DIR.parents[1] / "git-hooks" / "commit-msg"

FAKE_GH = r"""#!/usr/bin/env python3
import json
import os
import sys

d = os.environ["FAKE_GH_DIR"]
args = sys.argv[1:]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\n")
if os.path.exists(os.path.join(d, "fail")):
    sys.exit("gh: could not connect to api.github.com")
with open(os.path.join(d, "prs.json")) as f:
    prs = json.load(f)
if args[:2] == ["pr", "view"]:
    key = args[2]
    fields = args[args.index("--json") + 1].split(",")
    for pr in prs:
        if key in (pr["headRefName"], str(pr["number"])):
            print(json.dumps({k: pr[k] for k in fields if k in pr}))
            sys.exit()
    sys.exit('no pull requests found for branch "' + key + '"')
sys.exit("fake gh: unexpected call " + " ".join(args))
"""

STACK = ("feat/a", "feat/b", "feat/c")


def pr(number, head, base, state="OPEN"):
    return {"number": number, "state": state, "headRefName": head, "baseRefName": base}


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
        for key, value in {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@e",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@e",
            "FAKE_GH_DIR": str(self.gh),
            "PIPELINEKIT_STATE_DIR": str(tmp / "state"),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        }.items():
            monkeypatch.setenv(key, value)
        self.origin = tmp / "origin.git"
        git(tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.work = tmp / "work"
        git(tmp, "init", "-q", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(self.origin))
        write(self.work, "base.txt", "base\n", "feat: base")
        for parent, branch in zip(("main",) + STACK[:-1], STACK, strict=True):
            git(self.work, "switch", "-q", "-c", branch, parent)
            name = branch.split("/")[1] + ".txt"
            write(self.work, name, branch + "\n", f"feat: add {name}")
        git(self.work, "switch", "-q", "main")
        git(self.work, "push", "-q", "origin", "main", *STACK)
        monkeypatch.chdir(self.work)

    def set_prs(self, prs):
        (self.gh / "prs.json").write_text(json.dumps(prs))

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
        return git(self.work, "for-each-ref", "--format=%(refname) %(objectname)")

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


@pytest.fixture
def st(tmp_path, monkeypatch):
    return Stack(tmp_path, monkeypatch)


def update(capsys, *args):
    rc = ship_stack.main(["update", *args])
    out = capsys.readouterr()
    return rc, out.out + out.err


def test_merges_each_base_into_its_head_bottom_up(st, capsys):
    st.fix_on_main()
    main = st.sha("main")
    before = {b: st.sha(b) for b in STACK}
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.sha("main") == main
    for base, head in zip(("main",) + STACK[:-1], STACK, strict=True):
        assert st.holds(head, base), f"{head} lacks {base}"
        assert not st.holds(base, head), f"{base} took in {head}: wrong direction"
        assert git(st.work, "log", "-1", "--format=%P", head).split()[0] == before[head]
    assert (
        git(st.work, "log", "-1", "--format=%s", "feat/a")
        == "Merge branch 'main' into feat/a"
    )
    assert git(st.work, "log", "-1", "--format=%s", "feat/c") == (
        "Merge branch 'feat/b' into feat/c"
    )
    # nothing pushed; the commands to push are printed, bottom-up
    assert st.on_origin("feat/a") == before["feat/a"]
    pushes = [line.strip() for line in out.splitlines() if "git push" in line]
    assert pushes == [f"git push origin {b}" for b in STACK]
    assert "--force" not in out and "+feat" not in out
    assert len(st.worktrees()) == 1
    assert git(st.work, "branch", "--show-current") == "main"


def test_the_order_comes_from_the_pull_requests_down_to_a_branch_without_one(
    st, capsys
):
    st.fix_on_main()
    st.set_prs([pr(9, "main", "release/1.0", "MERGED"), *PRS])
    rc, out = update(capsys, "feat/b")
    assert rc == 0, out
    assert st.holds("feat/b", "main")
    assert not st.holds("feat/c", "feat/b")
    calls = [json.loads(x) for x in (st.gh / "calls.jsonl").read_text().splitlines()]
    viewed = [c[2] for c in calls if c[:2] == ["pr", "view"]]
    assert viewed[:3] == ["feat/b", "feat/a", "main"]
    assert "main <- feat/a (#1) <- feat/b (#2)" in out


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
    assert st.refs() == refs
    assert len(st.worktrees()) == 1


def test_a_pull_request_whose_head_is_not_the_branch_asked_for_is_refused(
    st, capsys, monkeypatch
):
    st.fix_on_main()
    real = ship_stack.pr_view

    def other(key, cwd):
        found = real(key, cwd)
        return dict(found, head="feat/x") if key == "feat/b" else found

    monkeypatch.setattr(ship_stack, "pr_view", other)
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "feat/x" in out and "#2" in out
    assert st.refs() == refs


def test_a_base_changed_on_github_since_the_order_was_read_stops(
    st, capsys, monkeypatch
):
    st.fix_on_main()
    real = ship_stack.pr_view
    seen = []

    def moved(key, cwd):
        found = real(key, cwd)
        seen.append(key)
        if key == "1" and found:
            found = dict(found, base="feat/z")
        return found

    monkeypatch.setattr(ship_stack, "pr_view", moved)
    refs = st.refs()
    rc, out = update(capsys, "feat/c")
    assert rc == 1
    assert "#1" in out and "feat/z" in out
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
    assert "ship_stack.py update feat/c --push" in out
    assert len(st.worktrees()) == 1
    # what merged before the conflict was pushed; the rest was not
    assert st.on_origin("feat/a") == st.sha("feat/a")
    assert st.on_origin("feat/b") == b_before


def test_a_rerun_after_resolving_by_hand_continues(st, capsys):
    st.fix_on_main("b.txt", "main's b\n")
    rc, _ = update(capsys, "feat/c")
    assert rc == 1
    a_after = st.sha("feat/a")
    git(st.work, "switch", "-q", "feat/b")
    git(st.work, "merge", "-q", "--no-edit", "feat/a", check=False)
    Path(st.work, "b.txt").write_text("both\n")
    git(st.work, "add", "b.txt")
    git(st.work, "commit", "-q", "--no-edit")
    b_resolved = st.sha("feat/b")
    rc, out = update(capsys, "feat/c")
    assert rc == 0, out
    assert st.sha("feat/a") == a_after
    assert st.sha("feat/b") == b_resolved
    assert st.holds("feat/c", "feat/b")
    assert "feat/a (#1): up to date with main" in out
    rc, out = update(capsys, "feat/c")
    assert rc == 0
    assert out.count("up to date") == 3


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
    real = ship_stack.run

    def spy(cmd, *a, **kw):
        calls.append(list(cmd))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(ship_stack, "run", spy)
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 0, out
    pushes = [c for c in calls if c[:2] == ["git", "push"]]
    assert pushes == [["git", "push", "origin", b] for b in STACK]
    for b in STACK:
        assert st.on_origin(b) == st.sha(b)
    assert "--force" not in out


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
    with pytest.raises(SystemExit):
        ship_stack.main(["update", "--", "-x"])
    with pytest.raises(SystemExit):
        ship_stack.main(["update", "feat..x"])
