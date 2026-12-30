#!/usr/bin/env python3
"""Check each history update on pre-push stdin, independent of HEAD and the index."""

from __future__ import annotations

import contextlib
import importlib
import os
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
# The same installed list, case folding, exceptions and path display as pre-commit.
guard = importlib.import_module("bash-guard")
REFUSE = 3


def log(kind: str, rule: str, reason: str) -> None:
    # Never include the remote, git output or the scanner's report.
    with contextlib.suppress(Exception):
        import kitlog

        kitlog.log("pre-push", kind, rule, reason)


def scan(options: list[str]) -> int:
    """Scan patches for the same commits whose paths we checked."""
    if not shutil.which("gitleaks"):
        print("pre-push: gitleaks not installed, secrets NOT scanned", file=sys.stderr)
        return 0
    version = subprocess.run(
        ["gitleaks", "version"], capture_output=True, timeout=10
    ).stdout
    match = re.search(rb"\b8\.(\d+)", version.lstrip(b"v"))
    sub = "detect" if match and int(match[1]) < 19 else "git"
    rc = subprocess.run(
        [
            "gitleaks",
            sub,
            "--redact",
            "--no-banner",
            "--exit-code",
            "3",
            "--log-level",
            "warn",
            "-v",
            "--log-opts",
            " ".join(options),
        ],
        stdout=sys.stderr,
    ).returncode
    if not rc:
        return 0
    if rc == 3:
        kind, rule = "block", "pre-push.secret"
        reason = "gitleaks found a secret in the outgoing commits"
        step = "remove the secret from the outgoing commits, then push again."
    else:
        kind, rule = "error", "pre-push.gitleaks-failed"
        reason = f"gitleaks {sub} failed (exit {rc})"
        step = "fix gitleaks, then push again."
    if os.environ.get("PIPELINEKIT_ALLOW_SECRET") == "1":
        print(
            f"pre-push: {reason}. PIPELINEKIT_ALLOW_SECRET=1 allows this push.",
            file=sys.stderr,
        )
        log("override", "pre-push.allow-secret", reason)
        return 0
    print(f"pre-push: {reason}. Push refused. [{rule}]", file=sys.stderr)
    print(f"Next: {step}", file=sys.stderr)
    log(kind, rule, reason)
    return REFUSE


def check(remote: str) -> int:
    # Git sends the original objects even when a local replacement exists.
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    patterns = guard.load_patterns(guard.HOOK_LIST)
    fold = guard.ignores_case(os.getcwd())
    for line in sys.stdin.buffer:
        _, local, _, target = line.split()
        if not local.strip(b"0"):  # deletion
            continue
        tip, old = local.decode("ascii"), target.decode("ascii")
        # Walk every commit, including roots and changes made during a merge.
        # Without rename detection the destination is always an added path.
        options = ["--root", "--diff-merges=first-parent", "--no-renames"]
        if old.strip("0"):
            options.append(f"{old}..{tip}")
        else:
            options.append(tip)
            # A new ref has no old tip. Exclude only this remote's published
            # history. Never pass a URL or path into gitleaks' log options.
            if re.fullmatch(r"[A-Za-z0-9._-]+", remote):
                options.extend(["--not", f"--remotes={remote}"])
        paths = subprocess.run(
            [
                "git",
                "log",
                "--format=",
                "--raw",
                "--no-show-signature",
                "--ignore-submodules=none",
                "-z",
                "--diff-filter=d",
                *options,
                "--",
            ],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        if not paths:
            continue
        fields = iter(paths.split(b"\0"))
        seen = set()
        for meta in fields:
            if not meta:  # git log separates commits with another NUL
                continue
            mode = meta.split()[1]
            path = os.fsdecode(next(fields)) + ("/" if mode == b"160000" else "")
            if path in seen:
                continue
            seen.add(path)
            if guard.never_stage(path, patterns, fold):
                reason = "an outgoing commit adds or changes a never-stage path"
                print(
                    f"pre-push: {reason} {guard.shown(path)} [pre-push.never-stage]",
                    file=sys.stderr,
                )
                print(
                    "Next: remove the listed path from the outgoing commits, "
                    "then push again.",
                    file=sys.stderr,
                )
                log("block", "pre-push.never-stage", reason)
                return REFUSE
        if scan(options):
            return REFUSE
    return 0


if __name__ == "__main__":
    sys.stderr.reconfigure(errors="backslashreplace")
    try:
        sys.exit(check(sys.argv[1]))
    except (OSError, ValueError, subprocess.SubprocessError, guard.Block) as exc:
        print(
            f"pre-push: cannot check outgoing commits ({type(exc).__name__})",
            file=sys.stderr,
        )
        sys.exit(2)
