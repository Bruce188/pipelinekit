"""Changes between the GitHub calls of a merge."""

import json
from functools import cache
from pathlib import Path

import pytest
from ship_fixtures import check, ship


@pytest.mark.parametrize("draft", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        {"statusCheckRollup": [check("lint", "FAILURE")]},
        {"headRefOid": "1" * 40},
        {"baseRefName": "next"},
        {"isDraft": True},
        {"state": "CLOSED"},
        {"reviewDecision": "REVIEW_REQUIRED"},
        {"title": "Release v1.2.3"},
        {"labels": [{"name": "needs-owner"}]},
    ],
    ids=["ci", "head", "base", "draft", "closed", "review", "title", "label"],
)
def test_change_after_each_call(sb, monkeypatch, draft, change):
    sb.passed()
    initial = sb.pr(isDraft=draft, mergeStateStatus="DRAFT" if draft else "CLEAN")
    monkeypatch.chdir(sb.work)
    for key in ("PATH", "FAKE_GH", "HOME", "SHIP_POLL_SECONDS"):
        monkeypatch.setenv(key, sb.env[key])
    original = ship.Repo.gh

    @cache
    def unchanged(*args):
        return original(ship.Repo(), *args)

    def gh(repo, *args, timeout=30):
        calls.append(args)
        if args[:2] == ("pr", "view") and ship.PR_FIELDS in args:
            result = 0, json.dumps(pr), ""
        elif args[:2] == ("pr", "ready"):
            pr.update(isDraft="--undo" in args, mergeStateStatus="CLEAN")
            result = 0, "", ""
        elif args[:2] == ("pr", "merge"):
            merges.append(len(calls))
            result = 0, "", ""
        else:
            result = unchanged(*args)
        if len(calls) == after:
            pr.update(change)
        return result

    monkeypatch.setattr(ship.Repo, "gh", gh)
    calls, merges, pr, after = [], [], initial.copy(), None
    args = ["merge", "--stay", "--settle", "0", "--timeout", "0"]
    assert ship.main(args) == 0
    (merge,) = merges
    baseline = calls
    for after in range(1, merge - 1):
        # A draft cannot be turned into a draft again until marked ready.
        if (
            draft
            and "isDraft" in change
            and ("pr", "ready", "7") not in baseline[:after]
        ):
            continue
        calls, merges, pr = [], [], initial.copy()
        assert ship.main(args) != 0 and not merges, (after, baseline[after - 1])
        if "isDraft" in change:
            assert pr["isDraft"]
            if not draft:
                assert ("pr", "ready", "7") not in calls
    assert baseline[merge - 2] == ("pr", "view", "--json", ship.PR_FIELDS)


def test_draft_during_ci(sb):
    sb.passed()
    sb.state(pr_sequence=[sb.pr(isDraft=False, mergeStateStatus="CLEAN"), sb.pr()])
    done = sb.ship("merge")
    assert done.returncode and "turned into a draft" in done.stdout
    assert not sb.calls("pr ready") and not sb.calls("pr merge")


def test_undo_failure(sb):
    sb.passed()
    sb.state(merge_error="refused", undo_error="cannot undo")
    done = sb.ship("merge")
    assert done.returncode == 1
    assert "Could not restore draft #7: cannot undo" in done.stdout
    assert "refused" in done.stdout


def test_closed_after_ready(sb):
    sb.passed()
    sb.state(after_ready_sequence=[{"state": "CLOSED"}])
    done = sb.ship("merge")
    assert done.returncode == 1
    assert "was closed" in done.stdout and "still marked ready" in done.stdout


def test_skill_explains_last_read():
    skill = (Path(__file__).parents[1] / "SKILL.md").read_text()
    assert "after the last read" in skill and "deleted test record" in skill


@pytest.mark.parametrize("change", ["untick", "delete judge"])
def test_change_during_final_gates(sb, monkeypatch, change):
    sb.passed()
    path = sb.judged()
    monkeypatch.chdir(sb.work)
    for key in ("PATH", "FAKE_GH", "HOME", "SHIP_POLL_SECONDS"):
        monkeypatch.setenv(key, sb.env[key])
    original = ship.Repo.gh
    ready = False

    def gh(repo, *args, timeout=30):
        nonlocal ready
        result = original(repo, *args, timeout=timeout)
        if args[:2] == ("pr", "ready"):
            ready = True
        if ready and args[:2] == ("issue", "view") and args[-1] == "body,state":
            if change == "delete judge":
                path.unlink(missing_ok=True)
            return 0, json.dumps({"body": "- [x] it works", "state": "OPEN"}), ""
        return result

    monkeypatch.setattr(ship.Repo, "gh", gh)
    assert ship.main(["merge", "--stay", "--settle", "0"]) == 1
    assert not sb.calls("pr merge")
    assert "--undo" in sb.calls("pr ready")[-1]
