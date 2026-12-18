"""check_repo.py and tidy.py: merged branches left on GitHub and stacks of pull
requests that pile up are warnings, and tidy.py deletes only what is safe."""

import json
import os
import subprocess
import sys

import pytest
from check_fixtures import CHECK, KIT, check

sys.path.insert(0, str(KIT))
import check_repo  # noqa: E402

TIDY = KIT / "tidy.py"

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
state = json.load(open(os.environ["FAKE_GH_STATE"]))
with open(os.environ["FAKE_GH_STATE"] + ".calls", "a") as f:
    f.write(json.dumps(args) + "\n")
if args[:2] == ["repo", "view"]:
    print(json.dumps({"nameWithOwner": "o/r", "deleteBranchOnMerge": state["auto"],
                      "defaultBranchRef": {"name": "main"}}))
elif args[:2] == ["pr", "list"]:
    print(json.dumps(state[args[args.index("--state") + 1]]))
elif args[:2] == ["api", "--paginate"]:
    for name, sha in state["branches"].items():
        print(f"{name}\t{sha}")
elif args[:3] == ["api", "-X", "DELETE"]:
    if args[3].endswith("/locked"):
        sys.exit("HTTP 422: Reference cannot be deleted")
else:
    sys.exit("fake gh: " + " ".join(args))
"""


def pr(number, head, base="main", oid=None, cross=False):
    return {
        "number": number,
        "headRefName": head,
        "headRefOid": oid or f"{number:040d}",
        "baseRefName": base,
        "isCrossRepository": cross,
    }


def tip(number):
    return f"{number:040d}"


@pytest.fixture
def repo(tmp_path):
    """A git checkout whose origin is on GitHub, a fake gh and its state."""
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    subprocess.run(
        ["git", "-C", str(work), "remote", "add", "origin", "https://github.com/o/r"],
        check=True,
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    state = tmp_path / "gh.json"

    def set_state(auto=True, open_=(), merged=(), branches=None):
        state.write_text(
            json.dumps(
                {
                    "auto": auto,
                    "open": list(open_),
                    "merged": list(merged),
                    "branches": branches or {"main": "f" * 40},
                }
            )
        )

    set_state()
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_GH_STATE": str(state),
    }
    return {
        "work": work,
        "env": env,
        "set": set_state,
        "calls": state.parent / "gh.json.calls",
    }


def calls(repo):
    path = repo["calls"]
    if not path.exists():
        return []
    made = [json.loads(x) for x in path.read_text().splitlines()]
    return [c for c in made if c[0] in ("repo", "pr", "api")]


def tidy(repo, *args):
    p = subprocess.run(
        [sys.executable, str(TIDY), *args],
        capture_output=True,
        text=True,
        cwd=repo["work"],
        env=dict(os.environ, **repo["env"]),
    )
    return p.returncode, p.stdout + p.stderr


def test_a_merged_branch_goes_only_when_nothing_needs_it():
    merged = [
        pr(1, "feat/1-done"),
        pr(2, "feat/2-moved-on"),
        pr(3, "feat/3-base-of-open"),
        pr(4, "release/1.2"),
        pr(5, "main"),
        pr(6, "feat/6-gone"),
    ]
    tips = {
        "feat/1-done": tip(1),
        "feat/2-moved-on": "e" * 40,
        "feat/3-base-of-open": tip(3),
        "release/1.2": tip(4),
        "main": tip(5),
    }
    open_prs = [pr(7, "feat/7-next", base="feat/3-base-of-open")]
    assert check_repo.stale_branches(tips, merged, open_prs, "main") == [
        ("feat/1-done", 1)
    ]


def test_the_longest_stack_is_named_by_its_bottom():
    open_prs = [
        pr(10, "a", "main"),
        pr(11, "b", "a"),
        pr(12, "c", "b"),
        pr(13, "x", "gone-feature"),
        pr(14, "loop-1", "loop-2"),
        pr(15, "loop-2", "loop-1"),
        pr(16, "r", "release/2"),
    ]
    assert check_repo.longest_stack(open_prs, "main") == (5, 10, 3)
    assert check_repo.longest_stack([pr(10, "a")], "main") == (0, 0, 0)


def test_the_warnings_name_counts_and_the_bottom_pr(kit, repo):
    stack = [pr(20, "s0")] + [pr(21 + i, f"s{i + 1}", f"s{i}") for i in range(11)]
    repo["set"](
        auto=False,
        open_=stack,
        merged=[pr(1, "feat/1-done"), pr(2, "feat/2-done")],
        branches={"main": "f" * 40, "feat/1-done": tip(1), "feat/2-done": tip(2)},
    )
    rc, out = check(kit, cwd=repo["work"], env=repo["env"])
    assert rc == 0, out
    assert "[warn] o/r keeps the branches of merged pull requests" in out
    assert "gh repo edit o/r --delete-branch-on-merge" in out
    assert "[warn] 2 branches of merged pull requests left on GitHub" in out
    assert "/kit tidy" in out
    assert (
        "[warn] 11 open pull requests stacked on feature branches (more than 10); "
        "the longest stack (12) starts at #20" in out
    )
    assert "[fail]" not in out


def test_a_tidy_repository_is_quiet(kit, repo):
    stack = [pr(20, "s0")] + [pr(21 + i, f"s{i + 1}", f"s{i}") for i in range(10)]
    repo["set"](open_=stack, merged=[pr(1, "feat/1-done")])
    rc, out = check(kit, cwd=repo["work"], env=repo["env"])
    assert rc == 0, out
    assert "pull requests" not in out and "repository not checked" not in out


@pytest.mark.parametrize(
    "args, env",
    [(("--quick",), {}), (("--no-remote",), {}), ((), {"PIPELINEKIT_REPO_CHECK": "0"})],
)
def test_quick_offline_or_switched_off_asks_nothing(kit, repo, args, env):
    repo["set"](auto=False)
    rc, out = check(kit, *args, cwd=repo["work"], env=dict(repo["env"], **env))
    assert "keeps the branches" not in out
    assert calls(repo) == []


def test_tidy_lists_then_deletes_only_safe_branches(repo):
    repo["set"](
        open_=[pr(9, "feat/9-next", base="feat/3-base")],
        merged=[pr(1, "feat/1-done"), pr(3, "feat/3-base"), pr(4, "fork", cross=True)],
        branches={
            "main": "f" * 40,
            "feat/1-done": tip(1),
            "feat/3-base": tip(3),
            "fork": tip(4),
        },
    )
    rc, out = tidy(repo, "list")
    assert rc == 0 and "feat/1-done (#1 merged)" in out and "1 to delete in o/r." in out
    assert not [c for c in calls(repo) if "DELETE" in c]
    rc, out = tidy(repo, "delete")
    assert rc == 0, out
    deleted = [c[3] for c in calls(repo) if c[:3] == ["api", "-X", "DELETE"]]
    assert deleted == ["repos/o/r/git/refs/heads/feat/1-done"]
    assert "Deleted feat/1-done (#1 merged)." in out


def test_tidy_says_what_it_could_not_delete(repo):
    repo["set"](merged=[pr(1, "locked")], branches={"locked": tip(1)})
    rc, out = tidy(repo, "delete")
    assert rc == 1 and "Could not delete locked: HTTP 422" in out


def test_tidy_takes_only_list_or_delete(repo):
    assert tidy(repo)[0] == 2 and tidy(repo, "delete", "x")[0] == 2
    assert calls(repo) == []
    assert CHECK.exists()
