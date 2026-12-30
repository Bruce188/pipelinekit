"""post-edit-format.py runs the project's own prettier after an Edit or Write.

It never blocks the edit: it exits 0 and prints nothing whatever happens, and a
prettier that hangs is stopped after 5 s.
"""

import importlib.util
import io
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
    """Has the process stopped, including an unreaped zombie?"""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        state = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "stat="], capture_output=True
        )
        if state.stdout.lstrip().startswith(b"Z"):
            return True
        time.sleep(0.05)
    return False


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
    # Use the workspace formatter until the package has its own.
    assert run_hook(tmp_path, edit(src))[0] == [f"--write -- {src}"]
    (tmp_path / "format.log").unlink()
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
    assert run_hook(tmp_path, edit(linked))[0] == [f"--write -- {src}"]


@pytest.mark.parametrize("folder", ["build", "dist", ".git", "node_modules"])
def test_project_root_and_link(tmp_path, folder, monkeypatch):
    root = tmp_path / folder / "project"
    src = source(root)
    (root / "package.json").write_text("{}")
    fake_prettier(root, 'pwd >> "$FORMAT_LOG"')
    link = tmp_path / "link.ts"
    link.symlink_to(src)
    monkeypatch.setenv("PYTHONIOENCODING", "not-an-encoding")
    assert run_hook(tmp_path, edit(link))[0] == [f"--write -- {src}", str(root)]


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
    # A real prettier can catch SIGTERM.
    fake_prettier(root, f"trap '' TERM\necho $$ > \"{pidfile}\"\nexec sleep 30")
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    calls, out, err, took = run_hook(tmp_path, edit(src))
    assert calls == [f"--write -- {src}"] * 2
    assert out == err == ""
    assert 4 < took < 15, took
    assert gone(int(pidfile.read_text()))
    (event,) = (tmp_path / "state" / "events.jsonl").read_text().splitlines()
    event = json.loads(event)
    assert (event["hook"], event["kind"]) == ("post-edit-format", "warn")
    assert event["rule"] == "format.timeout" and "5 s" in event["reason"]


@pytest.mark.parametrize("why", ["not executable", "no interpreter"])
def test_a_prettier_that_cannot_start_stays_quiet(tmp_path, root, why):
    prettier = fake_prettier(root)
    if why == "not executable":
        prettier.chmod(0o644)
    else:
        prettier.write_text("#!/no/such/interpreter\n")
    calls, out, err, _ = run_hook(tmp_path, edit(source(root)))
    assert calls == [] and out == err == ""


def refusal(tmp_path):
    """The reason of the one event in the log, a format.untrusted warning."""
    (event,) = (tmp_path / "state" / "events.jsonl").read_text().splitlines()
    event = json.loads(event)
    assert (event["hook"], event["kind"]) == ("post-edit-format", "warn")
    assert event["rule"] == "format.untrusted"
    return event["reason"]


@pytest.mark.parametrize("mode", [0o1777, 0o777])
@pytest.mark.parametrize("place", ["project", "node_modules", "node_modules/.bin"])
def test_a_folder_anyone_can_write_to_runs_nothing(
    tmp_path, root, monkeypatch, place, mode
):
    """Below /tmp, another user can plant a package.json and a prettier."""
    fake_prettier(root)
    src = source(root, "home/notes.json")
    assert run_hook(tmp_path, edit(src))[0] == [f"--write -- {src}"]
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    folder = root if place == "project" else root / place
    folder.chmod(mode)
    calls, out, err, _ = run_hook(tmp_path, edit(src))
    assert len(calls) == 1 and out == err == ""
    assert f"anyone can write to {folder};" in refusal(tmp_path)


@pytest.mark.parametrize("place", ["file", "target", "intermediate"])
def test_unsafe_prettier(tmp_path, root, monkeypatch, place):
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    prettier = fake_prettier(root)
    target = root / "node_modules/prettier/bin/run"
    target.parent.mkdir(parents=True)
    prettier.rename(target)
    link = root / "tools"
    link.mkdir()
    (link / "run").symlink_to(target)
    prettier.symlink_to(link / "run")
    unsafe = {"file": target, "target": target.parent.parent, "intermediate": link}[
        place
    ]
    unsafe.chmod(0o777)
    assert run_hook(tmp_path, edit(source(root)))[:3] == ([], "", "")
    assert f"anyone can write to {unsafe};" in refusal(tmp_path)


def test_prettier_link_outside_project(tmp_path, root, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    prettier = fake_prettier(root)
    target = tmp_path / "prettier"
    prettier.rename(target)
    prettier.symlink_to(target)
    src = source(root)
    assert run_hook(tmp_path, edit(src))[0] == [f"--write -- {src}"]
    tmp_path.chmod(0o777)
    assert len(run_hook(tmp_path, edit(src))[0]) == 1
    assert f"anyone can write to {tmp_path};" in refusal(tmp_path)


@pytest.mark.parametrize("place", ["project", "prettier"])
def test_a_prettier_of_another_user_is_not_run(
    tmp_path, root, monkeypatch, capfd, place
):
    spec = importlib.util.spec_from_file_location("post_edit_format", HOOK)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    prettier = os.fsencode(fake_prettier(root))
    log = tmp_path / "format.log"
    monkeypatch.setenv("FORMAT_LOG", str(log))
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    stdin = json.dumps(edit(source(root))).encode()
    theirs = prettier if place == "prettier" else os.fsencode(root)
    real = os.stat

    def stat(name, *args, **kw):
        st = real(name, *args, **kw)
        if name != theirs:
            return st
        return os.stat_result([*st[:4], os.geteuid() + 1, *st[5:]])

    monkeypatch.setattr(hook.os, "stat", stat)
    monkeypatch.setattr(hook.sys, "path", list(sys.path))
    monkeypatch.setattr(hook.sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin)))
    hook.main()
    assert not log.exists() and capfd.readouterr() == ("", "")
    assert f"another user owns {os.fsdecode(theirs)};" in refusal(tmp_path)


def test_no_event_for_a_shared_project_without_prettier(tmp_path, root, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    src = source(root)
    root.chmod(0o777)
    assert run_hook(tmp_path, edit(src))[:3] == ([], "", "")
    assert not (tmp_path / "state").exists()


def test_the_event_is_logged_with_a_safe_path(tmp_path, root, monkeypatch):
    """PYTHONSAFEPATH leaves the folder of the script out of sys.path."""
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(tmp_path / "state"))
    fake_prettier(root)
    src = source(root)
    root.chmod(0o777)
    assert run_hook(tmp_path, dict(edit(src), cwd=None))[:3] == ([], "", "")
    assert "cwd" not in json.loads((tmp_path / "state/events.jsonl").read_text())
    assert "anyone can write to" in refusal(tmp_path)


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
        dict(tool_input=dict(file_path="/x/\ud800.ts")),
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


def test_a_hanging_prettier_leaves_no_process_behind(tmp_path, root):
    """A prettier behind a wrapper that does not exec: the whole group stops."""
    pidfile = tmp_path / "child.pid"
    fake_prettier(
        root,
        f"""python3 -c 'import os, signal; os.setsid(); signal.pause()' &
echo $! > "{pidfile}"
wait""",
    )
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


def test_utf8_path_in_ascii_locale(tmp_path, root, monkeypatch):
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("PYTHONUTF8", "0")
    fake_prettier(root)
    src = source(root, "src/é.ts")
    calls, out, err, _ = run_hook(tmp_path, edit(src))
    assert calls == [f"--write -- {src}"]
    assert out == err == ""


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="needs waitid")
def test_unreaped_child_has_stopped():
    with subprocess.Popen(["true"]) as child:
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
        assert gone(child.pid, wait=0.1)
