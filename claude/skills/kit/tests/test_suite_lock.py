"""The full test run takes a lock: a second full run waits for the first."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

fcntl = pytest.importorskip("fcntl")

REPO = Path(__file__).resolve().parents[4]


def root_conftest():
    spec = importlib.util.spec_from_file_location("root_conftest", REPO / "conftest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUITE = list(root_conftest().SUITE)
# The test files are left out, so a run of the whole suite costs a second.
NO_FILES = "--ignore-glob=*/test_*.py"

# Loaded with -p. Each run notes when it started, before any lock is taken.
# Once it has its tests it waits until every run has started, holds the tests
# for a moment and notes when it had them: runs that are not kept apart
# overlap there.
PROBE = """
import json, os, time
from pathlib import Path

OUT = Path(os.environ["PROBE_OUT"])
RUNS = int(os.environ["PROBE_RUNS"])

def pytest_cmdline_main(config):
    with open(OUT / "started", "a") as f:
        f.write("x")

def pytest_collection_modifyitems(config, items):
    deadline = time.monotonic() + 30
    while len((OUT / "started").read_text()) < RUNS and time.monotonic() < deadline:
        time.sleep(0.05)
    start = time.monotonic()
    time.sleep(0.3)
    with open(OUT / "runs.jsonl", "a") as f:
        f.write(json.dumps([start, time.monotonic()]) + "\\n")
"""


def start(tmp_path, *argsets, lock=None, **env_extra):
    """Start one pytest run per set of arguments at once."""
    (tmp_path / "probe.py").write_text(textwrap.dedent(PROBE))
    env = dict(
        os.environ,
        PYTHONPATH=str(tmp_path),
        PROBE_OUT=str(tmp_path),
        PROBE_RUNS=str(len(argsets)),
        PIPELINEKIT_TEST_LOCK=str(lock or tmp_path / "suite.lock"),
        **env_extra,
    )
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "probe"]
    return [
        subprocess.Popen(
            [*cmd, "-p", "no:cacheprovider", NO_FILES, *args],
            cwd=REPO,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for args in argsets
    ]


def finish(procs, timeout=60):
    """(return code, output) of each run."""
    try:
        outs = [p.communicate(timeout=timeout)[0] for p in procs]
        return [(p.returncode, out) for p, out in zip(procs, outs, strict=True)]
    finally:
        for p in procs:
            p.kill()
            p.wait()


def runs(tmp_path, *argsets, timeout=60, **kw):
    """Run them at once: the (start, end) of each run's tests, and its output."""
    results = finish(start(tmp_path, *argsets, **kw), timeout)
    for code, out in results:
        assert code in (0, 5), out
    lines = (tmp_path / "runs.jsonl").read_text().splitlines()
    return sorted(json.loads(ln) for ln in lines), [out for _, out in results]


def test_a_second_full_run_waits_for_the_first(tmp_path):
    (first, second), outs = runs(tmp_path, SUITE, SUITE)
    assert first[1] <= second[0], f"the full runs overlapped: {first} {second}"
    waited = [o for o in outs if "Another full test run (pid " in o]
    assert len(waited) == 1, outs
    assert f"holds {tmp_path / 'suite.lock'}; this one starts when it ends" in waited[0]


def hold(path, holder=""):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)  # as if a full run were going
    os.write(fd, holder.encode())
    return fd


def test_part_of_the_suite_takes_no_lock(tmp_path):
    fd = hold(tmp_path / "suite.lock")
    try:
        ((run,), _) = runs(tmp_path, SUITE[:3], timeout=15)
    except subprocess.TimeoutExpired:
        pytest.fail("a partial run waited for the lock")
    finally:
        os.close(fd)
    assert run[1] > run[0]


def test_a_waiting_run_names_the_holder_even_with_capture_off(tmp_path):
    lock = tmp_path / "suite.lock"
    fd = hold(lock, "pid 4242, started then, in somewhere")
    (proc,) = start(
        tmp_path, [*SUITE, "-p", "no:capture"], PIPELINEKIT_TEST_LOCK_WAIT="30"
    )
    # Free the lock only once the run says it waits, however slow its start.
    out = ""
    while "Another full test run" not in out and (line := proc.stdout.readline()):
        out += line
    os.close(fd)
    ((code, rest),) = finish([proc])
    out += rest
    assert code in (0, 5), out
    assert (
        f"Another full test run (pid 4242, started then, in somewhere) holds {lock}"
        in out
    )
    assert "AttributeError" not in out
    assert lock.read_text().startswith("pid ")  # the run wrote itself in
    assert "pid 4242" not in lock.read_text()


def test_a_holder_that_has_not_written_its_line_yet_is_still_named(
    tmp_path, monkeypatch
):
    lock = tmp_path / "suite.lock"
    fd = hold(lock)  # the lock is taken, the line is not there yet
    conftest = root_conftest()
    said = []

    def sleep(_):
        if said:
            os.close(fd)
        else:
            os.pwrite(fd, b"pid 4242, started now, in here", 0)

    monkeypatch.setenv("PIPELINEKIT_TEST_LOCK", str(lock))
    monkeypatch.setattr(conftest, "full_run", lambda config: True)
    monkeypatch.setattr(conftest, "say", lambda config, line: said.append(line))
    monkeypatch.setattr(conftest, "time", SimpleNamespace(**vars(time)))
    conftest.time.sleep = sleep
    conftest.pytest_configure(SimpleNamespace())
    conftest.pytest_unconfigure(None)
    assert len(said) == 1, said
    assert "Another full test run (pid 4242, started now, in here) holds" in said[0]


def test_a_wait_gives_up_at_its_limit_and_names_the_lock(tmp_path):
    lock = tmp_path / "suite.lock"
    fd = hold(lock)
    try:
        began = time.monotonic()
        ((code, out),) = finish(
            start(tmp_path, SUITE, PIPELINEKIT_TEST_LOCK_WAIT="1"), timeout=30
        )
    finally:
        os.close(fd)
    assert code not in (0, 5), out
    assert time.monotonic() - began < 20
    assert f"waiting for the test lock {lock}" in out
    assert "or set PIPELINEKIT_TEST_LOCK_WAIT to wait longer" in out


@pytest.mark.parametrize("value", ["nan", "inf", "-1", "x", ""])
def test_a_wait_limit_that_is_not_a_usable_number_falls_back_to_480(value, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_TEST_LOCK_WAIT", value)
    assert root_conftest().wait_limit() == 480.0
    monkeypatch.setenv("PIPELINEKIT_TEST_LOCK_WAIT", "0")
    assert root_conftest().wait_limit() == 0.0


@pytest.mark.parametrize("make", ["missing", "symlink", "shared", "foreign"])
def test_a_lock_it_cannot_trust_or_open_is_skipped(tmp_path, make):
    target = tmp_path / "target"
    target.write_text("keep")
    lock = tmp_path / "suite.lock"
    if make == "missing":
        lock = tmp_path / "missing" / "dir" / "x.lock"
        want = "running without it. Set PIPELINEKIT_TEST_LOCK to a writable file."
    elif make == "symlink":
        lock.symlink_to(target)
        want = "running without it. Set PIPELINEKIT_TEST_LOCK to a writable file."
    elif make == "shared":
        lock.write_text("")
        lock.chmod(0o666)
        want = "is not yours alone (owner or mode); running without it."
    else:  # a file of the user's that is no lock: never overwritten
        lock.write_text("keep me")
        lock.chmod(0o600)
        want = "holds other data; running without it."
    _, (out,) = runs(tmp_path, SUITE, lock=lock)
    assert want in out and str(lock) in out
    assert target.read_text() == "keep"
    if make == "foreign":
        assert lock.read_text() == "keep me"


def test_the_suite_is_the_folders_ci_runs():
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    runs = [
        [
            a
            for a in ln.split("-m pytest -q", 1)[1].partition(" ||")[0].split()
            if not a.startswith("-")
        ]
        for ln in ci.splitlines()
        if "-m pytest -q" in ln
    ]
    # The Mac runs the full suite in one invocation.
    assert sum(sorted(run) == sorted(SUITE) for run in runs) == 1
    runs = [run for run in runs if sorted(run) != sorted(SUITE)]
    # The hooks run once more, alone, on Python 3.9.
    runs.remove(["claude/hooks/tests"])
    # Some kit files have a job of their own, and the run of their folder leaves
    # them out: test_workflow.py checks that each file runs once.
    runs.remove(["claude/skills/kit/tests/test_check*.py"])
    # In parts, each folder in one of them.
    assert sorted(folder for run in runs for folder in run) == sorted(SUITE)


def test_the_full_run_with_workers_takes_the_lock_once(tmp_path):
    pytest.importorskip("xdist")
    lock = tmp_path / "suite.lock"
    fd = hold(lock)
    try:
        ((code, out),) = finish(
            start(tmp_path, [*SUITE, "-n2"], PIPELINEKIT_TEST_LOCK_WAIT="1")
        )
    finally:
        os.close(fd)
    assert code not in (0, 5) and "waiting for the test lock" in out, out
    # Free again: the run takes it, and its own workers do not wait for it.
    ((code, out),) = finish(start(tmp_path, [*SUITE, "-n2"]))
    assert code in (0, 5) and "Another full test run" not in out, out
    assert lock.read_text().startswith("pid ")


@pytest.mark.skipif(not os.path.isdir("/tmp"), reason="no /tmp")
def test_every_full_run_of_a_user_shares_one_lock(tmp_path, monkeypatch):
    conftest = root_conftest()
    monkeypatch.delenv("PIPELINEKIT_TEST_LOCK", raising=False)
    paths = set()
    for temp in ("a", "b"):  # two sessions with their own TMPDIR
        (tmp_path / temp).mkdir()
        monkeypatch.setenv("TMPDIR", str(tmp_path / temp))
        monkeypatch.setattr(tempfile, "tempdir", None)
        paths.add(conftest.lock_path())
    assert paths == {f"/tmp/pipelinekit-tests-{os.getuid()}.lock"}
    monkeypatch.setenv("PIPELINEKIT_TEST_LOCK", str(tmp_path / "own.lock"))
    assert conftest.lock_path() == str(tmp_path / "own.lock")


@pytest.mark.parametrize(
    "args, opts, want",
    [
        (SUITE, {}, True),
        (["."], {}, True),
        ([*reversed(SUITE), "claude/skills/docs-writer/tests"], {}, True),
        (SUITE[:3], {}, False),
        ([*SUITE[:3], "claude/skills/judge-loop/tests/test_loop_skill.py"], {}, False),
        (SUITE, {"keyword": "agent"}, False),
        (SUITE, {"markexpr": "slow"}, False),
        (SUITE, {"collectonly": True}, False),
    ],
)
def test_which_runs_count_as_the_full_suite(args, opts, want):
    option = SimpleNamespace(
        **{"keyword": "", "markexpr": "", "collectonly": False, **opts}
    )
    config = SimpleNamespace(
        option=option, args=args, invocation_params=SimpleNamespace(dir=REPO)
    )
    assert root_conftest().full_run(config) is want
