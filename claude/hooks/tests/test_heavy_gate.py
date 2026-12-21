"""Heavy-job scheduling with a simulated clock and real competing processes."""

import contextlib
import fcntl
import json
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


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "GHelper" / "config.json"
    path.parent.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PIPELINEKIT_GHELPER_CONFIG", str(path))
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("PIPELINEKIT_HEAVY_ACTIVE", raising=False)
    return path


@pytest.fixture
def gate(config, monkeypatch):
    monkeypatch.syspath_prepend(str(HOOKS))
    import heavy_gate

    monkeypatch.setattr(heavy_gate.os, "getloadavg", lambda: (0, 0, 0))
    return heavy_gate


def mode(config, number, watts, base=None):
    data = {"performance_mode": number, f"limit_total_{number}": watts}
    if base is not None:
        data[f"mode_base_{number}"] = base
    config.write_text(json.dumps(data))


def events():
    lines = Path("state/events.jsonl").read_text().splitlines()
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
        '{"performance_mode": 1}',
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
    with gate.acquire():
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
    with gate.acquire():
        assert clock.now == 1821
    log = events()
    waits = [e["reason"] for e in log if e["rule"] == "gate.wait"]
    assert len(waits) == 3
    assert "quiet" in waits[0] and "light" in waits[1] and "load" in waits[2]
    assert log[-1]["rule"] == "gate.resume" and "1821" in log[-1]["reason"]
    assert all(e["rule"] != "gate.force" for e in log)


def run(*args, **kwargs):
    return subprocess.run(
        [str(GATE), *args], capture_output=True, text=True, timeout=6, **kwargs
    )


@pytest.fixture
def low_load(config, tmp_path, monkeypatch):
    # The host's load and the project's other tests cannot affect this subprocess.
    (tmp_path / "sitecustomize.py").write_text(
        "import os\nos.getloadavg=lambda:(0,0,0)"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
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
        "private $*",
        input="from stdin\n",
    )
    assert result.returncode == 23 and result.stderr == ""
    assert result.stdout == "19 private $* from stdin\n"
    assert "private" not in Path("state/events.jsonl").read_text()
    assert run("--", "no-such-command-here").returncode == 127
    assert run("--").returncode == 2


def test_unwritable_lock_directory_runs_immediately(config):
    mode(config, 2, 15)
    Path("state").write_text("not a directory")
    result = run("--", sys.executable, "-c", "print('ran')")
    assert result.returncode == 0 and result.stdout == "ran\n"


def wait_for(predicate):
    until = time.monotonic() + 6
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

    try:
        wait_for(start("a"))
        wait_for(start("b"))
        third = start("c")
        wait_for(lambda: "queue 1" in status())
        assert "slots in use 2/2" in status() and not third()
        mode(config, 4, 15, 1)
        time.sleep(1.2)  # running jobs finish after a downgrade
        assert "slots in use 2/1" in status() and not third()
        jobs[0].communicate(b"\n", timeout=5)
        wait_for(lambda: "slots in use 1/1" in status())
        time.sleep(1.2)  # let the waiter recheck the downgraded limit
        assert not third()
        mode(config, 1, 45)
        wait_for(third)
        assert "queue 0" in status() and "slots in use 2/2" in status()
        assert "private-argument" not in Path("state/events.jsonl").read_text()
        assert any(e["rule"] == "gate.resume" for e in events())
        fourth = start("d")
        wait_for(lambda: "queue 1" in status())
        jobs[-1].kill()
        jobs[-1].wait(timeout=5)
        assert "queue 0" in status() and not fourth()
    finally:
        for job in jobs:
            job.kill()
            job.wait(timeout=5)
    assert "slots in use 0/2" in status()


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
    with gate.acquire():
        assert clock.now == 906
    force = events()[-1]
    assert force["rule"] == "gate.force"
    assert "901" in force["reason"] and "906" in force["reason"]
    assert f"pid {os.getpid()}," in force["reason"]


def test_sandbox_bypass_logged_without_arguments(config):
    mode(config, 2, 15)
    Path("state").mkdir()
    Path("state/heavy").write_text("cannot create locks")
    result = run("--", sys.executable, "-c", "print('private')")
    assert result.returncode == 0
    assert events()[-1]["rule"] == "gate.bypass"
    assert "private" not in Path("state/events.jsonl").read_text()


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
            job.wait(timeout=5)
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
        job.communicate(b"\n", timeout=5)
        assert job.returncode == 0
        assert "slots in use 0/1" in slots_in_use()
    finally:
        job.kill()
        job.wait(timeout=5)
        with contextlib.suppress(ValueError, OSError):
            os.kill(int(Path("child").read_text()), signal.SIGKILL)


def test_pipeline_exit_and_signals_match_a_direct_run(low_load):
    script = f"set -o pipefail; '{GATE}' -- yes | head -n 1"
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=6
    )
    assert (result.returncode, result.stdout, result.stderr) == (141, "y\n", "")
    code = "from pathlib import Path; import time; Path('up').touch(); time.sleep(30)"
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", code])
    try:
        wait_for(Path("up").exists)
        job.send_signal(signal.SIGTERM)
        assert job.wait(timeout=5) == -signal.SIGTERM
    finally:
        job.kill()
        job.wait(timeout=5)
    assert "slots in use 0/1" in slots_in_use()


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
    with gate.acquire():
        assert clock.now == 1
    quiet.close()
    waits = [e["reason"] for e in events() if e["rule"] == "gate.wait"]
    assert len(waits) == 1 and ", queue," in waits[0]
    assert capsys.readouterr().err == "heavy_gate.py: waiting (queue)\n"
    assert events()[-1]["rule"] == "gate.resume"


def test_a_closed_stderr_does_not_skip_the_wait(low_load, tmp_path):
    (tmp_path / ".pipelinekit.json").write_text(
        '{"quiet_windows":["00:00-23:59","23:59-00:01"]}'
    )
    read, write = os.pipe()
    os.close(read)
    job = subprocess.Popen(
        [str(GATE), "--", "touch", "ran"], stderr=write, stdout=subprocess.DEVNULL
    )
    os.close(write)
    try:
        wait_for(lambda: "queue 1" in slots_in_use())
        time.sleep(1.2)
        assert job.poll() is None and not Path("ran").exists()
    finally:
        job.kill()
        job.wait(timeout=5)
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
    assert subprocess.run(first, stdout=subprocess.DEVNULL, timeout=6).returncode == 0
    holder = subprocess.Popen(
        [str(GATE), "--", sys.executable, "-c", "input()"], stdin=subprocess.PIPE
    )
    try:
        wait_for(lambda: "slots in use 1/1" in slots_in_use())
        Path("go").touch()
        wait_for(lambda: "queue 1" in slots_in_use())
        assert not Path("nested-ran").exists()
        holder.communicate(b"\n", timeout=5)
        wait_for(Path("nested-ran").exists)
    finally:
        holder.kill()
        holder.wait(timeout=5)


def gone(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    return stat.rpartition(")")[2].split()[0] == "Z"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl")
def test_killing_the_gate_ends_its_command_with_the_slot(low_load):
    code = "import os,time; open('pid', 'w').write(str(os.getpid())); time.sleep(30)"
    job = subprocess.Popen([str(GATE), "--", sys.executable, "-c", code])
    try:
        wait_for(lambda: Path("pid").exists() and Path("pid").read_text())
        pid = int(Path("pid").read_text())
        job.kill()
        job.wait(timeout=5)
        wait_for(lambda: gone(pid))
        assert "slots in use 0/1" in slots_in_use()
    finally:
        job.kill()
        job.wait(timeout=5)
        with contextlib.suppress(ValueError, OSError):
            os.kill(int(Path("pid").read_text()), signal.SIGKILL)
