"""Inject faults only after the stack has passed preflight."""

import os
import shlex
import shutil
import tempfile

import pytest
from test_ship_stack_update import (
    HANG,
    HARD,
    STACK,
    Stack,
    fail_git,
    git,
    reads,
    ship_stack,
    ship_stack_read,
    update,
)


@pytest.fixture
def st(tmp_path, monkeypatch):
    return Stack(tmp_path, monkeypatch)


def check_stop(rc, out, number):
    head = STACK[number - 1]
    assert rc == 1, out
    assert out.count("Stopped at ") == 1, out
    assert f"STOP: Stopped at {head} (#{number}):" in out
    assert f"Left: {', '.join(STACK[number - 1 :])}" in out.splitlines()
    assert 'ship_stack.py" update feat/c --push' in out
    assert "Traceback" not in out and "Done." not in out
    assert "is as it was" not in out


def test_unreadable_hint_keeps_conflict(st, capsys, monkeypatch):
    st.fix_on_main("b.txt", "different")
    state = fail_git(monkeypatch, reads("refs/heads/feat/a"), HARD, phase="stopped")
    rc, out = update(capsys, "feat/c", "--push")
    assert state.get("hit")
    assert "conflicts in b.txt" in out and "git merge its base" in out
    assert "Stopped at feat/b (#2)" in out and rc == 1


@pytest.mark.parametrize("source", ["mkdtemp", "listdir", "run"])
def test_os_error_during_merge(st, capsys, monkeypatch, source):
    st.fix_on_main()
    git(st.work, "worktree", "add", "-q", str(st.tmp / "wt"), "feat/c")
    step = ship_stack.step

    def fail(*args, **kwargs):
        raise OSError("disk unavailable")

    def inject(repo, pr, trees):
        with monkeypatch.context() as patch:
            if pr["number"] == 2:
                module = {"mkdtemp": tempfile, "listdir": os, "run": ship_stack_read}
                patch.setattr(module[source], source, fail)
            return step(repo, pr, trees)

    monkeypatch.setattr(ship_stack, "step", inject)
    rc, out = update(capsys, "feat/c", "--push")
    check_stop(rc, out, 2)
    assert "disk unavailable" in out
    assert st.on_origin("feat/a") == st.sha("feat/a")


def test_finish_error_keeps_original_stop(st, capsys, monkeypatch):
    st.fix_on_main("b.txt", "different")

    def fail(*args):
        raise OSError("push unavailable")

    monkeypatch.setattr(ship_stack, "finish", fail)
    rc, out = update(capsys, "feat/c", "--push")
    assert rc == 1 and "push unavailable" in out
    assert "Stopped at feat/b (#2)" in out and "conflicts in b.txt" in out
    assert "Left: feat/b, feat/c" in out and "update feat/c --push" in out


@pytest.mark.parametrize("answer", [HANG, HARD], ids=["hang", "hard"])
@pytest.mark.parametrize("checked", [False, True], ids=["temporary", "checked"])
def test_each_merge_git_call(st, capsys, monkeypatch, answer, checked):
    st.fix_on_main()
    wt = st.tmp / "wt"
    if checked:
        git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    trees, before = st.worktrees(), st.pushed()
    step, run = ship_stack.step, ship_stack_read.run
    calls = []
    active = fault = None

    def trace(repo, pr, trees):
        nonlocal active
        active = pr["number"]
        try:
            return step(repo, pr, trees)
        finally:
            active = None

    def inject(cmd, **kwargs):
        if active and cmd[0] == "git":
            calls.append((active, cmd[1]))
            if len(calls) == fault:
                return answer
        return run(cmd, **kwargs)

    monkeypatch.setattr(ship_stack, "step", trace)
    monkeypatch.setattr(ship_stack_read, "run", inject)
    assert update(capsys, "feat/c", "--push")[0] == 0
    clean = calls.copy()
    assert {n for n, _ in clean} == {1, 2, 3}
    for fault, (number, command) in enumerate(clean, 1):
        for branch, oid in before.items():
            for repo in (st.work, st.origin):
                git(repo, "update-ref", f"refs/heads/{branch}", oid)
        if checked:
            git(wt, "reset", "--hard", "HEAD")
        calls.clear()
        rc, out = update(capsys, "feat/c", "--push")
        assert calls[fault - 1] == (number, command)
        assert st.worktrees() == trees, (fault, command, out)
        if rc:
            check_stop(rc, out, number)
            for i, branch in enumerate(STACK, 1):
                expected = before[branch] if i >= number else st.sha(branch)
                assert st.on_origin(branch) == expected, out
        fault = None
        rc, out = update(capsys, "feat/c", "--push")
        assert rc == 0, out
        for branch in STACK:
            assert st.holds(branch, "main")
            assert st.on_origin(branch) == st.sha(branch)


@pytest.mark.parametrize("answer", [HANG, HARD, None], ids=["hang", "hard", "unknown"])
def test_abort_must_be_verified(st, capsys, monkeypatch, answer):
    st.fix_on_main("b.txt", "different")
    wt = st.tmp / "wt-b"
    git(st.work, "worktree", "add", "-q", str(wt), "feat/b")
    run = ship_stack_read.run
    aborted = False

    def inject(cmd, **kwargs):
        nonlocal aborted
        if cmd == ["git", "merge", "--abort"]:
            aborted = True
            if answer:
                return answer
        if aborted and not answer and reads("MERGE_HEAD")(cmd[1:]):
            return HARD
        return run(cmd, **kwargs)

    monkeypatch.setattr(ship_stack_read, "run", inject)
    rc, out = update(capsys, "feat/c", "--push")
    check_stop(rc, out, 2)
    assert aborted and "conflicts in b.txt" in out
    assert "was aborted" not in out and str(wt) in out
    assert "run git merge feat/a" not in out
    if answer:
        assert git(wt, "rev-parse", "MERGE_HEAD") == st.sha("feat/a")
        assert "merge is still in progress" in out
    else:
        assert "could not verify" in out


@pytest.mark.parametrize("answer", [HANG, HARD])
@pytest.mark.parametrize("conflict", [False, True])
def test_removal_notes(st, capsys, monkeypatch, answer, conflict):
    parent = st.tmp / "with spaces"
    parent.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(parent))
    if conflict:
        st.fix_on_main("b.txt", "different")
    else:
        st.fix_on_main()
    before = st.pushed()
    fail_git(monkeypatch, lambda a: a[:2] == ["worktree", "remove"], answer, "step")
    rc, out = update(capsys, "feat/c", "--push")
    if conflict:
        assert rc == 1 and out.count("Stopped at ") == 1
        assert "Stopped at feat/b (#2)" in out and "Resolve it by hand:" in out
        assert "Left: feat/b, feat/c" in out and "Done." not in out
    else:
        assert rc == 0 and "Done." in out
    for branch in STACK:
        expected = before[branch] if conflict and branch != "feat/a" else st.sha(branch)
        assert st.on_origin(branch) == expected
    notes = [
        x for x in out.splitlines() if x.startswith("Note: the temporary worktree ")
    ]
    assert len(notes) == (2 if conflict else 3), out
    for note in notes:
        assert f"is still registered: {answer[2]}." in note
        cmd = shlex.split(note.split("Remove it with: ")[1])
        assert cmd[:-1] == ["git", "worktree", "remove"]
        assert not os.path.exists(cmd[-1])
        assert f"worktree {os.path.realpath(cmd[-1])}" in st.worktrees()
        git(st.work, *cmd[1:])
    assert len(st.worktrees()) == 1


@pytest.mark.parametrize("case", ["once", "add", "os", "folder", "list", "locked"])
def test_cleanup(st, capsys, monkeypatch, case):
    st.fix_on_main()
    run = ship_stack_read.run
    paths = []

    def inject(cmd, **kwargs):
        if cmd[:3] == ["git", "worktree", "add"]:
            if case == "add":
                return HARD
            if case == "locked":
                git(st.work, *cmd[1:])
                git(st.work, "worktree", "lock", cmd[-2])
                return HANG
        if cmd[:3] == ["git", "worktree", "remove"]:
            paths.append(cmd[-1])
            if case == "os":
                raise OSError("git unavailable")
            if case in ("folder", "list") or (case == "once" and len(paths) == 1):
                return HARD
        if (
            case == "list"
            and len(paths) >= 2
            and cmd[:3] == ["git", "worktree", "list"]
        ):
            paths.clear()
            return HARD
        return run(cmd, **kwargs)

    def deny(*args, **kwargs):
        raise PermissionError("cannot delete")

    monkeypatch.setattr(ship_stack_read, "run", inject)
    if case == "folder":
        monkeypatch.setattr(tempfile, "tempdir", str(st.tmp))
        monkeypatch.setattr(shutil, "rmtree", deny)
    rc, out = update(capsys, "feat/c", "--push")
    if case in ("add", "locked"):
        check_stop(rc, out, 1)
    else:
        assert rc == 0 and "Done." in out
    if case in ("once", "add"):
        assert paths and "Note:" not in out and len(st.worktrees()) == 1
    elif case == "list":
        assert out.count("may still be registered") == 3
    elif case == "locked":
        path = shlex.quote(paths[0])
        assert f"git worktree unlock {path} && git worktree remove {path}" in out
        assert "-f" not in out
    else:
        assert out.count("Note: the temporary worktree") == 3
        if case == "folder":
            assert f"Delete the folder {paths[0]} first" in out
        else:
            assert "git unavailable" in out


@pytest.mark.parametrize("conflict", [True, False])
def test_temporary_merge_failure(st, capsys, monkeypatch, conflict):
    st.fix_on_main("b.txt" if conflict else "fix.txt", "different")
    run = ship_stack_read.run
    aborted = False

    def inject(cmd, **kwargs):
        nonlocal aborted
        if cmd == ["git", "merge", "--abort"]:
            aborted = True
            return HARD
        if not conflict and cmd[:3] == ["git", "merge", "--no-ff"]:
            return HARD
        return run(cmd, **kwargs)

    monkeypatch.setattr(ship_stack_read, "run", inject)
    rc, out = update(capsys, "feat/c", "--push")
    assert "ship-stack-" not in out and "still in progress" not in out
    assert not aborted and len(st.worktrees()) == 1
    if conflict:
        assert rc == 1 and out.count("Stopped at ") == 1
        assert "Stopped at feat/b (#2)" in out and "conflicts in b.txt" in out
        assert "feat/b is as it was. Resolve it by hand:" in out
        assert "run git merge feat/a" in out
    else:
        check_stop(rc, out, 1)
        assert HARD[2] in out and "Check that, then run" in out
        assert "Resolve it by hand" not in out


@pytest.mark.parametrize(
    "case", ["moved", "unchanged", "merged", "unreadable", "remote"]
)
def test_failed_update_ref(st, capsys, monkeypatch, case):
    st.fix_on_main()
    if case == "remote":
        git(st.work, "branch", "-D", "feat/b")
    before = st.pushed()
    ref = "refs/heads/feat/b"
    run = ship_stack_read.run
    failed = False
    read_failed = False

    def inject(cmd, **kwargs):
        nonlocal failed, read_failed
        if cmd[:2] == ["git", "update-ref"] and ref in cmd:
            if case == "moved":
                git(st.work, "update-ref", ref, st.sha("feat/c"))
            elif case == "merged":
                assert run(cmd, **kwargs)[0] == 0
            failed = True
            return HARD
        if failed and case == "unreadable" and not read_failed and reads(ref)(cmd[1:]):
            read_failed = True
            return HANG
        return run(cmd, **kwargs)

    monkeypatch.setattr(ship_stack_read, "run", inject)
    rc, out = update(capsys, "feat/c", "--push")
    check_stop(rc, out, 2)
    assert failed and HARD[2] in out
    assert st.pushed() == {**before, "feat/a": st.sha("feat/a")}
    assert ("branch moved during the merge" in out) == (case == "moved")
    if case in ("unchanged", "remote"):
        assert f"git could not update feat/b, it was left as it was: {HARD[2]}" in out
    elif case == "merged":
        assert "git reported a failure although feat/b is at the merge" in out
        assert "left as it was" not in out
    elif case == "unreadable":
        assert read_failed
        assert "left as it was" not in out and "at the merge" not in out


@pytest.mark.parametrize("reason", ["File exists.", "File exists"])
def test_stop_ends_with_one_full_stop(st, capsys, monkeypatch, reason):
    st.fix_on_main()
    fail_git(
        monkeypatch,
        lambda args: args[0] == "update-ref" and "refs/heads/feat/b" in args,
        (128, "", reason),
        phase="step",
    )
    rc, out = update(capsys, "feat/c", "--push")
    check_stop(rc, out, 2)
    stop = next(line for line in out.splitlines() if line.startswith("STOP:"))
    assert stop.endswith("File exists.")
