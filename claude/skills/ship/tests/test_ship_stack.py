"""ship.py and a pull request of a judged stack: the stack gate and the move of
the pull requests above it after a merge."""

import importlib.util
import json
import os
from pathlib import Path

import pytest
from ship_fixtures import BRANCH, Sandbox, gates, last_line, ship

STACK = Path(__file__).resolve().parents[1] / "ship_stack.py"
LOOP_TEXT = Path(__file__).resolve().parents[2] / "judge-loop" / "loop_text.py"


def load(path):
    spec = importlib.util.spec_from_file_location(f"cap_of_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stack_state(
    sandbox, rounds=1, items=None, prs=None, head=None, folder=None, **fields
):
    """Write the state of a stack loop with PR #7 on the checked-out branch."""
    prs = prs or [{"pr": 7, "issue": 1, "branch": BRANCH}]
    heads = {str(e["pr"]): head or sandbox.head() for e in prs}
    st = {
        "kind": "build",
        "branch": prs[-1]["branch"],
        "stack": {"base": "main", "prs": prs},
        "rounds": [{"n": n + 1, "heads": heads} for n in range(rounds)],
        "items": items or {},
        **fields,
    }
    path = sandbox.work / "docs" / "loops" / (folder or "stack") / "build"
    path.mkdir(parents=True, exist_ok=True)
    (path / "state.json").write_text(json.dumps(st))
    exclude = sandbox.work / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "docs/\n")
    return path / "state.json"


@pytest.fixture
def sb(tmp_path):
    return Sandbox(tmp_path)


def item(pr, open_=True, settled=None):
    return {"open": open_, "pr": pr, "settled": settled or {}}


def stack_gate(sandbox):
    return gates(sandbox.ship("status", "--json"))["stack"]


def test_a_pull_request_outside_a_stack_passes(sb):
    got = stack_gate(sb)
    assert got["state"] == "pass" and got["detail"] == "not in a judged stack"


def test_status_lists_the_stack_gate_before_ci(sb):
    names = [g["gate"] for g in json.loads(sb.ship("status", "--json").stdout)["gates"]]
    assert names[-2:] == ["stack", "ci"]


def test_a_stack_without_a_judged_round_holds(sb):
    stack_state(sb, rounds=0)
    got = stack_gate(sb)
    assert got["state"] == "fail" and "no judged round" in got["detail"]


def test_an_open_item_on_the_pull_request_holds(sb):
    stack_state(sb, items={"general:1": item(7)})
    got = stack_gate(sb)
    assert got["state"] == "fail"
    assert got["detail"].startswith("1 item open at or below #7 (general:1)")


def test_an_open_item_below_holds_and_one_above_does_not(sb):
    prs = [
        {"pr": 6, "issue": 0, "branch": "feat/0-below"},
        {"pr": 7, "issue": 1, "branch": BRANCH},
        {"pr": 8, "issue": 2, "branch": "feat/2-above"},
    ]
    stack_state(sb, prs=prs, items={"a:1": item(8)})
    assert stack_gate(sb)["state"] == "pass"
    stack_state(sb, prs=prs, items={"a:1": item(8), "b:2": item(6)})
    assert "1 item open at or below #7 (b:2)" in stack_gate(sb)["detail"]


def test_a_settled_or_closed_item_does_not_hold(sb):
    settled = {"note": "the user takes it"}
    stack_state(
        sb, items={"a:1": item(7, settled=settled), "b:2": item(7, open_=False)}
    )
    assert stack_gate(sb)["state"] == "pass"


def test_an_item_raised_again_holds(sb):
    again = {"note": "taken", "raised_again": True}
    stack_state(sb, items={"a:1": item(7, settled=again)})
    assert stack_gate(sb)["state"] == "fail"


def test_the_stack_merges_bottom_up(sb):
    prs = [
        {"pr": 6, "issue": 0, "branch": "feat/0-below"},
        {"pr": 7, "issue": 1, "branch": BRANCH},
    ]
    stack_state(sb, prs=prs)
    sb.state(pr=sb.pr(baseRefName="feat/0-below"))
    got = stack_gate(sb)
    assert got["state"] == "fail"
    assert got["detail"] == (
        "#6 below it merges first: a stack merges bottom-up; once #6 has merged, "
        "set the base of #7 to the branch #6 merged into"
    )


def test_the_part_above_waits_for_the_stack_below(sb):
    lower = [{"pr": 5, "issue": 3, "branch": "feat/3-lower"}]
    stack_state(sb, prs=lower, folder="lower")
    path = stack_state(sb, folder="upper")
    st = json.loads(path.read_text())
    st["stack"]["base"] = "feat/3-lower"
    path.write_text(json.dumps(st))
    sb.state(pr=sb.pr(baseRefName="feat/3-lower"))
    got = stack_gate(sb)
    assert got["state"] == "fail"
    assert got["detail"].startswith("#5 below it merges first")


@pytest.mark.parametrize("outcome", ["done", "budget", "accepted"])
def test_items_left_when_the_loop_ended_do_not_hold(sb, outcome):
    stack_state(sb, items={"general:1": item(7)}, outcome=outcome)
    got = stack_gate(sb)
    assert got["state"] == "pass", got


@pytest.mark.parametrize("outcome", ["open", "stalled", "blocked", "abandoned"])
def test_items_left_in_an_unfinished_loop_hold(sb, outcome):
    stack_state(sb, items={"general:1": item(7)}, outcome=outcome)
    assert stack_gate(sb)["state"] == "fail"


def test_a_commit_after_the_judged_head_holds(sb):
    stack_state(sb)
    sb.commit("fix: unjudged")
    sb.git("push", "-q")
    sb.state()
    got = stack_gate(sb)
    assert got["state"] == "fail"
    assert got["detail"].startswith("1 commit on #7 not judged since round 1")


def test_a_merge_of_the_base_after_the_judged_head_passes(sb):
    stack_state(sb)
    sb.git("checkout", "-q", "main")
    sb.commit("fix: on main")
    sb.git("push", "-q", "origin", "main")
    sb.git("checkout", "-q", BRANCH)
    sb.git("merge", "-q", "--no-ff", "-m", "chore: merge main", "main")
    sb.git("push", "-q")
    sb.state()
    got = stack_gate(sb)
    assert got["state"] == "pass", got
    assert got["detail"].startswith("judged in round 1 of the stack")


def judged_stack(sb, base, below, prs, heads):
    return sb.judged(
        base=base,
        base_ref=f"refs/remotes/origin/{base}",
        base_sha=below,
        stack={"base": base, "prs": prs},
        rounds=[{"n": 1, "commit": sb.head(), "base_sha": below, "heads": heads}],
    )


@pytest.fixture
def top_record(sb):
    lower, top = sb.head(), "feat/2-above"
    sb.git("checkout", "-q", "-b", top)
    sb.commit("feat: second change")
    path = judged_stack(
        sb,
        "main",
        sb.git("rev-parse", "main"),
        [{"pr": 7, "issue": 1, "branch": BRANCH}, {"pr": 8, "issue": 2, "branch": top}],
        {"7": lower, "8": sb.head()},
    )
    sb.git("checkout", "-q", BRANCH)
    return path


def dry_run(sb):
    recorded = sb.ship("record", "--result", "pass", "--release", "no")
    assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    return sb.ship("merge", "--dry-run")


def test_lower_uses_the_stack_record(sb, top_record):
    got = gates(sb.ship("status", "--json"))["judged"]
    assert got["state"] == "pass" and sb.head()[:7] in got["detail"], got
    done = dry_run(sb)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("merge", [False, True])
def test_lower_accepts_only_a_base_merge(sb, top_record, merge):
    if merge:
        sb.git("checkout", "-q", "main")
        sb.commit("fix: on main")
        sb.git("push", "-q")
        sb.git("checkout", "-q", BRANCH)
        sb.git("merge", "-q", "--no-ff", "-m", "merge main", "main")
    else:
        sb.commit("fix: unjudged")
    sb.git("push", "-q")
    sb.state()
    done = dry_run(sb)
    assert (done.returncode == 0) == merge, done.stdout
    got = gates(sb.ship("status", "--json"))
    assert got["judged"]["state"] == ("pass" if merge else "fail"), got["judged"]
    assert got["stack"]["state"] == ("pass" if merge else "fail"), got["stack"]


@pytest.mark.parametrize("change", ["none", "merge-edit", "commit", "missing"])
def test_middle_after_bottom_merged(sb, change):
    bottom, top = "feat/3-bottom", "feat/2-top"
    sb.git("branch", bottom)
    heads = {"6": sb.head() if change != "missing" else ""}
    (sb.work / "middle").write_text("judged")
    sb.git("add", "middle")
    sb.commit("feat: middle")
    heads["7"] = sb.head()
    sb.git("checkout", "-qb", top)
    sb.commit("feat: top")
    heads["8"] = sb.head()
    prs = [
        {"pr": 6, "issue": 3, "branch": bottom},
        {"pr": 7, "issue": 1, "branch": BRANCH},
        {"pr": 8, "issue": 2, "branch": top},
    ]
    judged_stack(sb, "main", sb.git("rev-parse", "main"), prs, heads)
    sb.git("checkout", "-q", "main")
    sb.git("merge", "--no-ff", "-m", "merge bottom", bottom)
    sb.git("push", "-q")
    sb.git("checkout", "-q", BRANCH)
    sb.git("merge", "--no-commit", "main")
    if change == "merge-edit":
        (sb.work / "middle").write_text("unjudged")
        sb.git("add", "middle")
    sb.commit("merge main")
    if change == "commit":
        sb.commit("fix: unjudged")
    sb.git("push", "-q")
    sb.state()
    done = dry_run(sb)
    assert (done.returncode == 0) == (change == "none"), done.stdout
    got = gates(sb.ship("status", "--json"))["judged"]
    assert got["state"] == ("pass" if change == "none" else "fail"), got
    if change == "merge-edit":
        assert "changes differ" in got["detail"]


def test_stack_notes_and_index_come_from_the_top_worktree(sb, top_record):
    other = sb.tmp / "above"
    sb.git("worktree", "add", "-q", str(other), "feat/2-above")
    top_record.parents[3].rename(other / "docs")
    path = other / top_record.relative_to(sb.work)
    assert gates(sb.ship("status", "--json"))["judged"]["state"] == "pass"
    (path.parent / "changes.md").write_text("- followup: still needs an issue\n")
    got = gates(sb.ship("status", "--json"))["judged"]
    assert got["state"] == "fail" and "still needs an issue" in got["detail"]
    sb.git("add", "-f", "docs/loops", cwd=other)
    got = gates(sb.ship("status", "--json"))["judged"]
    assert got["state"] == "fail" and "tracked" in got["detail"]


@pytest.mark.parametrize("problem", ["branch", "unfinished", "schema", "local"])
def test_stack_cannot_override_a_bad_or_unfinished_record(sb, top_record, problem):
    st = json.loads(top_record.read_text())
    if problem == "branch":
        st["stack"]["prs"][0]["branch"] = "feat/1-elsewhere"
    elif problem == "unfinished":
        st["outcome"] = "open"
    elif problem == "schema":
        st["schema"] = 2
    else:
        sb.judged("blocked")
    top_record.write_text(json.dumps(st))
    got = gates(sb.ship("status", "--json"))["judged"]
    assert got["state"] == "fail", got


@pytest.mark.parametrize(
    "change", ["none", "multi", "unmerged", "merge-edit", "commit", "missing-base"]
)
def test_stack_top_retargeted_to_release(sb, change):
    base, release = "feat/3-lower", "release/1"
    sb.git("branch", base)
    below = sb.head()
    prs = [{"pr": 7, "issue": 1, "branch": BRANCH}]
    heads = {}
    if change == "multi":
        sb.commit("feat: middle pull request")
        sb.git("branch", "feat/4-middle")
        prs.insert(0, {"pr": 6, "issue": 4, "branch": "feat/4-middle"})
        heads["6"] = sb.head()
    (sb.work / "feature").write_text("judged\n")
    sb.git("add", "feature")
    sb.commit("feat: upper stack")
    heads["7"] = sb.head()
    judged_stack(sb, base, "" if change == "missing-base" else below, prs, heads)
    sb.git("checkout", "-q", "-b", release, "main")
    if change != "unmerged":
        sb.git("merge", "-q", "--no-ff", "-m", "merge lower stack", base)
    if change == "multi":
        sb.git("merge", "-q", "--no-ff", "-m", "merge middle", "feat/4-middle")
    (sb.work / "other").write_text("on the release\n")
    sb.git("add", "other")
    sb.commit("fix: on the release")
    sb.git("push", "-q", "origin", release)
    sb.git("checkout", "-q", BRANCH)
    sb.git("merge", "-q", "--no-ff", "--no-commit", release)
    if change == "merge-edit":
        (sb.work / "feature").write_text("unjudged\n")
        sb.git("add", "feature")
    sb.commit("chore: merge the release")
    if change == "commit":
        sb.commit("fix: after the round")
    sb.git("push", "-q")
    sb.state(pr=sb.pr(baseRefName=release))
    done = dry_run(sb)
    if change in ("none", "multi"):
        assert done.returncode == 0, done.stdout + done.stderr
    else:
        assert done.returncode != 0, done.stdout
        assert "judged" in done.stdout
        if change == "merge-edit":
            assert "changes differ" in done.stdout
        if change == "missing-base":
            assert "no valid commit below" in done.stdout


def test_the_newest_stack_state_counts(sb):
    old = stack_state(sb, rounds=0, folder="old")
    newer = stack_state(sb, folder="newer")
    stat = newer.stat()
    os.utime(old, (stat.st_atime - 100, stat.st_mtime - 100))
    assert stack_gate(sb)["state"] == "pass"


def bad_state(sb, text):
    path = sb.work / "docs" / "loops" / "bad" / "build"
    path.mkdir(parents=True)
    (path / "state.json").write_text(text)
    exclude = sb.work / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "docs/\n")


def test_worktree_list_failure_holds_the_gate(sb):
    stack = load(STACK)
    sb.root = sb.work
    sb.try_git = lambda *args: (1, "", "cannot list")
    result, record = stack.stack_gate(sb, sb.pr(), ship.gate)
    assert record is None
    assert result["state"] == "fail" and "worktree" in result["detail"]


def test_a_damaged_state_holds_the_gate(sb):
    bad_state(sb, "{not json")
    got = stack_gate(sb)
    assert got["state"] == "fail", got
    assert "docs/loops/bad/build/state.json (not JSON)" in got["detail"]
    assert got["detail"].endswith("repair it or move it away, then ship again")


def test_a_loop_without_a_stack_passes(sb):
    path = stack_state(sb)
    st = json.loads(path.read_text())
    del st["stack"]
    path.write_text(json.dumps(st))
    got = stack_gate(sb)
    assert got["state"] == "pass" and got["detail"] == "not in a judged stack"


def test_the_state_cap_is_the_loops():
    assert load(STACK).MAX_STATE == load(LOOP_TEXT).MAX_STATE


def test_a_state_over_four_mib_is_still_read(sb):
    path = stack_state(sb, items={"general:1": item(7)}, pad="x" * 4 * 1024 * 1024)
    assert 4 * 1024 * 1024 < path.stat().st_size <= load(STACK).MAX_STATE
    got = stack_gate(sb)
    assert got["state"] == "fail", got
    assert got["detail"].startswith("1 item open at or below #7 (general:1)")


def test_a_state_over_the_cap_holds_the_gate(sb):
    cap = load(STACK).MAX_STATE
    stack_state(sb, pad="x" * cap)
    got = stack_gate(sb)
    assert got["state"] == "fail", got
    assert f"over the cap of {cap} bytes" in got["detail"]


def test_merge_is_held_by_the_stack_gate(sb):
    stack_state(sb, items={"general:1": item(7)})
    sb.passed()
    done = sb.ship("merge")
    assert done.returncode != 0
    assert sb.calls("pr merge") == []


def above(number, login="me", cross=False):
    return {
        "number": number,
        "author": {"login": login},
        "isCrossRepository": cross,
        "headRefName": f"feat/{number}-above",
    }


def test_after_a_merge_own_pull_requests_above_move_to_the_base(sb):
    stack_state(sb)
    sb.passed()
    sb.state(stacked=[above(8), above(9, login="you"), above(10, cross=True)])
    done = sb.ship("merge", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    asked = sb.calls("pr list")[-1]
    assert asked[:6] == ["pr", "list", "--base", BRANCH, "--state", "open"]
    assert sb.calls("pr edit") == [["pr", "edit", "8", "--base", "main"]]
    assert sb.calls("pr update-branch") == [["pr", "update-branch", "8"]]
    out = done.stdout
    assert "Moved #8 to main and merged main into its branch." in out
    assert "Not moved: #9 on feat/1-thing is not yours" in out
    assert "Not moved: #10 on feat/1-thing is not yours" in out
    assert last_line(done).startswith("Merged #7 into main")


def test_a_failed_move_is_named_and_the_merge_still_counts(sb):
    sb.passed()
    sb.state(stacked=[above(8)], edit_error="HTTP 422: base invalid")
    done = sb.ship("merge", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Not moved: #8: gh pr edit failed (HTTP 422: base invalid)" in done.stdout
    assert sb.calls("pr update-branch") == []
    assert last_line(done).startswith("Merged #7 into main")


def test_a_failed_update_names_the_merge_to_do_by_hand(sb):
    sb.passed()
    sb.state(stacked=[above(8)], update_error="merge conflict")
    done = sb.ship("merge", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Moved #8 to main, not updated: gh pr update-branch failed" in done.stdout
    assert "merge main into feat/8-above by hand (never rebase)" in done.stdout


def test_nothing_above_moves_nothing(sb):
    sb.passed()
    done = sb.ship("merge", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert sb.calls("pr edit") == [] and "Moved" not in done.stdout


def test_the_stack_code_has_no_way_past_a_review():
    for path in STACK.parent.glob("ship_stack*.py"):
        text = path.read_text()
        assert "--admin" not in text and "--auto" not in text, path


def test_lower_keeps_judgement_with_independent_edits_to_one_file(sb):
    sb.git("checkout", "-q", "main")
    path = sb.work / "shared"
    original = "first\nsecond\nthird\nfourth\nlast\n"
    path.write_text(original)
    sb.git("add", "shared")
    sb.commit("feat: shared file")
    below = sb.head()
    sb.git("checkout", "-q", BRANCH)
    sb.git("merge", "-q", "-m", "merge main", "main")
    path.write_text(original.replace("first", "judged"))
    sb.git("add", "shared")
    sb.commit("feat: first line")
    lower = sb.head()
    top = "feat/2-top"
    sb.git("checkout", "-qb", top)
    sb.commit("feat: top")
    judged_stack(
        sb,
        "main",
        below,
        [{"pr": 7, "issue": 1, "branch": BRANCH}, {"pr": 8, "issue": 2, "branch": top}],
        {"7": lower, "8": sb.head()},
    )
    sb.git("checkout", "-q", "main")
    path.write_text(original.replace("last", "base"))
    sb.git("add", "shared")
    sb.commit("fix: last line")
    sb.git("push", "-q")
    sb.git("checkout", "-q", BRANCH)
    sb.git("merge", "-q", "-m", "merge main", "main")
    sb.git("push", "-q")
    sb.state()
    result = dry_run(sb)
    assert result.returncode == 0, result.stdout
