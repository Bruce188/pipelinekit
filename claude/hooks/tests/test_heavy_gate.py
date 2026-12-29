"""Heavy slot admission and pool lock deadlines."""

import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def gate(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PIPELINEKIT_HEAVY_ACTIVE", raising=False)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import heavy_gate

    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PIPELINEKIT_GHELPER_CONFIG", str(tmp_path / "missing"))
    monkeypatch.delenv("PIPELINEKIT_HEAVY_SLOTS", raising=False)
    monkeypatch.setattr(heavy_gate.os, "getloadavg", lambda: (0, 0, 0))
    return heavy_gate


def test_slot_override(gate, monkeypatch):
    assert gate.capacity() == 1
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "2")
    first, _ = gate.acquire()
    with first:
        second, _ = gate.acquire()
        with second:
            assert "slots in use 2/2" in gate.status()
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "0")
    assert gate.capacity() == 0


def test_busy_pool_refuses_without_starting(gate, monkeypatch, capsys):
    gate.heavy_dir().mkdir()
    with gate.lock_file(gate.heavy_dir() / "pool") as held:
        assert gate.try_lock(held)
        monkeypatch.setattr(gate, "LOCK_TIMEOUT", 0)
        monkeypatch.setattr(gate, "run", lambda *args: pytest.fail("ran without slot"))
        assert gate.main(["--", "make"]) != 0
        assert "pool lock" in capsys.readouterr().err
        assert "pool lock" in gate.status()
    assert "slots in use 0/1" in gate.status()


def test_override_precedence_and_invalid_limits(gate, monkeypatch, capsys):
    monkeypatch.setattr(gate, "ghelper", lambda: pytest.fail("read G-Helper"))
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "1")
    assert gate.capacity() == 1
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "-1")
    assert gate.main(["--", "make"]) != 0
    assert "PIPELINEKIT_HEAVY_SLOTS" in capsys.readouterr().err


def test_gate_runs_command_and_releases_slot(gate, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_HEAVY_SLOTS", "2")
    # Keep fork, process priority and orphan handling out of the pytest worker.
    script = """
import os, sys
sys.path.insert(0, sys.argv[1])
import heavy_gate
os.getloadavg = lambda: (0, 0, 0)
sys.exit(heavy_gate.main(["--", "nice", "echo", "docker"]))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(Path(gate.__file__).parent)],
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "docker\n"
    assert "slots in use 0/2" in gate.status()


def test_unreadable_limits_refuse(gate, tmp_path, monkeypatch, capsys):
    broken = tmp_path / "broken"
    broken.write_text("{")
    monkeypatch.setenv("PIPELINEKIT_GHELPER_CONFIG", str(broken))
    monkeypatch.setattr(gate, "run", lambda *args: pytest.fail("unknown limit"))
    assert gate.main(["--", "make"]) != 0
    assert "cannot acquire a slot" in capsys.readouterr().err
