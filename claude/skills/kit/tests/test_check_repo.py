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
def named():
    return args[args.index("-R") + 1] if "-R" in args else None
if args[:2] == ["repo", "view"]:
    if args[2] != "o/r":
        sys.exit("fake gh: repo view without o/r")
    print(json.dumps({"nameWithOwner": "o/r", "deleteBranchOnMerge": state["auto"],
                      "defaultBranchRef": {"name": "main"}}))
elif args == ["repo", "edit", "o/r", "--delete-branch-on-merge"]:
    if state["edit_error"]:
        sys.exit(state["edit_error"])
    state["auto"] = True
    with open(os.environ["FAKE_GH_STATE"], "w") as f:
        json.dump(state, f)
elif args[:2] == ["pr", "list"]:
    if named() != "o/r":
        sys.exit("fake gh: pr list without -R o/r")
    print(json.dumps(state[args[args.index("--state") + 1]]))
elif args[:2] == ["api", "--paginate"]:
    for name, sha in state["branches"].items():
        print(f"{name}\t{sha}\t{str(name in state['protected']).lower()}")
elif args[0] == "api" and args[1].startswith("repos/o/r/git/ref/heads/"):
    name = args[1].split("/heads/")[1]
    if name == "missing":
        sys.exit("HTTP 404")
    assert args[2:] == ["-q", ".object.sha"]
    print("changed" if name == "moved" else state["branches"][name])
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
    for name, url in (
        ("origin", "https://github.com/o/r.git"),
        ("upstream", "git@github.com:up/r.git"),
    ):
        subprocess.run(["git", "-C", str(work), "remote", "add", name, url], check=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    state = tmp_path / "gh.json"

    def set_state(
        auto=True, open_=(), merged=(), branches=None, protected=(), edit_error=""
    ):
        state.write_text(
            json.dumps(
                {
                    "auto": auto,
                    "edit_error": edit_error,
                    "open": list(open_),
                    "merged": list(merged),
                    "branches": branches or {"main": "f" * 40},
                    "protected": list(protected),
                }
            )
        )

    set_state()
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_GH_STATE": str(state),
        "PIPELINEKIT_STATE_DIR": str(tmp_path / "state"),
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
        pr(7, "feat/7-fork-base"),
        pr(8, "develop"),
        pr(9, "feat/9-guarded"),
        pr(19, "feat/19-into-develop", base="develop"),
    ]
    tips = {
        "feat/1-done": tip(1),
        "feat/2-moved-on": "e" * 40,
        "feat/3-base-of-open": tip(3),
        "release/1.2": tip(4),
        "main": tip(5),
        "feat/7-fork-base": tip(7),
        "develop": tip(8),
        "feat/9-guarded": tip(9),
    }
    open_prs = [
        pr(17, "feat/17-next", base="feat/3-base-of-open"),
        pr(18, "patch-1", base="feat/7-fork-base", cross=True),
    ]
    assert check_repo.stale_branches(
        tips, merged, open_prs, "main", {"feat/9-guarded"}
    ) == [("feat/1-done", 1)]


def test_the_longest_stack_is_named_by_its_bottom():
    open_prs = [
        pr(10, "a", "main"),
        pr(11, "b", "a"),
        pr(12, "c", "b"),
        pr(13, "x", "gone-feature"),
        pr(14, "loop-1", "loop-2"),
        pr(15, "loop-2", "loop-1"),
        pr(16, "r", "release/2"),
        pr(17, "patch", "c", cross=True),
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
    assert "/kit protect" in out
    assert "gh repo edit o/r --delete-branch-on-merge" in out
    assert not [c for c in calls(repo) if c[:2] == ["repo", "edit"]]
    assert "[warn] 2 branches of merged pull requests left on GitHub" in out
    assert "/kit tidy" in out
    assert (
        "[warn] 11 open pull requests stacked on feature branches (more than 10); "
        "the longest stack (12) starts at #20" in out
    )
    assert "[fail]" not in out


def test_protect_enables_auto_delete_for_origin_once(kit, repo):
    repo["set"](auto=False)
    rc, out = tidy(repo, "protect")
    assert rc == 0 and "o/r" in out, out
    rc, out = check(kit, cwd=repo["work"], env=repo["env"])
    assert rc == 0 and "keeps the branches" not in out, out
    rc, out = tidy(repo, "protect")
    assert rc == 0 and "already" in out, out
    edits = [c for c in calls(repo) if c[:2] == ["repo", "edit"]]
    assert edits == [["repo", "edit", "o/r", "--delete-branch-on-merge"]]


def test_protect_reports_a_refused_edit(repo):
    repo["set"](auto=False, edit_error="HTTP 403: Forbidden")
    rc, out = tidy(repo, "protect")
    assert rc == 1 and "HTTP 403" in out, out


def test_protect_leaves_an_unknown_setting_alone(repo):
    repo["set"](auto=None)
    rc, out = tidy(repo, "protect")
    assert rc != 0 and "o/r" in out, out
    assert not [c for c in calls(repo) if c[:2] == ["repo", "edit"]]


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
    assert out.rstrip().endswith(f"python3 {TIDY} delete feat/1-done")
    assert not [c for c in calls(repo) if "DELETE" in c]
    rc, out = tidy(repo, "delete", "feat/1-done", "feat/3-base", "main")
    assert rc == 1, out
    assert "Skipped feat/3-base: not a merged branch" in out
    assert "Skipped main: not a merged branch" in out
    deleted = [c[3] for c in calls(repo) if c[:3] == ["api", "-X", "DELETE"]]
    assert deleted == ["repos/o/r/git/refs/heads/feat/1-done"]
    assert "Deleted feat/1-done (#1 merged)." in out


def test_tidy_skips_a_protected_branch_and_a_name_gone_from_the_list(repo):
    repo["set"](
        merged=[pr(1, "feat/1-done")],
        branches={"main": "f" * 40, "feat/1-done": tip(1)},
        protected=["feat/1-done"],
    )
    rc, out = tidy(repo, "list")
    assert rc == 0 and "No branches of merged pull requests left" in out
    rc, out = tidy(repo, "delete", "feat/1-done", "it's-$x")
    assert rc == 1 and "Skipped feat/1-done" in out and "Skipped it's-$x" in out
    assert not [c for c in calls(repo) if "DELETE" in c]


def test_the_origin_names_the_repository():
    for url in (
        "https://github.com/o/r",
        "https://github.com/o/r.git/",
        "git@GitHub.com:o/r.git",
        "ssh://git@ssh.github.com:443/o/r.git",
    ):
        assert check_repo.ORIGIN.search(url).groups() == ("o", "r"), url
    for url in (
        "https://notgithub.com/o/r",
        "https://gitlab.com/o/r",
        "https://git.corp/mirrors/github.com/o/r.git",
        "/srv/github.com/o/r",
        "file:///srv/github.com/o/r",
        "https://github.com@evil.com/o/r",
    ):
        assert check_repo.ORIGIN.search(url) is None, url


def test_tidy_says_what_it_could_not_delete(repo):
    repo["set"](merged=[pr(1, "locked")], branches={"locked": tip(1)})
    rc, out = tidy(repo, "delete", "locked")
    assert rc == 1 and "Could not delete locked: HTTP 422" in out


def test_tidy_rejects_missing_or_unexpected_arguments(repo):
    assert tidy(repo)[0] == 2 and tidy(repo, "delete")[0] == 2
    assert tidy(repo, "protect", "other/repo")[0] == 2
    assert tidy(repo, "remove", "x")[0] == 2
    assert calls(repo) == []
    assert CHECK.exists()


def test_a_repository_gh_cannot_read_is_info_only(kit, repo):
    repo["set"](auto=False)
    (repo["work"] / ".." / "bin" / "gh").write_text(
        "#!/bin/sh\necho 'HTTP 401' >&2\nexit 1\n"
    )
    rc, out = check(kit, cwd=repo["work"], env=repo["env"])
    assert "[info] repository not checked: gh repo view failed: HTTP 401" in out
    assert "[fail]" not in out and "keeps the branches" not in out


def test_too_many_open_pull_requests_deletes_nothing(repo, monkeypatch):
    monkeypatch.setattr(check_repo, "OPEN_LIMIT", 2)
    repo["set"](
        open_=[pr(7, "a"), pr(8, "b")],
        merged=[pr(1, "feat/1-done")],
        branches={"main": "f" * 40, "feat/1-done": tip(1)},
    )
    monkeypatch.chdir(repo["work"])
    for key, value in repo["env"].items():
        monkeypatch.setenv(key, value)
    found, error = check_repo.survey()
    assert found == {} and "2 or more open pull requests" in error


def test_delete_rechecks_each_tip_immediately_before_deleting(repo):
    names = ["first", "moved", "missing", "last"]
    repo["set"](
        merged=[pr(i, name) for i, name in enumerate(names, 1)],
        branches={name: tip(i) for i, name in enumerate(names, 1)},
    )
    rc, out = tidy(repo, "delete", *names)
    assert rc == 1 and "Skipped moved" in out and "Skipped missing" in out
    assert [arg for c in calls(repo) for arg in c if "/git/ref" in arg] == [
        "repos/o/r/git/ref/heads/first",
        "repos/o/r/git/refs/heads/first",
        "repos/o/r/git/ref/heads/moved",
        "repos/o/r/git/ref/heads/missing",
        "repos/o/r/git/ref/heads/last",
        "repos/o/r/git/refs/heads/last",
    ]


def test_full_check_caches_one_day_but_tidy_reads_live(kit, repo, tmp_path):
    state = tmp_path / "state"
    env = repo["env"]
    env["PIPELINEKIT_STATE_DIR"] = str(state)

    def report():
        rc, out = check(kit, cwd=repo["work"], env=env)
        assert rc == 0, out
        return out

    repo["set"](auto=False, open_=[pr(2, "child", "parent")])
    assert "keeps the branches" in report()
    first = calls(repo)
    repo["set"](merged=[pr(3, "new")], branches={"new": tip(3)})
    env["PIPELINEKIT_STACK_LIMIT"] = "0"
    assert "stacked on feature branches" in report()
    assert calls(repo) == first
    assert "new (#3 merged)" in tidy(repo, "list")[1]
    (path,) = state.glob("repository-*.json")
    record = json.loads(path.read_text())
    record["checked_at"] -= 86400
    path.write_text(json.dumps(record))
    assert "1 branch of merged pull requests" in report()
    path.write_text("{")
    repo["set"](auto=False)
    assert "keeps the branches" in report()
    subprocess.run(
        ["git", "remote", "set-url", "origin", "https://github.com/o/other"],
        cwd=repo["work"],
        check=True,
    )
    assert "repository not checked" in report()


def test_skill_description_covers_cleanup_and_stacks():
    lines = (KIT / "SKILL.md").read_text(encoding="utf-8").splitlines()
    description = next(line for line in lines if line.startswith("description:"))
    assert "merged branches" in description and "stacks" in description


@pytest.mark.parametrize("action", ["protect", "delete"])
def test_changes_clear_cached_warnings(kit, repo, action):
    if action == "protect":
        repo["set"](auto=False)
        warning = "keeps the branches"
        args = ["protect"]
    else:
        repo["set"](merged=[pr(1, "done")], branches={"done": tip(1)})
        warning = "1 branch of merged pull requests"
        args = ["delete", "done", "unknown"]
    assert warning in check(kit, cwd=repo["work"], env=repo["env"])[1]
    result = tidy(repo, *args)
    if action == "delete":
        assert result[0] == 1 and "Deleted done" in result[1]
        repo["set"]()
    else:
        assert result[0] == 0
    rc, out = check(kit, cwd=repo["work"], env=repo["env"])
    assert rc == 0 and warning not in out


def test_cache_must_name_the_origin(repo, monkeypatch):
    monkeypatch.chdir(repo["work"])
    for key, value in repo["env"].items():
        monkeypatch.setenv(key, value)
    repo["set"](auto=False)
    assert check_repo.repository_summary()[0]["repo"] == "o/r"
    path = repo["work"].parent / "state"
    (record,) = path.glob("repository-*.json")
    data = json.loads(record.read_text())
    data["repo"] = "other/repo"
    record.write_text(json.dumps(data))
    assert check_repo.repository_summary()[0]["repo"] == "o/r"


def test_protect_checks_live_setting_before_asking(repo, monkeypatch):
    monkeypatch.chdir(repo["work"])
    for key, value in repo["env"].items():
        monkeypatch.setenv(key, value)
    assert check_repo.repository_summary()[0]["auto_delete"] is True
    repo["set"](auto=False)
    assert check_repo.repository_summary()[0]["auto_delete"] is True
    before = len(calls(repo))
    rc, out = tidy(repo, "protect-status")
    assert rc == 0 and "off for o/r" in out
    assert [c[:2] for c in calls(repo)[before:]] == [["repo", "view"]]
    skill = (KIT / "SKILL.md").read_text()
    assert 'tidy.py" protect-status' in skill.split("## Automatic branch deletion")[1]
