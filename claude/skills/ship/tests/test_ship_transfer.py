"""`ship.py export` on one machine and `ship.py import` on another: the merge
gates accept the records, `status` shows the same loop, nothing private leaves."""

import getpass
import json
import random
import string

import pytest
import ship_private
from records_fixtures import NAME, URL, Two, item
from ship_fixtures import BRANCH, gates, last_line


@pytest.fixture
def two(tmp_path):
    found = Two(tmp_path)
    found.cloud.commit()
    found.home.git("pull", "-q")
    return found


def test_the_merge_command_accepts_an_imported_loop_and_test(two):
    two.cloud.ready()
    out = two.export()
    assert "Exported: judge loop, test record of feat/1-thing" in out.stdout
    before = two.home.ship("merge", "--grace", "0", "--timeout", "1")
    assert before.returncode == 1
    assert "no judge record" in before.stdout
    two.bring()
    done = two.home.ship("merge", "--grace", "0", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert last_line(done).startswith("Merged #7 into main")
    assert "imported from me, a cloud session, " in done.stdout


def answer(score):
    gap = {
        "id": "I1", "problem": "a gap", "evidence": "app.py:1", "fix": "close it",
        "check": "run it", "label": "should", "about": "correctness",
    }  # fmt: skip
    return {
        "overall": score,
        "dimensions": {"fit": score},
        "blocking": [],
        "improvements": [] if score == 10 else [gap],
        "win": "H",
        "risk": "L",
        "answers": {"win": "w", "risk": "r", "complexity": "c"},
        "verdict": "APPROVE" if score == 10 else "CHANGES",
        "read": "full",
    }


def test_a_loop_and_a_test_made_by_the_real_commands_merge_elsewhere(two):
    """loop.py and ship.py record on one machine, import and merge on the other."""
    cloud = two.cloud
    folder = cloud.state_file.parent

    def loop(*args, code=0):
        done = cloud.loop(*args)
        assert done.returncode == code, done.stdout + done.stderr

    loop("start", "build", "--no-sweep")
    (folder / "criteria.md").write_text("- it works\n")
    for n, score in ((1, 9), (2, 10)):
        if n == 2:
            cloud.commit(text="x = 2\n")
        loop("brief")
        path = folder / "judge/in" / f"r{n}_general.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(answer(score)))
        loop("save", "general", "--tokens", str(n * 1000))
        loop("round", code=0 if score == 10 else 1)
    done = cloud.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr
    two.export()
    two.home.git("pull", "-q")
    two.bring()
    mine, theirs = (m.loop("status").stdout for m in (cloud, two.home))
    kept = [x for x in theirs.splitlines() if not x.startswith("Imported: ")]
    assert kept == mine.splitlines()
    assert "done" in mine
    done = two.home.ship("merge", "--grace", "0", "--stay")
    assert done.returncode == 0, done.stdout + done.stderr
    assert last_line(done).startswith("Merged #7 into main")


def test_status_shows_the_same_loop_and_where_it_came_from(two):
    two.cloud.judged(7, 9, outcome="budget", items={"general:I1": item(issue=5)})
    two.export()
    two.bring()
    mine, theirs = (
        json.loads(m.loop("status", "--json").stdout) for m in (two.cloud, two.home)
    )
    stamp = theirs.pop("imported")
    assert mine.pop("imported") == {}
    assert mine == theirs
    assert [r["tokens"] for r in theirs["scores"]] == [
        {"general": 1000},
        {"general": 2000},
    ]
    assert theirs["scores"][0]["models"]["general"]["model"] == "opus"
    assert stamp["account"] == "me"
    assert stamp["commit"] == two.home.head()
    text = two.home.loop("status").stdout
    assert "Imported: made in a cloud session, exported by me at 20" in text
    assert "Imported:" not in two.cloud.loop("status").stdout


def test_the_notes_the_gate_reads_come_along(two):
    two.cloud.judged(9, outcome="budget", items={"general:I1": item()})
    folder = two.cloud.state_file.parent
    (folder / "leftovers").mkdir()
    (folder / "leftovers/all.md").write_text("- general I1 (#12)\n")
    (folder / "judge").mkdir()
    (folder / "judge/r1_general.json").write_text("{}")
    two.export()
    assert set(two.files()) == {"manifest.json", "state.json", "leftovers.md"}
    two.bring()
    assert gates(two.home.ship("status", "--json"))["judged"]["state"] == "pass"


def test_a_loop_that_waits_for_the_user_waits_after_the_import_too(two):
    held = {"general:I1": item(about="security")}
    two.cloud.judged(8, outcome="blocked", items=held)
    two.cloud.tested()
    two.export()
    two.bring()
    done = two.home.ship("merge", "--grace", "0", "--timeout", "1", "--dry-run")
    assert done.returncode == 3
    assert "is waiting for the user" in done.stdout


def test_the_user_answers_an_imported_loop_here(two):
    held = {"general:I1": item(about="security")}
    two.cloud.judged(8, outcome="blocked", items=held)
    two.cloud.tested()
    two.export()
    two.bring()
    note = ("--note", "it can wait")
    assert two.home.loop("accept", *note).returncode == 3  # needs the user's yes
    done = two.home.loop("accept", "--user-ok", *note)
    assert done.returncode == 0, done.stdout
    assert two.home.state()["imported"]["account"] == "me"
    # the item it left still needs an issue, as with a loop made here
    found = gates(two.home.ship("status", "--json"))["judged"]
    assert "that has no issue ([general I1])" in found["detail"]
    settle = ("settle", "general", "I1", "--issue", "5", "--user-ok", *note)
    assert two.home.loop(*settle).returncode == 0
    assert gates(two.home.ship("status", "--json"))["judged"]["state"] == "pass"
    # what was answered here is newer than the record it came from
    before = two.home.records()
    assert two.home.ship("import").returncode == 1
    assert two.home.records() == before


def test_a_failed_test_fails_after_the_import_too(two):
    two.cloud.judged()
    two.cloud.tested("fail")
    two.export()
    two.bring()
    found = gates(two.home.ship("status", "--json"))["tested"]
    assert found["state"] == "fail"
    assert "still open: F1" in found["detail"]


def test_a_session_test_does_not_count_after_the_import_either(two):
    two.cloud.judged()
    two.cloud.tested(tester="session")
    two.export()
    two.bring()
    found = gates(two.home.ship("status", "--json"))["tested"]
    assert found["state"] == "fail"
    assert "was a session test" in found["detail"]


def test_the_branch_and_its_diff_hold_no_record(two):
    two.cloud.ready()
    head = two.cloud.head()
    two.export()
    two.bring()
    for machine in (two.cloud, two.home):
        assert machine.head() == head
        assert machine.git("status", "--porcelain") == ""
        assert "docs/" not in machine.git("diff", "--name-only", "origin/main...HEAD")
    ref, sha = two.ref()
    assert ref.startswith(f"refs/pipelinekit/records/{NAME}-")
    # no history in common: no pull request can be made from it
    assert two.cloud.git("merge-base", sha, head, check=False) == ""


def test_a_second_export_goes_on_from_the_first(two):
    two.cloud.ready()
    two.export()
    _, first = two.ref()
    two.bring()
    two.cloud.commit(text="x = 2\n")
    two.cloud.judged(9, 10)
    two.cloud.tested()
    two.export()
    _, second = two.ref()
    assert two.cloud.git("rev-parse", f"{second}^") == first
    two.home.git("pull", "-q")
    two.bring()
    assert two.home.state()["commit"] == two.cloud.head()
    assert len(two.home.tests()["rounds"]) == 2


def test_follow_ups_filed_after_the_export_are_sent_again(two):
    """They add no round, and the first record holds the merge without them."""
    two.cloud.judged(9, outcome="budget", items={"general:I1": item()})
    two.export()
    two.bring()
    found = gates(two.home.ship("status", "--json"))["judged"]
    assert "that has no issue" in found["detail"]
    state = two.cloud.state()
    state["items"]["general:I1"]["issue"] = 5
    two.cloud.state_file.write_text(json.dumps(state))
    two.export()
    two.bring()
    assert two.home.state()["items"]["general:I1"]["issue"] == 5
    assert gates(two.home.ship("status", "--json"))["judged"]["state"] == "pass"


def test_an_imported_loop_answered_here_is_not_replaced_by_a_later_export(two):
    two.cloud.judged(9, outcome="budget", items={"general:I1": item()})
    two.export()
    two.bring()
    settle = ("settle", "general", "I1", "--issue", "5", "--note", "later")
    assert two.home.loop(*settle).returncode == 0
    state = two.cloud.state()
    state["items"]["general:I1"]["issue"] = 6
    two.cloud.state_file.write_text(json.dumps(state))
    two.export()
    done = two.bring(code=1)
    assert "newer or not the same work" in done.stdout
    assert two.home.state()["items"]["general:I1"]["issue"] == 5


def test_a_skip_travels_and_counts_for_its_own_commit(two):
    skip = {"reason": "docs only", "files": 1, "lines": 2, "user_ok": False}
    two.cloud.judged(outcome="skip", rounds=[], skip=skip)
    two.export()
    two.bring()
    found = gates(two.home.ship("status", "--json"))["judged"]
    assert found["state"] == "pass"
    assert "skipped on" in found["detail"]


def test_a_branch_named_like_a_home_folder_can_be_exported(two):
    name = "feat/3-home-page"
    two.cloud.git("checkout", "-q", "-b", name)
    two.cloud.git("push", "-q", "-u", "origin", name)
    pr = two.sb.pr(headRefName=name, headRefOid=two.cloud.head())
    two.refresh(two.cloud, pr=pr)
    state = two.cloud.judged(branch=name, name="feat-3-home-page")
    path = two.cloud.root / "docs/loops/feat-3-home-page/build/state.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(state))
    two.export()
    assert json.loads(two.files()["state.json"])["branch"] == name


def not_sent(two, *words, **env):
    before = two.sb.git("ls-remote", str(two.origin))
    done = two.export(code=1, **env)
    line = last_line(done)
    assert line.startswith("Not exported: "), done.stdout
    for word in words:
        assert word in line, line
    assert two.sb.git("ls-remote", str(two.origin)) == before


def test_an_export_never_replaces_a_newer_record_on_the_remote(two):
    two.cloud.judged(8, 9, 10)
    two.cloud.tested()
    two.export()
    two.cloud.judged(8, 10)
    not_sent(two, "on the remote, the judge record there is newer", "import it here")
    two.cloud.judged(8, 9, 10)
    two.cloud.test_file.unlink()
    not_sent(two, "the record on the remote holds more than this one")


def test_an_export_needs_the_pushed_commit_a_record_and_write_access(two):
    not_sent(two, "no judge loop and no test record")
    two.cloud.ready()
    two.cloud.commit(text="x = 3\n", push=False)
    not_sent(two, "push the branch first")
    two.cloud.git("push", "-q", "origin", "HEAD")
    not_sent(two, "its judge loop is for", "is not a merge")
    two.cloud.ready()
    path = "repos/o/r/collaborators/me/permission"
    two.rest[path] = {"permission": "read", "user": {"login": "me"}}
    two.refresh(two.cloud)
    not_sent(two, "me has no write access")


def test_an_export_of_a_loop_that_goes_on_is_refused(two):
    two.cloud.judged(8, outcome="open")
    not_sent(two, "has not ended (open)")


def test_a_refused_push_names_the_other_way(two):
    hook = two.origin / "hooks" / "update"
    hook.write_text('#!/bin/sh\ncase "$1" in refs/heads/*) ;; *) exit 1 ;; esac\n')
    hook.chmod(0o755)
    two.cloud.ready()
    not_sent(two, "the push was refused", "ship.py export --as-branch")
    two.export("--as-branch")


# ---------------------------------------------------------------- CI


def test_merge_says_that_ci_ran_the_full_suite(two):
    two.sb.git("config", "user.name", "x")
    folder = two.cloud.root / ".github/workflows"
    folder.mkdir(parents=True)
    two.cloud.git("checkout", "-q", "main")
    two.cloud.commit(".github/workflows/ci.yml", "on: [push, pull_request]\n")
    two.cloud.git("checkout", "-q", BRANCH)
    two.cloud.git("merge", "-q", "--no-edit", "main")
    two.cloud.git("push", "-q", "origin", "HEAD")
    two.refresh(two.cloud)
    two.cloud.ready()
    two.export()
    two.home.git("pull", "-q")
    two.bring()
    done = two.home.ship("merge", "--dry-run")
    assert done.returncode == 0, done.stdout
    head = two.home.head()[:7]
    assert "Full test run: CI passed on main at " in done.stdout
    assert f"{BRANCH} at {head}; nothing to run on this machine." in done.stdout


def test_merge_says_that_there_is_no_ci_to_read(two):
    two.home.ready()
    done = two.home.ship("merge", "--dry-run")
    assert done.returncode == 0, done.stdout
    assert "Full test run: CI has none to read (no CI workflow)" in done.stdout
    assert "on this machine, as before" in done.stdout


# ---------------------------------------------------------------- private text

SECRET = "ghp_" + "a1" * 18
DIRTY = (
    "see /home/alice/proj/a.py, /Users/bob/x, /root/.ssh/id, C:\\Users\\carol\\y, "
    "\\\\wsl$\\Ubuntu\\home\\dave\\z, /mnt/c/Users/erin/q, file:///home/frank/r, "
    "HOME=/home/grace, -I/home/heidi/inc, /tmp/run-1/-home-ivan-proj/log, "
    "/private/var/folders/ab/cd/T, vscode-remote://wsl+ubuntu/home/judy/p, "
    f"mail mallory@example.com or {SECRET}"
)
GONE = [
    "alice",
    "bob",
    "carol",
    "dave",
    "erin",
    "frank",
    "grace",
    "heidi",
    "ivan",
    "judy",
    "mallory",
    "example.com",
    "/root",
    "/tmp",
    "folders",
]


def test_an_export_holds_no_places_names_or_addresses(two):
    here = f"{two.cloud.root}/app.py:3 on {two.cloud.env['HOME']}/x"
    two.cloud.judged(
        9,
        outcome="budget",
        items={"general:I1": item(f"{DIRTY} {here}", issue=4)},
        notes=[{"round": 1, "action": "accept", "text": DIRTY}],
    )
    (two.cloud.state_file.parent / "changes.md").write_text(f"- x {DIRTY} {here}\n")
    two.cloud.tested(notes=DIRTY)
    two.export()
    text = "\n".join(two.files().values())
    assert "app.py:3" in text  # a path in the project stays
    for word in (*GONE, SECRET, str(two.sb.tmp)):
        assert word not in text, word
    _, sha = two.ref()
    who = two.cloud.git("log", "-1", "--format=%an %ae %cn %ce %B", sha)
    assert "Test" not in who and "test@example.com" not in who
    two.bring()


def test_a_criterion_with_a_path_still_counts_after_the_import(two):
    text = "a run writes to /home/alice/out"
    two.cloud.judged()
    two.cloud.tested(criteria=[f"#1 {text}"])
    two.refresh(two.cloud, bodies={"1": f"- [ ] {text}"})
    two.export()
    assert "alice" not in two.files()["uat.json"]
    two.bring()
    found = gates(two.home.ship("status", "--json"))["tested"]
    assert found["state"] == "pass", found
    two.refresh(two.cloud, bodies={"1": f"- [ ] {text}\n- [ ] and more"})
    found = gates(two.home.ship("status", "--json"))["tested"]
    assert "no passing acceptance result for: #1 and more" in found["detail"]


def test_the_machine_is_not_named(monkeypatch):
    monkeypatch.setattr(getpass, "getuser", lambda: "zoe")
    monkeypatch.setattr(ship_private.socket, "gethostname", lambda: "zoes-pc.lan")
    monkeypatch.setenv("HOME", "/home/zoe2")
    hider = ship_private.Hider()
    assert hider.hide("Zoe ran it as zoe2 on zoes-pc") == "*** ran it as *** on ***"
    assert ship_private.Hider(keep=("zoe",)).hide("zoe") == "zoe"
    monkeypatch.setattr(getpass, "getuser", lambda: "root")
    assert "root" not in ship_private.machine_names()


@pytest.mark.parametrize(
    "text",
    [
        "uses actions/checkout@v7.0.1",
        "https://github.com/o/r/pull/7",
        "the docs/loops/x/build folder",
        "a score of 9/10 in 2/3 rounds",
    ],
)
def test_ordinary_text_stays(text):
    assert ship_private.Hider(names=()).hide(text) == text


def test_no_mark_is_longer_than_what_it_hides():
    """A text at the judge loop's length limit must not grow past it."""
    hider = ship_private.Hider(names=("abc",))
    for text in ("/home/a", "/Users/b", "/root/", "a@b.co", "/tmp/abc", "-home-a-",
                 "abc"):  # fmt: skip
        assert len(hider.hide(text)) <= len(text), text


def test_a_judges_text_is_never_part_of_a_command(two):
    text = "$(touch pwned) `touch pwned`; touch pwned #"
    two.cloud.judged(9, outcome="budget", items={"general:I1": item(text, issue=4)})
    two.cloud.tested(notes=text)
    out = two.export().stdout + two.bring().stdout
    assert "pwned" not in out
    assert not list(two.sb.tmp.rglob("pwned"))
    assert two.home.state()["items"]["general:I1"]["problem"] == text


def test_the_url_of_the_tests_is_the_one_a_clone_shows(two):
    assert two.home.git("config", "--get", "remote.origin.url") == URL


def test_a_home_folder_with_spaces_does_not_leak_a_surname():
    text = r"C:\Users\Jane Example\notes"
    assert "Example" not in ship_private.Hider(names=[]).hide(text)


def test_login_matching_the_tester_role_only_hides_private_text(two):
    two.cloud.env["LOGNAME"] = "agent"
    two.cloud.tested(notes="agent")
    two.export()
    record = json.loads(two.files()["uat.json"])
    assert record["rounds"][0]["tester"] == "agent"
    assert record["rounds"][0]["notes"] == "***"


@pytest.mark.parametrize(
    "path",
    [
        "/home/o'brien/x",
        '/Users/Jan "Peters"/x',
        "/home/Jan (Peters)/x",
        "/home/Jan,Peters/x",
        "/Users/Jan O'Brien/x",
        r"/home/jan\ peters/x",
        r"C:\Documents and Settings\Jan Peters\x",
        "/home/fixture login/x",
        r"C:\Users\Zoë Müller there",
    ],
)
def test_private_home(path):
    hidden = ship_private.Hider(names=[]).hide(path + "\nnext")
    assert hidden in ("~/x\nnext", "~\\x\nnext", "~\nnext")


def test_private_exact_home(monkeypatch):
    monkeypatch.setenv("HOME", "/custom/Jan O'Brien")
    monkeypatch.setattr(getpass, "getuser", lambda: "Jan O'Brien")
    hide = ship_private.Hider().hide
    assert hide(r"/custom/Jan\ O\'Brien/x and Jan\ O\'Brien") == "~/x and ***"
    assert hide(r"\custom\Jan O'Brien\x") == r"~\x"
    assert hide("/custom/Jan O'Brien for it") == "~ for it"


def test_private_prefix_is_not_a_complete_name(monkeypatch):
    monkeypatch.setenv("HOME", "/home/jan")
    hide = ship_private.Hider().hide
    assert hide(r"/home/jan\ peters/x") == "~/x"


def test_private_export(two):
    two.cloud.env["LOGNAME"] = "Jan O'Brien"
    notes = "\n".join(
        [
            r"/home/jan\ peters/x",
            "/Users/Jan O'Brien/x",
            r"C:\Users\Zoë Müller there",
            r"Jan\ O\'Brien",
            r"C:\Documents and Settings\Jan Peters\x",
            "see docs/guide.md",
        ]
    )
    two.cloud.tested(notes=notes)
    two.export()
    data = two.files()["uat.json"]
    assert "docs/guide.md" in data
    assert all(word not in data.lower() for word in ("peters", "brien", "müller"))


def test_private_login_in_a_criterion_is_hidden(two):
    two.cloud.env["LOGNAME"] = "Jan O'Brien"
    two.cloud.tested(criteria=[r"#1 Jan\ O\'Brien checked"])
    two.export()
    record = json.loads(two.files()["uat.json"])
    assert record["rounds"][0]["criteria"] == ["#1 *** checked"]


def test_private_login_cannot_break_a_home_prefix():
    assert ship_private.Hider(names=["Users"]).hide("/Users/Jan Peters/x") == "~/x"


@pytest.mark.parametrize("legacy", [False, True])
def test_exact_imported_criteria(two, legacy):
    text = "write /home/fixture.one/out"
    two.cloud.judged()
    two.cloud.tested(criteria=[f"#1 {text}"])
    two.refresh(two.cloud, bodies={"1": f"- [x] {text}"})
    two.export()
    two.bring()
    if legacy:
        data = two.home.tests()
        data["rounds"][-1].pop("criteria_sha256", None)
        two.home.test_file.write_text(json.dumps(data))
    else:
        two.refresh(two.cloud, bodies={"1": "- [x] write /home/fixture.two/out"})
    found = gates(two.home.ship("status", "--json"))["tested"]
    assert found["state"] == "fail"
    assert "repeat the acceptance test" in found["detail"]
    assert (
        two.home.ship("record", "--result", "pass", "--release", "no").returncode == 0
    )
    assert gates(two.home.ship("status", "--json"))["tested"]["state"] == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "-home-fixture-login-repo",
        "C--Users-fixture-login-repo",
        "%2Fhome%2Ffixture%2Elogin",
        r"\u002Fhome\u002Ffixture\u002elogin",
        "fixture%2elogin",
        r"fixture\u002elogin",
    ],
)
def test_private_spelling(text):
    hider = ship_private.Hider(names=["fixture", "fixture.login"])
    hidden = hider.hide(text)
    assert "login" not in hidden and "fixture" not in hidden


def test_route_and_common_login():
    text = "test root user GET /users/42 returns 404"
    assert ship_private.Hider(names=text.split()[:3]).hide(text) == text


def test_export_scans_fields(two):
    two.cloud.env["LOGNAME"] = "fixture.login"
    two.cloud.tested(extra={"fixture.login": 1})
    out = two.export(code=1).stdout
    assert "uat.json" in out and "extra" in out and "fixture" not in out


def test_export_preserves_routes_and_hides_encoded_names(two):
    two.cloud.env["LOGNAME"] = "fixture.login"
    route = "GET /users/42 returns 404"
    notes = (
        "-home-fixture-login-repo C--Users-fixture-login-repo "
        r"%2Fhome%2Ffixture%2Elogin \u002Fhome\u002Ffixture\u002elogin"
    )
    two.cloud.tested(criteria=[f"#1 {route}"], notes=notes)
    two.export()
    record = json.loads(two.files()["uat.json"])["rounds"][0]
    assert record["criteria"] == [f"#1 {route}"]
    assert record["notes"] == "~-repo ~-repo ~ ~"


def test_home_aliases_and_name_boundaries(monkeypatch):
    monkeypatch.setenv("HOME", "/custom/fixture.login")
    monkeypatch.setenv("USERPROFILE", r"D:\Users\other.profile")
    hide = ship_private.Hider().hide
    assert (
        hide("-custom-fixture-login-repo D--Users-other-profile-repo")
        == "~-repo ~-repo"
    )
    text = "prefixture.login fixture.login2 GET %2Fusers%2F42 returns 404"
    assert hide(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "GET /home/42/posts returns 404",
        "https://example.test/home/42/profile",
        "GET /home/42 returns 404 and docs/readme",
    ],
)
def test_keep_routes_with_more_segments(text):
    assert ship_private.Hider(names=[]).hide(text) == text
    assert not ship_private.left("changes.md", text.encode())


def test_nested_escapes_hide_only_private_text():
    hider = ship_private.Hider(names=["quux.nimbo"])
    routes = "GET /home/a/b localhost:8000/home/a/b api.example:80/home/a%25252Fb"
    text = routes + " quux%25252Enimbo%252520end"
    assert hider.hide(text) == routes + " ***%252520end"


def test_final_scan_sees_nested_escapes():
    hider = ship_private.Hider(names=["quux.nimbo"])
    assert ship_private.left("note", b"quux%2525252Enimbo", hider=hider)


def test_too_many_escape_layers_withheld(two):
    two.cloud.judged()
    two.cloud.tested(notes="quux%" + "25" * 20 + "2Enimbo")
    done = two.export()
    assert "notes line 1" in done.stdout and "escapes nested too deep" in done.stdout
    assert "[withheld]" in two.files()["uat.json"]
    assert "quux" not in done.stdout


def test_html_entities_in_export(two):
    two.cloud.env["LOGNAME"] = "fix.ture"
    notes = []
    for slash in ("&#47;", "&#x2F;", "&sol;", "&sol", "&#47", "&#x2F"):
        path = f"{slash}home{slash}quux{slash}x fix&#46;ture"
        for _ in range(6):
            notes.append(path)
            path = path.replace("&", "&amp;")
    two.cloud.tested(notes="\n".join(notes))
    two.export()
    record = json.loads(two.files()["uat.json"])["rounds"][0]
    for line in record["notes"].splitlines():
        assert line.startswith("~") and "quux" not in line and line.endswith("x ***")


def test_escaped_login_boundaries(two):
    two.cloud.env["LOGNAME"] = "zorbel"
    lines = []
    for code in ("n", "r", "t", "b", "f", "v", "u0020", "x20", "U00000020", "040"):
        for level in range(10):
            sep = "\\" * (2**level) + code
            lines.append(f"ran{sep}zorbel here and zorbel{sep}again")
    two.cloud.tested(notes="\n".join(lines))
    two.export()
    record = json.loads(two.files()["uat.json"])["rounds"][0]
    assert record["notes"] == "\n".join(lines).replace("zorbel", "***")
    two.bring()


def surround(rng, text):
    def words():
        return "".join(rng.choices(string.ascii_letters + " .,!?-:012", k=24))

    return f"{words()} [{text}] {words()}"


def layered(rng, char, depth):
    """Wrap the leading escape marker to grow linearly even at depth ten."""
    named = {"/": "sol", ".": "period", "&": "amp", "%": "percnt", "\\": "bsol"}
    value = char
    for _ in range(depth):
        head, tail = value[0], value[1:]
        n = ord(head)
        forms = [
            f"%{n:02X}",
            rf"\u{n:04X}",
            rf"\x{n:02X}",
            rf"\{n:03o}",
            f"&#{n}",
            f"&#x{n:x}",
            "&" + named[head],
        ]
        if head in "/\\":
            forms.append("\\" + head)
        prefix = rng.choice(forms)
        if prefix.startswith("&") and (
            rng.getrandbits(1) or tail[:1] in string.hexdigits
        ):
            prefix += ";"
        value = prefix + tail
    return value


@pytest.mark.parametrize("depth", range(1, 11))
def test_random_private_export(two, depth):
    rng = random.Random(518 + depth)
    lines, expected = [], []
    login = "".join(rng.choices(string.ascii_lowercase, k=9))
    two.cloud.env["LOGNAME"] = login + ".nimbo"
    for _ in range(24):
        leaf = "".join(rng.choices(string.ascii_lowercase, k=9))
        path = layered(rng, "/", depth) + "home/" + leaf + "/out"
        name = login + layered(rng, ".", depth) + "nimbo"
        line = surround(rng, path + " " + name)
        lines.append(line)
        expected.append(line.replace(path, "~/out").replace(name, "***"))
    two.cloud.tested(notes="\n".join(lines))
    two.export()
    record = json.loads(two.files()["uat.json"])["rounds"][0]
    # Compare the entire output to independently constructed safe plaintext.
    assert record["notes"].splitlines() == expected


def test_random_ordinary_export(two):
    rng = random.Random(519)
    notes = "\n".join(
        surround(rng, layered(rng, ".", rng.randint(1, 10))) for _ in range(100)
    )
    two.cloud.tested(notes=notes)
    two.export()
    assert json.loads(two.files()["uat.json"])["rounds"][0]["notes"] == notes


def test_private_only_in_an_intermediate_view():
    hider = ship_private.Hider(names=["zorbel"])
    text = "ran%20zorbel%2561"
    assert ship_private.left("note", text.encode(), hider=hider)
    assert hider.hide(text) == "ran%20***%2561"


def test_exact_decode_limit():
    hide = ship_private.Hider(names=["fix.ture"]).hide
    layers = "25" * (ship_private.DECODE_LIMIT - 1)
    assert hide(f"fix%{layers}2Eture") == "***"
    assert hide(f"fix%25{layers}2Eture") == "[withheld]"


def test_api_routes_and_ambiguous_homes(two):
    two.cloud.env["LOGNAME"] = "zorbel"
    routes = (
        '/api/home/x/y /v1/Users/42/home GET "/home/a/b" '
        "POST '/Users/z/q' /users/x/home"
    )
    notes = routes + " /home/quux/y /api/home/zorbel/y"
    two.cloud.tested(notes=notes)
    two.export()
    record = json.loads(two.files()["uat.json"])["rounds"][0]
    assert record["notes"] == routes + " ~/y /api~/y"
    two.bring()


def test_export_grep_codes(two):
    two.cloud.env["LOGNAME"] = "zorbel.vim"
    lines = [
        f"{esc}[01;31m{esc}[Kzorbel.vim{esc}[m{esc}[K"
        for esc in ("", "?", "\ufffd", "\u241b")
    ]
    two.cloud.tested(notes="\n".join(lines))
    two.export()
    notes = json.loads(two.files()["uat.json"])["rounds"][0]["notes"]
    assert notes.splitlines() == [v.replace("zorbel.vim", "***") for v in lines]


def test_export_mixed_utf8(two):
    two.cloud.env["LOGNAME"] = "zoëbel"
    lines = [r"zo\0303\0253bel", r"zo\u00c3\u00abbel", "zo&#195;&#171;bel", "zoÃ«bel"]
    two.cloud.tested(notes="\n".join(lines))
    two.export()
    notes = json.loads(two.files()["uat.json"])["rounds"][0]["notes"]
    assert notes.splitlines() == ["***" for v in lines]


@pytest.mark.parametrize("index", range(5))
def test_varied_export(two, index):
    from time import monotonic

    from test_ship_growth import VARIED, varied

    two.cloud.env["LOGNAME"] = "Quilla van Zorbel"
    two.cloud.judged()
    value = varied(VARIED[index])
    (two.cloud.state_file.parent / "changes.md").write_text(value)
    start = monotonic()
    two.export()
    elapsed = monotonic() - start
    print(f"export {index} took {elapsed:.3f}s")
    assert elapsed < 10
    assert two.files()["changes.md"] == value.strip()


def test_export_line_boundaries(two):
    two.cloud.env.update(LOGNAME="Quilla van Zorbel", USER="zorbel.vim")
    public = r"{\"path\":\"src\/a\/b.py\",\"line\":202,\"ok\":\"a\nb\"}"
    route = "**POST** `/home/list`"
    text = "\n".join([route, public, "zorbel&#46%3Bvim", public])
    two.cloud.tested(notes=text)
    two.export()
    assert json.loads(two.files()["uat.json"])["rounds"][0]["notes"] == text.replace(
        "zorbel&#46%3Bvim", "***"
    )


def test_deep_line_export(two):
    two.cloud.judged()
    (two.cloud.state_file.parent / "changes.md").write_text(
        "before\n%" + "25" * 500000 + "zorbel.vim\nafter"
    )
    done = two.export()
    assert two.files()["changes.md"] == "before\n[withheld]\nafter"
    assert "changes.md line 2: escapes nested too deep" in done.stdout
    assert "zorbel" not in done.stdout
    two.bring()


@pytest.mark.parametrize("limit", [1, 20000, 130000])
def test_export_budget(two, monkeypatch, limit):
    import records_fixtures

    script = two.sb.tmp / "budget.py"
    script.write_text(
        f"import sys\nsys.path.insert(0,{str(records_fixtures.SHIP.parent)!r})\n"
        f"import ship_private, ship\nship_private.WORK_LIMIT={limit}\n"
        "sys.exit(ship.main())\n"
    )
    monkeypatch.setattr(records_fixtures, "SHIP", script)
    two.cloud.tested(notes="safe\n" + "x" * 50000 + "zorbel.vim")
    if limit == 1:
        not_sent(two, "uat.json", "withheld")
        return
    done = two.export()
    assert "uat.json.rounds[0].notes line 2: work limit reached" in done.stdout
    assert "zorbel" not in done.stdout
    assert json.loads(two.files()["uat.json"])["rounds"][0]["notes"] == "[withheld]"
    two.bring()


def test_repeated_and_hostile_exports(two):
    two.cloud.env["LOGNAME"] = "zorbel.vim"
    two.cloud.judged()
    folder = two.cloud.state_file.parent
    size = 2**20
    unit = r"{\"path\":\"src\/a\/b.py\",\"line\":202,\"ok\":\"a\nb\"}" + "\n"
    json_lines = (unit * (size // len(unit) + 1))[:size]
    escapes = "%41" * (size // 3)
    noise = "".join(random.Random(518015).choices("%&#\\0123456789", k=size - 11))
    (folder / "changes.md").write_text(json_lines)
    (folder / "questions.md").write_text(escapes)
    (folder / "followups.md").write_text(noise + " zorbel.vim")
    done = two.export()
    files = two.files()
    assert files["changes.md"] == json_lines.strip()
    assert files["questions.md"] == escapes
    assert files["followups.md"] == "[withheld]"
    assert "followups.md line 1: invalid character reference" in done.stdout
    assert "zorbel" not in done.stdout


@pytest.mark.parametrize("index", range(5))
def test_export_encoded_octal_digit(two, index):
    from test_ship_privacy import F1, PRIVATE

    login = PRIVATE[index]
    two.cloud.env["LOGNAME"] = login
    two.cloud.tested(notes="\n".join(login.replace("i", part) for part in F1))
    two.export()
    assert json.loads(two.files()["uat.json"])["rounds"][0]["notes"].splitlines() == [
        "***"
    ] * len(F1)
