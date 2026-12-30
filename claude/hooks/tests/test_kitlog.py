"""kitlog.py: what an event holds, who can read it, and that logging never fails."""

import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
KITLOG = HOOKS / "kitlog.py"

_spec = importlib.util.spec_from_file_location("kitlog", KITLOG)
kitlog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kitlog)


@pytest.fixture
def state(tmp_path, monkeypatch):
    d = tmp_path / "state"
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(d))
    monkeypatch.delenv("PIPELINEKIT_LOG", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    return d


def events(state):
    return [json.loads(ln) for ln in (state / "events.jsonl").read_text().splitlines()]


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_event_fields(state):
    data = {"session_id": "abc-123", "tool_use_id": "toolu_9", "cwd": "/work/repo"}
    assert kitlog.log("bash-guard", "block", "git.no-verify", "why", data, "git/git")
    (e,) = events(state)
    assert e["v"] == kitlog.VERSION
    assert (e["hook"], e["kind"], e["rule"]) == ("bash-guard", "block", "git.no-verify")
    assert (e["reason"], e["prog"]) == ("why", "git/git")
    assert e["session"] == "abc-123" and e["tool_use_id"] == "toolu_9"
    assert e["cwd"] == "/work/repo"
    assert kitlog.RULE.match(e["rule"])
    assert len(e["ts"]) == 20 and e["ts"].endswith("Z")
    assert "claude" not in e


def test_empty_fields_are_left_out(state):
    assert kitlog.log("pre-push", "block", "pre-push.protected-branch")
    (e,) = events(state)
    assert set(e) == {"ts", "v", "hook", "kind", "rule", "reason", "cwd"}


def test_claude_session_is_marked(state, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    kitlog.log("commit-msg", "block", "commit-msg.format", "x")
    assert events(state)[0]["claude"] is True


def test_only_the_owner_can_read_the_log(state):
    kitlog.log("bash-guard", "ask", "sql.destructive", "x")
    assert mode(state) == 0o700
    assert mode(state / "events.jsonl") == 0o600


def test_a_log_made_before_is_made_private(state):
    state.mkdir(mode=0o755)
    state.chmod(0o755)
    log = state / "events.jsonl"
    log.write_text("")
    log.chmod(0o644)
    old = state / "events.jsonl.1"
    old.write_text("")
    assert kitlog.log("bash-guard", "ask", "sql.destructive", "x")
    assert mode(state) == 0o700 and mode(log) == 0o600


def test_a_directory_that_holds_other_files_is_private(state):
    state.mkdir()
    state.chmod(0o755)
    (state / "notes.txt").write_text("mine")
    assert kitlog.log("bash-guard", "ask", "sql.destructive", "x")
    assert mode(state) == 0o700 and mode(state / "events.jsonl") == 0o600


def test_a_shared_directory_keeps_its_mode(state):
    state.mkdir()
    state.chmod(0o1777)
    assert kitlog.log("bash-guard", "ask", "sql.destructive", "x")
    assert mode(state) == 0o1777 and mode(state / "events.jsonl") == 0o600


def test_reason_is_one_clean_line_without_credentials(state):
    reason = "push to\n\x1b[31m https://user:s3cret@example.com/o/r.git " + "x" * 900
    kitlog.log("bash-guard", "block", "git.push-remote", reason)
    text = (state / "events.jsonl").read_text()
    assert text.count("\n") == 1
    assert "s3cret" not in text and "user:" not in text
    (e,) = events(state)
    assert "https://example.com/o/r.git" in e["reason"]
    assert len(e["reason"]) == 300
    assert not any(ord(ch) < 32 for ch in e["reason"])


@pytest.mark.parametrize("ch", ["x", "\u00e9", "\U0001f600"])
def test_a_line_never_exceeds_the_limit(state, ch):
    data = {"session_id": ch * 500, "tool_use_id": ch * 500, "cwd": "/" + ch * 5000}
    assert kitlog.log(
        "bash-guard", "block", "git.never-stage", ch * 5000, data, ch * 99
    )
    raw = (state / "events.jsonl").read_bytes()
    assert raw.endswith(b"\n") and len(raw) <= kitlog.MAX_LINE
    (e,) = events(state)
    assert e["rule"] == "git.never-stage" and e["reason"].startswith(ch)


def test_rotation_keeps_one_older_file(state, monkeypatch):
    monkeypatch.setattr(kitlog, "MAX_BYTES", 400)
    for i in range(30):
        assert kitlog.log("bash-guard", "block", "git.no-verify", f"event {i}")
    old, cur = state / "events.jsonl.1", state / "events.jsonl"
    assert old.exists() and cur.stat().st_size < 400 + kitlog.MAX_LINE
    assert sorted(p.name for p in state.iterdir()) == ["events.jsonl", "events.jsonl.1"]
    assert mode(old) == 0o600 and mode(cur) == 0o600
    last = json.loads(cur.read_text().splitlines()[-1])
    assert last["reason"] == "event 29"


@pytest.mark.parametrize("how", ["directory in the way", "read-only directory"])
def test_a_log_that_cannot_be_moved_still_records_up_to_a_limit(
    state, monkeypatch, how
):
    if how == "read-only directory" and os.geteuid() == 0:
        pytest.skip("root writes into a read-only directory")
    monkeypatch.setattr(kitlog, "MAX_BYTES", 400)
    monkeypatch.setattr(kitlog, "MAX_UNROTATED", 1600)
    # The size of a line must not depend on where the checkout is.
    data = {"cwd": "/work"}
    assert kitlog.log("bash-guard", "block", "git.no-verify", "first", data)
    if how == "directory in the way":
        (state / "events.jsonl.1").mkdir()
    else:
        state.chmod(0o500)
    cur = state / "events.jsonl"
    try:
        written = [
            kitlog.log("bash-guard", "block", "git.no-verify", f"event {i}", data)
            for i in range(40)
        ]
    finally:
        state.chmod(0o700)
    assert written[:8] == [True] * 8  # well past 400 bytes
    assert written[-1] is False  # but not past the limit
    assert 1600 <= cur.stat().st_size < 1600 + kitlog.MAX_LINE
    assert not (state / "events.jsonl.1").is_file()


def test_switched_off(state, monkeypatch):
    monkeypatch.setenv("PIPELINEKIT_LOG", "0")
    assert kitlog.log("bash-guard", "block", "git.no-verify", "x") is False
    assert not state.exists()


def test_a_log_that_cannot_be_written_is_ignored(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", str(blocker / "state"))
    assert kitlog.log("bash-guard", "block", "git.no-verify", "x") is False


def test_a_symlinked_log_is_not_followed(state, tmp_path):
    state.mkdir()
    target = tmp_path / "elsewhere"
    target.write_text("")
    (state / "events.jsonl").symlink_to(target)
    assert kitlog.log("bash-guard", "block", "git.no-verify", "x") is False
    assert target.read_text() == ""


@pytest.mark.parametrize(
    "hook,kind,rule",
    [
        ("bash-guard", "nope", "git.no-verify"),
        ("bash guard", "block", "git.no-verify"),
        ("bash-guard", "block", "Git.NoVerify"),
        ("bash-guard", "block", "no-dot"),
        ("bash-guard", "block", "git.no verify"),
        ("", "block", "git.no-verify"),
    ],
)
def test_names_outside_the_format_are_refused(state, hook, kind, rule):
    assert kitlog.log(hook, kind, rule, "x") is False
    assert not state.exists()


def test_odd_arguments_do_not_raise(state):
    assert kitlog.log("bash-guard", "block", "git.no-verify", None, "not a dict", 5)
    assert kitlog.log("bash-guard", "block", "git.no-verify", b"\xff", {"cwd": 7})
    assert kitlog.log(None, None, None) is False
    assert len(events(state)) == 2


def test_default_location_follows_xdg(tmp_path, monkeypatch):
    monkeypatch.delenv("PIPELINEKIT_STATE_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert kitlog.log_path() == str(tmp_path / "xdg" / "pipelinekit" / "events.jsonl")
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    want = tmp_path / "home" / ".local" / "state" / "pipelinekit" / "events.jsonl"
    assert kitlog.log_path() == str(want)


@pytest.mark.parametrize(
    "explicit,xdg,want",
    [
        ("~/kit-state", "", "home/kit-state"),
        ("kit-state", "", "home/.local/state/pipelinekit"),
        ("./kit-state", "~/xdg", "home/xdg/pipelinekit"),
        ("", "xdg", "home/.local/state/pipelinekit"),
        ("", "~", "home/pipelinekit"),
    ],
)
def test_a_tilde_is_expanded_and_a_relative_path_is_not_used(
    tmp_path, monkeypatch, explicit, xdg, want
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIPELINEKIT_STATE_DIR", explicit)
    monkeypatch.setenv("XDG_STATE_HOME", xdg)
    monkeypatch.chdir(tmp_path)
    assert kitlog.state_dir() == str(tmp_path / want)


def cli(state, *args):
    env = {"PATH": "/usr/bin:/bin", "PIPELINEKIT_STATE_DIR": str(state)}
    return subprocess.run(
        [sys.executable, str(KITLOG), *args], capture_output=True, text=True, env=env
    )


def test_cli_writes_one_event(state):
    p = cli(state, "pre-push", "block", "pre-push.protected-branch", "push", "refused")
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "")
    (e,) = events(state)
    assert (e["hook"], e["kind"], e["rule"]) == (
        "pre-push",
        "block",
        "pre-push.protected-branch",
    )
    assert e["reason"] == "push refused"


@pytest.mark.parametrize(
    "args", [(), ("pre-push",), ("pre-push", "block"), ("a b", "nope", "x", "y")]
)
def test_cli_exits_zero_whatever_it_is_given(state, args):
    p = cli(state, *args)
    assert p.returncode == 0 and p.stderr == ""
    assert not state.exists()


def test_cli_exits_zero_when_the_log_cannot_be_written(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    p = cli(blocker / "state", "pre-push", "block", "pre-push.protected-branch")
    assert p.returncode == 0 and p.stderr == ""


@pytest.mark.parametrize(
    "url,kept",
    [
        ("https://h.example/o/r.git?access_token=SECRET", "https://h.example/o/r.git"),
        (
            "https://h.example/o/r.git?private_token=SECRET&x=1",
            "https://h.example/o/r.git",
        ),
        ("https://h.example/o/r.git#token=SECRET", "https://h.example/o/r.git"),
        ("u5:SECRET@h.example:o/r.git", "h.example:o/r.git"),
        ("//u11:SECRET@h.example/o/r.git", "//h.example/o/r.git"),
        ("https://u3:SEC@RET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("https:/u12:SECRET@h.example/.env", "https:/h.example/.env"),
        ("https://SECRET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("git@h.example:o/r.git", "git@h.example:o/r.git"),
        ("ssh://h.example:22/o/r.git", "ssh://h.example:22/o/r.git"),
        ("https://u1:SEC RET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("https://u1:SEC'RET@h.example/o/r.git", "https://h.example/o/r.git"),
        ('https://u1:SEC"RET@h.example/o/r.git', "https://h.example/o/r.git"),
        ("https://SEC RET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("ssh://u1:SEC\tRET@h.example:22/o/r.git", "ssh://h.example:22/o/r.git"),
        ("u5:SEC RET@h.example:o/r.git", "h.example:o/r.git"),
        ("https://h.example/o/r.git?SECRET", "https://h.example/o/r.git"),
        ("https://h.example/o/r.git#SECRET", "https://h.example/o/r.git"),
        ("https://h.example/o/r.git?SECRET#x", "https://h.example/o/r.git"),
        ("https://h.example?SECRET", "https://h.example"),
        ("https://h.example/o/r.git;tok=SECRET", "https://h.example/o/r.git"),
        ("https://h.example/o;tok=SECRET/r.git", "https://h.example/o"),
        ("https://h.example/o/r.git%3Ftoken=SECRET", "https://h.example/o/r.git"),
        ("https://h.example/o/r.git%3ftoken=SECRET", "https://h.example/o/r.git"),
        ("https://h.example/o/r.git%23SECRET", "https://h.example/o/r.git"),
        ("https://h.example/o/r.git%3Btok=SECRET", "https://h.example/o/r.git"),
        ("https://u1:p@s/SECRET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("https://u1:SEC/RET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("https://u1:S/E/C@R/ET@h.example/o/r.git", "https://h.example/o/r.git"),
        ("ssh://u1:SEC/RET@h.example:22/o/r.git", "ssh://h.example:22/o/r.git"),
        ("ssh://h.example:22/o;x/r.git", "ssh://h.example:22/o"),
    ],
)
def test_no_form_of_a_remote_keeps_its_credentials(state, url, kept):
    reason = f"push to remote '{url}' is not allowed; only origin"
    kitlog.log("bash-guard", "block", "git.push-remote", reason)
    (e,) = events(state)
    assert e["reason"] == f"push to remote '{kept}' is not allowed; only origin"
    assert "SEC" not in (state / "events.jsonl").read_text()


def test_reason_has_no_character_that_changes_how_a_line_reads(state):
    odd = "\x9b\u202e\u2066\u200b\xad\u2028\u2029\ufeff\U000e0041\ud800"
    kitlog.log("bash-guard", "block", "git.push-remote", f"a{odd}b")
    (e,) = events(state)
    assert e["reason"] == "a b"


def test_a_named_pipe_at_the_log_path_is_left_alone(state):
    state.mkdir()
    pipe = state / "events.jsonl"
    os.mkfifo(pipe)
    env = {"PATH": "/usr/bin:/bin", "PIPELINEKIT_STATE_DIR": str(state)}
    args = [sys.executable, str(KITLOG), "pre-push", "block", "pre-push.x", "y"]
    p = subprocess.run(args, capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0 and p.stderr == ""
    reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
    try:
        subprocess.run(args, env=env, timeout=30)
        assert os.read(reader, 100) == b""
    finally:
        os.close(reader)


def test_a_semicolon_in_the_reason_text_is_kept(state):
    kitlog.log("bash-guard", "block", "git.push-remote", "no; not a/b; c;d")
    (e,) = events(state)
    assert e["reason"] == "no; not a/b; c;d"


@pytest.mark.parametrize("value", [{"a": 1}, ["x"], 7, True, b"bytes"])
def test_a_session_or_cwd_that_is_no_string_is_stored_empty(state, value):
    data = {"session_id": value, "tool_use_id": value, "cwd": value}
    assert kitlog.log("bash-guard", "block", "git.no-verify", "x", data)
    (e,) = events(state)
    assert not {"session", "tool_use_id", "cwd"} & set(e), e


def test_letters_that_draw_as_nothing_are_not_logged(state):
    blank = "\u3164\u115f\u1160\uffa0\u2800\u180e"
    blank += "\u034f\u17b4\u17b5\u180b\u180f\ufe00\ufe0f\ufff9\U0001d173\U000e0100"
    data = {"session_id": f"s{blank}1", "tool_use_id": f"t{blank}", "cwd": f"/{blank}w"}
    reason, prog = f"a{blank}b", f"g{blank}"
    kitlog.log("bash-guard", "block", "git.push-remote", reason, data, prog)
    (e,) = events(state)
    assert (e["reason"], e["session"], e["tool_use_id"]) == ("a b", "s 1", "t")
    assert (e["cwd"], e["prog"]) == ("/ w", "g")


def test_literal_state_paths_are_listed():
    # Also catch new writers outside the paths exercised below.
    pattern = re.compile(r"""join\((?:kitlog\.)?state_dir\(\),\s*['"]([^'"]+)['"]""")
    for root in (HOOKS.parent, HOOKS.parents[1] / "scripts"):
        for path in root.rglob("*.py"):
            if "tests" not in path.parts:
                for name in pattern.findall(path.read_text(encoding="utf-8")):
                    assert name in kitlog.OWN_FILES, (path, name)


def test_state_writers_use_private_known_files(state):
    state.mkdir()
    state.chmod(0o755)
    tmp = state / "update.json.tmp"
    tmp.touch()
    tmp.chmod(0o644)
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import runpy; "
            "runpy.run_path('session-check.py')['reminded_recently']('.', 100); "
            "runpy.run_path('../skills/kit/check.py')['store_answer']('.', 'feat', "
            "dict(checked_at=100, state='gone', commit=''))",
        ],
        cwd=HOOKS,
        check=True,
    )
    assert kitlog.log("bash-guard", "ask", "sql.destructive")
    assert {"update.json", "garden-reminders.json"} <= {p.name for p in state.iterdir()}
    assert {p.name for p in state.iterdir()} <= kitlog.OWN_FILES
    assert mode(state) == 0o700
    for p in state.iterdir():
        assert mode(p) == 0o600, p


def test_rotation_closes_an_existing_public_log(state, monkeypatch):
    state.mkdir()
    log = state / "events.jsonl"
    log.write_text("old")
    log.chmod(0o644)
    monkeypatch.setattr(kitlog, "MAX_BYTES", 3)
    assert kitlog.log("bash-guard", "ask", "sql.destructive")
    assert mode(state / "events.jsonl.1") == mode(log) == 0o600


def test_remote_secrets_in_log_and_manifest(state):
    spec = importlib.util.spec_from_file_location(
        "check_base", HOOKS.parent / "skills/kit/check_base.py"
    )
    manifest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manifest)
    cases = [
        ("git@example.com:r.git;tok=X", "git@example.com:r.git"),
        ("u:pa/S@host:path", "host:path"),
        ("https://u:pa/ss word@host/r.git", "https://host/r.git"),
        ("https://u:" + "a" * 4100 + "@h/r", "https://h/r"),
        ("https://h/r.git&token=X", "https://h/r.git"),
        ("https://h/r.git%253Ftoken=X", "https://h/r.git"),
    ]
    cases.extend(
        [
            ("https://u:SECRET%40host/r", "https://host/r"),
            ("https://u:SECRET/@host/r", "https://host/r"),
            ("https://u:SEC%40RET@host/r", "https://host/r"),
            ("https://u:SEC%40R ET@host/r", "https://host/r"),
            ("https://u:SEC x RET@host/r", "https://host/r"),
            ("https://u:SEC/RE/@T@host/r", "https://host/r"),
            ("u:12/3 SECRET@host", "host"),
            ("https://h/r'k;SECRET", "https://h/r'k"),
            ('https://h/r"k;SECRET', 'https://h/r"k'),
            ("r.git;tok=SECRET", "r.git"),
            ("r.git;tok=SEC'RET", "r.git"),
            ("https://h/r%25253Ftok=SECRET", "https://h/r"),
            ("https://h/r%252526tok=SECRET", "https://h/r"),
            ("https://host/@scope/pkg", "https://host/@scope/pkg"),
            ("https://u:SECRET@host/@scope/pkg", "https://host/@scope/pkg"),
            ("https://host:443/@scope/pkg", "https://host:443/@scope/pkg"),
            ("https://u:12/3 SECRET%40host/r", "https://host/r"),
        ]
    )
    for user in ("", "user:"):
        for sep in ("", "/"):
            secret = user + "a" * 250 + sep + "b" * 250
            cases.append((f"https://{secret}@host/o/r.git", "https://host/o/r.git"))
    for url, kept in cases:
        assert manifest.without_credentials(url) == kept
        assert (
            kitlog.event("bash-guard", "block", "git.push-remote", url)["reason"]
            == kept
        )
    plain = "push to https://h:8443/x failed; ask bob@example.com"
    assert kitlog.without_credentials(plain) == plain
    plain = "https://host/path user@example.com"
    assert kitlog.without_credentials(plain) == plain
    plain = "note: contact user@example.com"
    assert kitlog.without_credentials(plain) == plain


def test_hostile_reason_finishes_promptly():
    import time

    start = time.monotonic()
    for reason in ("a" * 4000, "a:" * 2000, "//" * 2000, "a/" * 2000):
        assert kitlog.without_credentials(reason) == reason
    assert time.monotonic() - start < 2


@pytest.mark.parametrize("permissions", [0o644, 0o444, 0o222, 0o700, 0o666])
def test_private_modes_on_both_logs(state, permissions):
    state.mkdir()
    logs = [state / "events.jsonl", state / "events.jsonl.1"]
    for log in logs:
        log.touch()
        log.chmod(permissions)
    assert kitlog.log("bash-guard", "ask", "sql.destructive")
    assert all(mode(log) == 0o600 for log in logs)


@pytest.mark.parametrize("kind", ["regular", "symlink", "hardlink", "foreign"])
def test_rotated_log_in_mixed_directory(state, monkeypatch, kind):
    state.mkdir()
    state.chmod(0o755)
    other = state / "notes"
    other.write_text("unchanged")
    other.chmod(0o644)
    old = state / "events.jsonl.1"
    if kind == "symlink":
        old.symlink_to(other)
    elif kind == "hardlink":
        os.link(other, old)
    else:
        old.write_text("old")
        old.chmod(0o644)
    if kind == "foreign":
        original = os.fstat

        def stat_fd(fd):
            st = original(fd)
            if st.st_ino == old.stat().st_ino:
                return os.stat_result((*st[:4], st.st_uid + 1, *st[5:]))
            return st

        monkeypatch.setattr(os, "fstat", stat_fd)
    assert kitlog.log("bash-guard", "ask", "sql.destructive")
    assert mode(old) == (0o600 if kind == "regular" else 0o644)
    if kind != "regular":
        monkeypatch.setattr(kitlog, "MAX_BYTES", 1)
        assert kitlog.log("bash-guard", "ask", "sql.destructive")
        assert mode(old) == 0o644
    assert mode(state) == 0o700 and mode(other) == 0o644


@pytest.mark.parametrize(
    "url",
    [
        "https://u:SECRET@h.example/o/r",
        "https:/u:SECRET@h.example/r",
        "//u:SECRET@h.example/r",
        "u:SECRET@h.example:r",
        "https://SECRET@h.example/r",
        "https://u:pa SECRET/x@h.example/r",
        "https://u:pa; SECRET@h.example/r",
        "https://u:pa SECRET;@h.example/r",
        "https://u:pa/ SECRET@h.example/r",
        "https://h.example/r;tok='SECRET'",
        'https://h.example/r;tok="SECRET"',
        "https://h.example/r?tok='SECRET'",
        "https://u:SECRET@h.example/r#SECRET",
    ],
)
def test_embedded_credentials(url):
    for before in "'\"([{<=,;/\x60":
        for after in "'\")]}>=,;/\x60":
            reason = f"origin={before}{url}{after}"
            assert "SECRET" not in kitlog.without_credentials(reason), reason


def test_redaction_leaves_quoted_prose():
    text = "'https://host/path?tok=SECRET' failed, ask 'support'"
    assert (
        kitlog.without_credentials(text) == "'https://host/path' failed, ask 'support'"
    )


def test_quoted_url_through_hooks(state):
    url = "https://u:SECRET@h.example"
    cli(state, "bash-guard", "block", "git.push-remote", f"origin='{url}/o/r'")
    cmd = f"""git add "url='{url}/.env" """
    p = subprocess.run(
        [str(HOOKS / "bash-guard.py")],
        input=json.dumps({"tool_input": {"command": cmd}}),
        text=True,
        capture_output=True,
        env=dict(os.environ, CLAUDE_HOME=str(HOOKS.parent)),
    )
    assert p.returncode == 2
    assert len(events(state)) == 2
    assert "SECRET" not in (state / "events.jsonl").read_text()
