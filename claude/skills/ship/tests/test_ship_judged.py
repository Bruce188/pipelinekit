"""The judged gate: the build was judged after the acceptance test."""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import ship_judged
from ship_fixtures import BRANCH, SHIP, gates, last_line, ref, refused, ship

SLUG = "feat-1-thing"
LOOP_DIR = f"docs/loops/{SLUG}/build"
RECORD = f"docs/loops/{SLUG}/build/state.json"
MOVE = f"move the folder docs/loops/{SLUG}/build away and judge again"
UNREADABLE = f"not a readable judge record ({RECORD}): {MOVE}"
NO_RECORD = (
    f"no judge record ({RECORD}, in this checkout): run /judge-loop "
    "(loop.py start build), or loop.py skip --reason for a change with nothing "
    "to judge"
)
LOOP = SHIP.parents[1] / "judge-loop" / "loop.py"
SWITCH_CASES = SHIP.parents[1] / "judge-loop" / "tests" / "switch_cases.json"
ROOT = SHIP.parents[3]
# One marker says the tests run from the repository; there the files they read
# must be there, not skipped.
IN_REPO = (ROOT / "scripts" / "install.sh").is_file()


def repo_file(path):
    if not IN_REPO:
        pytest.skip("not running from the repository")
    assert path.is_file(), path
    return path


def judged(sb, **env):
    done = sb.ship("status", "--json", **env)
    return gates(done)["judged"]


def stops(sb):
    """Whether the status asks the user, and its exit code."""
    done = sb.ship("status", "--json")
    return json.loads(done.stdout)["stop"], done.returncode


def detail(sb, **env):
    return judged(sb, **env)["detail"]


def filed(sb, line):
    """An issue number for an item the loop left, as the user writes it."""
    path = sb.work / LOOP_DIR / "leftovers" / "all.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(line + "\n")


def short(sb, ref="HEAD"):
    return sb.git("rev-parse", "--short=7", ref)


# ---------------------------------------------------------------- the gate in place


def test_green_then_tested_then_judged(sb):
    names = list(gates(sb.ship("status", "--json")))
    assert names.index("green") + 1 == names.index("tested")
    assert names.index("tested") + 1 == names.index("judged")


def test_a_passed_test_without_a_judge_record_is_not_merged(sb):
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr
    done = refused(sb, "judged", 1)
    assert last_line(done) == f"Not merged: judged: {NO_RECORD}."


def test_a_judged_and_tested_branch_merges(sb):
    sb.passed()
    done = sb.ship("merge", "--grace", "0")
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(sb.calls("pr merge")) == 1


def test_without_a_pull_request_the_record_is_still_read(sb):
    sb.state(pr=None)
    assert detail(sb) == NO_RECORD
    sb.judged()
    assert detail(sb) == f"done, 10 from 1 judge in 1 round on {short(sb)}"


# ---------------------------------------------------------------- Judge loop: off


@pytest.mark.parametrize("rel", ["CLAUDE.md", ".claude/CLAUDE.md"])
def test_off_on_the_base_branch_passes(sb, rel):
    text = "# Project\n\nJudge loop: off\n"
    sb.change(rel, text, text + "More.\n")
    gate = judged(sb)
    assert gate["state"] == "pass"
    assert gate["detail"] == f"off ({rel}:3 on main)"


def test_off_only_on_the_branch_does_not_count(sb):
    sb.change("CLAUDE.md", "# Project\n", "Judge loop: off\n")
    assert detail(sb) == NO_RECORD


def test_off_inside_a_code_block_does_not_count(sb):
    text = "```\nJudge loop: off\n```\n"
    sb.change("CLAUDE.md", text, text + "More.\n")
    assert detail(sb) == NO_RECORD


def test_off_after_blank_lines_on_the_base_branch_names_its_line(sb):
    text = "\n\nJudge loop: off\n"
    sb.change("CLAUDE.md", text, text + "More.\n")
    assert detail(sb) == "off (CLAUDE.md:3 on main)"


def test_an_indented_off_line_on_the_base_branch_is_code(sb):
    text = "    Judge loop: off\n"
    sb.change("CLAUDE.md", text, text + "More.\n")
    assert detail(sb) == NO_RECORD


def test_a_base_file_over_a_megabyte_is_not_read(sb):
    text = "Judge loop: off\n" + "\u00e9" * 600_000 + "\n"
    sb.change("CLAUDE.md", text, text + "More.\n")
    assert detail(sb) == NO_RECORD


def test_off_in_the_user_file_under_claude_home(sb):
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir()
    (home / "CLAUDE.md").write_text("Judge loop: OFF\n")
    assert detail(sb) == "off ($CLAUDE_HOME/CLAUDE.md:1)"


def test_off_in_the_user_file_under_home(sb):
    home = Path(sb.env["HOME"]) / ".claude"
    home.mkdir()
    (home / "CLAUDE.md").write_text("# Me\n\nJudge loop: off\n")
    assert detail(sb, CLAUDE_HOME="") == "off (~/.claude/CLAUDE.md:3)"


def link_user_file(sb, make):
    """Make ~/.claude/CLAUDE.md a link to what `make` puts at a path it is given."""
    home = Path(sb.env["HOME"]) / ".claude"
    home.mkdir()
    folder = sb.tmp / "dotfiles"
    folder.mkdir()
    target = folder / "CLAUDE.md"
    (home / "CLAUDE.md").symlink_to(make(target) or target)


def off_file(path):
    path.write_text("# Me\n\nJudge loop: off\n")


def test_a_linked_user_file_is_read_by_status_and_merge(sb):
    link_user_file(sb, off_file)
    assert detail(sb, CLAUDE_HOME="") == "off (~/.claude/CLAUDE.md:3)"
    done = sb.ship("record", "--result", "pass", "--release", "no")
    assert done.returncode == 0, done.stderr
    done = sb.ship("merge", "--grace", "0", CLAUDE_HOME="")
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(sb.calls("pr merge")) == 1


def make_fifo(path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no named pipes")
    os.mkfifo(path)


def make_big(path):
    off_file(path)
    with path.open("a") as fh:
        fh.write("x" * (1024 * 1024))


def device(path):
    if not Path(os.devnull).is_char_device():
        pytest.skip("no character device")
    return Path(os.devnull)


LINKED = {
    "a named pipe": (make_fifo, "a named pipe, not a regular file"),
    "a folder": (Path.mkdir, "a folder, not a file"),
    "a missing file": (lambda path: None, "a link to a missing file"),
    "a device": (device, "not a regular file"),
    "a file over a megabyte": (make_big, "larger than 1 MB"),
}


POINTER = (
    "your user-level CLAUDE.md cannot be read and may say `Judge loop: off`: "
    "see the policy gate"
)


@pytest.mark.parametrize("kind", LINKED)
def test_a_link_to_something_else_is_named_in_one_line(sb, kind):
    make, why = LINKED[kind]
    link_user_file(sb, make)
    sb.passed()
    line = (
        f"cannot read ~/.claude/CLAUDE.md ({why}): "
        "make it a readable regular file or remove it"
    )
    found = gates(sb.ship("status", "--json", timeout=20, CLAUDE_HOME=""))
    # The cause is named once, by the policy gate; the judged gate points to it.
    assert (found["policy"]["state"], found["policy"]["detail"]) == ("fail", line)
    assert (found["judged"]["state"], found["judged"]["detail"]) == ("fail", POINTER)
    done = sb.ship(
        "merge", "--grace", "0", "--timeout", "1", timeout=20, CLAUDE_HOME=""
    )
    assert done.returncode == 3, done.stdout + done.stderr
    assert sb.calls("pr merge") == [] and sb.calls("pr ready") == []
    assert line in last_line(done)


def test_an_off_line_on_the_base_branch_passes_past_an_unreadable_user_file(sb):
    text = "Judge loop: off\n"
    sb.change("CLAUDE.md", text, text + "More.\n")
    link_user_file(sb, lambda path: None)
    assert judged(sb, CLAUDE_HOME="")["state"] == "pass"


def test_both_gates_read_claude_md_through_one_helper():
    import ship_gates

    assert ship_gates.read_policy is ship_judged.read_policy
    assert ship_gates.READ_FIX == ship_judged.READ_FIX


def test_the_kit_template_as_user_file_does_not_switch_the_judge_off(sb):
    template = repo_file(SHIP.parents[2] / "CLAUDE.md.template")
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir()
    (home / "CLAUDE.md").write_text(template.read_text())
    assert detail(sb) == NO_RECORD


def first_switches(text):
    """The first valid line per key of one text, as {key: value}."""
    out = {}
    for key, value, _, _ in ship_judged.parse_switches(text):
        if value is not None and key not in out:
            out[key] = value
    return out


def loop_start():
    sys.path.insert(0, str(repo_file(LOOP).parent))
    try:
        import loop_start  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    return loop_start


def test_the_switch_rule_is_the_judge_loops(sb, monkeypatch):
    cases = json.loads(repo_file(SWITCH_CASES).read_text())["cases"]
    assert len(cases) >= 30
    theirs = loop_start().parse_switches
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir()
    monkeypatch.setenv("CLAUDE_HOME", str(home))
    offs = 0
    for case in cases:
        text = case["text"]
        assert first_switches(text) == case["switches"], case["name"]
        found = ship_judged.parse_switches(text)
        assert found == theirs(text), case["name"]
        # What the gate reports: the line and the file it stands in.
        lines = [n for k, v, n, _ in found if k == "Judge loop" and v == "off"]
        want = f"$CLAUDE_HOME/CLAUDE.md:{lines[0]}" if lines else ""
        (home / "CLAUDE.md").write_text(text)
        assert ship_judged.off_line(SimpleNamespace(), "") == (want, ""), case["name"]
        offs += bool(lines)
    assert offs >= 3


def test_the_stop_rules_are_the_judge_loops():
    assert ship_judged.STOP_RULES == loop_start().STOP_RULES


def test_the_extra_roles_and_switch_lines_are_the_judge_loops():
    loop = loop_start()
    assert loop.EXTRA_ROLES == ship_judged.EXTRA_ROLES
    assert ship_judged.SWITCH.pattern == loop.SWITCH.pattern
    assert ship_judged.SWITCH.flags == loop.SWITCH.flags


# ---------------------------------------------------------------- the record's path


def test_a_branch_name_that_cannot_name_a_record(sb):
    sb.git("checkout", "-q", "-b", "feat/" + "a" * 90)
    sb.state(pr=None)
    assert detail(sb) == "the branch name cannot name a judge record: rename the branch"


def test_an_off_line_comes_before_the_branch_name(sb):
    sb.git("checkout", "-q", "-b", "feat/" + "a" * 90)
    sb.state(pr=None)
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir()
    (home / "CLAUDE.md").write_text("Judge loop: off\n")
    assert judged(sb) == {
        "gate": "judged",
        "state": "pass",
        "detail": "off ($CLAUDE_HOME/CLAUDE.md:1)",
        "hints": [],
    }


@pytest.mark.parametrize(
    "level",
    ["docs", "docs/loops", f"docs/loops/{SLUG}", f"docs/loops/{SLUG}/build", RECORD],
)
def test_a_record_reached_through_a_link_fails(sb, level):
    path = sb.judged()
    moved = sb.tmp / "moved"
    (sb.work / level).rename(moved)
    (sb.work / level).symlink_to(moved)
    assert path.exists()
    assert detail(sb) == (
        f"the judge record is reached through a link ({RECORD}): replace the "
        f"link with a plain folder, then {MOVE}"
    )


@pytest.mark.parametrize("rel", ["docs/loops/x/notes.md", "DOCS/Loops/x/notes.md"])
def test_tracked_files_under_docs_loops_fail(sb, rel):
    file = sb.work / rel
    file.parent.mkdir(parents=True)
    file.write_text("x\n")
    sb.git("add", "-f", "--", rel)
    sb.git("commit", "-q", "-m", "chore: notes")
    sb.judged()
    reason = detail(sb)
    assert reason == (
        "files under docs/loops are tracked by git; the judge record must be a "
        f"local file: git -C {shlex.quote(str(sb.work))} rm -r --cached "
        "':(icase)docs/loops', then judge again"
    )
    command = reason.split("local file: git ")[1].removesuffix(", then judge again")
    sb.git(*shlex.split(command))
    assert file.exists() and "tracked by git" not in detail(sb)


@pytest.mark.parametrize(
    "var",
    [
        "GIT_LITERAL_PATHSPECS",
        "GIT_NOGLOB_PATHSPECS",
        "GIT_GLOB_PATHSPECS",
        "GIT_ICASE_PATHSPECS",
    ],
)
def test_a_tracked_record_is_found_whatever_the_pathspec_settings(sb, var):
    sb.judged()
    sb.git("add", "-f", "--", RECORD)
    sb.git("commit", "-q", "-m", "chore: record")
    assert detail(sb, **{var: "1"}) == (
        "files under docs/loops are tracked by git; the judge record must be a "
        f"local file: git -C {shlex.quote(str(sb.work))} rm -r --cached "
        "':(icase)docs/loops', then judge again"
    )


def gate_here(sb, monkeypatch, base="main", failing=lambda args: False, answer=None):
    """The gate in this process, with the sandbox's homes and git config; the
    git calls `failing` picks give `answer`."""
    for name in ("CLAUDE_HOME", "HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
        monkeypatch.setenv(name, sb.env[name])

    def try_git(*args):
        if failing(args):
            return answer
        return ship.run(["git", *args], cwd=sb.work)

    repo = SimpleNamespace(
        root=sb.work, branch=BRANCH, remote="origin", try_git=try_git
    )
    return ship_judged.judged_gate(repo, sb.head(), base)


def gate_with(sb, monkeypatch, failing, answer):
    found = gate_here(sb, monkeypatch, failing=failing, answer=answer)
    assert found["state"] == "fail"
    return found["detail"]


def test_without_a_base_an_off_line_on_main_is_not_read(sb, monkeypatch):
    text = "Judge loop: off\n"
    sb.change("CLAUDE.md", text, text + "More.\n")
    asked = []
    monkeypatch.setattr(ship_judged, "base_blob", lambda *a: asked.append(a))
    found = gate_here(sb, monkeypatch, base="")
    assert (found["state"], found["detail"]) == ("fail", NO_RECORD)
    assert asked == []


def test_without_a_base_the_user_file_is_read(sb, monkeypatch):
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir()
    (home / "CLAUDE.md").write_text("Judge loop: off\n")
    found = gate_here(sb, monkeypatch, base="")
    assert (found["state"], found["detail"]) == (
        "pass",
        "off ($CLAUDE_HOME/CLAUDE.md:1)",
    )


GIT_FAILS = (128, "", "hint: x\nfatal: bad object")


def test_a_git_failure_is_told_apart_from_no_tracked_files(sb, monkeypatch):
    sb.judged()
    found = gate_with(
        sb,
        monkeypatch,
        lambda args: "ls-files" in args,
        (128, "", "hint: x\nfatal: bad index file"),
    )
    assert found == (
        "git ls-files could not say whether files under docs/loops are tracked: "
        "fatal: bad index file"
    )


# ---------------------------------------------------------------- reading the record


def test_a_folder_where_the_record_should_be_is_unreadable(sb):
    (sb.work / RECORD).mkdir(parents=True)
    assert detail(sb) == UNREADABLE


def test_a_record_over_five_megabytes_is_unreadable(sb):
    path = sb.judged()
    with path.open("a") as fh:
        fh.write(" " * (5 * 1024 * 1024))
    assert detail(sb) == UNREADABLE


needs_fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes")


def quick_detail(sb):
    """The gate's detail; a ship.py that waits on a pipe fails the test."""
    return gates(sb.ship("status", "--json", timeout=20))["judged"]["detail"]


@needs_fifo
def test_a_named_pipe_where_the_record_should_be_is_unreadable(sb):
    path = sb.judged()
    path.unlink()
    os.mkfifo(path)
    assert quick_detail(sb) == UNREADABLE


@needs_fifo
def test_a_named_pipe_as_the_user_file_is_named_not_waited_on(sb):
    home = Path(sb.env["CLAUDE_HOME"])
    home.mkdir()
    os.mkfifo(home / "CLAUDE.md")
    code = (
        "from types import SimpleNamespace; import ship_judged; "
        "print(repr(ship_judged.off_line(SimpleNamespace(), '')))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SHIP.parent,
        env=sb.env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    why = "cannot read $CLAUDE_HOME/CLAUDE.md (a named pipe, not a regular file)"
    assert done.stdout == repr(("", why)) + "\n", done.stderr


BAD_FIELDS = {
    "budget is a bool": {"budget": True},
    "items is a list": {"items": []},
    "an item is a string": {"items": {"I1": "x"}},
    "an item has no open": {"items": {"I1": {"kind": "blocking", "settled": {}}}},
    "raised_again is text": {
        "items": {
            "I1": {
                "kind": "blocking",
                "open": True,
                "settled": {"round": 1, "raised_again": "1"},
            }
        }
    },
    "a switch is a string": {"switches": ["Judges: x"]},
    "panel is text": {"panel": "general"},
    "the commit is not a hash": {"commit": "HEAD"},
    "the commit is an option": {"commit": "-x"},
    "an unknown outcome": {"outcome": "merged"},
    "an unknown kind": {"kind": "x;y"},
    "a skip without counts": {"outcome": "skip", "skip": {"reason": "x"}},
}


@pytest.mark.parametrize("fields", BAD_FIELDS.values(), ids=BAD_FIELDS.keys())
def test_a_record_with_a_wrong_field_is_unreadable(sb, fields):
    sb.judged(**fields)
    assert detail(sb) == UNREADABLE


@pytest.mark.parametrize("text", ["{", "[]", '{"schema": "1"}', "\xff"])
def test_a_record_that_is_not_a_json_object_is_unreadable(sb, text):
    path = sb.judged()
    path.write_bytes(text.encode("latin-1"))
    assert detail(sb) == UNREADABLE


def test_a_record_of_another_schema(sb):
    sb.judged(schema=3)
    assert detail(sb) == (
        f"the judge record {RECORD} was written by another version of the kit: "
        "run the installer"
    )


def test_a_plan_record(sb):
    sb.judged(kind="plan")
    assert detail(sb) == f"the record {RECORD} is for a plan loop: {MOVE}"


@pytest.mark.parametrize(
    ("branch", "shown"),
    [("feat/2-other", "feat/2-other"), ("feat/\x1b[2J", "another branch")],
)
def test_a_record_for_another_branch(sb, branch, shown):
    sb.judged(branch=branch)
    assert detail(sb) == f"the record {RECORD} is for {shown}: {MOVE}"


@pytest.mark.parametrize(
    ("outcome", "tail"),
    [
        (
            "skip",
            "skipped against develop, the pull request goes to main: loop.py "
            "skip again with --base main",
        ),
        (
            "done",
            "judged against develop, the pull request goes to main: /judge-loop "
            "(loop.py start build --base main)",
        ),
        (
            "open",
            "judged against develop, the pull request goes to main: /judge-loop "
            "(loop.py abandon, then loop.py start build --base main)",
        ),
    ],
)
def test_a_record_against_another_base(sb, outcome, tail):
    sb.judged(outcome=outcome, base="develop")
    assert detail(sb) == tail


# ---------------------------------------------------------------- outcomes


@pytest.mark.parametrize(("outcome", "n"), [("open", 2), ("stalled", 1)])
def test_an_unfinished_loop(sb, outcome, n):
    sb.judged(outcome=outcome)
    assert (
        detail(sb)
        == f"judge loop {LOOP_DIR} not finished (round {n} of 5): loop.py status"
    )
    assert stops(sb) == (False, 1)


@pytest.mark.parametrize("outcome", ["ask", "blocked", "spent"])
def test_a_loop_waiting_for_the_user_stops_the_merge(sb, outcome):
    sb.passed()
    sb.judged(outcome=outcome)
    assert stops(sb) == (True, 3)
    done = refused(sb, "judged", 3)
    why = ship_judged.STOP_WHY[outcome][:-1]
    assert last_line(done) == (
        f"STOP: judged: the judge loop {LOOP_DIR} is waiting for the user. "
        f"{why} (loop.py status). Ask the user."
    )


def test_an_abandoned_loop(sb):
    sb.judged(outcome="abandoned")
    assert detail(sb) == (
        f"judge loop {LOOP_DIR} abandoned: /judge-loop (loop.py start build)"
    )


def test_a_skip_on_the_head_passes(sb):
    sb.judged(outcome="skip")
    gate = judged(sb)
    assert gate["state"] == "pass"
    assert gate["detail"] == f"skipped on {short(sb)} (1 file, 2 lines): docs only"


def test_a_skip_the_user_asked_for_says_so_and_its_reason_is_cleaned(sb):
    skip = {"reason": "a\x1b[31mb\nc\u200b", "files": 3, "lines": 1, "user_ok": True}
    sb.judged(outcome="skip", skip=skip)
    assert detail(sb) == (
        f"skipped on {short(sb)} (3 files, 1 line, user asked): a [31mb c"
    )


def test_a_skip_before_new_commits_fails(sb):
    sb.judged(outcome="skip")
    sb.commit("feat: more")
    sb.git("push", "-q", "origin", BRANCH)
    sb.state()
    assert detail(sb) == (
        "new commits since the skip: judge them with /judge-loop (loop.py start "
        "build), or skip again if there is still nothing to judge"
    )


def test_commits_after_the_judged_one_are_counted(sb):
    sb.judged()
    first = short(sb)
    (sb.work / "app.py").write_text("a\nb\n")
    sb.git("add", "app.py")
    sb.git("commit", "-q", "-m", "fix: after")
    sb.git("push", "-q", "origin", BRANCH)
    sb.state()
    gate = judged(sb)
    assert gate["state"] == "pass"
    assert gate["detail"] == (
        f"done, 10 from 1 judge in 1 round on {first} (1 commit before the head); "
        "1 file, 2 lines since"
    )


def test_commits_merged_in_from_the_base_are_not_counted(sb):
    sb.judged()
    first = short(sb)
    sb.git("checkout", "-q", "main")
    (sb.work / "base.txt").write_text("x\ny\nz\n")
    sb.git("add", "base.txt")
    sb.git("commit", "-q", "-m", "feat: on main")
    sb.git("push", "-q", "origin", "main")
    sb.git("checkout", "-q", BRANCH)
    sb.git("merge", "-q", "--no-edit", "main")
    (sb.work / "app.py").write_text("a\nb\n")
    sb.git("add", "app.py")
    sb.git("commit", "-q", "-m", "fix: after")
    sb.git("push", "-q", "origin", BRANCH)
    sb.state()
    assert detail(sb) == (
        f"done, 10 from 1 judge in 1 round on {first} (2 commits before the head); "
        "1 file, 2 lines since"
    )


def test_a_judged_commit_no_longer_on_the_branch(sb):
    tree = sb.git("rev-parse", "HEAD^{tree}")
    other = sb.git("commit-tree", tree, "-m", "elsewhere")
    sb.judged(commit=other)
    assert detail(sb) == (
        f"the judged commit {other[:7]} is no longer on this branch (rebased or "
        "amended): judge again"
    )


def test_an_unknown_judged_commit_names_the_git_error(sb):
    sb.judged(commit="0" * 40)
    found = detail(sb)
    assert found.startswith(
        "the judged commit 0000000 is no longer on this branch (rebased or "
        "amended): judge again (fatal: "
    ), found


def judged_before_the_head(sb):
    """A done record one commit before the head; the judged commit, short."""
    sb.judged()
    first = short(sb)
    sb.commit("fix: after")
    return first


def test_a_git_failure_placing_the_judged_commit_against_the_base(sb, monkeypatch):
    first = judged_before_the_head(sb)
    found = gate_with(
        sb,
        monkeypatch,
        lambda args: args[0] == "merge-base" and args[-1].startswith("refs/"),
        GIT_FAILS,
    )
    assert found == (
        f"git merge-base could not place {first} against main: fatal: bad object"
    )


@pytest.mark.parametrize(
    ("command", "answer", "why"),
    [
        ("rev-list", GIT_FAILS, "fatal: bad object"),
        ("rev-list", (0, "many", ""), "git rev-list gave no count"),
        ("log", GIT_FAILS, "fatal: bad object"),
    ],
    ids=["rev-list fails", "rev-list gives no count", "the size fails"],
)
def test_a_git_failure_measuring_the_commits_since_the_judged_one(
    sb, monkeypatch, command, answer, why
):
    first = judged_before_the_head(sb)
    found = gate_with(sb, monkeypatch, lambda args: args[0] == command, answer)
    assert found == f"git could not measure the commits since {first}: {why}"


def test_a_judged_commit_already_on_the_base(sb):
    sb.judged(commit=sb.git("rev-parse", "origin/main"))
    assert detail(sb) == (
        f"the judged commit {short(sb, 'origin/main')} is already on main: judge "
        "the branch's own commits with /judge-loop (loop.py start build)"
    )


def item(kind, open_=True, settled=None):
    return {"kind": kind, "open": open_, "settled": settled or {}}


SETTLED = {"round": 1, "user_ok": False, "note": "n", "raised_again": 0}
PASSES = {
    "budget": (
        {"outcome": "budget", "items": {"I1": item("improvement"), "I2": item("x")}},
        "budget used, 2 items left, on {sha}",
    ),
    "stopped early": (
        {
            "outcome": "budget",
            "stop": {"rule": "all-nits", "round": 1, "why": "round 1 raised only nits"},
            "items": {"I1": item("improvement")},
        },
        "stopped early by all-nits after round 1, 1 item left, on {sha}",
    ),
    "accepted": (
        {"outcome": "accepted", "items": {"B1": item("blocking")}},
        "accepted by the user in round 1 of 5 with 1 item left (1 blocking), on {sha}",
    ),
    "settled": (
        {"items": {"B1": item("blocking", settled=SETTLED)}},
        "done, 10 from 1 judge in 1 round on {sha}; 1 settled (1 blocking)",
    ),
    "raised again": (
        {
            "outcome": "budget",
            "items": {"I1": item("improvement", settled=dict(SETTLED, raised_again=1))},
        },
        "budget used, 1 item left, on {sha}",
    ),
    "panel forced": (
        {"panel_forced": "full", "panel": ["general", "tests"]},
        "done, 10 from 2 judges in 1 round on {sha}; panel forced: --panel full",
    ),
    "judge rounds": (
        {"switches": [{"key": "Judge rounds", "value": 3, "where": "CLAUDE.md:1"}]},
        "done, 10 from 1 judge in 1 round on {sha}; Judge rounds: 3",
    ),
    "fallback agents": (
        {"agents": "fallback"},
        "done, 10 from 1 judge in 1 round on {sha}; agents: fallback",
    ),
}


@pytest.mark.parametrize(("fields", "reason"), PASSES.values(), ids=PASSES.keys())
def test_the_pass_reason(sb, fields, reason):
    sb.judged(**fields)
    for name in ("I1", "I2", "B1"):
        filed(sb, f"- [ ] {name}: filed as #50")
    gate = judged(sb)
    assert gate["state"] == "pass"
    assert gate["detail"] == reason.format(sha=short(sb))


SIX = ["correctness", "security", "tests", "operations", "user-experience", "scope"]
THREE = ["correctness+tests", "security+operations", "user-experience+scope"]
COMBINED_PASSES = {
    "three": ([], [], "3 combined judges"),
    "codex": (["codex"], ["codex"], "3 combined judges and codex"),
    "codex and strongest": (
        ["codex", "strongest"],
        ["codex", "strongest"],
        "3 combined judges, codex and strongest",
    ),
    "panel order, not scores order": (
        ["strongest", "codex"],
        ["codex", "strongest"],
        "3 combined judges, strongest and codex",
    ),
    "a panel holding a non-string": ([{"x": 1}, 7, "codex"], ["codex"], None),
}


@pytest.mark.parametrize(
    ("extra", "scored", "who"), COMBINED_PASSES.values(), ids=COMBINED_PASSES.keys()
)
def test_the_pass_reason_of_a_combined_last_round(sb, extra, scored, who):
    commit = sb.head()
    rounds = [
        {"n": n, "commit": commit, "panel": "full", "scores": dict.fromkeys(SIX, 9)}
        for n in (1, 2)
    ]
    scores = dict.fromkeys(THREE + scored, 10)
    rounds.append({"n": 3, "commit": commit, "panel": "combined", "scores": scores})
    sb.judged(panel=SIX + extra, rounds=rounds)
    gate = judged(sb)
    assert gate["state"] == "pass"
    who = who or "3 combined judges and codex"
    assert gate["detail"] == f"done, 10 from {who} in 3 rounds on {short(sb)}"


@pytest.mark.parametrize(
    ("rounds", "n"),
    [([], 0), (["x"], 1), ([{"panel": "combined", "scores": []}], 1)],
    ids=["no rounds", "a round that is a string", "scores that are a list"],
)
def test_a_pass_reason_from_a_bad_last_round_counts_the_panel(sb, rounds, n):
    sb.judged(panel=SIX, rounds=rounds)
    gate = judged(sb)
    assert gate["state"] == "pass"
    reason = f"done, 10 from 6 judges in {n} round{'s' * (n != 1)} on {short(sb)}"
    assert gate["detail"] == reason


OPEN_BLOCKING = {
    "done": {"items": {"B1": item("blocking")}},
    "budget": {"outcome": "budget", "items": {"B1": item("blocking")}},
    "budget, raised again": {
        "outcome": "budget",
        "items": {"B1": item("blocking", settled=dict(SETTLED, raised_again=1))},
    },
}


@pytest.mark.parametrize("fields", OPEN_BLOCKING.values(), ids=OPEN_BLOCKING.keys())
def test_a_finished_record_with_an_open_blocking_item_is_unreadable(sb, fields):
    sb.judged(**fields)
    assert detail(sb) == UNREADABLE


# ---------------------------------------------------------------- with the judge loop


def loop(sb, *args):
    done = subprocess.run(
        [sys.executable, str(LOOP), *args],
        cwd=sb.work,
        env=sb.env,
        capture_output=True,
        text=True,
        check=False,
    )
    return done


FOLDER = Path("docs") / "loops" / SLUG / "build"


def finding(x, label, about="other"):
    return {
        "id": x,
        "label": label,
        "about": about,
        "problem": f"problem {x}",
        "evidence": f"app.py:1 evidence {x}",
        "fix": f"fix {x}",
        "check": f"check {x}",
    }


TIERS = {
    "win": "H",
    "risk": "L",
    "answers": {"win": "w", "risk": "r", "complexity": "c"},
}
ANSWERS = {
    10: {
        "overall": 10,
        "verdict": "APPROVE",
        "blocking": [],
        "improvements": [],
        "read": "full",
        **TIERS,
    },
    9: {
        "overall": 9,
        "verdict": "CHANGES",
        "blocking": [],
        "improvements": [finding("I1", "should", "correctness")],
        **TIERS,
    },
    5: {
        "overall": 5,
        "verdict": "CHANGES",
        "blocking": [finding("B1", "blocker")],
        "improvements": [],
        **TIERS,
    },
}


def ok(done, code=0):
    assert done.returncode == code, done.stdout + done.stderr
    return done


def start(sb, *flags):
    # no sweep step: these tests read the records of judge rounds
    ok(loop(sb, "start", "build", "--no-sweep", *flags))
    (sb.work / FOLDER / "criteria.md").write_text("- it works\n")


def record(sb):
    return json.loads((sb.work / FOLDER / "state.json").read_text())


def rewrite(sb, **fields):
    st = record(sb)
    st.update(fields)
    (sb.work / FOLDER / "state.json").write_text(json.dumps(st))


def run_round(sb, score, **fields):
    """Brief, save the answer and count the round."""
    ok(loop(sb, "brief"))
    n = record(sb)["pending"]["round"]
    folder = sb.work / FOLDER / "judge" / "in"
    folder.mkdir(parents=True, exist_ok=True)
    data = dict(ANSWERS[score], dimensions={"fit": score}, **fields)
    (folder / f"r{n}_general.txt").write_text(json.dumps(data))
    ok(loop(sb, "save", "general"))
    return loop(sb, "round")


def judge_round(sb, score, **fields):
    return run_round(sb, score, **fields).returncode


def more(sb, n):
    (sb.work / "app.py").write_text("a\n" * (n + 3))
    sb.git("commit", "-q", "-am", f"fix: more {n}")
    sb.state()


@pytest.fixture
def real(sb):
    repo_file(LOOP)
    sb.change("app.py", "a\n", "a\nb\nc\n")
    return sb


def test_the_done_record_the_judge_loop_writes(real):
    sb = real
    start(sb, "--base", "origin/main")
    budget = record(sb)["budget"]
    assert (
        detail(sb)
        == f"judge loop {LOOP_DIR} not finished (round 1 of {budget}): loop.py status"
    )
    assert judge_round(sb, 10) == 0
    assert record(sb)["outcome"] == "done"
    gate = judged(sb)
    assert gate["state"] == "pass"
    assert gate["detail"] == f"done, 10 from 1 judge in 1 round on {short(sb)}"
    rewrite(sb, outcome="ask")  # loop.py reaches it for a plan only
    assert stops(sb) == (True, 3)


def test_the_budget_and_blocked_records_the_judge_loop_writes(real):
    sb = real
    start(sb)
    rewrite(sb, budget=1)
    judge_round(sb, 9, improvements=[finding("I1", "should")])
    assert record(sb)["outcome"] == "budget"
    assert "[general I1]" in detail(sb)
    filed(sb, "- [ ] general I1: filed as #50")
    assert detail(sb) == f"budget used, 1 item left, on {short(sb)}"
    more(sb, 1)
    start(sb, "--rejudge", "the commit since")
    rewrite(sb, budget=1)
    judge_round(sb, 5)
    assert record(sb)["outcome"] == "blocked"
    assert stops(sb) == (True, 3)
    assert detail(sb) == (
        f"the judge loop {LOOP_DIR} is waiting for the user. An item that is "
        "blocking or about correctness, security or money is still open "
        "(loop.py status)"
    )


@pytest.mark.parametrize(("rel", "lines"), (("NOTES.md", 2), ("big.py", 500)))
def test_unjudged_fixes_after_an_early_stop_do_not_pass(real, rel, lines):
    sb = real
    start(sb)
    assert judge_round(sb, 9) == 1  # a should is open
    (sb.work / rel).write_text("".join(f"fix {i}\n" for i in range(lines)))
    sb.git("add", rel)
    sb.git("commit", "-q", "-m", "fix: after round 1")
    assert loop(sb, "brief").returncode == 3
    assert record(sb)["outcome"] == "blocked"
    assert judged(sb)["state"] == "fail"
    assert stops(sb) == (True, 3)


def test_the_accepted_and_stalled_records_the_judge_loop_writes(real):
    sb = real
    start(sb)
    budget = record(sb)["budget"]
    assert judge_round(sb, 9) == 1
    ok(loop(sb, "accept", "--note", "good enough", "--user-ok"))
    assert record(sb)["outcome"] == "accepted"
    filed(sb, "- [ ] general I1: filed as #50")
    assert detail(sb) == (
        f"accepted by the user in round 1 of {budget} with 1 item left (0 blocking, "
        f"1 about correctness, security or money), on {short(sb)}"
    )
    more(sb, 1)
    start(sb, "--rejudge", "the commit since")
    rewrite(sb, budget=5)
    rounds = 0
    while record(sb)["outcome"] == "open" and rounds < 4:
        judge_round(sb, 9)
        rounds += 1
        more(sb, rounds + 1)
    assert record(sb)["outcome"] == "stalled"
    assert detail(sb) == (
        f"judge loop {LOOP_DIR} not finished (round {rounds} of 5): loop.py status"
    )


def test_the_skip_and_the_abandon_the_judge_loop_writes(real):
    sb = real
    done = loop(sb, "skip", "--reason", "tests only")
    assert done.returncode == 0, done.stdout + done.stderr
    assert detail(sb) == f"skipped on {short(sb)} (1 file, 2 lines): tests only"
    (sb.work / "app.py").write_text("a\nb\nc\nd\n")
    sb.git("commit", "-q", "-am", "feat: more")
    done = loop(sb, "start", "build")
    assert done.returncode == 0, done.stdout + done.stderr
    sb.git("push", "-q")
    done = loop(sb, "abandon", "--note", "not needed")
    assert done.returncode == 0, done.stdout + done.stderr
    assert detail(sb) == (
        f"judge loop {LOOP_DIR} abandoned: /judge-loop (loop.py start build)"
    )


# ---------------------------------------------------------------- the docs


@pytest.mark.parametrize(
    "rel",
    [
        "claude/skills/ship/SKILL.md",
        "README.md",
        "docs-source/components.md",
        "documentation/components.html",
    ],
)
def test_the_docs_name_the_judged_gate(rel):
    text = repo_file(ROOT / rel).read_text()
    assert "`judged`" in text or "<code>judged</code>" in text, rel


def repo_text(rel):
    return repo_file(ROOT / rel).read_text()


@pytest.mark.parametrize(
    ("rel", "table"),
    [
        ("README.md", r"(?:^\|.*\n)+"),
        ("docs-source/components.md", r"(?:^\|.*\n)+"),
        ("documentation/components.html", r"<table\b[^>]*>[\s\S]*?</table>"),
    ],
)
def test_owner_decides_is_listed_with_the_judge_and_merge_settings(rel, table):
    settings = (
        "Judge to 10:",
        "Judge to the cap:",
        "Owner decides:",
        "Merges: ask first",
    )
    tables = re.findall(table, repo_text(rel), re.M)
    assert any(all(setting in block for setting in settings) for block in tables)


def test_the_components_page_says_where_an_off_line_counts():
    source = repo_text("docs-source/components.md")
    row = next(r for r in source.splitlines() if r.startswith("| `judged` |"))
    assert (
        "`Judge loop: off` on the base branch or in your user-level `CLAUDE.md` "
        "passes and is named in the reason"
    ) in row
    page = repo_text("documentation/components.html")
    start = page.index("<td><code>judged</code></td>")
    row = page[start : page.index("</tr>", start)]
    assert (
        "<code>Judge loop: off</code> on the base branch or in your user-level" in row
    )


def test_the_ship_skill_judges_the_build_after_the_acceptance_test():
    text = repo_text("claude/skills/ship/SKILL.md")
    judge = text.index("\n10. **Judge.** After the passed test, the build is judged")
    assert text.index("\n4. **Test.**") < text.index("\n9. **Record.**") < judge
    assert "`python3 ~/.claude/skills/judge-loop/loop.py <command>`" in text
    assert "\n- The branch's judge loop is waiting for the user." in text


def test_the_gate_names_start_and_abandon_with_the_judge_loop_skill():
    source = (SHIP.parent / "ship_judged.py").read_text()
    assert {"start", "abandon", "status", "skip"} <= set(
        re.findall(r"loop\.py ([a-z]+)", source)
    )
    for m in re.finditer(r"loop\.py (?!status\b|skip\b)[a-z]+", source):
        assert "/judge-loop (" in source[max(0, m.start() - 60) : m.start()], m[0]
    text = repo_text("claude/skills/ship/SKILL.md")
    assert "; `start`, `abandon` and the rounds go through `/judge-loop`" in text


def test_the_template_judges_the_build_after_the_acceptance_test():
    text = repo_text("claude/CLAUDE.md.template")
    assert (
        "- A PR you opened is yours to finish. Its checks run in this order: green"
        " base, then acceptance, then review (the judge loop). Use the `ship` skill:"
    ) in text
    assert "user says so. Record them with `loop.py skip --reason`.\n" in text


LIMITS = (
    "not that a judge ran or judged well",
    "the session can write or remove",
    "rest on the session's word, like",
    "a build needs no plan loop",
    "commits after the judged one are covered by the acceptance test",
    "the pass reason shows the size since the judged commit",
    "the pass reason names where the line stands",
    'under "changes since install"',
)


@pytest.mark.parametrize(
    "rel", ["claude/skills/ship/SKILL.md", "docs-source/installation.md"]
)
def test_the_docs_state_the_limits_of_the_judge_record(rel):
    text = repo_text(rel).lower()
    for words in LIMITS:
        assert words in text, (rel, words)


# ---------------------------------------------------------------- Owner decides

OWNER = [{"key": "Owner decides", "value": ["money"], "where": "CLAUDE.md:1"}]


def owned(kind="money", **over):
    return {**item("improvement", **over), "owner_kind": kind}


@pytest.fixture
def stopped(real):
    sb = real
    line = "Owner decides: money\n"
    sb.change("CLAUDE.md", line, line + "More.\n")
    start(sb, "--panel", "single")
    nits = [dict(finding(i, "nit"), owner_kind="none") for i in ("I1", "I2")]
    assert judge_round(sb, 9, improvements=nits) == 0
    assert record(sb)["outcome"] == "budget"
    ok(sb.ship("record", "--result", "pass", "--release", "no"))
    return sb


def listed(sb, *numbers):
    """List the follow-ups the next `leftovers --file` opens in the pull
    request body, as finish requires (the fake gh numbers them from 101)."""
    refs = ", ".join(f"#{n}" for n in numbers)
    sb.state(pr=sb.pr(body=f"Closes #1\nFollow-ups: {refs}"))


def test_merge_refuses_open_items_without_issues(stopped):
    sb = stopped
    assert "2 follow-ups without an issue" in ok(loop(sb, "finish"), 3).stdout
    # The judged gate refuses items without an issue before linked reads them.
    assert "leftovers --file" in last_line(refused(sb, "judged", 1))


def test_listing_issues_does_not_replace_finishing_the_loop(stopped):
    sb = stopped
    ok(loop(sb, "leftovers", "--file"))
    sb.state(pr=sb.pr(body="Closes #1\nFollow-ups: #101, #102"))
    assert "loop.py finish" in last_line(refused(sb, "linked", 1))


def test_finish_must_cover_each_open_item_and_later_item(sb):
    sb.state(pr=sb.pr(body="Closes #1\nFollow-ups: #101, #102"))
    sb.judged(
        outcome="budget",
        switches=OWNER,
        items={"general:I1": dict(item("improvement"), issue=101)},
        later=[{"role": "general", "id": "L1", "issue": 102}],
        finished={"commit": sb.head(), "issues": [101]},
    )
    assert gates(sb.ship("status", "--json"))["linked"]["state"] == "fail"
    rewrite(sb, finished={"commit": sb.head(), "issues": [101, 102]})
    assert gates(sb.ship("status", "--json"))["linked"]["state"] == "pass"


@pytest.mark.parametrize("host", ["github.com", "git.example.com"])
def test_follow_ups_can_link_to_issues_in_this_repository(sb, host):
    sb.env.pop("GH_HOST", None)
    if host != "github.com":
        sb.env["GH_HOST"] = host
    sb.judged(
        outcome="budget",
        switches=OWNER,
        items={
            "general:I1": dict(item("improvement"), issue=101),
            "general:I2": dict(item("improvement"), issue=102),
        },
        finished={"commit": sb.head(), "issues": [101, 102]},
    )
    body = f"Closes #1\nFollow-ups: o/r#101, https://{host}/o/r/issues/102"
    sb.state(pr=sb.pr(body=body.replace("o/r", "else/where")))
    assert gates(sb.ship("status", "--json"))["linked"]["state"] == "fail"
    sb.state(pr=sb.pr(body=body.replace(host, host.replace(".", "-"))))
    assert gates(sb.ship("status", "--json"))["linked"]["state"] == "fail"
    sb.state(pr=sb.pr(body=body))
    assert gates(sb.ship("status", "--json"))["linked"]["state"] == "pass"


def test_one_checklist_issue_for_every_follow_up_links_the_loop(stopped):
    sb = stopped
    listed(sb, 101)
    ok(loop(sb, "leftovers", "--file", "--one"))
    ok(loop(sb, "finish"))
    assert record(sb)["finished"]["issues"] == [101]
    assert gates(sb.ship("status", "--json"))["linked"]["state"] == "pass"


def test_a_later_item_completed_before_decided_needs_no_issue(stopped):
    sb = stopped
    later = dict(finding("L1", "nit"), role="general", judge="general", round=1)
    rewrite(sb, later=[dict(later, done=True)])
    listed(sb, 101, 102)
    ok(loop(sb, "leftovers", "--file"))
    ok(loop(sb, "finish"))
    assert record(sb)["finished"]["issues"] == [101, 102]
    ok(sb.ship("merge", "--grace", "0"))


def stop_with_same_problem(sb, kind):
    """An open item and two later findings with different IDs and evidence."""
    line = "Owner decides: money\nJudge rounds: 2\n"
    sb.change("CLAUDE.md", line, line + "More.\n")
    start(sb, "--panel", "single")
    first = dict(finding("I1", "should"), owner_kind="none")
    wrong = dict(finding("C1", "should", "correctness"), owner_kind="none")
    assert judge_round(sb, 9, improvements=[first, wrong]) == 1
    rewrite(sb, closed=1)  # the list the later findings stay out of
    more(sb, 1)
    sb.git("push", "-q", "origin", BRANCH)
    later = [
        dict(finding("L1", "nit"), problem="missing check", owner_kind="none"),
        dict(finding("L2", "nit"), problem="missing check", owner_kind=kind),
    ]
    stop = ok(run_round(sb, 9, improvements=[first], later=later))
    assert record(sb)["outcome"] == "budget"
    ok(sb.ship("record", "--result", "pass", "--release", "no"))
    return stop.stdout


def test_each_later_item_with_the_same_problem_needs_its_own_issue(real):
    sb = real
    assert "No open item waits for the owner" in stop_with_same_problem(sb, "none")
    listed(sb, 101, 102, 103)
    ok(loop(sb, "leftovers", "--file"))
    report = ok(loop(sb, "finish")).stdout
    assert "Follow-up: #101 open item [general I1]" in report
    assert "Follow-up: #102 later item [general L1]" in report
    assert "Follow-up: #103 later item [general L2]" in report
    sb.state(pr=sb.pr(body="Closes #1\nFollow-ups: #101, #102"))
    assert "#103" in last_line(refused(sb, "linked", 1))
    sb.state(pr=sb.pr(body="Closes #1\nFollow-ups: #101, #102, #103"))
    ok(sb.ship("merge", "--grace", "0"))
    assert len(sb.calls("pr merge")) == 1


def test_a_second_later_item_with_the_same_problem_can_wait_for_the_owner(real):
    sb = real
    stop = stop_with_same_problem(sb, "money")
    assert "Waits for the owner: [general L2] (money)" in stop
    listed(sb, 101, 102, 103)
    ok(loop(sb, "leftovers", "--file"))
    report = ok(loop(sb, "finish")).stdout
    assert "Waits for the owner: [general L2] (money): missing check" in report
    assert record(sb)["finished"]["waits"] == ["general:L2"]
    assert "[general L2] (money)" in last_line(refused(sb, "judged", 3))


def test_merge_requires_every_follow_up_from_the_stop_report_in_the_body(stopped):
    sb = stopped
    listed(sb, 101, 102)
    ok(loop(sb, "leftovers", "--file"))
    report = ok(loop(sb, "finish")).stdout
    assert "Follow-up: #101 open item [general I1]" in report
    assert "Follow-up: #102 open item [general I2]" in report
    sb.state()
    why = last_line(refused(sb, "linked", 1))
    assert "#101" in why and "#102" in why

    sb.state(pr=sb.pr(body="Closes #1\nFollow-ups: #101, #1020\n<!-- #102 -->"))
    why = last_line(refused(sb, "linked", 1))
    assert "#102" in why and "#101" not in why

    sb.state(pr=sb.pr(body="Closes #1\nFollow-ups: #101, #102"))
    ok(sb.ship("merge", "--grace", "0"))
    assert len(sb.calls("pr merge")) == 1
    assert [call[2] for call in sb.calls("issue view") if call[-1] == "state"] == ["1"]


@pytest.mark.parametrize(
    "body",
    [
        "Closes #1\nCloses #101\nCloses #102",
        "Closes #1\nFollow-ups: #101\nFixes #102",
        "Closes #1, #102\nFollow-ups: #101",
    ],
)
def test_a_follow_up_listed_with_a_closing_keyword_is_refused(stopped, body):
    sb = stopped
    listed(sb, 101, 102)
    ok(loop(sb, "leftovers", "--file"))
    ok(loop(sb, "finish"))
    sb.state(pr=sb.pr(body=body))
    why = last_line(refused(sb, "linked", 1))
    assert "#102" in why and "without a closing keyword" in why
    assert not sb.calls("pr merge")


def test_a_follow_up_github_would_close_is_refused(stopped):
    sb = stopped
    listed(sb, 101, 102)
    ok(loop(sb, "leftovers", "--file"))
    ok(loop(sb, "finish"))
    pr = sb.pr(body="Closes #1\nFollow-ups: #101, #102")
    pr["closingIssuesReferences"] = [ref(1), ref(102)]
    sb.state(pr=pr)
    assert "#102" in last_line(refused(sb, "linked", 1))


def test_an_open_item_of_an_owner_kind_keeps_the_pull_request_open(sb):
    sb.judged(outcome="budget", switches=OWNER, items={"general:I1": owned()})
    gate = judged(sb)
    assert gate["state"] == "fail"
    assert gate["detail"] == (
        "waits for the owner, as the project's Owner decides: line asks: "
        "[general I1] (money). Ask the owner, then record the answer with "
        "/judge-loop (loop.py settle <role> <id> --note <why> --issue N or --done)"
    )
    assert stops(sb)[0]


def test_an_item_raised_again_after_it_was_settled_waits_again(sb):
    again = {**SETTLED, "raised_again": 2}
    sb.judged(
        outcome="budget", switches=OWNER, items={"general:I1": owned(settled=again)}
    )
    assert judged(sb)["state"] == "fail"


def test_a_later_item_of_an_owner_kind_waits_until_it_is_settled(sb):
    later = {"round": 1, "judge": "general", "role": "general", "id": "L1"}
    later["owner_kind"] = "money"
    sb.judged(outcome="done", switches=OWNER, later=[later])
    assert "[general L1] (money)" in judged(sb)["detail"]
    decided = {**later, "decided": True, "issue": 41}  # filed: no item lacks one
    sb.judged(outcome="done", switches=OWNER, later=[decided])
    assert judged(sb)["state"] == "pass"


def test_a_loop_started_before_the_line_holds_its_open_items(sb):
    sb.change("CLAUDE.md", "Owner decides: money\n", "Owner decides: money\nMore.\n")
    sb.judged(outcome="budget", items={"general:I1": item("improvement")})
    gate = judged(sb)
    assert gate["state"] == "fail"
    assert "this loop started before it: [general I1] (untagged)" in gate["detail"]


def test_a_loop_started_with_the_line_lets_other_kinds_merge(sb):
    sb.change("CLAUDE.md", "Owner decides: money\n", "Owner decides: money\nMore.\n")
    other = {**item("improvement"), "owner_kind": "none", "issue": 41}
    sb.judged(outcome="budget", switches=OWNER, items={"general:I1": other})
    assert judged(sb)["state"] == "pass"


def test_an_owner_line_that_is_not_a_list_is_unreadable(sb):
    bad = [{**OWNER[0], "value": "money"}]
    sb.judged(outcome="budget", switches=bad, items={"general:I1": owned()})
    assert detail(sb) == UNREADABLE


WAITS_NOT = {
    "settled": {
        "outcome": "budget",
        "switches": OWNER,
        "items": {"general:I1": owned(settled=SETTLED)},
    },
    "another kind": {
        "outcome": "budget",
        "switches": [{**OWNER[0], "value": ["security"]}],
        "items": {"general:I1": {**owned(), "issue": 41}},
    },
    "no line": {"outcome": "budget", "items": {"general:I1": {**owned(), "issue": 41}}},
    "accepted": {
        "outcome": "accepted",
        "switches": OWNER,
        "items": {"general:I1": {**owned(), "issue": 41}},
    },
}


@pytest.mark.parametrize("fields", WAITS_NOT.values(), ids=WAITS_NOT.keys())
def test_what_does_not_wait_for_the_owner(sb, fields):
    sb.judged(**fields)
    assert judged(sb)["state"] == "pass"


def test_an_owner_kind_that_is_not_text_is_unreadable(sb):
    sb.judged(outcome="budget", items={"general:I1": owned(kind=3)})
    assert detail(sb) == UNREADABLE
