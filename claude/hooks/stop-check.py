#!/usr/bin/env python3
"""Compare the turn with UserPromptSubmit, including pre-existing dirty files."""

from __future__ import annotations

import json
import os
import re
import stat
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

TIMEOUT = 30


def command():
    try:
        mode = os.lstat("CLAUDE.md").st_mode
    except FileNotFoundError:
        return ""
    if not stat.S_ISREG(mode):
        raise ValueError("CLAUDE.md is not a regular file")
    fence = ""
    with open("CLAUDE.md", "rb") as f:
        for raw in f:
            line = raw.rstrip(b"\r\n")
            if fence:
                if re.fullmatch(fence, line.strip()):
                    fence = b""
            elif m := re.match(rb" {0,3}(`{3,}|~{3,})", line):
                fence = m[1] + b"+"
            elif line.startswith(b"Quick check: "):
                return line[13:].strip().decode()
    return ""


def snapshot():
    """Git supplies indexed blob ids. Hash unstaged and untracked bytes too."""
    import hashlib
    import subprocess

    try:
        p = subprocess.run(
            ["git", "ls-files", "-z", "-v", "-s", "-m", "-o", "--exclude-standard"],
            capture_output=True,
            timeout=8,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("git ls-files timed out") from exc
    if p.returncode or p.stderr or (p.stdout and not p.stdout.endswith(b"\0")):
        raise ValueError("git ls-files could not list project files")
    files = {}
    algorithm = (
        "sha256" if re.search(rb"(?:^|\0)H [0-7]+ [a-f0-9]{64} ", p.stdout) else "sha1"
    )
    for entry in p.stdout.split(b"\0"):
        if not entry:
            continue
        if entry.startswith(b"? "):
            path = entry[2:]
        else:
            info, path = entry.split(b"\t", 1)
            tag, mode, oid, stage = info.split()
            if stage != b"0":
                raise ValueError("cannot compare unmerged files")
            if tag == b"H" or mode == b"160000":
                files[path] = mode + oid
                continue
            if tag != b"C":
                raise ValueError("cannot compare a skipped index entry")
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            if entry.startswith(b"? "):
                raise
            files.pop(path, None)
            continue
        # Use Git's blob encoding so staging identical bytes keeps the same key.
        h = hashlib.new(algorithm)
        h.update(f"blob {st.st_size}\0".encode())
        if stat.S_ISLNK(st.st_mode):
            mode = b"120000"
            h.update(os.readlink(path))
        elif stat.S_ISREG(st.st_mode):
            if re.search(
                rb"(^|/)(\.env($|\.)|id_(rsa|ed25519|ecdsa|dsa)|"
                rb"credentials|.*\.(key|pem|p12|pfx)$)",
                path,
                re.I,
            ):
                raise ValueError("cannot compare a protected file")
            mode = b"100755" if st.st_mode & stat.S_IXUSR else b"100644"
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
        else:
            raise ValueError("cannot compare a special file")
        files[path] = mode + h.hexdigest().encode()
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path + b"\0" + files[path] + b"\0")
    return digest.hexdigest()


def run_check(cmd):
    import contextlib
    import shlex
    import signal
    import subprocess
    import tempfile

    import kitlog

    with tempfile.TemporaryFile() as output:
        try:
            p = subprocess.Popen(
                shlex.split(cmd),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=dict(os.environ, PIPELINEKIT_STOP_CHECK="0"),
            )
        except (OSError, ValueError):
            print(
                json.dumps(
                    {"systemMessage": "Quick check cannot start. Run it manually."}
                )
            )
            return None
        try:
            if p.wait(timeout=TIMEOUT) == 0:
                return ""
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            print(
                json.dumps({"systemMessage": "Quick check timed out. Run it manually."})
            )
            return None
        output.seek(max(0, output.tell() - 4096))
        tail = output.read(4096).decode(errors="replace").strip()[-1000:]
        return f"Quick check failed (exit {p.returncode}). {kitlog.tidy(tail, 1000)}"


def save(path, state):
    import tempfile

    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(state, f)
    os.replace(f.name, path)


def state_path(session):
    import hashlib
    from pathlib import Path

    import kitlog

    key = hashlib.sha256(json.dumps([os.getcwd(), session]).encode()).hexdigest()
    return Path(kitlog.state_dir()) / "stop-check" / key


def main():
    if os.environ.get("PIPELINEKIT_STOP_CHECK") == "0":
        return
    event = None
    session = None
    try:
        data = json.load(sys.stdin.buffer)
        event = data["hook_event_name"]
        if event not in ("UserPromptSubmit", "Stop") or data.get("agent_id"):
            return
        os.chdir(os.environ.get("CLAUDE_PROJECT_DIR") or data["cwd"])
        session = data["session_id"]
        cmd = command()
        if not cmd:
            return
        import hashlib

        import kitlog

        path = state_path(session)
        check = hashlib.sha256(cmd.encode()).hexdigest()
        if event == "UserPromptSubmit":
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                passed = json.loads(path.read_bytes())["passed"]
            except FileNotFoundError:
                passed = []
            if isinstance(passed, str):  # older state kept only the last pass
                passed = [passed] if passed else []
            path.unlink(missing_ok=True)
            save(path, dict(before=snapshot(), passed=passed, blocks=0, check=check))
            return
        try:
            state = json.loads(path.read_bytes())
        except FileNotFoundError as exc:
            raise ValueError("missing prompt state") from exc
        except (OSError, ValueError) as exc:
            raise ValueError("unreadable prompt state") from exc
        if not isinstance(state, dict) or not all(
            isinstance(state.get(k), str) for k in ("before", "check")
        ):
            raise ValueError("invalid prompt state")
        passed = state.get("passed")
        if not isinstance(passed, list) or not all(isinstance(k, str) for k in passed):
            raise ValueError("invalid quick check cache")
        if type(state.get("blocks")) is not int or not 0 <= state["blocks"] <= 2:
            raise ValueError("invalid refusal count")
        if state["check"] != check:
            raise ValueError("quick check command changed during the turn")
        now = snapshot()
        cache = hashlib.sha256((now + cmd).encode()).hexdigest()
        if now == state["before"] or cache in passed:
            return
        failure = run_check(cmd)
        if failure is None:
            return
        if not failure:
            passed.append(cache)
            state["blocks"] = 0
            save(path, state)
            return
        if state["blocks"] >= 2:
            print(json.dumps({"systemMessage": failure}))
            return
        state["blocks"] += 1
        save(path, state)
        reason = failure + " [stop.quick-check]\nNext: Fix the failing tests and retry."
        if state["blocks"] == 2:
            reason += " If still failing, name the remaining failures in your reply."
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        RecursionError,
        ImportError,
    ) as exc:
        if event == "UserPromptSubmit" and session is not None:
            import contextlib

            with contextlib.suppress(OSError, ValueError, ImportError):
                state_path(session).unlink(missing_ok=True)
        if event == "Stop":
            why = " ".join(str(exc).split())[:160]
            print(json.dumps({"systemMessage": f"Quick check did not run. {why}"}))
        return
    kitlog.log("stop-check", "block", "stop.quick-check", "Quick check failed", data)
    print(json.dumps({"decision": "block", "reason": reason}))


if __name__ == "__main__":
    main()
