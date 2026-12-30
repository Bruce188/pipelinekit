"""Records that are forged, mixed up, cut or old: `ship.py import` refuses each
with its reason and changes nothing."""

import json

import pytest
from records_fixtures import KEEP, NAME, Two, item
from ship_fixtures import BRANCH, gates


@pytest.fixture
def two(tmp_path):
    """The branch judged and tested in the cloud, and exported."""
    found = Two(tmp_path)
    found.cloud.commit()
    found.home.git("pull", "-q")
    found.cloud.ready()
    found.export()
    return found


def rebase_commit(value, sha):
    """Every commit a record names, set to `sha`."""
    if "rounds" in value:
        for rnd in value["rounds"]:
            rnd["commit"] = sha
    if "commit" in value:
        value["commit"] = sha
    return value


# ---------------------------------------------------------------- mixed up


def test_a_record_of_another_branch_is_refused(two):
    # put where this branch's record is looked for
    two.forge(manifest=lambda m: m.update(branch="feat/2-other"))
    two.refused("it is for feat/2-other, not for feat/1-thing")


@pytest.mark.parametrize("name", ["state.json", "uat.json"])
def test_one_record_of_another_branch_in_the_set_is_refused(two, name):
    two.forge({name: lambda v: v.update(branch="feat/2-other")})
    two.refused("record is for feat/2-other, not for feat/1-thing")


def test_a_record_of_another_repository_is_refused(two):
    two.forge(manifest=lambda m: m.update(repository={"id": 8, "name": "o/r"}))
    two.refused("it is for another repository (o/r), not for o/r")


def test_a_renamed_repository_is_still_the_same_one(two):
    two.rest["repos/o/r"] = {"id": 7, "full_name": "o/new-name"}
    two.refresh(two.cloud, repo=two.sb.repo(nameWithOwner="o/new-name"))
    assert "Imported." in two.bring().stdout


def test_a_branch_of_a_fork_is_refused(two):
    """The owner of a fork can write there, which says nothing about this one."""
    two.refresh(two.cloud, pr=two.sb.pr(isCrossRepository=True))
    two.refused("the pull request comes from a fork")
    two.refresh(two.cloud, repo=two.sb.repo(nameWithOwner="upstream/r"))
    two.refused("the branch's remote is o/r, the pull requests are in upstream/r")


def test_a_commit_this_checkout_does_not_have_is_refused(two):
    two.forge(
        {n: lambda v: rebase_commit(v, "a" * 40) for n in ("state.json", "uat.json")},
        manifest=lambda m: m.update(commit="a" * 40),
    )
    two.refused("it is for aaaaaaa, a commit this checkout does not have")


def test_a_commit_pushed_after_the_export_is_refused(two):
    old = two.cloud.head()
    two.cloud.commit(text="x = 2\n")
    two.home.git("pull", "-q")
    two.refused(f"it is for {old[:7]}, not for", "came after", "is not a merge")


@pytest.mark.parametrize(
    ("name", "what"), [("state.json", "judge loop"), ("uat.json", "test record")]
)
def test_one_record_of_an_earlier_commit_is_refused(two, name, what):
    early = two.cloud.git("rev-parse", "HEAD~1")
    two.forge({name: lambda v: rebase_commit(v, early)})
    two.refused(f"its {what} is for {early[:7]}", "is not a merge")


def test_a_record_for_another_base_is_refused(two):
    two.forge(
        {"state.json": lambda v: v.update(base="feat/evil", base_ref="")},
        manifest=lambda m: m.update(base="feat/evil"),
    )
    two.refused("made against feat/evil, the pull request goes to main")


# ---------------------------------------------------------------- the base merged in


def merge_main(two, how=None, file="other.txt"):
    """main moves on and is merged into the branch, by hand with `how`."""
    cloud = two.cloud
    cloud.git("checkout", "-q", "main")
    cloud.commit(file, "from main\n")
    cloud.git("checkout", "-q", BRANCH)
    cloud.git("merge", "-q", "--no-edit", *(how or ()), "main")
    return cloud


def pushed(two):
    two.cloud.git("push", "-q", "origin", "HEAD")
    two.refresh(two.cloud)
    two.home.git("pull", "-q")


def test_an_earlier_commit_with_only_the_base_merged_in_is_taken(two):
    merge_main(two)
    pushed(two)
    assert "Imported." in two.bring().stdout
    found = gates(two.home.ship("status", "--json"))
    assert found["judged"]["state"] == "pass"
    # as with a local record: a test counts for its own commit only
    assert found["tested"]["state"] == "fail"
    assert "test again" in found["tested"]["detail"]


def test_a_merge_with_changes_of_its_own_is_refused(two):
    cloud = merge_main(two, ["--no-commit", "--no-ff"])
    (cloud.root / "app.py").write_text("x = 'not judged'\n")
    cloud.git("add", "--", "app.py")
    cloud.git("commit", "-q", "--no-edit")
    pushed(two)
    two.refused("holds changes of its own")


def test_a_merge_of_another_branch_is_refused(two):
    cloud = two.cloud
    cloud.git("checkout", "-q", "-b", "feat/9-side", "main")
    cloud.commit("side.py", "y = 1\n")
    cloud.git("checkout", "-q", BRANCH)
    cloud.git("merge", "-q", "--no-edit", "feat/9-side")
    pushed(two)
    two.refused("merges something else than main")


# ---------------------------------------------------------------- changed, cut


def test_a_changed_file_is_refused(two):
    two.forge(
        {"state.json": lambda v: v["rounds"][0]["scores"].update(general=8)},
        seal=False,
    )
    two.refused("it was changed after the export: state.json")


def test_a_file_cut_short_is_refused(two):
    def cut(m):
        m["files"]["uat.json"]["size"] += 10

    two.forge(manifest=cut)
    two.refused("it was cut short: uat.json")


@pytest.mark.parametrize("name", ["state.json", "uat.json", "manifest.json"])
def test_half_an_export_is_refused(two, name):
    two.forge(drop=[name], seal=False)
    two.refused(f"it is not complete: {name} is missing")


def test_notes_without_their_loop_are_refused(two):
    two.forge(drop=["state.json"], extra={"changes.md": "- followup: x\n"})
    two.refused("it is not complete: state.json is missing")


def test_a_file_the_manifest_does_not_name_is_refused(two):
    two.forge(extra={"changes.md": "- followup: x\n"}, seal=False)
    two.refused("it holds a file its manifest.json does not name: changes.md")


@pytest.mark.parametrize("name", ["state", "..", "run.sh", "docs"])
def test_a_file_no_record_has_is_refused(two, name):
    if name == "..":  # git makes no such tree entry
        name = "a..b"
    two.forge(extra={name: "x"})
    two.refused("it holds a file no record has")


@pytest.mark.parametrize("mode", ["120000", "100755"])
def test_a_link_or_a_program_in_a_record_is_refused(two, mode):
    two.forge(mode=mode)
    two.refused("in it is not a plain file")


def lacks_a_round(st):
    del st["rounds"][0]


def no_tens(st):
    st["rounds"][-1]["scores"]["general"] = 9


BROKEN = {
    "a round is missing": (lacks_a_round, "lacks a round"),
    "no round at all": (lambda st: st.update(rounds=[]), "no counted round"),
    "a loop that goes on": (lambda st: st.update(outcome="open"), "has not ended"),
    "a round under way": (
        lambda st: st.update(pending={"round": 3}),
        "has not ended",
    ),
    "given up": (lambda st: st.update(outcome="abandoned"), "has not ended"),
    "an unknown outcome": (lambda st: st.update(outcome="great"), "no known outcome"),
    "done without a 10": (no_tens, "done without a 10"),
    "a plan": (lambda st: st.update(kind="plan"), "is for a plan"),
    "another schema": (lambda st: st.update(schema=9), "another version of the kit"),
    "a field is gone": (lambda st: st.pop("items") and None, "is not complete"),
    "a serious item is open": (
        lambda st: st["items"].update({"general:I1": item(about="security")}),
        "is not complete",
    ),
    "an ended commit of its own": (
        lambda st: st.update(commit="b" * 40),
        "its last round did not judge",
    ),
    "a stamp": (lambda st: st.update(imported={}), "field of its own import"),
    "what loop.py cannot read": (
        lambda st: st.update(streak=-1),
        "loop.py cannot read the judge loop",
    ),
}


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_a_judge_loop_that_is_not_whole_is_refused(two, case):
    change, reason = BROKEN[case]
    two.forge({"state.json": lambda st: change(st)})
    two.refused(reason)


def first(**fields):
    return lambda data: data["rounds"][0].update(fields)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (first(result="fine"), "missing or not complete"),
        (first(tester="nobody"), "missing or not complete"),
        (first(round=2), "missing or not complete"),
        (first(open=["F1"]), "a pass that cannot be"),
        (first(release=""), "a pass that cannot be"),
        (lambda data: data.update(rounds=[]), "has no round"),
        (lambda data: data.update(schema=2), "another version of the kit"),
    ],
)
def test_a_test_record_that_is_not_whole_is_refused(two, change, reason):
    two.forge({"uat.json": lambda data: change(data)})
    two.refused(reason)


def test_a_manifest_that_is_not_whole_is_refused(two):
    for gone in ("commit", "account", "base", "repository", "files", "made_in"):
        two.forge(manifest=lambda m, gone=gone: m.pop(gone))
        two.refused("its manifest.json is not complete")


def test_no_record_at_all_is_said(two):
    ref, _ = two.ref()
    two.cloud.git("push", "-q", "origin", f":{ref}")
    two.refused("there is no record of feat/1-thing on origin")


# ---------------------------------------------------------------- the account


def allow(two, login, **answer):
    two.rest[f"repos/o/r/collaborators/{login}/permission"] = answer or KEEP
    two.refresh(two.cloud)


@pytest.mark.parametrize("permission", ["read", "none", "triage", ""])
def test_an_account_without_write_access_is_refused(two, permission):
    allow(two, "me", permission=permission, user={"login": "me"})
    two.refused("me has no write access to o/r")


def test_an_account_that_is_no_collaborator_is_refused(two):
    two.forge(manifest=lambda m: m.update(account="stranger"))
    two.refused("GitHub did not say whether stranger can write to o/r", "404")


def test_an_answer_about_another_account_is_refused(two):
    allow(two, "me", permission="admin", user={"login": "you"})
    two.refused("no clear answer about the account me")


def test_an_account_that_is_a_path_is_refused(two):
    two.forge(manifest=lambda m: m.update(account="me/../me"))
    two.refused("its manifest.json is not complete")


def test_github_not_answering_is_refused(two):
    two.rest["repos/o/r"] = "HTTP 502: Bad Gateway"
    two.refresh(two.cloud)
    two.refused("GitHub did not answer about o/r", "502")


def test_a_remote_that_is_not_github_is_refused(two):
    two.home.git("remote", "set-url", "origin", str(two.origin))
    two.refused("is not a GitHub repository")


def test_a_pull_request_ref_is_never_read(two):
    """refs/pull/N/head is what an account without write access can fill."""
    ref, sha = two.ref()
    two.cloud.git("push", "-q", "origin", f"{sha}:refs/pull/9/head", f":{ref}")
    two.refused("there is no record of feat/1-thing on origin")


def as_branch(two):
    ref, _ = two.ref()
    two.cloud.git("push", "-q", "origin", f":{ref}")
    out = two.export("--as-branch").stdout
    ref, sha = two.ref()
    assert ref.startswith("refs/heads/claude/pipelinekit-records-feat-1-thing-")
    assert ref in out
    return f"repos/o/r/activity?ref={ref}&per_page=1", sha


def test_a_branch_takes_the_records_where_a_remote_takes_no_other_ref(two):
    path, sha = as_branch(two)
    two.rest[path] = [{"after": sha, "actor": {"login": "me"}}]
    two.refresh(two.cloud)
    assert "Imported." in two.bring().stdout


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ([], "did not say who pushed"),
        ([{"after": "f" * 40, "actor": {"login": "me"}}], "did not say who pushed"),
        (KEEP, "it names me, but you pushed it"),
        ("HTTP 500: oops", "did not say who pushed"),
    ],
)
def test_a_record_branch_somebody_else_pushed_is_refused(two, answer, reason):
    path, sha = as_branch(two)
    if answer is KEEP:
        answer = [{"after": sha, "actor": {"login": "you"}}]
    two.rest[path] = answer
    two.refresh(two.cloud)
    two.refused(reason)


# ---------------------------------------------------------------- old and new


def test_the_same_record_twice_changes_nothing(two):
    two.bring()
    before = two.home.records()
    assert "Nothing to import" in two.bring().stdout
    assert two.home.records() == before


def test_an_older_record_never_replaces_a_newer_import(two):
    old = two.ref()
    two.cloud.commit(text="x = 2\n")
    two.cloud.judged(8, 9, 10)
    two.cloud.tested()
    two.export()
    two.home.git("pull", "-q")
    two.bring()
    two.cloud.git("push", "-q", "-f", "origin", f"{old[1]}:{old[0]}")
    two.home.git("reset", "-q", "--hard", "HEAD~1")
    two.refused("already has the record", "never replaces a newer one")


def test_a_newer_local_loop_is_kept(two):
    two.home.judged(9, 9, 10)
    two.refused("the judge record there is newer or not the same work", "3 rounds")


def test_another_loop_on_the_same_commit_is_kept(two):
    two.home.judged(8, 10)
    two.refused("newer or not the same work")


def test_a_local_loop_that_the_record_goes_on_from_is_moved_aside(two):
    two.home.judged(9, outcome="stalled")
    out = two.bring().stdout
    assert f"Moved aside: docs/loops/{NAME}/build.1" in out
    assert len(two.home.state()["rounds"]) == 2
    aside = two.home.state_file.parents[1] / "build.1" / "state.json"
    assert json.loads(aside.read_text())["outcome"] == "stalled"


def test_a_local_loop_that_ended_on_an_earlier_commit_is_moved_aside(two):
    two.home.judged(10, commit=two.home.git("rev-parse", "HEAD~1"))
    assert "Moved aside" in two.bring().stdout


def test_a_local_loop_still_running_on_an_earlier_commit_is_kept(two):
    early = two.home.git("rev-parse", "HEAD~1")
    two.home.judged(7, outcome="open", commit=early)
    two.refused("newer or not the same work")


def test_a_local_record_that_cannot_be_read_is_kept(two):
    two.home.state_file.parent.mkdir(parents=True)
    two.home.state_file.write_text("{")
    two.refused("is not readable JSON")


def test_a_local_test_on_the_same_commit_is_kept(two):
    two.home.tested("fail")
    two.refused("the test record there is newer or not the same work")


def test_a_release_said_here_is_not_lifted_by_a_record(two):
    two.home.tested(release="yes")
    two.refused("the test record there is newer or not the same work")


def test_local_failed_rounds_stay_in_the_joined_record(two):
    """The stop after repeated failures counts them on every machine."""
    early = two.home.git("rev-parse", "HEAD~1")
    two.home.tested("fail", "fail", commit=early)
    two.bring()
    rounds = two.home.tests()["rounds"]
    assert [r["result"] for r in rounds] == ["fail", "fail", "pass"]
    assert [r["round"] for r in rounds] == [1, 2, 3]


def test_a_refused_test_record_leaves_the_loop_out_too(two):
    two.home.tested("fail")
    two.refused("newer or not the same work")
    assert not two.home.state_file.exists()


# ---------------------------------------------------------------- the branch


@pytest.mark.parametrize("rel", ["docs/loops/x/build/state.json", "docs/uat/x.json"])
def test_a_branch_that_tracks_records_is_refused(two, rel):
    path = two.home.root / rel
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    two.home.git("add", "-f", "--", rel)
    two.refused("the branch tracks files under docs/loops or docs/uat")


def test_a_test_record_that_came_with_the_branch_does_not_count(two):
    two.bring()
    two.home.git("add", "-f", "--", f"docs/uat/{NAME}.json")
    two.home.git("commit", "-q", "-m", "docs: x")
    found = gates(two.home.ship("status", "--json"))["tested"]
    assert found["state"] == "fail"
    assert "is tracked by git" in found["detail"]


def test_a_link_in_the_place_of_a_record_folder_is_refused(two, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (two.home.root / "docs").mkdir()
    (two.home.root / "docs/loops").symlink_to(tmp_path / "elsewhere")
    two.refused("docs/loops is a link")


def test_the_default_branch_takes_no_record(two):
    two.home.git("checkout", "-q", "main")
    two.refused("main is checked out")


def test_record_shallow_history(two):
    machine = two.cloud
    machine.git("fetch", "--depth=1", "origin", BRANCH)
    assert machine.git("rev-parse", "--is-shallow-repository") == "true"
    done = machine.ship("record", "--result", "pass", "--release", "no")
    assert "git fetch --unshallow" in done.stderr
    assert "git merge origin/main" not in done.stderr
