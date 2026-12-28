"""post-edit-format.py runs the project's own prettier after an Edit or Write.

It never blocks the edit: it exits 0 and prints nothing whatever happens, and a
prettier that hangs is stopped after 5 s.
"""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "post-edit-format.py"

FAKE = """#!/bin/sh
echo "$*" >> "$FORMAT_LOG"
{tail}
"""


def fake_prettier(root, tail=""):
    path = root / "node_modules" / ".bin" / "prettier"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FAKE.format(tail=tail))
    path.chmod(0o755)
    return path


@pytest.fixture
def root(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text("{}\n")
    return app


def source(root, rel="src/index.ts"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("const a=1\n")
    return path


def run_hook(tmp_path, stdin):
    """Run the hook the way a PostToolUse event does.

    Returns (prettier calls, stdout, stderr, seconds taken)."""
    log = tmp_path / "format.log"
    if not isinstance(stdin, (str, bytes)):
        stdin = json.dumps(stdin)
    if isinstance(stdin, str):
        stdin = stdin.encode()
    start = time.monotonic()
    r = subprocess.run(
        [str(HOOK)],
        input=stdin,
        env=dict(os.environ, FORMAT_LOG=str(log)),
        capture_output=True,
        timeout=30,
    )
    took = time.monotonic() - start
    assert r.returncode == 0, r.stderr
    calls = log.read_text().splitlines() if log.exists() else []
    return calls, r.stdout.decode(), r.stderr.decode(), took


def gone(pid, wait=2.0):
    """Has process `pid` exited within `wait` seconds?"""
    deadline = time.monotonic() + wait
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        # A container's PID 1 may never reap zombies, which pass os.kill(pid, 0).
        # Linux puts the state after the final ')' of the process name.
        with contextlib.suppress(OSError):
            stat = Path(f"/proc/{pid}/stat").read_bytes()
            if stat.rsplit(b")", 1)[-1].startswith(b" Z "):
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def edit(path, tool="Edit"):
    return dict(tool_name=tool, tool_input=dict(file_path=str(path)))


@pytest.mark.parametrize("ext", ["ts", "tsx", "js", "jsx", "json", "yaml", "yml"])
@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_formats_a_matching_file(tmp_path, root, ext, tool):
    fake_prettier(root)
    src = source(root, f"src/index.{ext}")
    calls, out, err, _ = run_hook(tmp_path, edit(src, tool))
    assert calls == [f"--write -- {src}"]
    assert out == "" and err == ""


def test_uses_the_nearest_package_json(tmp_path, root):
    fake_prettier(root)
    inner = root / "packages" / "web"
    inner.mkdir(parents=True)
    (inner / "package.json").write_text("{}\n")
    src = source(inner)
    # The nearest package.json has no prettier of its own: nothing runs.
    assert run_hook(tmp_path, edit(src))[0] == []
    fake_prettier(inner, 'echo inner >> "$FORMAT_LOG"')
    assert run_hook(tmp_path, edit(src))[0] == [f"--write -- {src}", "inner"]


@pytest.mark.parametrize("name", ["README.md", "main.py", "notes.txt", "Makefile"])
def test_skips_other_extensions(tmp_path, root, name):
    fake_prettier(root)
    calls, out, err, _ = run_hook(tmp_path, edit(source(root, name)))
    assert calls == [] and out == "" and err == ""


@pytest.mark.parametrize("folder", ["node_modules/pkg", ".git", "dist", "build/out"])
@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_skips_generated_and_vendored_folders(tmp_path, root, folder, tool):
    fake_prettier(root)
    src = source(root, f"{folder}/x.js")
    link = root / "linked"
    link.symlink_to(src.parent, target_is_directory=True)
    for path in (src, link / src.name):
        assert run_hook(tmp_path, edit(path, tool))[0] == []


def test_checks_the_link_name_as_well_as_its_target(tmp_path, root):
    fake_prettier(root)
    src = source(root)
    for name in ("dist", "linked"):
        (root / name).symlink_to(src.parent, target_is_directory=True)
    assert run_hook(tmp_path, edit(root / "dist" / src.name))[0] == []
    linked = root / "linked" / src.name
    assert run_hook(tmp_path, edit(linked))[0] == [f"--write -- {linked}"]


def test_does_nothing_without_prettier(tmp_path, root):
    calls, out, err, _ = run_hook(tmp_path, edit(source(root)))
    assert calls == [] and out == "" and err == ""


def test_does_nothing_without_package_json(tmp_path):
    loose = tmp_path / "loose"
    fake_prettier(loose)
    assert run_hook(tmp_path, edit(source(loose)))[0] == []


def test_formats_and_stops_a_hang_without_timeout(tmp_path, root, monkeypatch):
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "python3").symlink_to(sys.executable)
    for name in ("sh", "sleep"):
        (tools / name).symlink_to(shutil.which(name))
    monkeypatch.setenv("PATH", str(tools))
    assert shutil.which("timeout") is None
    src = source(root)
    fake_prettier(root, 'echo "// formatted" >> "$3"')
    assert run_hook(tmp_path, edit(src))[0] == [f"--write -- {src}"]
    assert src.read_text().endswith("// formatted\n")

    pidfile = tmp_path / "formatter.pid"
    fake_prettier(root, f'echo $$ > "{pidfile}"\nexec sleep 30')
    _, out, err, took = run_hook(tmp_path, edit(src))
    assert out == err == ""
    assert 4 < took < 15, took
    assert gone(int(pidfile.read_text()))


def test_survives_a_hanging_prettier(tmp_path, root):
    fake_prettier(root, "exec sleep 30")
    src = source(root)
    calls, out, err, took = run_hook(tmp_path, edit(src))
    assert calls == [f"--write -- {src}"]
    assert out == "" and err == ""
    assert 4 < took < 15, took


def test_a_failing_prettier_stays_quiet(tmp_path, root):
    fake_prettier(root, 'echo "SyntaxError: boom" >&2\necho noise\nexit 2')
    src = source(root)
    calls, out, err, _ = run_hook(tmp_path, edit(src))
    assert calls == [f"--write -- {src}"]
    assert out == "" and err == ""


@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "not json",
        "[]",
        "null",
        b"\xff\xfe{",
        dict(tool_input=None),
        dict(tool_input=dict(file_path=5)),
        dict(tool_input=dict(file_path="")),
        dict(tool_input=dict(file_path="/no/such/dir/index.ts")),
    ],
)
def test_always_exits_zero_and_quietly(tmp_path, root, stdin):
    fake_prettier(root)
    calls, out, err, _ = run_hook(tmp_path, stdin)
    assert calls == [] and out == "" and err == ""


def test_a_folder_named_like_a_source_file_is_left_alone(tmp_path, root):
    fake_prettier(root)
    folder = root / "conf.json"
    folder.mkdir()
    assert run_hook(tmp_path, edit(folder))[0] == []


@pytest.mark.skipif(not os.path.exists("/proc/self/stat"), reason="needs Linux /proc")
def test_gone_counts_an_unreaped_child_as_stopped():
    assert not gone(os.getpid(), wait=0)
    with subprocess.Popen(["true"]) as child:
        # Wait for exit but leave the child a zombie until the context reaps it.
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
        assert gone(child.pid, wait=0)


def test_a_hanging_prettier_leaves_no_process_behind(tmp_path, root):
    """A prettier behind a wrapper that does not exec: the whole group stops."""
    pidfile = tmp_path / "child.pid"
    fake_prettier(root, f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    src = source(root)
    _, out, err, took = run_hook(tmp_path, edit(src))
    assert out == "" and err == ""
    assert 4 < took < 15, took
    pid = int(pidfile.read_text())
    assert gone(pid)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_stopped_hook_stops_prettier_too(tmp_path, root, sig):
    """Claude Code stopping the hook (a cancel or its own timeout) does not
    leave a hanging prettier running without a limit."""
    pidfile = tmp_path / "child.pid"
    fake_prettier(root, f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    hook = subprocess.Popen(
        [str(HOOK)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(os.environ, FORMAT_LOG=str(tmp_path / "format.log")),
    )
    hook.stdin.write(json.dumps(edit(source(root))).encode())
    hook.stdin.close()
    deadline = time.monotonic() + 4
    while not (pidfile.exists() and pidfile.read_text().strip()):
        assert time.monotonic() < deadline, "prettier did not start"
        time.sleep(0.05)
    pid = int(pidfile.read_text())
    start = time.monotonic()
    hook.send_signal(sig)
    hook.wait(timeout=10)
    assert time.monotonic() - start < 3, "the hook waited for the limit"
    out, err = hook.stdout.read(), hook.stderr.read()
    assert hook.returncode == 0 and out == b"" and err == b""
    assert gone(pid)
