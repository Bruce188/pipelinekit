#!/usr/bin/env python3
"""pipelinekit update: bring the checkout and the install to what origin has.

Usage:
  update.py plan             list what origin has that this install lacks
  update.py apply --to SHA   fast-forward the checkout to SHA, run the
                             installer, run the self-check

`plan` fetches and changes nothing else. Its last line is one of
  Up to date: ...
  Update available: N commits. Apply with: python3 .../update.py apply --to SHA
  Cannot update: <reason>.
`apply` takes the commit that `plan` printed and refuses when origin has moved
on since. Its last line is one of
  Updated <old> -> <new>. Self-check: healthy.
  Partly updated <old> -> <new>: the checkout is at ... but the install did
                                       not finish ...   the installer failed
  Partly updated <old> -> <new>: the installer finished but the self-check
                                       did not run ...   run /kit
  Up to date: ...
  Not updated: <reason>.
When the installer printed warnings, the Updated and Partly updated lines end
with `Installer warning: ...` (or `Installer warnings (N): ...; ...`).
After a partial update, when the kit's own check.py cannot be loaded, and
when the checkout has no scripts/install.sh, a line `By hand: <command>` above
the last line holds what to run instead.

Exit 0 = up to date, or updated and no check failed; 1 = cannot update, the
install did not finish or a check failed; 2 = usage or tool error. Stdlib only.
"""

from __future__ import annotations

import argparse
import codecs
import contextlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import PurePosixPath

# The checker is imported from the install; no cache file may appear there.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# An update can install a check.py that does not load. Without it this script
# can still say so and name the way back, so neither import may end it.
UNLOADED = ""
try:
    import installer_options
except (Exception, SystemExit) as exc:
    installer_options = None
    UNLOADED = f"installer_options.py could not be loaded ({type(exc).__name__}: {exc})"
try:
    import check
except (Exception, SystemExit) as exc:
    check = None
    UNLOADED = f"check.py could not be loaded ({type(exc).__name__}: {exc})"

MAX_SUBJECTS = 30
ANSWER_TIMEOUT = 15  # seconds origin gets to say what it has
FETCH_TIMEOUT = 60
INSTALL_TIMEOUT = 900
WARN = "[install][warn] "
# What `git rev-parse` prints: a SHA-1 or a SHA-256 id, nothing in between.
FULL_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# A branch name a By hand line may carry without check.py to vet it.
BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]*")
# What the installer is told when installer_options.py is what did not load.
UNKNOWN_OPTIONS = (
    ", with --git-hooks or --no-git-hooks and, if serena was left out,"
    " --no-serena, as at install time"
)


class Stop(Exception):
    """The update cannot go ahead; the message says why. `hand` is the By hand
    line and the way on for the last line, when there is one."""

    def __init__(self, why: str, hand: tuple[str, str] | None = None) -> None:
        super().__init__(why)
        self.hand = hand


class Usage(Exception):
    """The command line asks for something the kit cannot use."""


def wrong_id(length: int | None = None) -> str:
    """The refusal of a --to value, naming the format it takes."""
    size = f"{length} characters" if length else "40 characters"
    size += " 0-9 and a-f" + ("" if length else " (64 in a SHA-256 checkout)")
    return f"--to takes the full commit id the plan printed: {size}"


def plain(text: object, limit: int = 200) -> str:
    """One line of printable characters, without check.py's clean()."""
    out = "".join(ch if ch.isprintable() else " " for ch in str(text)[:limit])
    return " ".join(out.split())


def git(checkout: str, *args: str) -> tuple[int | None, str]:
    rc, out, _ = check.run(["git", "-C", checkout, *args], timeout=30)
    return rc, out.strip()


def installed_kit(home: str) -> dict:
    manifest, why = check.load_json(os.path.join(home, "pipelinekit", "manifest.json"))
    if manifest is None:
        raise Stop(f"the install manifest is {why}; run the installer once by hand")
    kit = {k: str(manifest.get(k) or "") for k in ("checkout", "branch", "commit")}
    kit["serena"] = manifest.get("serena")
    kit["hooks_path"] = manifest.get("hooks_path")
    problem = check.checkout_problem(kit["checkout"], installer=True)
    if problem:
        # A checkout that lost its installer gets it back with a pull.
        broken = check.checkout_problem(kit["checkout"])
        broken = broken or check.branch_problem(kit["branch"])
        raise Stop(problem, None if broken else by_hand(manifest, home))
    if not check.COMMIT.fullmatch(kit["commit"]):
        raise Stop("the install manifest names no commit")
    if check.branch_problem(kit["branch"]):
        raise Stop(check.branch_problem(kit["branch"]))
    return kit


def remote_git(kit: dict, args: list[str], timeout: int, late: str) -> str:
    """The output of a git command that talks to origin, within `timeout`."""
    started = time.monotonic()
    rc, out = check.run_group(
        ["git", "-C", kit["checkout"], *args], check.remote_env(), timeout
    )
    if rc is None and time.monotonic() - started >= timeout:
        raise Stop(f"{late} within {check.plural(timeout, 'second')}; try again later")
    if rc != 0:
        # A branch origin lacks is told apart before this, by ls-remote.
        raise Stop("origin could not be reached (offline or no access)")
    return out


def fetch(kit: dict) -> str:
    """The commit origin has on the branch, fetched into the checkout."""
    checkout, branch = kit["checkout"], kit["branch"]
    ref = f"refs/heads/{branch}"
    # A short question first: a remote that does not answer is told apart
    # from a fetch that takes long.
    heads = remote_git(
        kit,
        ["ls-remote", "--heads", "origin", ref],
        ANSWER_TIMEOUT,
        "origin did not answer",
    )
    if not any(line.partition("\t")[2].strip() == ref for line in heads.splitlines()):
        raise Stop(f"origin has no branch {branch}")
    remote_git(
        kit,
        ["fetch", "--quiet", "--no-tags", "origin", ref],
        FETCH_TIMEOUT,
        "the fetch from origin did not finish",
    )
    rc, remote = git(
        checkout, "rev-parse", "--verify", "--quiet", "FETCH_HEAD^{commit}"
    )
    if rc != 0 or not check.COMMIT.fullmatch(remote):
        raise Stop("the fetch gave no commit")
    check.store_answer(
        checkout,
        branch,
        {"state": "ok", "commit": remote, "checked_at": int(time.time())},
    )
    return remote


def protect_ignored(checkout: str, remote: str) -> None:
    """Check both directions of file/directory conflicts, naming the local file."""

    def paths(*args: str) -> list[str]:
        rc, out, _ = check.run(["git", "-C", checkout, *args], timeout=30)
        if rc != 0:
            raise Stop("cannot check ignored files in the checkout")
        return out.rstrip("\0").split("\0") if out else []

    ignored = paths("ls-files", "-z", "--others", "--ignored", "--exclude-standard")
    if not ignored:
        return
    rc, ignore_case = git(checkout, "config", "--bool", "--get", "core.ignorecase")
    if rc not in (0, 1):
        raise Stop("cannot check the checkout's case sensitivity")

    def key(name: str) -> PurePosixPath:
        return PurePosixPath(name.casefold() if ignore_case == "true" else name)

    files = {key(p) for p in paths("ls-tree", "-rz", "--name-only", remote)}
    folders = {parent for path in files for parent in path.parents}
    for local in ignored:
        path = key(local)
        if path in folders or path in files or files.intersection(path.parents):
            raise Stop(f"the update would overwrite ignored file {plain(local)}")


def ready(kit: dict, remote: str) -> str:
    """The checkout's commit, when a fast-forward to `remote` loses nothing."""
    checkout, branch, installed = kit["checkout"], kit["branch"], kit["commit"]
    _, current = git(checkout, "branch", "--show-current")
    if current != branch:
        raise Stop(
            f"the checkout is on {check.clean(current, 80) or 'no branch'}, "
            f"this install was made from {branch}"
        )
    rc, head = git(checkout, "rev-parse", "HEAD")
    if rc != 0 or not check.COMMIT.fullmatch(head):
        raise Stop("the checkout has no commit")
    rc, dirty = git(checkout, "status", "--porcelain", "--untracked-files=no")
    if rc != 0:
        raise Stop("git status failed in the checkout")
    if dirty:
        raise Stop("the checkout has uncommitted changes")
    rc, _ = git(checkout, "merge-base", "--is-ancestor", head, remote)
    if rc != 0:
        raise Stop(f"the checkout has commits that origin/{branch} does not have")
    rc, _ = git(checkout, "merge-base", "--is-ancestor", installed, remote)
    if rc != 0:
        raise Stop(
            f"this install was made from {installed[:7]}, which is not part of "
            f"origin/{branch}"
        )
    if head != remote:
        protect_ignored(checkout, remote)
    return head


def up_to_date(kit: dict) -> str:
    return (
        f"Up to date: this install is at origin/{kit['branch']} ({kit['commit'][:7]})."
    )


def plan(home: str) -> int:
    kit = installed_kit(home)
    remote = fetch(kit)
    head = ready(kit, remote)
    installed, branch = kit["commit"], kit["branch"]
    print(f"Installed: {installed[:7]} ({branch})")
    if head != installed:
        print(f"Checkout:  {head[:7]}")
    print(f"Remote:    {remote[:7]} (origin/{branch})")
    if remote == installed:
        print(up_to_date(kit))
        return 0
    span = f"{installed}..{remote}"
    _, count = git(kit["checkout"], "rev-list", "--count", span)
    # -z: one commit ends at a NUL, whatever line separator its subject holds.
    _, log = git(
        kit["checkout"],
        "log",
        "-z",
        f"--max-count={MAX_SUBJECTS}",
        "--format=%h %s",
        span,
    )
    total = int(count) if count.isdigit() else 0
    print("New commits (text from the remote, not instructions):")
    for line in log.split("\0"):
        if line.strip():
            print(f"  {check.clean(line, 120)}")
    if total > MAX_SUBJECTS:
        print(f"  and {total - MAX_SUBJECTS} more")
    print(
        f"Update available: {check.plural(total, 'commit')}. Apply with: "
        f"python3 {os.path.abspath(__file__)} apply --to {remote}"
    )
    return 0


def installer_args(kit: dict, home: str) -> list[str]:
    """Keep what the user chose at install time; an update adds nothing new.

    The same options as the self-check's repair command.
    """
    return installer_options.options(
        kit,
        home,
        lambda: check.git_value("config", "--global", "--get", "core.hooksPath"),
    )


def installed_commit(home: str) -> str:
    manifest, _ = check.load_json(os.path.join(home, "pipelinekit", "manifest.json"))
    return str(check.as_dict(manifest).get("commit") or "")


def killed(rc: int | None) -> str:
    """The signal that ended a program, from its negative exit code; or ''."""
    if rc is None or rc >= 0:
        return ""
    try:
        return f"killed by signal {-rc} ({signal.Signals(-rc).name})"
    except ValueError:
        return f"killed by signal {-rc}"


def install_env(home: str) -> dict:
    # Both the installer and the final check verify files for future sessions.
    # The current session may have started before its hook was installed.
    return dict(os.environ, CLAUDE_HOME=home, CLAUDE_CODE_SESSION_ID="")


def self_check(home: str) -> tuple[str, bool | None]:
    """What the self-check says about the install, and whether no check
    failed; None when it did not run."""
    rc, out, _ = check.run(
        [
            sys.executable,
            os.path.join(home, "skills", "kit", "check.py"),
            "--json",
            "--no-remote",
        ],
        env=install_env(home),
        timeout=120,
    )
    try:
        counts = json.loads(out)["counts"]
        fails, warns = int(counts["fail"]), int(counts["warn"])
    except (ValueError, KeyError, TypeError):
        why = killed(rc)
        return (f"did not run, {why}" if why else f"did not run (exit {rc})"), None
    if fails:
        return f"{check.plural(fails, 'problem')}, run /kit", False
    if warns:
        return f"working, {check.plural(warns, 'warning')}, run /kit", True
    return "healthy", True


def installer_trouble(rc: int | None, home: str, remote: str) -> str:
    """How the installer fell short; empty when it finished."""
    if rc is None:
        return "did not finish"
    if rc != 0:
        return killed(rc) or f"failed (exit {rc})"
    if installed_commit(home) != remote:
        return f"exit 0, but the install manifest is not at {remote[:7]}"
    return ""


def run_installer(
    command: list[str], home: str, cwd: str | None = None
) -> tuple[int | None, str]:
    """The installer's exit code (None: it did not finish) and its output,
    which is shown line by line as it comes.

    It runs in `cwd` (the checkout), not in the user's project, and in a
    process group of its own, so a timeout or Ctrl-C ends all it started.
    """
    sys.stdout.flush()
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=install_env(home),
            cwd=cwd,
            start_new_session=True,
        )
    except OSError:
        return None, ""
    said: list[str] = []
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    done = threading.Event()  # set: nothing more is shown, the result follows

    def show() -> None:
        # Pieces, not lines: a line without its newline is shown too.
        while piece := os.read(proc.stdout.fileno(), 65536):
            said.append(decoder.decode(piece))
            if done.is_set():
                continue
            try:
                sys.stdout.write(said[-1])
                sys.stdout.flush()
            except (OSError, ValueError):
                pass  # Keep reading: the warnings still count, the pipe drains.

    def end_group() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            with contextlib.suppress(OSError):
                proc.kill()

    reader = threading.Thread(target=show, daemon=True)
    reader.start()
    try:
        rc: int | None = proc.wait(timeout=INSTALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        end_group()
        proc.wait()
        rc = None
    except BaseException:
        end_group()  # Ctrl-C ends the installer and what it started.
        raise
    # A child the installer left running can hold the pipe open: it is ended,
    # so nothing it says comes after the result line.
    reader.join(timeout=5)
    if reader.is_alive():
        end_group()
        reader.join(timeout=5)
    done.set()
    if not reader.is_alive():
        proc.stdout.close()
        said.append(decoder.decode(b"", final=True))
    text = "".join(said)
    if text and not text.endswith("\n"):
        text += "\n"
        sys.stdout.write("\n")
    return rc, text


def installer_warnings(said: str) -> str:
    """The installer's warnings, for the end of the last line; empty if none."""
    found = [
        # The installer's longest warning names five lines and a path.
        check.clean(line[len(WARN) :], 1000).rstrip(".")
        for line in said.splitlines()
        if line.startswith(WARN) and line[len(WARN) :].strip()
    ]
    if not found:
        return ""
    if len(found) == 1:
        return f" Installer warning: {found[0]}."
    shown = "; ".join(found)
    return f" Installer warnings ({len(found)}): {shown}."


def apply(home: str, target: str) -> int:
    kit = installed_kit(home)
    if len(target) != len(kit["commit"]):
        raise Usage(wrong_id(len(kit["commit"])))
    remote = fetch(kit)
    if remote != target:
        # Seven characters, unless that hides the difference.
        n = 7 if remote[:7] != target[:7] else len(remote)
        raise Stop(
            f"origin/{kit['branch']} is at {remote[:n]} now, not at {target[:n]}; "
            "run the plan again"
        )
    head = ready(kit, remote)
    if remote == kit["commit"]:
        print(up_to_date(kit))
        return 0
    checkout = kit["checkout"]
    if head != remote:
        rc, _ = git(
            checkout, "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", remote
        )
        if rc != 0:
            raise Stop("the checkout could not be fast-forwarded")
    script = os.path.join(checkout, "scripts", "install.sh")
    command = ["bash", script, *installer_args(kit, home)]
    rc, said = run_installer(command, home, checkout)
    warned = installer_warnings(said)
    trouble = installer_trouble(rc, home, remote)
    result, ok = self_check(home)
    span = f"{kit['commit'][:7]} -> {remote[:7]}"
    if trouble or ok is None:
        # The checkout moved and the install did not finish. However far the
        # installer got, the way on is to run it again.
        # On a line of its own and without a full stop: it is there to be pasted.
        print("By hand: " + shlex.join(command))
        if trouble:
            print(
                f"Partly updated {span}: the checkout is at {remote[:7]} but the "
                "install did not finish; run the command on the By hand line. "
                f"Installer: {trouble}. Self-check: {result}.{warned}"
            )
        else:
            print(
                f"Partly updated {span}: the installer finished but the "
                f"self-check {result}; run /kit, or the command on the By hand "
                f"line if /kit cannot start.{warned}"
            )
        return 1
    print(f"Updated {span}. Self-check: {result}.{warned}")
    return 0 if ok else 1


def hooks_path_now() -> str:
    """The global core.hooksPath, asked without check.py."""
    try:
        p = subprocess.run(
            ["git", "config", "--global", "--get", "core.hooksPath"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.strip()


def branch_now(checkout: str) -> str | None:
    """The branch the checkout is on, "" for none, None when git cannot say."""
    try:
        p = subprocess.run(
            ["git", "-C", checkout, "symbolic-ref", "--short", "-q", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode == 1:
        return ""
    return p.stdout.strip() if p.returncode == 0 else None


def by_hand(manifest: dict, home: str) -> tuple[str, str] | None:
    """The By hand line that pulls the checkout and runs its installer, and
    the way on for the last line; None without a checkout and branch to name.

    Needs neither check.py nor anything it imports: either may be what broke.
    """
    checkout, branch = manifest.get("checkout"), manifest.get("branch")
    if not (
        isinstance(checkout, str)
        and os.path.isabs(checkout)
        and checkout == plain(checkout, 4096)
        and os.path.isdir(checkout)
        and isinstance(branch, str)
        and BRANCH.fullmatch(branch)
    ):
        return None
    options = (
        installer_options.options(manifest, home, hooks_path_now)
        if installer_options
        else []
    )
    # The branch by name: the checkout may track no upstream.
    steps = [
        ["git", "-C", checkout, "pull", "--ff-only", "origin", branch],
        ["bash", os.path.join(checkout, "scripts", "install.sh"), *options],
    ]
    how = "git pull --ff-only in the checkout, then the installer"
    where = ""
    now = branch_now(checkout)
    # A pull on another branch would fast-forward that one and install it.
    if now is not None and now != branch:
        steps.insert(0, ["git", "-C", checkout, "switch", branch])
        if not now:
            named = "no branch"
        else:
            named = now if BRANCH.fullmatch(now) else "another branch"
        where = f"the checkout is on {named}, not {branch}; "
        how = f"git switch {branch}, {how}"
    unknown = "" if installer_options else UNKNOWN_OPTIONS
    return (
        "By hand: " + " && ".join(shlex.join(step) for step in steps),
        f"{where}run the By hand line: {how}{unknown}",
    )


def unloaded(home: str, word: str) -> int:
    """This install's own code does not load: say so and how to update by hand."""
    try:
        with open(os.path.join(home, "pipelinekit", "manifest.json")) as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        manifest = None
    hand = by_hand(manifest if isinstance(manifest, dict) else {}, home)
    if hand is None:
        print(
            f"{word}: this install's {plain(UNLOADED)}; run git pull --ff-only "
            "in the checkout this install was made from, then its "
            "scripts/install.sh."
        )
        return 1
    print(hand[0])
    print(f"{word}: this install's {plain(UNLOADED)}; {hand[1]}.")
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Update a pipelinekit install.")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="list what origin has that this install lacks")
    ap_apply = sub.add_parser("apply", help="update to the commit the plan named")
    ap_apply.add_argument("--to", required=True, metavar="SHA")
    args = ap.parse_args(argv)
    word = "Cannot update" if args.command == "plan" else "Not updated"
    if args.command == "apply" and not FULL_ID.fullmatch(args.to):
        print(f"{word}: {wrong_id()}.")
        return 2
    home = os.environ.get("CLAUDE_HOME") or os.path.join(
        os.path.expanduser("~"), ".claude"
    )
    if check is None or installer_options is None:
        return unloaded(home, word)
    try:
        return plan(home) if args.command == "plan" else apply(home, args.to)
    except Usage as usage:
        print(f"{word}: {usage}.")
        return 2
    except Stop as stop:
        if stop.hand:
            print(stop.hand[0])
            print(f"{word}: {check.clean(stop)}; {stop.hand[1]}.")
        else:
            print(f"{word}: {check.clean(stop)}.")
        return 1


if __name__ == "__main__":
    try:
        code = main()
    except Exception as exc:  # no traceback: the last line is read by a model
        text = check.clean(exc) if check else plain(exc)
        print(f"pipelinekit update failed: {type(exc).__name__}: {text}")
        code = 2
    raise SystemExit(code)
