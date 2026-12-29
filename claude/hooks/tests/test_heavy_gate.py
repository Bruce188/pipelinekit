"""Heavy-job scheduling with a simulated clock and real competing processes."""

import contextlib
import fcntl
import json
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GATE = HOOKS / "heavy_gate.py"
# Generous, so a slow runner does not fail; a passing run never waits this long.
DEADLINE = 30
GB = 1024**3


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "GHelper" / "config.json"
    path.parent.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PIPELINEKIT_GHELPER_CONFIG", str(path))
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    # The user's own settings must not change what a test expects.
    for name in (
        "PIPELINEKIT_HEAVY_ACTIVE",
        "PIPELINEKIT_HEAVY_SLOTS",
        "PIPELINEKIT_AGENT_SLOTS",
        "PIPELINEKIT_AGENT_MEMORY_GB",
        "PIPELINEKIT_HEAVY_PAUSE",
    ):
        monkeypatch.delenv(name, raising=False)
    return path


@pytest.fixture
def gate(config, monkeypatch):
    monkeypatch.syspath_prepend(str(HOOKS))
    import heavy_gate

    monkeypatch.setattr(heavy_gate.os, "getloadavg", lambda: (0, 0, 0))
    monkeypatch.setattr(heavy_gate, "free_memory", lambda: math.inf)
    return heavy_gate


def mode(config, number, watts, base=None):
    data = {"performance_mode": number}
    if watts is not None:
        data[f"limit_total_{number}"] = watts
    if base is not None:
        data[f"mode_base_{number}"] = base
    config.write_text(json.dumps(data))


def events():
    path = Path("state/events.jsonl")
    lines = path.read_text().splitlines() if path.exists() else []
    return [json.loads(line) for line in lines]


@pytest.mark.parametrize(
    "number, watts, base, expected",
    [
        (1, 40, None, 2),
        (1, 39, None, 1),
        (0, 30, None, 0),
        (2, 15, None, 0),
        (2, 45, 1, 2),
        (3, 30, 1, 1),
        (4, 15, 1, 1),
        (7, 5, 1, 1),
        (8, 40, 0, 1),
        (9, 39, 2, 0),
        (10, 55, 2, 1),
        # G-Helper may store no limit until one is customized: stock limits.
        (1, None, None, 2),
        (0, None, None, 0),
        (2, None, None, 0),
        (3, None, 1, 1),
    ],
)
def test_active_spl_and_base(gate, config, number, watts, base, expected):
    mode(config, number, watts, base)
    assert gate.capacity() == expected


@pytest.mark.parametrize(
    "contents",
    [
        None,
        "{",
        "[]",
        "{}",
        '{"performance_mode": true, "limit_total_1": 60}',
        '{"performance_mode": 2, "limit_total_2": false}',
        '{"performance_mode": 2, "limit_total_2": null}',
        '{"performance_mode": 3, "limit_total_3": 55, "mode_base_3": {}}',
    ],
)
def test_unreadable_or_bad_config_is_one_slot(gate, config, contents):
    if contents is not None:
        config.write_text(contents)
    assert gate.capacity() == 1


def test_heavy_slot_override(gate, config, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "2")
    simulate(gate, monkeypatch, iter([]))
    with gate.acquire()[0], gate.acquire()[0]:
        assert "slots in use 2/2" in gate.status()
    mode(config, 1, 45)
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "0")
    assert "slots in use 0/0" in gate.status()
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "1")
    assert gate.capacity() == 1
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "3")
    assert "PIPELINEKIT_HEAVY_SLOTS" in gate.status()
    monkeypatch.delenv("PIPELINEKIT_HEAVY_SLOTS")
    assert gate.capacity() == 2


def test_pool_lock_timeout_never_bypasses_slots(gate, monkeypatch, capsys):
    with ticket("pool", ""):
        real = fcntl.flock

        def nonblocking(file, flags):
            assert flags & fcntl.LOCK_NB
            real(file, flags)

        monkeypatch.setattr(fcntl, "flock", nonblocking)
        monkeypatch.setattr(gate, "run", lambda *args: pytest.fail("ran without slot"))
        simulate(gate, monkeypatch, iter([(60, lambda: None), (60, lambda: None)]))
        assert gate.main(["--", "make"]) != 0
        assert "pool lock" in capsys.readouterr().err
        assert "pool lock" in gate.status()
    assert "slots in use 0/1" in gate.status()


def test_discovery_and_override(gate, config, monkeypatch, tmp_path):
    mode(config, 1, 55)
    monkeypatch.delenv("PIPELINEKIT_GHELPER_CONFIG")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert gate.capacity() == 2
    monkeypatch.delenv("APPDATA")
    users = tmp_path / "Users"
    roaming = users / "sample" / "AppData" / "Roaming"
    roaming.mkdir(parents=True)
    config.parent.rename(roaming / "GHelper")
    monkeypatch.setattr(gate, "WSL_USERS", users)
    assert gate.capacity() == 2
    monkeypatch.setenv("PIPELINEKIT_GHELPER_CONFIG", str(config))
    assert gate.capacity() == 1


def test_mode_switches_are_immediate_and_logged_once(gate, config):
    for number, expected in [(1, 2), (3, 1), (4, 1), (2, 0), (1, 2)]:
        config.write_text(
            json.dumps(
                {
                    "performance_mode": number,
                    "limit_total_1": 45,
                    "limit_total_2": 15,
                    "limit_total_3": 20,
                    "mode_base_3": 1,
                    "limit_total_4": 15,
                    "mode_base_4": 1,
                    "mode_name_4": "Turbo",
                }
            )
        )
        assert f"slots in use 0/{expected}" in gate.status()
    changes = [e for e in events() if e["rule"] == "gate.tier"]
    assert len(changes) == 4
    assert all(e["ts"].endswith("Z") and e["kind"] == "gate" for e in changes)


@pytest.mark.parametrize(
    "now, expected",
    [
        ("09:59", False),
        ("10:00", True),
        ("10:59", True),
        ("11:00", False),
        ("23:30", True),
        ("00:01", True),
        ("02:00", False),
    ],
)
def test_quiet_hours_in_project_from_subdir(gate, now, expected):
    Path(".pipelinekit.json").write_text(
        '{"quiet_windows":["invalid","10:00-11:00","23:30-02:00"]}'
    )
    Path("src").mkdir()
    os.chdir("src")
    assert gate.quiet(now) is expected
    Path(".git").mkdir()
    assert not gate.quiet(now)


def simulate(gate, monkeypatch, steps):
    """Advance the clock in large steps, failing promptly on an extra sleep."""
    clock = SimpleNamespace(now=0)

    def advance(delay):
        assert delay > 0
        seconds, update = next(steps)
        clock.now += seconds
        update()

    monkeypatch.setattr(gate, "monotonic", lambda: clock.now)
    monkeypatch.setattr(gate, "sleep", advance)
    return clock


@pytest.mark.parametrize("watts, limit", [(45, 16), (20, 10)])
def test_load_wait_and_force_only_after_15_minutes(
    gate, config, monkeypatch, watts, limit
):
    mode(config, 1, watts)
    monkeypatch.setattr(gate.os, "getloadavg", lambda: (limit + 1, 0, 0))
    clock = simulate(gate, monkeypatch, iter([(899, lambda: None), (1, lambda: None)]))
    with gate.acquire()[0]:
        assert clock.now == 900
    log = events()
    assert [e["rule"] for e in log] == ["gate.tier", "gate.wait", "gate.force"]
    assert "load" in log[1]["reason"] and "900" in log[2]["reason"]


def test_quiet_and_light_only_cannot_be_forced_or_count_as_load_wait(
    gate, config, monkeypatch
):
    project = Path(".pipelinekit.json")
    project.write_text('{"quiet_windows":["00:00-23:59","23:59-00:01"]}')
    mode(config, 1, 40)
    monkeypatch.setattr(gate.os, "getloadavg", lambda: (17, 0, 0))

    def quiet_ends():
        project.unlink()
        mode(config, 2, 15)

    def load_falls():
        monkeypatch.setattr(gate.os, "getloadavg", lambda: (9, 0, 0))

    steps = [(901, quiet_ends), (910, lambda: mode(config, 4, 15, 1)), (10, load_falls)]
    clock = simulate(gate, monkeypatch, iter(steps))
    with gate.acquire()[0]:
        assert clock.now == 1821
    log = events()
    waits = [e["reason"] for e in log if e["rule"] == "gate.wait"]
    assert len(waits) == 3
    assert "quiet" in waits[0] and "light" in waits[1] and "load" in waits[2]
    assert log[-1]["rule"] == "gate.resume" and "1821" in log[-1]["reason"]
    assert all(e["rule"] != "gate.force" for e in log)


def run(*args, **kwargs):
    return subprocess.run(
        [str(GATE), *args], capture_output=True, text=True, timeout=DEADLINE, **kwargs
    )


@pytest.fixture
def low_load(config, tmp_path, monkeypatch):
    # The host's load and the project's other tests cannot affect this subprocess.
    (tmp_path / "sitecustomize.py").write_text(
        "import os\nos.getloadavg=lambda:(0,0,0)"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    # Nor can the host's free memory.
    monkeypatch.setenv("PIPELINEKIT_AGENT_MEMORY_GB", "0")
    mode(config, 3, 20, 1)


def test_nested_calls_stdio_argv_priority_and_exit_status(low_load):
    code = "import os,sys; print(os.nice(0),sys.argv[1],input()); sys.exit(23)"
    result = run(
        "--",
        str(GATE),
        "--",
        sys.executable,
        "-c",
        code,
        "private-argument $*",
        input="from stdin\n",
    )
    assert result.returncode == 23 and result.stderr == ""
    assert result.stdout == "19 private-argument $* from stdin\n"
    assert "private-argument" not in Path("state/events.jsonl").read_text()
    assert run("--", "no-such-command-here").returncode == 127
    assert run("--").returncode == 2


def test_unwritable_lock_directory_runs_immediately(low_load):
    Path("state").write_text("not a directory")
    result = run("--", sys.executable, "-c", "print('ran')")
    assert result.returncode == 0 and result.stdout == "ran\n"


def wait_for(predicate):
    until = time.monotonic() + DEADLINE
    while not predicate():
        assert time.monotonic() < until, "gate did not reach expected state"
        time.sleep(0.03)


def test_two_projects_share_slots_and_downgrade_counts_both(low_load, config, tmp_path):
    mode(config, 1, 45)
    jobs = []

    def start(name):
        project = tmp_path / name
        project.mkdir()
        code = "from pathlib import Path; Path('started').touch(); input()"
        job = subprocess.Popen(
            [str(GATE), "--", sys.executable, "-c", code, "private-argument"],
            cwd=project,
            stdin=subprocess.PIPE,
        )
        jobs.append(job)
        return (project / "started").exists

    def status():
        return run("status", check=True).stdout

    def rechecked():
        """Go through light only to one slot, so the waiter logs both reasons.
        The status call after it takes the pool lock once that check ended."""
        seen = len(waits(jobs[2].pid))
        mode(config, 2, 15)
        wait_for(lambda: len(waits(jobs[2].pid)) > seen)
        mode(config, 4, 15, 1)
        wait_for(lambda: len(waits(jobs[2].pid)) > seen + 1)
        return waits(jobs[2].pid)[-2:]

    try:
        wait_for(start("a"))
        wait_for(start("b"))
        third = start("c")
        wait_for(lambda: "queue 1" in status())
        assert "slots in use 2/2" in status() and not third()
        # Running jobs keep going for a while after a downgrade.
        assert rechecked() == ["light only", "slots full"]
        assert "slots in use 2/1" in status() and not third()
        jobs[0].communicate(b"\n", timeout=DEADLINE)
        wait_for(lambda: "slots in use 1/1" in status())
        assert rechecked() == ["light only", "slots full"]
        assert "slots in use 1/1" in status() and not third()
        mode(config, 1, 45)
        wait_for(third)
        assert "queue 0" in status() and "slots in use 2/2" in status()
        assert "private-argument" not in Path("state/events.jsonl").read_text()
        assert any(e["rule"] == "gate.resume" for e in events())
        fourth = start("d")
        wait_for(lambda: "queue 1" in status())
        jobs[-1].kill()
        jobs[-1].wait(timeout=DEADLINE)
        assert "queue 0" in status() and not fourth()
    finally:
        for job in jobs:
            job.kill()
            job.wait(timeout=DEADLINE)
    # A killed gate's keeper holds the slot until the command is gone.
    wait_for(lambda: "slots in use 0/2" in status())


def waits(pid):
    """The reasons a gate logged for its waits, in order."""
    mark = f"pid {pid}, "
    return [
        e["reason"][len(mark) :].split(", ")[0]
        for e in events()
        if e["rule"] == "gate.wait" and e["reason"].startswith(mark)
    ]


def test_unreadable_appdata_still_uses_gate(gate, config, monkeypatch, tmp_path):
    monkeypatch.delenv("PIPELINEKIT_GHELPER_CONFIG")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    original = Path.is_file

    def inaccessible(path):
        if path == config:
            raise PermissionError
        return original(path)

    monkeypatch.setattr(Path, "is_file", inaccessible)
    assert "slots in use 0/1" in gate.status()


def test_expired_load_wait_still_requires_capacity(gate, config, monkeypatch):
    mode(config, 1, 45)
    monkeypatch.setattr(gate.os, "getloadavg", lambda: (20, 0, 0))
    steps = [(901, lambda: mode(config, 2, 15)), (5, lambda: mode(config, 1, 45))]
    clock = simulate(gate, monkeypatch, iter(steps))
    with gate.acquire()[0]:
        assert clock.now == 906
    force = events()[-1]
    assert force["rule"] == "gate.force"
    assert "901" in force["reason"] and "906" in force["reason"]
    assert f"pid {os.getpid()}," in force["reason"]


def test_sandbox_bypass_logged_without_arguments(low_load, config):
    mode(config, 1, 45)
    Path("state").mkdir()
    Path("state/heavy").write_text("cannot create locks")
    result = run("--", sys.executable, "-c", "print('private-argument')")
    assert result.returncode == 0
    assert result.stdout == "private-argument\n"
    assert events()[-1]["rule"] == "gate.bypass"
    assert "private-argument" not in Path("state/events.jsonl").read_text()


def test_waiters_with_same_pid_in_separate_sandboxes(low_load, config, tmp_path):
    mode(config, 2, 15)
    with (tmp_path / "sitecustomize.py").open("a") as setup:
        setup.write("\nos.getpid=lambda:42\n")
    jobs = []
    try:
        for expected in [1, 2]:
            jobs.append(subprocess.Popen([str(GATE), "--", "true"]))
            wait_for(lambda count=expected: f"queue {count}" in run("status").stdout)
    finally:
        for job in jobs:
            job.kill()
            job.wait(timeout=DEADLINE)
    assert "queue 0" in run("status").stdout


def slots_in_use():
    return run("status", check=True).stdout


@pytest.mark.parametrize("close", ["os.closerange(3, 4096)", "None"])
def test_slot_belongs_to_the_gate_not_the_command_or_its_children(low_load, close):
    # The command closes its stray descriptors, or leaves a child holding them.
    code = (
        f"import os,subprocess,sys; {close};"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],"
        " start_new_session=True, close_fds=False);"
        "open('child', 'w').write(str(p.pid)); input()"
    )
    job = subprocess.Popen(
        [str(GATE), "--", sys.executable, "-c", code], stdin=subprocess.PIPE
    )
    try:
        wait_for(Path("child").exists)
        assert "slots in use 1/1" in slots_in_use()
        job.communicate(b"\n", timeout=DEADLINE)
        assert job.returncode == 0
        assert "slots in use 0/1" in slots_in_use()
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
        with contextlib.suppress(ValueError, OSError):
            os.kill(int(Path("child").read_text()), signal.SIGKILL)


def test_pipeline_exit_and_signals_match_a_direct_run(low_load):
    script = f"set -o pipefail; '{GATE}' -- yes | head -n 1"
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=DEADLINE
    )
    assert (result.returncode, result.stdout, result.stderr) == (141, "y\n", "")
    # The gate re-raises the signal only after removing its marker.
    assert not list(Path("state/heavy").glob("active-*"))
    code = "from pathlib import Path; import time; Path('up').touch(); time.sleep(30)"
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", code])
    try:
        wait_for(Path("up").exists)
        job.send_signal(signal.SIGTERM)
        assert job.wait(timeout=DEADLINE) == -signal.SIGTERM
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
    assert "slots in use 0/1" in slots_in_use()
    assert not list(Path("state/heavy").glob("active-*"))


def ticket(name, reason):
    root = Path("state/heavy")
    root.mkdir(parents=True, exist_ok=True)
    marker = (root / name).open("wb")
    fcntl.flock(marker, fcntl.LOCK_EX)
    marker.write(reason.encode())
    marker.flush()
    return marker


def test_an_earlier_waiter_goes_first(gate, config, monkeypatch, capsys):
    mode(config, 1, 45)
    quiet = ticket("wait-0-41-a", "quiet window")
    earlier = ticket("wait-1-42-b", "slots full")
    clock = simulate(gate, monkeypatch, iter([(1, earlier.close)]))
    with gate.acquire()[0]:
        assert clock.now == 1
    quiet.close()
    waits = [e["reason"] for e in events() if e["rule"] == "gate.wait"]
    assert len(waits) == 1 and ", queue," in waits[0]
    assert capsys.readouterr().err == "heavy_gate.py: waiting (queue)\n"
    assert events()[-1]["rule"] == "gate.resume"


def test_a_closed_stderr_does_not_skip_the_wait(low_load, config, tmp_path):
    project = tmp_path / ".pipelinekit.json"
    project.write_text('{"quiet_windows":["00:00-23:59","23:59-00:01"]}')
    read, write = os.pipe()
    os.close(read)
    job = subprocess.Popen(
        [str(GATE), "--", "touch", "ran"], stderr=write, stdout=subprocess.DEVNULL
    )
    os.close(write)
    try:
        wait_for(lambda: waits(job.pid) == ["quiet window"])
        # A second reason, written to the closed stderr again, after the first.
        mode(config, 2, 15)
        project.unlink()
        wait_for(lambda: waits(job.pid) == ["quiet window", "light only"])
        slots_in_use()  # the pool lock: that check has ended
        assert job.poll() is None and not Path("ran").exists()
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
    assert all(e["rule"] != "gate.bypass" for e in events())


def test_a_process_left_running_queues_once_its_gate_ends(low_load):
    later = (
        "import subprocess,sys,time; from pathlib import Path\n"
        "while not Path('go').exists(): time.sleep(0.05)\n"
        "subprocess.run([sys.argv[1], '--', 'touch', 'nested-ran'])"
    )
    code = (
        "import subprocess,sys; subprocess.Popen([sys.executable, '-c',"
        f" {later!r}, sys.argv[1]], start_new_session=True)"
    )
    first = [str(GATE), "--", sys.executable, "-c", code, str(GATE)]
    done = subprocess.run(first, stdout=subprocess.DEVNULL, timeout=DEADLINE)
    assert done.returncode == 0
    holder = subprocess.Popen(
        [str(GATE), "--", sys.executable, "-c", "input()"], stdin=subprocess.PIPE
    )
    try:
        wait_for(lambda: "slots in use 1/1" in slots_in_use())
        Path("go").touch()
        wait_for(lambda: "queue 1" in slots_in_use())
        assert not Path("nested-ran").exists()
        holder.communicate(b"\n", timeout=DEADLINE)
        wait_for(Path("nested-ran").exists)
    finally:
        holder.kill()
        holder.wait(timeout=DEADLINE)


def state(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return "gone"
    return stat.rpartition(")")[2].split()[0]


def gone(pid):
    return state(pid) in ("gone", "Z")


def pids(*names):
    wait_for(lambda: all(Path(n).exists() and Path(n).read_text() for n in names))
    return [int(Path(n).read_text()) for n in names]


# The command waits for an ordinary worker, in its own process group.
WORKER = (
    "import os,subprocess,sys; open('pid', 'w').write(str(os.getpid()));"
    "subprocess.run([sys.executable, '-c', sys.argv[1]])"
)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl, /proc")
@pytest.mark.parametrize("group", [False, True])
def test_killing_the_gate_ends_its_command_and_workers_with_the_slot(low_load, group):
    worker = (
        "import os,time; open('worker', 'w').write(str(os.getpid())); time.sleep(60)"
    )
    job = subprocess.Popen(
        [str(GATE), "--", sys.executable, "-c", WORKER, worker],
        start_new_session=True,
    )
    found = []
    try:
        found = pids("pid", "worker")
        if group:  # the gate's whole process group, its keeper included
            os.killpg(job.pid, signal.SIGKILL)
        job.kill()
        job.wait(timeout=DEADLINE)
        wait_for(lambda: all(gone(pid) for pid in found))
        wait_for(lambda: "slots in use 0/1" in slots_in_use())
        wait_for(lambda: not list(Path("state/heavy").glob("active-*")))
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
        for pid in found:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl, /proc")
def test_orphans_that_exit_are_reaped_while_the_command_runs(low_load):
    command = (
        "import subprocess,time; from pathlib import Path;"
        "subprocess.run(['sh', '-c', 'sleep 0.1 & echo $! > orphan'])\n"
        "while not Path('release').exists(): time.sleep(0.05)\n"
        "raise SystemExit(7)"
    )
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", command])
    try:
        (orphan,) = pids("orphan")
        wait_for(lambda: state(orphan) == "gone")  # not a zombie of the gate
        assert job.poll() is None
        Path("release").touch()
        assert job.wait(timeout=DEADLINE) == 7  # the command's own status
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_cancelled_job_keeps_its_slot_until_its_workers_end(low_load):
    worker = (
        "import os,signal,time; from pathlib import Path;"
        "signal.signal(signal.SIGTERM, lambda *a: Path('term').touch());"
        "open('worker', 'w').write(str(os.getpid()))\n"
        "while not Path('release').exists(): time.sleep(0.05)"
    )
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", WORKER, worker])
    found = []
    try:
        found = pids("pid", "worker")
        job.send_signal(signal.SIGTERM)
        wait_for(Path("term").exists)  # the signal reached the worker too
        wait_for(lambda: gone(found[0]))
        assert job.poll() is None and "slots in use 1/1" in slots_in_use()
        Path("release").touch()
        assert job.wait(timeout=DEADLINE) == -signal.SIGTERM
        assert gone(found[1]) and "slots in use 0/1" in slots_in_use()
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
        for pid in found:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_lowered_limit_pauses_the_extra_job_within_five_minutes(
    low_load, config, tmp_path
):
    # The gates' clock runs 100 times faster: five minutes pass in three seconds.
    with (tmp_path / "sitecustomize.py").open("a") as setup:
        setup.write("\nimport time\n_m = time.monotonic\n")
        setup.write("time.monotonic = lambda: _m() * 100\n")
    mode(config, 1, 45)
    code = "import os,time; open('pid', 'w').write(str(os.getpid())); time.sleep(60)"
    jobs, found = [], []
    try:
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
            command = [str(GATE), "--", sys.executable, "-c", code]
            jobs.append(subprocess.Popen(command, cwd=name, stderr=subprocess.PIPE))
            found += pids(f"{name}/pid")
        mode(config, 4, 15, 1)
        wait_for(lambda: state(found[1]) == "T")
        (pause,) = [e for e in events() if e["rule"] == "gate.pause"]
        assert "slot 1," in pause["reason"]
        assert float(pause["reason"].rpartition(" ")[2].rstrip("s")) < 300
        time.sleep(1)  # another 100 seconds at the lowered limit
        assert state(found[1]) == "T" and state(found[0]) != "T"
        assert "slots in use 2/1" in slots_in_use()
        assert all(e["rule"] != "gate.continue" for e in events())
        mode(config, 1, 45)
        wait_for(lambda: state(found[1]) not in ("T", "gone"))
        assert [e["rule"] for e in events()].count("gate.continue") == 1
    finally:
        for job in jobs:
            job.kill()
            job.wait(timeout=DEADLINE)
    assert jobs[1].stderr.read() == (
        b"heavy_gate.py: paused (over the limit)\nheavy_gate.py: continued\n"
    )


@pytest.mark.parametrize("light", [False, True])
def test_without_the_lock_directory_quiet_windows_and_light_only_still_hold(
    gate, config, monkeypatch, capsys, light
):
    Path("state").mkdir()
    Path("state/heavy").write_text("not a directory")
    project = Path(".pipelinekit.json")
    if light:
        mode(config, 2, 15)
    else:
        mode(config, 1, 45)
        project.write_text('{"quiet_windows":["00:00-23:59","23:59-00:01"]}')

    def lift():
        project.unlink(missing_ok=True)
        mode(config, 1, 45)

    clock = simulate(gate, monkeypatch, iter([(60, lift)]))
    started = []
    monkeypatch.setattr(gate.os, "setpriority", lambda *args: None)
    monkeypatch.setattr(gate, "run", lambda *args: started.append(clock.now) or 0)
    assert gate.main(["--", "make", "test"]) == 0
    assert started == [60]
    why = "light only" if light else "quiet window"
    assert capsys.readouterr().err == f"heavy_gate.py: waiting ({why})\n"
    log = events()
    assert [e["rule"] for e in log] == ["gate.bypass", "gate.wait", "gate.resume"]
    assert why in log[1]["reason"] and "waited 60.0s" in log[2]["reason"]


def test_agents_count_apart_from_heavy_jobs(gate, config, monkeypatch):
    for number, watts, base, heavy, cap in [
        (1, 45, None, 2, 4),
        (4, 15, 1, 1, 2),
        (2, 15, None, 0, 1),
    ]:
        mode(config, number, watts, base)
        assert f"slots in use 0/{heavy}" in gate.status()
        assert f"agents running 0/{cap}, agents waiting 0" in gate.status()
    monkeypatch.setenv("PIPELINEKIT_AGENT_SLOTS", " 0, 3,6")
    assert "agents running 0/0" in gate.status()
    for bad in ["1,2", "a,b,c", "1,2,3,4", "²,1,1"]:
        monkeypatch.setenv("PIPELINEKIT_AGENT_SLOTS", bad)
        assert "agents running 0/1" in gate.status()
    monkeypatch.delenv("PIPELINEKIT_AGENT_SLOTS")
    # Light only holds heavy jobs back, not an agent; no sleep is allowed.
    simulate(gate, monkeypatch, iter([]))
    with gate.acquire(agent=True)[0]:
        assert "agents running 1/1" in gate.status()
    mode(config, 1, 45)
    held = [gate.acquire()[0], gate.acquire()[0], gate.acquire(agent=True)[0]]
    line = gate.status()
    assert "slots in use 2/2, queue 0; agents running 1/4, agents waiting 0" in line
    for file in held:
        file.close()


@pytest.mark.parametrize(
    "threads, load, memory, expected",
    [
        (20, 11.9, 3 * GB, ""),
        (20, 12, 3 * GB, "load"),
        (10, 6, 8 * GB, "load"),
        (20, 0, 3 * GB - 1, "memory"),
        (20, 30, 1, "memory"),
    ],
)
def test_agents_wait_on_load_by_threads_and_on_free_memory(
    gate, monkeypatch, threads, load, memory, expected
):
    monkeypatch.setattr(gate.os, "cpu_count", lambda: threads)
    monkeypatch.setattr(gate.os, "getloadavg", lambda: (load, 0, 0))
    monkeypatch.setattr(gate, "free_memory", lambda: memory)
    assert gate.reason_to_wait(4, 0, agent=True) == expected


def test_low_memory_is_never_forced(gate, config, monkeypatch):
    mode(config, 1, 45)
    monkeypatch.setattr(gate, "free_memory", lambda: GB)

    def freed():
        monkeypatch.setattr(gate, "free_memory", lambda: 4 * GB)

    clock = simulate(gate, monkeypatch, iter([(1800, lambda: None), (1, freed)]))
    with gate.acquire(agent=True)[0]:
        assert clock.now == 1801
    rules = [e["rule"] for e in events()]
    assert "gate.force" not in rules and rules[-1] == "gate.resume"
    assert "agent, memory" in events()[-2]["reason"]


def test_heavy_commands_inside_an_agent_take_a_heavy_slot(
    low_load, tmp_path, monkeypatch
):
    stub = tmp_path / "bin" / "claude"
    stub.parent.mkdir()
    stub.write_text('#!/bin/sh\nexec "$@"\n')
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    result = run("--", "claude", str(GATE), "--", str(GATE), "status")
    assert result.returncode == 0, result.stderr
    assert "slots in use 1/1" in result.stdout
    assert "agents running 1/2" in result.stdout


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_command_killed_directly_takes_its_workers_with_it(low_load):
    worker = (
        "import os,time; open('worker', 'w').write(str(os.getpid())); time.sleep(60)"
    )
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", WORKER, worker])
    found = []
    try:
        found = pids("pid", "worker")
        os.kill(found[0], signal.SIGTERM)
        assert job.wait(timeout=DEADLINE) == -signal.SIGTERM
        assert gone(found[1]) and "slots in use 0/1" in slots_in_use()
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
        for pid in found:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)


def test_a_nested_gate_runs_in_the_enclosing_process_group(low_load):
    code = (
        "import os; open('pid', 'w')"
        ".write(f'{os.getpid()} {os.getppid()} {os.getpgid(0)}')"
    )
    job = subprocess.Popen(
        [str(GATE), "--", str(GATE), "--", sys.executable, "-c", code]
    )
    try:
        assert job.wait(timeout=DEADLINE) == 0
        pid, parent, group = map(int, Path("pid").read_text().split())
        # No gate in between, and the outer gate's pause reaches it.
        assert parent == job.pid and group == pid
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)


def stubs(tmp_path, monkeypatch, **scripts):
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    for name, body in scripts.items():
        (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_an_agent_inside_an_agent_runs_on_its_slot(low_load, tmp_path, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_AGENT_SLOTS", "1,1,1")
    stubs(
        tmp_path,
        monkeypatch,
        claude=f'exec "{GATE}" -- codex exec',
        codex=f'"{GATE}" status; exec "{GATE}" -- "{GATE}" status',
    )
    result = run("--", "claude", "-p")
    assert result.returncode == 0, result.stderr
    first, second = result.stdout.splitlines()
    assert "agents running 1/1, agents waiting 0" in first
    # A heavy command inside it still takes a heavy slot.
    assert "slots in use 1/1" in second and "agents running 1/1" in second


def test_agents_are_never_forced_on_load(gate, config, monkeypatch):
    mode(config, 1, 45)
    monkeypatch.setattr(gate.os, "getloadavg", lambda: (99, 0, 0))

    def falls():
        monkeypatch.setattr(gate.os, "getloadavg", lambda: (0, 0, 0))

    clock = simulate(gate, monkeypatch, iter([(1800, lambda: None), (1, falls)]))
    with gate.acquire(agent=True)[0]:
        assert clock.now == 1801
    rules = [e["rule"] for e in events()]
    assert "gate.force" not in rules and rules[-1] == "gate.resume"


@pytest.mark.parametrize(
    "value, expected",
    [
        (
            "1.5",
            "",
        ),
        ("4", "memory"),
        ("", "memory"),
        ("nan", "memory"),
        ("-1", "memory"),
    ],
)
def test_the_memory_floor_can_be_lowered(gate, monkeypatch, value, expected):
    monkeypatch.setattr(gate, "free_memory", lambda: 2 * GB)
    monkeypatch.setenv("PIPELINEKIT_AGENT_MEMORY_GB", value)
    assert gate.reason_to_wait(4, 0, agent=True) == expected


@pytest.mark.parametrize("value, slot", [(None, 0), ("1", 0), ("0", None)])
def test_pausing_can_be_turned_off(gate, config, monkeypatch, value, slot):
    mode(config, 1, 45)
    if value is not None:
        monkeypatch.setenv("PIPELINEKIT_HEAVY_PAUSE", value)
    seen = []
    monkeypatch.setattr(gate.os, "setpriority", lambda *args: None)
    monkeypatch.setattr(
        gate, "run", lambda command, env, s, marker: seen.append(s) or 0
    )
    assert gate.main(["--", "make", "test"]) == 0
    assert seen == [slot]


@pytest.mark.parametrize("why", ["memory", "load", "slots full"])
def test_without_the_lock_directory_an_agent_still_waits_for_its_limits(
    gate, config, monkeypatch, capsys, why
):
    Path("state").mkdir()
    Path("state/heavy").write_text("not a directory")
    mode(config, 1, 45)
    if why == "memory":
        monkeypatch.setattr(gate, "free_memory", lambda: GB)
    elif why == "load":
        monkeypatch.setattr(gate.os, "getloadavg", lambda: (99, 0, 0))
    else:
        monkeypatch.setenv("PIPELINEKIT_AGENT_SLOTS", "0,0,0")

    def lift():
        monkeypatch.setattr(gate, "free_memory", lambda: math.inf)
        monkeypatch.setattr(gate.os, "getloadavg", lambda: (0, 0, 0))
        monkeypatch.delenv("PIPELINEKIT_AGENT_SLOTS", raising=False)

    # Never forced, however long it waits.
    clock = simulate(gate, monkeypatch, iter([(1800, lambda: None), (1, lift)]))
    started = []
    monkeypatch.setattr(gate.os, "setpriority", lambda *args: None)
    monkeypatch.setattr(gate, "run", lambda *args: started.append(clock.now) or 0)
    assert gate.main(["--", "claude", "-p"]) == 0
    assert started == [1801]
    assert capsys.readouterr().err == f"heavy_gate.py: waiting ({why})\n"
    rules = [e["rule"] for e in events()]
    assert rules == ["gate.bypass", "gate.wait", "gate.resume"]


def test_without_the_lock_directory_high_load_is_forced_after_15_minutes(
    gate, config, monkeypatch
):
    Path("state").mkdir()
    Path("state/heavy").write_text("not a directory")
    mode(config, 1, 45)
    monkeypatch.setattr(gate.os, "getloadavg", lambda: (99, 0, 0))
    clock = simulate(gate, monkeypatch, iter([(899, lambda: None), (1, lambda: None)]))
    started = []
    monkeypatch.setattr(gate.os, "setpriority", lambda *args: None)
    monkeypatch.setattr(gate, "run", lambda *args: started.append(clock.now) or 0)
    assert gate.main(["--", "make", "test"]) == 0
    assert started == [900]
    rules = [e["rule"] for e in events()]
    assert rules == ["gate.bypass", "gate.wait", "gate.force"]


def test_a_nested_gate_waits_out_a_quiet_window(gate, config, monkeypatch, capsys):
    mode(config, 1, 45)
    Path("state/heavy").mkdir(parents=True)
    project = Path(".pipelinekit.json")
    project.write_text('{"quiet_windows":["00:00-23:59","23:59-00:01"]}')
    clock = simulate(gate, monkeypatch, iter([(60, project.unlink)]))
    started = []
    monkeypatch.setattr(gate, "pass_through", lambda c: started.append(clock.now) or 0)
    # An enclosing gate holds its marker while it runs.
    with gate.lock_file(Path("state/heavy/active-outer")) as outer:
        fcntl.flock(outer, fcntl.LOCK_EX)
        monkeypatch.setenv("PIPELINEKIT_HEAVY_ACTIVE", "active-outer")
        assert gate.main(["--", "make", "test"]) == 0
    assert started == [60]
    assert capsys.readouterr().err == "heavy_gate.py: waiting (quiet window)\n"
    assert [e["rule"] for e in events()] == ["gate.wait", "gate.resume"]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_zombie_nobody_reaps_does_not_keep_the_group_alive(gate):
    # The keeper cannot reap the command, its sibling; an init that does not
    # reap would leave it a zombie for good.
    pid = os.fork()
    if not pid:
        os.setpgid(0, 0)
        os._exit(0)
    try:
        wait_for(lambda: state(pid) == "Z")
        os.killpg(pid, 0)  # a zombie still counts for kill
        assert not gate.alive(pid)
    finally:
        os.waitpid(pid, 0)
    assert not gate.alive(pid)
    assert gate.alive(os.getpgid(0))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_a_worker_that_ignores_signals_cannot_keep_the_slot(low_load, tmp_path):
    # The gates' clock runs 100 times faster: the 10-second grace is 0.1 s.
    with (tmp_path / "sitecustomize.py").open("a") as setup:
        setup.write("\nimport time\n_m = time.monotonic\n")
        setup.write("time.monotonic = lambda: _m() * 100\n")
    worker = (
        "import os,signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        "signal.signal(signal.SIGINT, signal.SIG_IGN);"
        "open('worker', 'w').write(str(os.getpid())); time.sleep(60)"
    )
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", WORKER, worker])
    found = []
    try:
        found = pids("pid", "worker")
        job.send_signal(signal.SIGTERM)
        assert job.wait(timeout=DEADLINE) == -signal.SIGTERM
        assert gone(found[1]) and "slots in use 0/1" in slots_in_use()
    finally:
        job.kill()
        job.wait(timeout=DEADLINE)
        for pid in found:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
