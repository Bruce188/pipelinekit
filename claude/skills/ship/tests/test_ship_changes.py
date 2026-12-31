"""The net change since a finished build's last judgement."""

import pytest
from ship_fixtures import BRANCH, SHIP, gates
from test_ship_judged import GIT_FAILS, gate_here


def change(sb, path, text):
    file = sb.work / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(text.encode())
    sb.git("add", path)
    sb.commit("fix: adjust")


def status(sb):
    sb.git("push", "-q")
    sb.state()
    return gates(sb.ship("status", "--json"))


@pytest.mark.parametrize("outcome", ["done", "budget", "accepted"])
def test_split_fix_and_revert(sb, outcome):
    sb.judged(outcome)
    first = sb.head()[:7]
    change(sb, "app.py", "x\n" * 6)
    change(sb, "app.py", "x\n" * 11)
    result = status(sb)["judged"]
    assert result["state"] == "fail"
    for word in (first, "1 file, 11 lines since", "loop.py start build"):
        assert word in result["detail"]
    sb.git("revert", "--no-edit", "HEAD~2..HEAD")
    result = status(sb)["judged"]
    assert result["state"] == "pass"
    assert "0 files, 0 lines since" in result["detail"]


@pytest.mark.parametrize(
    "path", ["auth.py", "a/CLAUDE.md", "skills/x/a.md", "agents/a.md", "a/security.md"]
)
def test_one_line_still_needs_judging(sb, path):
    sb.judged()
    change(sb, path, "x\n")
    assert status(sb)["judged"]["state"] == "fail"


def test_docs_and_mixed_files(sb):
    sb.judged()
    change(sb, "one.md", "x\n" * 20)
    change(sb, "two.rst", "y\n")
    result = status(sb)["judged"]
    assert result["state"] == "pass" and "2 files, 21 lines" in result["detail"]
    change(sb, "app.py", "z\n")
    assert status(sb)["judged"]["state"] == "fail"


@pytest.mark.parametrize("lines", [10, 11])
def test_only_the_merges_own_edits_count(sb, lines):
    sb.judged()
    sb.git("checkout", "main")
    change(sb, "auth.py", "base\n" * 20)
    sb.git("push", "-q")
    sb.git("checkout", BRANCH)
    sb.git("merge", "--no-commit", "main")
    change(sb, "app.py", "x\n" * lines)
    result = status(sb)["judged"]
    assert result["state"] == ("pass" if lines == 10 else "fail")
    assert f"1 file, {lines} lines since" in result["detail"]


def test_conflict_resolved_with_ours_counts(sb):
    change(sb, "auth.py", "ours\n")
    sb.judged()
    sb.git("checkout", "main")
    change(sb, "auth.py", "theirs\n")
    sb.git("push", "-q")
    sb.git("checkout", BRANCH)
    sb.git("merge", "-Xours", "main")
    assert status(sb)["judged"]["state"] == "fail"


@pytest.mark.parametrize("lines", [10, 11])
def test_lower_uses_its_own_head_then_merges_into_base(sb, lines):
    lower = sb.head()
    top = "feat/2-top"
    prs = [
        {"pr": 7, "branch": BRANCH, "issue": 1},
        {"pr": 8, "branch": top, "issue": 2},
    ]
    sb.git("checkout", "-b", top)
    change(sb, "top.py", "top\n")
    sb.judged(
        stack={"base": "main", "prs": prs},
        rounds=[{"n": 1, "commit": sb.head(), "heads": {"7": lower, "8": sb.head()}}],
    )
    sb.git("checkout", BRANCH)
    change(sb, "lower.py", "x\n" * lines)
    found = status(sb)
    for name in ("judged", "stack"):
        assert found[name]["state"] == ("pass" if lines == 10 else "fail"), found[name]
    assert f"1 file, {lines} lines since" in found["judged"]["detail"]
    if lines == 10:
        sb.git("checkout", "main")
        sb.git("merge", "--no-ff", "--no-edit", BRANCH)
        sb.git("push", "-q")
        sb.git("checkout", top)
        sb.git("merge", "--no-edit", "main")
        sb.git("push", "-qu", "origin", top)
        sb.state(pr=sb.pr(number=8, headRefName=top))
        found = gates(sb.ship("status", "--json"))
        assert found["judged"]["state"] == found["stack"]["state"] == "pass", found
        assert "0 files, 0 lines since" in found["judged"]["detail"]


def test_diff_error_fails_closed(sb, monkeypatch):
    sb.judged()
    change(sb, "app", "x")
    result = gate_here(
        sb, monkeypatch, failing=lambda args: args[0] == "diff", answer=GIT_FAILS
    )
    assert result["state"] == "fail" and "fatal: bad object" in result["detail"]


def test_exemption_matches_loop(monkeypatch):
    monkeypatch.syspath_prepend(str(SHIP.parents[1] / "judge-loop"))
    import loop_start
    import ship_changes

    for key in (
        "EXEMPT_LINES",
        "DOC_EXTENSIONS",
        "SENSITIVE_WORDS",
        "STEERING_FILES",
        "STEERING_FOLDERS",
    ):
        assert getattr(ship_changes, key) == getattr(loop_start, key)
    for path in [
        "a.py",
        "a.MD",
        "a/auth-test.py",
        "hooks/x",
        "SKILL.md",
        ".github/workflows/test.yml",
        "x/roles/a.md",
    ]:
        for n in (1, 10, 11, None):
            for subs in ([], [path]):
                rows = [(path, n, 0)]
                assert (
                    ship_changes.exempt(rows, subs)
                    == loop_start.Size(rows, subs).exempt
                )


def test_incomplete_measurement_is_not_an_empty_change(sb, monkeypatch):
    sb.judged()
    change(sb, "app", "x")
    result = gate_here(
        sb,
        monkeypatch,
        failing=lambda args: args[0] == "diff",
        answer=(0, ":000000 100644 0000000 abcd123 A\0app\0", ""),
    )
    assert result["state"] == "fail" and "git diff" in result["detail"]


def test_binary_has_no_line_count(sb):
    sb.judged()
    change(sb, "app.md", "x\0y")
    result = status(sb)["judged"]
    assert result["state"] == "fail" and "no line count" in result["detail"]


def test_submodule_even_when_hidden(sb):
    sb.judged()
    sb.git("config", "diff.ignoreSubmodules", "all")
    sb.git("update-index", "--add", "--cacheinfo", f"160000,{sb.head()},lib")
    sb.commit("fix: add library")
    result = status(sb)["judged"]
    assert result["state"] == "fail", result


def test_stack_record_tracked_in_other_worktree(sb):
    lower = sb.head()
    top = "feat/2-top"
    prs = [{"pr": 7, "branch": BRANCH}, {"pr": 8, "branch": top}]
    sb.git("checkout", "-b", top)
    change(sb, "top.py", "top")
    path = sb.judged(
        stack={"base": "main", "prs": prs},
        rounds=[{"n": 1, "commit": sb.head(), "heads": {"7": lower, "8": sb.head()}}],
    )
    sb.git("add", "-f", str(path))
    sb.commit("test: track record")
    sb.git("checkout", BRANCH)
    sb.git("worktree", "add", str(sb.work.parent / "other"), top)
    result = status(sb)["judged"]
    assert result["state"] == "fail", result

    assert "tracked" in result["detail"]
    sb.git(
        "-C",
        str(sb.work.parent / "other"),
        "rm",
        "--cached",
        str(path.relative_to(sb.work)),
    )
    assert status(sb)["judged"]["state"] == "pass"


def test_binary_conflict_kept_ours(sb):
    change(sb, "auth.bin", "ours\0")
    sb.judged()
    sb.git("checkout", "main")
    change(sb, "auth.bin", "theirs\0")
    sb.git("push", "-q")
    sb.git("checkout", BRANCH)
    sb.git("merge", "-Xours", "main")
    result = status(sb)["judged"]
    assert result["state"] == "fail", result
    assert "1 file" in result["detail"] and "loop.py start build" in result["detail"]
