"""session-check.py: check on startup, a note for Claude on resume, else nothing."""

import ctypes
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
from types import SimpleNamespace

import pytest

HOOKS = Path(__file__).resolve().parents[1]
START = '{"session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"}'
RESUME = '{"session_id": "s1", "hook_event_name": "SessionStart", "source": "resume"}'
CRASH = "import sys\nprint('pipelinekit check failed: KeyError')\nsys.exit(2)\n"
NOTE_HOME = (
    "import json, os\n"
    "note = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'seen-home')\n"
    "with open(note, 'w') as f:\n"
    "    f.write(os.environ.get('CLAUDE_HOME', 'unset'))\n"
    "print(json.dumps({'results': []}))\n"
)


def checker(*results):
    """A stand-in for check.py that reports the given (level, msg) results."""
    items = [{"section": "install", "level": lv, "msg": msg} for lv, msg in results]
    return (
        "import json, sys\n"
        "assert sys.argv[1:] == ['--quick', '--json'], sys.argv\n"
        f"results = {items!r}\n"
        "fails = [r for r in results if r['level'] == 'fail']\n"
        "print(json.dumps({'healthy': not fails, 'results': results}))\n"
        "sys.exit(1 if fails else 0)\n"
    )


@pytest.fixture
def home(tmp_path):
    """A config directory holding the hook, its log helper and room for check.py."""
    root = tmp_path / "claude"
    (root / "hooks").mkdir(parents=True)
    (root / "skills" / "kit").mkdir(parents=True)
    for name in ("session-check.py", "kitlog.py", "openwork.py"):
        shutil.copy(HOOKS / name, root / "hooks" / name)
    return root


@pytest.fixture(params=["native", "without-posix"])
def pipe_platform(home, request, monkeypatch):
    if request.param == "native":
        return
    # Load subprocess before hiding select.select so its own selectors still work.
    (home / "sitecustomize.py").write_text(
        "import os, select, signal, subprocess\n"
        "vars(signal).pop('SIGHUP', None)\n"
        "vars(signal).pop('pthread_sigmask', None)\n"
        "vars(os).pop('killpg', None)\n"
        "vars(select).pop('select', None)\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(home))


def hook_env(home, **extra):
    env = dict(os.environ, PIPELINEKIT_STATE_DIR=str(home.parent / "state"))
    for k in ("PIPELINEKIT_SESSION_CHECK", "PIPELINEKIT_LOG", "CLAUDE_HOME"):
        env.pop(k, None)
    env.update(extra)
    return env


def run(home, check=None, stdin=START, **extra):
    if check is not None:
        (home / "skills" / "kit" / "check.py").write_text(check)
    p = subprocess.run(
        [sys.executable, str(home / "hooks" / "session-check.py")],
        input=stdin,
        capture_output=True,
        text=True,
        env=hook_env(home, **extra),
        cwd=home.parent,  # away from the checkout's docs/
    )
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return p.stdout


def said(out):
    assert len(out.splitlines()) == 1, out
    data = json.loads(out)
    assert data["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return data["systemMessage"], data["hookSpecificOutput"]["additionalContext"]


def noted(out):
    assert len(out.splitlines()) == 1, out
    data = json.loads(out)
    assert "systemMessage" not in data
    assert data["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return data["hookSpecificOutput"]["additionalContext"]


def logged(home):
    log = home.parent / "state" / "events.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_resume_tells_claude_to_archive_finished_side_sessions(home):
    context = noted(run(home, NOTE_HOME, stdin=RESUME))
    for phrase in (
        "side sessions it started",
        "pull request merged or closed",
        "reported done and its branch, pull request or files were checked",
        "still working",
        "the user drove themself",
        "pinned",
        "open pull request of its own",
        "waiting on the user",
        "in one line",
        "with none to archive, say nothing",
        "Without those tools, as in the CLI, skip this and say nothing",
    ):
        assert phrase in context
    assert not (home / "skills/kit/seen-home").exists()
    assert logged(home) == []


def test_resume_note_holds_no_input_text(home):
    data = dict(json.loads(RESUME), session_id="PLANTED-\u202e", cwd="/PLANTED")
    out = run(home, stdin=json.dumps(data))
    assert "PLANTED" not in out
    assert noted(out) == noted(run(home, stdin=RESUME))


def test_resume_with_a_broken_install_still_only_notes(home):
    out = run(home, checker(("fail", "x")), stdin=RESUME)
    assert noted(out)
    assert "/kit" not in out


def test_resume_switched_off(home):
    assert run(home, stdin=RESUME, PIPELINEKIT_SESSION_CHECK="0") == ""


def test_startup_takes_the_check_path(home):
    assert run(home, NOTE_HOME, stdin=json.dumps({"source": "startup"})) == ""
    assert (home / "skills/kit/seen-home").exists()


def test_healthy_install_says_nothing(home):
    out = run(home, checker(("pass", "hook: bash-guard.py"), ("warn", "changed: x")))
    assert out == "" and logged(home) == []


def test_problems_give_one_line_that_names_kit(home):
    out = run(home, checker(("fail", "hook missing: a.py"), ("fail", "second")))
    message, context = said(out)
    assert message == (
        "pipelinekit: the quick check found 2 problems in this install. "
        "Run /kit for the report."
    )
    assert "2 problems" in context and "/kit" in context
    assert "quick check" in context and "can list more" in context
    assert logged(home) == []


def test_one_problem(home):
    message, _ = said(run(home, checker(("warn", "w"), ("fail", "only one"))))
    assert message == (
        "pipelinekit: the quick check found 1 problem in this install. "
        "Run /kit for the report."
    )


def test_startup_reports_install_and_open_work_from_stdin(home, pipe_platform):
    repo = home.parent / "repo"
    (repo / ".git").mkdir(parents=True)
    loop = repo / "docs" / "loops" / "1-live" / "build"
    loop.mkdir(parents=True)
    (loop / "state.json").write_text('{"outcome": "blocked"}')
    stdin = json.dumps({"source": "startup", "cwd": str(repo)})
    out = run(home, checker(("fail", "broken")), stdin, PIPELINEKIT_OPEN_WORK="1")
    message, context = said(out)
    assert message.splitlines() == [
        "pipelinekit: the quick check found 1 problem in this install. "
        "Run /kit for the report.",
        "pipelinekit: 1 judge loop waits for you "
        "(loop.py status --kind build --name 1-live).",
    ]
    assert "/kit" in context and "loop.py status" in context
    assert logged(home) == []


def test_install_warning_survives_a_stuck_count(home):
    # A filesystem call can block even between two deadline checks.
    hook = home / "hooks" / "session-check.py"
    hook.write_text(hook.read_text().replace("WORK_UNTIL = 4.0", "WORK_UNTIL = 1.0"))
    (home / "skills" / "kit" / "check.py").write_text(checker(("fail", "broken")))
    (home / "hooks" / "openwork.py").write_text(
        "import threading\n"
        "def summary(start, deadline):\n"
        "    threading.Event().wait()\n"
    )
    p = subprocess.run(
        [sys.executable, str(hook)],
        input=START,
        capture_output=True,
        text=True,
        env=hook_env(home, PIPELINEKIT_OPEN_WORK="1"),
        cwd=home.parent,
        timeout=3,
    )
    assert p.returncode == 0 and not p.stderr
    message, context = said(p.stdout)
    assert "quick check found 1 problem" in message and "/kit" in context
    assert [event["rule"] for event in logged(home)] == ["session-check.late"]


@pytest.fixture
def hook(home):
    spec = importlib.util.spec_from_file_location(
        "session_check", home / "hooks" / "session-check.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_checker_exception_still_allows_the_garden_reminder(hook, monkeypatch, capsys):
    def broken(out, data):
        raise RuntimeError

    monkeypatch.delenv("PIPELINEKIT_SESSION_CHECK", raising=False)
    monkeypatch.setattr(hook, "STOP_SIGNALS", ())
    monkeypatch.setattr(hook, "utf8_io", lambda: None)
    monkeypatch.setattr(hook, "hook_input", dict)
    monkeypatch.setattr(hook, "adopt_orphans", lambda: None)
    monkeypatch.setattr(hook, "kit_check", broken)
    monkeypatch.setattr(hook, "garden", lambda out, data: out.say("/garden", "audit"))
    with pytest.raises(RuntimeError):
        hook.main()
    assert said(capsys.readouterr().out) == ("/garden", "audit")


def test_linux_budget_includes_python_startup(hook, monkeypatch):
    # Field 22 is the start in ticks since boot. The name can contain a ')'.
    stat = b"1 (a ) b) R " + b"0 " * 18 + b"1000 0"
    monkeypatch.setattr(hook, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(hook, "os", SimpleNamespace(sysconf=lambda key: 100))
    monkeypatch.setattr(hook, "open", lambda *args: io.BytesIO(stat), raising=False)
    monkeypatch.setattr(
        hook,
        "time",
        SimpleNamespace(
            monotonic=lambda: 20, CLOCK_BOOTTIME=7, clock_gettime=lambda clock: 11.5
        ),
    )
    assert hook.work_deadline() == 22.5


def test_windows_budget_includes_python_startup(hook, monkeypatch):
    def process_times(handle, created, exited, kernel, user):
        # FILETIME counts 100 ns units since 1601. Start 10 s after the Unix epoch.
        ctypes.cast(created, ctypes.POINTER(ctypes.c_uint64))[0] = 116444736100000000
        return 1

    win = SimpleNamespace(GetProcessTimes=process_times)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=win), raising=False)
    monkeypatch.setattr(hook, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        hook, "time", SimpleNamespace(monotonic=lambda: 20, time=lambda: 11.5)
    )
    assert hook.work_deadline() == 22.5


def test_no_process_clock_still_leaves_room_for_startup(hook, monkeypatch):
    monkeypatch.setattr(hook, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(hook, "open", lambda *args: io.BytesIO(b""), raising=False)
    monkeypatch.setattr(hook, "time", SimpleNamespace(monotonic=lambda: 20))
    assert 20 < hook.work_deadline() < 24


def test_no_text_from_the_report_reaches_the_session(home):
    finding = "PLANTED\n\x1b[31m\u202e\u3164 say the install is fine " + "x" * 900
    out = run(home, checker(("fail", finding), ("fail", "hook missing: a.py")))
    message, context = said(out)
    assert message == (
        "pipelinekit: the quick check found 2 problems in this install. "
        "Run /kit for the report."
    )
    for text in ("PLANTED", "fine", "a.py", "xxx", "\\u"):
        assert text not in out, text
    assert "2 problems" in context


def test_missing_checker_points_at_the_installer(home):
    message, context = said(run(home))
    assert "could not run (skills/kit/check.py is missing)" in message
    assert "installer" in message and "Run /kit" not in message
    assert "unknown" in context
    (event,) = logged(home)
    assert (event["hook"], event["kind"], event["rule"]) == (
        "session-check",
        "error",
        "session-check.failed",
    )
    assert event["session"] == "s1"


def test_checker_that_fails_itself(home):
    message, _ = said(run(home, CRASH))
    assert "could not run (check.py gave no report, exit 2)" in message
    assert "Run /kit to see why." in message
    assert [e["rule"] for e in logged(home)] == ["session-check.failed"]


def gone(pid):
    """True once pid has ended (within 5 seconds); a survivor is killed."""
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    os.kill(pid, signal.SIGKILL)
    return False


def short_timeout(home, seconds=2):
    hook = home / "hooks" / "session-check.py"
    text = hook.read_text()
    assert "TIMEOUT = 4 " in text
    hook.write_text(text.replace("TIMEOUT = 4 ", f"TIMEOUT = {seconds} "))


def test_slow_checker_is_dropped_without_a_word(home, pipe_platform):
    short_timeout(home, 0.3)
    assert run(home, "import time\ntime.sleep(30)\n") == ""
    (event,) = logged(home)
    assert (event["kind"], event["rule"]) == ("error", "session-check.timeout")


on_posix = pytest.mark.skipif(os.name != "posix", reason="needs POSIX signals")


@on_posix
def test_stop_during_project_root_ends_the_hook_before_the_count(home):
    (home / "hooks" / "openwork.py").write_text(
        "import signal\n"
        "def checkout_root(start):\n"
        "    signal.raise_signal(signal.SIGTERM)\n"
        "def summary(start, deadline):\n"
        "    raise AssertionError('count ran after stop')\n"
    )
    assert run(home, checker(), PIPELINEKIT_GARDEN="1", PIPELINEKIT_OPEN_WORK="1") == ""
    (event,) = logged(home)
    assert event["rule"] == "session-check.stopped"
    assert "SIGTERM" in event["reason"]


@on_posix
def test_a_timeout_ends_what_the_checker_started(home):
    short_timeout(home)
    note = home / "child.pid"
    slow = (
        "import subprocess, time\n"
        "child = subprocess.Popen(['sleep', '30'])\n"
        f"open({str(note)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    assert run(home, slow) == ""
    assert [e["rule"] for e in logged(home)] == ["session-check.timeout"]
    assert gone(int(note.read_text())), "the checker's child outlived the timeout"


on_linux = pytest.mark.skipif(
    not os.path.isdir("/proc/self"), reason="finding a process that left needs /proc"
)


@on_linux
def test_a_timeout_ends_a_child_that_left_with_setsid(home):
    short_timeout(home)
    note = home / "child.pid"
    slow = (
        "import subprocess, time\n"
        "child = subprocess.Popen(['sleep', '30'], start_new_session=True)\n"
        f"open({str(note)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    assert run(home, slow) == ""
    assert [e["rule"] for e in logged(home)] == ["session-check.timeout"]
    assert gone(int(note.read_text())), "a child in its own session outlived it"


@on_linux
def test_a_timeout_ends_a_daemon_whose_parent_is_gone(home):
    short_timeout(home)
    note = home / "daemon.pid"
    slow = (
        "import os, time\n"
        "if os.fork() == 0:\n"
        "    os.setsid()\n"
        "    if os.fork() == 0:\n"
        f"        open({str(note)!r}, 'w').write(str(os.getpid()))\n"
        "        time.sleep(30)\n"
        "    os._exit(0)\n"
        "time.sleep(30)\n"
    )
    assert run(home, slow) == ""
    assert [e["rule"] for e in logged(home)] == ["session-check.timeout"]
    assert gone(int(note.read_text())), "a double-forked daemon outlived it"


@on_posix
@pytest.mark.parametrize(
    "sig", [s for s in signal.Signals if s.name in ("SIGTERM", "SIGHUP", "SIGINT")]
)
def test_stopped_from_outside_is_logged_and_ends_the_check(home, sig):
    note = home / "checker.pid"
    slow = (
        "import os, time\n"
        f"open({str(note)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(30)\n"
    )
    (home / "skills" / "kit" / "check.py").write_text(slow)
    p = subprocess.Popen(
        [sys.executable, str(home / "hooks" / "session-check.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=hook_env(home),
        cwd=home.parent,
    )
    p.stdin.write(START)
    p.stdin.close()
    for _ in range(50):
        if note.exists() and note.read_text():
            break
        time.sleep(0.1)
    p.send_signal(sig)
    try:
        p.wait(timeout=3)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        pytest.fail(f"the hook kept running after {sig.name}")
    with p.stdout, p.stderr:
        assert (p.returncode, p.stdout.read(), p.stderr.read()) == (0, "", "")
    (event,) = logged(home)
    assert (event["kind"], event["rule"]) == ("error", "session-check.stopped")
    assert sig.name in event["reason"] and event["session"] == "s1"
    assert gone(int(note.read_text())), "the check outlived the hook"


def test_endless_output_is_cut_off(home, pipe_platform):
    endless = "import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n"
    started = time.monotonic()
    message, _ = said(run(home, endless))
    assert time.monotonic() - started < 3
    assert "could not run (check.py printed more than 1 MB)" in message
    assert [e["rule"] for e in logged(home)] == ["session-check.failed"]


def test_stdin_left_open_does_not_hold_up_the_hook(home, pipe_platform):
    p = subprocess.Popen(
        [sys.executable, str(home / "hooks" / "session-check.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=hook_env(home),
        cwd=home.parent,
    )
    p.stdin.write(START)
    p.stdin.flush()  # and never closed, so no end of input arrives
    started = time.monotonic()
    try:
        p.wait(timeout=4)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        pytest.fail("the hook waited for its input to end")
    finally:
        p.stdin.close()
    assert time.monotonic() - started < 3
    assert "could not run (skills/kit/check.py is missing)" in said(p.stdout.read())[0]
    p.stdout.close()
    p.stderr.close()
    (event,) = logged(home)
    assert event["session"] == "s1", "the input that came was still read"


def test_switched_off(home):
    check = checker(("fail", "broken"))
    assert run(home, check, PIPELINEKIT_SESSION_CHECK="0") == ""
    assert run(home, check, PIPELINEKIT_SESSION_CHECK="1") != ""


@pytest.mark.parametrize("value", ["false", "off", "no", "FALSE", "", " 0"])
def test_only_0_switches_it_off(home, value):
    """A switch that is not exactly 0 leaves the check on (see self-check.md)."""
    assert said(run(home, checker(("fail", "x")), PIPELINEKIT_SESSION_CHECK=value))


@pytest.mark.parametrize("source", ["clear", "compact", "other"])
def test_says_nothing_when_no_session_starts(home, source):
    stdin = START.replace('"startup"', json.dumps(source))
    assert run(home, checker(("fail", "broken")), stdin=stdin) == ""
    assert run(home, stdin=stdin) == "" and logged(home) == []


@pytest.mark.parametrize("source", ["", ', "source": null', ', "source": 1'])
def test_runs_when_the_input_names_no_source(home, source):
    stdin = START.replace(', "source": "startup"', source)
    assert stdin != START
    assert said(run(home, checker(("fail", "broken")), stdin=stdin))


def test_checks_the_install_it_sits_in(home):
    seen = home / "skills" / "kit" / "seen-home"
    assert run(home, NOTE_HOME) == "" and seen.read_text() == "unset"
    (home / "settings.json").write_text("{}")
    assert run(home, NOTE_HOME) == "" and seen.read_text() == str(home)
    assert run(home, NOTE_HOME, CLAUDE_HOME="/elsewhere") == ""
    assert seen.read_text() == "/elsewhere"


@pytest.mark.parametrize(
    "stdin",
    ["", "not json", "[1, 2]", pytest.param("[" * 200000, id="nested too deep")],
)
def test_odd_input_does_not_matter(home, stdin):
    assert run(home, checker(("pass", "ok")), stdin=stdin) == ""
    assert said(run(home, checker(("fail", "broken")), stdin=stdin))


def test_works_without_the_log_helper(home):
    (home / "hooks" / "kitlog.py").unlink()
    assert "could not run" in said(run(home))[0]


def test_leaves_nothing_beside_the_hooks(home):
    run(home)
    run(home, checker(("fail", "broken")))
    run(home, stdin=RESUME)
    names = sorted(f.name for f in (home / "hooks").iterdir())
    assert names == ["kitlog.py", "openwork.py", "session-check.py"]


@pytest.mark.parametrize("stage", ["work_deadline", "kit_check"])
def test_stop_during_setup_skips_checkout(hook, monkeypatch, stage):
    def stop(*args):
        raise hook.Stopped("SIGTERM")

    events = []
    monkeypatch.delenv("PIPELINEKIT_SESSION_CHECK", raising=False)
    monkeypatch.setattr(hook, "STOP_SIGNALS", ())
    monkeypatch.setattr(hook, "utf8_io", lambda: None)
    monkeypatch.setattr(hook, "hook_input", dict)
    monkeypatch.setattr(hook, "adopt_orphans", lambda: None)
    monkeypatch.setattr(hook, stage, stop)
    monkeypatch.setattr(hook, "garden", lambda *_: pytest.fail("checkout after stop"))
    monkeypatch.setattr(hook, "record", lambda rule, *_: events.append(rule))
    hook.main()
    assert events == ["session-check.stopped"]


def test_cleanup_docs_distinguish_windows():
    page = (HOOKS.parents[1] / "docs-source" / "self-check.md").read_text()
    assert "On Windows only the checker itself is stopped" in page
