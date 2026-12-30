"""`ship.py combined`: the open stack merged on a throwaway branch and checked,
and the gate that holds a release until that passed on its head."""

import json
from pathlib import Path

import pytest
import ship_combined
from ship_fixtures import BRANCH, gates, last_line

RELEASE = "release/v1"
MODULE = Path(__file__).resolve().parents[1] / "ship_combined.py"
CHECK = (
    "import pathlib, sys\n"
    "pathlib.Path('ran.txt').write_text('yes')\n"
    "sys.exit(1 if pathlib.Path('bad.txt').exists() else 0)\n"
)


def put(sb, branch, start, files, subject):
    sb.git("checkout", "-q", "-B", branch, start)
    for rel, text in files.items():
        path = sb.work / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        sb.git("add", "--", rel)
    sb.git("commit", "-q", "-m", subject)
    sb.git("push", "-q", "-f", "origin", branch)
    return sb.head()


def open_pr(sb, number, head, base, sha, fork=False, draft=False, login="me"):
    sb.git("push", "-q", "-f", "origin", f"{sha}:refs/pull/{number}/head")
    return {
        "number": number,
        "headRefName": head,
        "baseRefName": base,
        "headRefOid": sha,
        "isCrossRepository": fork,
        "isDraft": draft,
        "author": {"login": login},
    }


def stack(sb, c_files=None, b_files=None, release_files=None):
    """release/v1 <- #11 <- #12 and #13 on release/v1; the checkout on #12."""
    files = {"CLAUDE.md": "# Rules\n\nChecks: `python3 check.py`\n", "check.py": CHECK}
    rel = put(sb, RELEASE, "main", {**files, **(release_files or {})}, "chore: v1")
    a = put(sb, "feat/11-a", RELEASE, {"a.txt": "a\n"}, "feat: a")
    b = put(sb, "feat/12-b", "feat/11-a", b_files or {"b.txt": "b\n"}, "feat: b")
    c = put(sb, "feat/13-c", RELEASE, c_files or {"c.txt": "c\n"}, "feat: c")
    prs = [
        open_pr(sb, 11, "feat/11-a", RELEASE, a),
        open_pr(sb, 12, "feat/12-b", "feat/11-a", b),
        open_pr(sb, 13, "feat/13-c", RELEASE, c),
    ]
    sb.git("checkout", "-q", "feat/12-b")
    sb.state(open_prs=prs)
    return rel, prs


def remote_refs(sb):
    return sb.git("ls-remote", str(sb.tmp / "origin.git"))


def leftovers(sb):
    return sb.git("branch", "--list", "ship-combined/*"), sb.git("worktree", "list")


def record(sb):
    path = sb.work / "docs" / "uat" / "combined-release-v1.json"
    return json.loads(path.read_text())


def merged(done):
    return [x for x in done.stdout.splitlines() if x.startswith("merged #")]


def test_the_stack_is_merged_bottom_up_and_passes(sb):
    rel, prs = stack(sb)
    before = remote_refs(sb)
    done = sb.ship("combined")
    assert done.returncode == 0, done.stdout + done.stderr
    assert merged(done) == [
        "merged #11 (feat/11-a)",
        "merged #13 (feat/13-c)",
        "merged #12 (feat/12-b)",
    ]
    assert last_line(done) == (
        f"Combined: {RELEASE} + 3 PRs passed (python3 check.py)."
    )
    data = record(sb)
    assert data["result"] == "pass" and data["release_sha"] == rel
    assert [p["sha"] for p in data["prs"]] == [prs[0]["headRefOid"],
                                               prs[2]["headRefOid"],
                                               prs[1]["headRefOid"]]  # fmt: skip
    assert remote_refs(sb) == before
    assert leftovers(sb)[0] == ""
    assert "ship-combined" not in leftovers(sb)[1]
    assert not (sb.work / "ran.txt").exists()


def test_a_conflict_names_the_pull_request_and_cleans_up(sb):
    stack(sb, b_files={"x.txt": "b\n"}, c_files={"x.txt": "c\n"})
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 1, done.stdout + done.stderr
    assert last_line(done) == (
        "Not combined: #12 (feat/12-b) conflicts with the stack below it: x.txt."
    )
    assert leftovers(sb)[0] == ""
    assert "ship-combined" not in leftovers(sb)[1]
    assert record(sb)["result"] == "fail"


def test_a_failing_check_names_the_pull_request_that_broke_it(sb):
    stack(sb, c_files={"bad.txt": "x\n"})
    done = sb.ship("combined")
    assert done.returncode == 1
    assert last_line(done) == (
        "Not combined: check failed after merging #13 (feat/13-c): python3 check.py."
    )
    assert leftovers(sb)[0] == ""


def test_a_check_that_fails_on_the_release_itself(sb):
    stack(sb, release_files={"bad.txt": "x\n"})
    done = sb.ship("combined")
    assert done.returncode == 1
    assert last_line(done).endswith(f"on {RELEASE} itself: python3 check.py.")


def test_the_stack_can_start_after_two_hundred_unrelated_pull_requests(sb):
    _, prs = stack(sb)
    unrelated = [
        dict(prs[0], number=n, headRefName=f"feat/{n}", baseRefName="other")
        for n in range(100, 300)
    ]
    sb.state(open_prs=[*unrelated, *prs])
    done = sb.ship("combined")
    assert done.returncode == 0, done.stdout
    assert [p["number"] for p in record(sb)["prs"]] == [11, 13, 12]


def test_an_incomplete_list_cannot_pass_even_with_an_explicit_release(sb):
    _, prs = stack(sb)
    unrelated = [
        dict(prs[0], number=n, headRefName=f"feat/{n}", baseRefName="other")
        for n in range(100, 200)
    ]
    sb.state(open_prs=[*unrelated, *prs], incomplete=True)
    done = sb.ship("combined", "--release", RELEASE)
    assert done.returncode == 2, done.stdout
    assert "incomplete" in last_line(done)
    assert not (sb.work / "docs" / "uat").exists()


def test_a_missing_base_cannot_silently_drop_a_pull_request(sb):
    _, prs = stack(sb)
    prs[2]["baseRefName"] = None
    sb.state(open_prs=prs)
    done = sb.ship("combined")
    assert done.returncode == 2, done.stdout
    assert "unreadable" in last_line(done)
    assert not merged(done)


def test_other_authors_drafts_and_same_named_fork_heads_all_go_in(sb):
    _, prs = stack(sb)
    prs[0].update(author={"login": "alice"}, isDraft=True)
    fork = open_pr(sb, 14, "feat/11-a", RELEASE, prs[2]["headRefOid"], fork=True)
    sb.state(open_prs=[*prs, fork], user_error="no login")
    done = sb.ship("combined")
    assert done.returncode == 0, done.stdout
    assert "to merge: #11 (feat/11-a) by alice, draft" in done.stdout
    assert "to merge: #14 (feat/11-a) by me, fork" in done.stdout
    assert [p["number"] for p in record(sb)["prs"]] == [11, 13, 14, 12]


def test_a_fork_can_break_the_checks_but_cannot_be_a_local_base(sb):
    _, prs = stack(sb, c_files={"bad.txt": "bad\n"})
    prs[2]["isCrossRepository"] = True
    unrelated = sb.pr(baseRefName="feat/13-c")
    sb.state(open_prs=[*prs, unrelated])
    done = sb.ship("combined")
    assert done.returncode == 1, done.stdout
    assert last_line(done) == (
        "Not combined: check failed after merging #13 (feat/13-c): python3 check.py."
    )
    assert record(sb)["result"] == "fail"
    assert "#7 " not in done.stdout


def test_a_branch_that_heads_no_pull_request_needs_a_release(sb):
    stack(sb)
    sb.git("checkout", "-q", "-b", "feat/99-x")
    done = sb.ship("combined")
    assert done.returncode == 2, done.stdout
    assert last_line(done) == (
        "Not combined: feat/99-x heads no open pull request: name the release "
        "branch with --release BRANCH."
    )
    assert not (sb.work / "docs" / "uat").exists()


def test_what_a_check_wrote_does_not_block_a_later_merge(sb):
    stack(sb, c_files={"ran.txt": "tracked\n", "bad.txt": "x\n"})
    done = sb.ship("combined")
    assert done.returncode == 1, done.stdout
    assert last_line(done) == (
        "Not combined: check failed after merging #13 (feat/13-c): python3 check.py."
    )


def test_a_killed_run_is_cleaned_up_by_the_next(sb):
    import os
    import subprocess

    stack(sb)
    gone = subprocess.Popen(["true"])
    gone.wait()
    tmpdir = sb.tmp / "tmpdir"
    dead = tmpdir / f"ship-combined-{gone.pid}-old"
    live = tmpdir / f"ship-combined-{os.getpid()}-now"
    sb.git(
        "worktree", "add", "-q", "-b", "ship-combined/dead", str(dead / "work"), RELEASE
    )
    sb.git(
        "worktree", "add", "-q", "-b", "ship-combined/live", str(live / "work"), RELEASE
    )
    sb.git("branch", "ship-combined/orphan", RELEASE)
    done = sb.ship("combined")
    assert done.returncode == 0, done.stdout
    assert leftovers(sb)[0] == "+ ship-combined/live"
    assert not dead.exists() and live.exists()
    assert str(dead) not in leftovers(sb)[1]


def test_a_pull_request_that_moved_is_refused(sb):
    _, prs = stack(sb)
    prs[1]["headRefOid"] = prs[0]["headRefOid"]
    sb.state(open_prs=prs)
    done = sb.ship("combined")
    assert done.returncode == 1
    assert (
        last_line(done)
        == "Not combined: #12 moved while combining: run combined again."
    )


def test_a_checks_line_added_by_the_stack_is_not_run(sb):
    rules = "# Rules\n\nChecks: `python3 check.py` `python3 boom.py`\n"
    stack(sb, c_files={"CLAUDE.md": rules, "boom.py": "raise SystemExit(1)\n"})
    done = sb.ship("combined")
    assert done.returncode == 0, done.stdout
    assert record(sb)["checks"] == ["python3 check.py"]


@pytest.mark.parametrize(
    ("text", "commands"),
    [
        ("Checks: `npm test` `npm run lint`\n", ["npm test", "npm run lint"]),
        ("- **Checks:** `make test`, `make lint`.\n", ["make test", "make lint"]),
        ("Check: never run `git push --force` before review\n", []),
        ("We run Checks: `x` in CI.\n", []),
    ],
)
def test_checks_lines(text, commands):
    assert ship_combined.check_commands([("CLAUDE.md", text)]) == commands


@pytest.mark.parametrize(
    "line",
    [
        "Checks: never run `git push --force` before review",
        "Checks: the CI runs everything",
        "- Checks: `npm test` and then `rm -rf build`",
    ],
)
def test_a_checks_line_with_prose_is_refused(line):
    with pytest.raises(ship_combined.Refused) as caught:
        ship_combined.check_commands([("CLAUDE.md", f"# Rules\n\n{line}\n")])
    assert caught.value.reason.startswith("CLAUDE.md:3 is a `Checks:` line")


def test_a_dirty_checkout_is_refused(sb):
    stack(sb)
    (sb.work / "b.txt").write_text("changed\n")
    done = sb.ship("combined")
    assert done.returncode == 1
    assert "uncommitted changes" in last_line(done)


def test_the_default_branch_needs_a_release(sb):
    sb.git("checkout", "-q", "main")
    done = sb.ship("combined")
    assert done.returncode == 2
    assert "--release BRANCH" in last_line(done)


def test_no_push_in_the_module():
    assert "push" not in MODULE.read_text()


KIT_INSTALL = (
    'mkdir -p "$CLAUDE_HOME/skills/kit"\n'
    'cp claude/skills/kit/check.py "$CLAUDE_HOME/skills/kit/"\n'
    'echo "$HOME" > "$CLAUDE_HOME/marker"\n'
)
KIT_CHECK = (
    "import os, pathlib\n"
    "home = pathlib.Path(os.environ['HOME'])\n"
    "assert (home / '.claude' / 'marker').read_text().strip() == str(home)\n"
    "pathlib.Path(os.environ['KIT_SEEN']).write_text(str(home))\n"
)


def test_the_kit_is_installed_into_a_temporary_home(sb):
    files = {
        "scripts/install.sh": KIT_INSTALL,
        "claude/skills/kit/check.py": KIT_CHECK,
    }
    sb.git("checkout", "-q", "main")
    put(sb, RELEASE, "main", files, "chore: kit")
    sb.state(open_prs=[])
    seen = sb.tmp / "seen.txt"
    done = sb.ship("combined", "--release", RELEASE, KIT_SEEN=str(seen))
    assert done.returncode == 0, done.stdout + done.stderr
    assert last_line(done).endswith(
        "(install into a temporary HOME and probe every hook)."
    )
    home = Path(seen.read_text())
    assert home.parent.parent == sb.tmp / "tmpdir"
    assert home.parent.name.startswith("ship-combined-")
    assert not home.exists()
    assert not (sb.tmp / "home" / ".claude").exists()
    assert list((sb.tmp / "tmpdir").glob("ship-combined-*")) == []


# ---------------------------------------------------------------- the gate


def release_pr(sb, rel):
    pr = sb.pr(
        number=20, title="chore: release v1", headRefName=RELEASE, headRefOid=rel
    )
    sb.state(pr=pr, open_prs=[])
    sb.git("checkout", "-q", RELEASE)


def combined_gate(sb):
    done = sb.ship("status", "--json", "--exit-zero")
    return gates(done)["combined"]


def test_a_release_without_a_combined_pass_is_held(sb):
    rel, _ = stack(sb)
    release_pr(sb, rel)
    found = combined_gate(sb)
    assert found["state"] == "fail"
    assert (
        found["detail"] == f"ship.py combined has not passed on {rel[:7]}: run it first"
    )
    done = sb.ship("merge", "--dry-run")
    assert done.returncode == 3
    assert "combined" in last_line(done)


def test_a_combined_pass_on_the_head_lets_the_gate_pass(sb):
    rel, _ = stack(sb)
    assert sb.ship("combined").returncode == 0
    release_pr(sb, rel)
    assert combined_gate(sb)["state"] == "pass"
    sb.state(pr=sb.pr(number=20, headRefName=RELEASE, headRefOid="0" * 40))
    assert combined_gate(sb)["state"] == "fail"


def test_combined_test_off_on_the_base(sb):
    sb.on_main("CLAUDE.md", "Combined test: off\n")
    rel, _ = stack(sb)
    release_pr(sb, rel)
    assert combined_gate(sb)["detail"] == "off: CLAUDE.md:1 on main"


def test_a_change_that_is_not_a_release_passes(sb):
    sb.git("checkout", "-q", BRANCH)
    assert combined_gate(sb)["detail"] == "not a release"


def test_kit_project_checks_also_run_in_a_temporary_home(sb):
    files = {
        "scripts/install.sh": KIT_INSTALL,
        "claude/skills/kit/check.py": KIT_CHECK,
        "CLAUDE.md": "Checks: `python3 check.py`\n",
        "check.py": (
            "import os, pathlib\n"
            "home = pathlib.Path.home()\n"
            "assert home != pathlib.Path(os.environ['CALLER_HOME'])\n"
            "assert pathlib.Path(os.environ['GIT_CONFIG_GLOBAL']).parent == home\n"
        ),
    }
    put(sb, RELEASE, "main", files, "chore: kit")
    sb.state(open_prs=[])
    done = sb.ship(
        "combined",
        "--release",
        RELEASE,
        CALLER_HOME=sb.env["HOME"],
        KIT_SEEN=str(sb.tmp / "seen"),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert (sb.tmp / "seen").exists()


def test_failed_cleanup_cannot_pass_a_combined_run(sb, monkeypatch):
    def failed(*args):
        return 1, "cannot clean worktree"

    monkeypatch.setattr(ship_combined, "call", failed)
    with pytest.raises(ship_combined.Refused, match="cannot clean worktree"):
        ship_combined.clean(sb.work)


def test_malformed_combined_record_cannot_pass_or_crash_status(sb):
    rel, _ = stack(sb)
    release_pr(sb, rel)
    path = sb.work / "docs/uat/combined-release-v1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"result": "pass", "release_sha": rel, "prs": 12}))
    assert combined_gate(sb)["state"] == "fail"
