"""The full test run takes a lock: a second full run waits for the first."""

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

fcntl = pytest.importorskip("fcntl")

REPO = Path(__file__).resolve().parents[4]
SUITE = [
    "claude/hooks/tests",
    "claude/skills/kit/tests",
    "claude/skills/ship/tests",
    "claude/skills/judge-loop/tests",
]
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
    deadline = time.time() + 30
    while len((OUT / "started").read_text()) < RUNS and time.time() < deadline:
        time.sleep(0.05)
    start = time.time()
    time.sleep(0.3)
    with open(OUT / "runs.jsonl", "a") as f:
        f.write(json.dumps([start, time.time()]) + "\\n")
"""


def runs(tmp_path, *argsets, timeout=60):
    """Start one pytest run per set of arguments at once: (start, end) each."""
    (tmp_path / "probe.py").write_text(textwrap.dedent(PROBE))
    env = dict(
        os.environ,
        PYTHONPATH=str(tmp_path),
        PROBE_OUT=str(tmp_path),
        PROBE_RUNS=str(len(argsets)),
        PIPELINEKIT_TEST_LOCK=str(tmp_path / "suite.lock"),
    )
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "probe",
        "-p",
        "no:cacheprovider",
    ]
    procs = [
        subprocess.Popen(
            [*cmd, NO_FILES, *args],
            cwd=REPO,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for args in argsets
    ]
    try:
        for p in procs:
            out, _ = p.communicate(timeout=timeout)
            assert p.returncode in (0, 5), out
    finally:
        for p in procs:
            p.kill()
            p.wait()
    lines = (tmp_path / "runs.jsonl").read_text().splitlines()
    return sorted(json.loads(ln) for ln in lines)


def test_a_second_full_run_waits_for_the_first(tmp_path):
    first, second = runs(tmp_path, SUITE, SUITE)
    assert first[1] <= second[0], f"the full runs overlapped: {first} {second}"


def test_part_of_the_suite_takes_no_lock(tmp_path):
    fd = os.open(tmp_path / "suite.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)  # as if a full run were going
    try:
        (run,) = runs(tmp_path, SUITE[:3])
    finally:
        os.close(fd)
    assert run[1] > run[0]


def root_conftest():
    spec = importlib.util.spec_from_file_location("root_conftest", REPO / "conftest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
