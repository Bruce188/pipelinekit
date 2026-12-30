"""Git, repository files, the state file and which loop is meant."""

# ruff: noqa: F403, F405
from __future__ import annotations

import contextlib
import datetime
import errno
import json
import math
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

from loop_panels import *
from loop_text import *

# Git and files ----------------------------------------------------------------


def git_said(text, rc):
    """Why a git command failed: its error line, without the hints around it."""
    lines = [line.strip() for line in (text or "").splitlines()]
    lines = [line for line in lines if line and not line.startswith("hint:")]
    errors = [line for line in lines if line.startswith(("fatal:", "error:"))]
    return " ".join((errors or lines or [""])[0].split())[:LIMIT] or f"exit {rc}"


class Git:
    """Every git call of the helper, run with the repository root as cwd."""

    def __init__(self, root):
        self.root = root

    def run(self, *args, ok=(0,)):
        proc = subprocess.run(
            ["git", *args], cwd=self.root, capture_output=True, check=False
        )
        if ok is not None and proc.returncode not in ok:
            err = proc.stderr.decode("utf-8", "replace")
            raise GitFailed(args[0], proc.returncode, git_said(err, proc.returncode))
        return proc

    def capped(self, *args, limit):
        """At most limit + 1 bytes of a command's output, read through a pipe;
        git is stopped there, so a huge output is never held whole."""
        with (
            tempfile.TemporaryFile() as err,
            subprocess.Popen(
                ["git", *args], cwd=self.root, stdout=subprocess.PIPE, stderr=err
            ) as proc,
        ):
            data = proc.stdout.read(limit + 1)
            if len(data) > limit:
                proc.kill()
            elif proc.wait():
                err.seek(0)
                said = git_said(err.read().decode("utf-8", "replace"), proc.returncode)
                raise GitFailed(args[0], proc.returncode, said)
        return data

    def out(self, *args, ok=(0,)):
        return os.fsdecode(self.run(*args, ok=ok).stdout).strip()

    def code(self, *args):
        return self.run(*args, ok=None).returncode


def git_entry():
    """True when the working folder or a folder above it holds a .git entry,
    looking up as git does: not into a folder of GIT_CEILING_DIRECTORIES."""
    try:
        here = Path(os.getcwd())
    except OSError:
        return False
    ceilings = {
        os.path.realpath(p)
        for p in os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep)
        if p
    }
    for i, folder in enumerate((here, *here.parents)):
        if i and str(folder) in ceilings:
            return False
        if os.path.lexists(folder / ".git"):
            return True
    return False


class Ctx:
    """The checkout a command runs in."""

    def __init__(self):
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"],
                capture_output=True,
                check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
        except OSError:
            raise Exit(2, NO_GIT) from None
        top = os.fsdecode(proc.stdout).strip()
        if proc.returncode:
            err = os.fsdecode(proc.stderr)
            if "not a git repository" in err and not git_entry():
                raise Exit(2, NOT_A_REPO)
            raise GitFailed(
                "rev-parse", proc.returncode, git_said(err, proc.returncode)
            )
        if not top:
            raise Exit(2, NOT_A_REPO)
        self.root = Path(os.path.realpath(top))
        self.git = Git(self.root)
        self.branch = self.git.out("branch", "--show-current")
        remote = ""
        if self.branch:
            remote = self.git.out("config", f"branch.{self.branch}.remote", ok=(0, 1))
        self.remote = remote if REMOTE_NAME.fullmatch(remote) else "origin"
        self.has_remote = bool(self.git.out("remote"))

    def head(self):
        return self.git.out("rev-parse", "--verify", "HEAD", ok=(0, 128))

    def resolve(self, ref):
        if not ref:
            return ""
        sha = self.git.out(
            "rev-parse",
            "--verify",
            "--quiet",
            "--end-of-options",
            f"{ref}^{{commit}}",
            ok=(0, 1, 128),
        )
        return sha if SHA.fullmatch(sha) else ""

    def merge_base(self, sha):
        out = self.git.out("merge-base", sha, "HEAD", ok=(0, 1))
        return out if SHA.fullmatch(out) else ""

    def dirty(self):
        out = self.git.run("status", "--porcelain", "-z", "--untracked-files=no").stdout
        return bool(out)

    def is_ancestor(self, older, newer):
        return self.git.code("merge-base", "--is-ancestor", older, newer) == 0


DIRTY = (
    "Refused: tracked files have uncommitted changes. "
    "Next: commit, then the same command."
)


def link_error(rel, folder):
    return Exit(
        2,
        f"Error: {show_path(rel)} is tracked by git or reached through a link. "
        f"Next: move the folder {show_path(folder)} away, then loop.py start again.",
    )


def check_contained(root, rel, folder=None):
    """No part of `rel` below the root is a link; the real path is the literal one."""
    parts = Path(rel).parts
    here = root
    for i, part in enumerate(parts):
        here = here / part
        try:
            st = os.lstat(here)
        except FileNotFoundError:
            break
        if stat.S_ISLNK(st.st_mode) or (
            i < len(parts) - 1 and not stat.S_ISDIR(st.st_mode)
        ):
            raise link_error(rel, folder or "/".join(parts[: i + 1]))
    if os.path.realpath(root / rel) != str(root / rel):
        raise link_error(rel, folder or rel)
    return root / rel


def folder_error(path):
    return IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), os.fspath(path))


def read_plain(path, limit):
    """The bytes of a regular file of at most `limit` bytes; None when missing.

    A link, a file of another type or a larger file gives False; a folder
    raises IsADirectoryError with its path.
    """
    if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
        return False
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as err:
        if os.path.islink(path):
            return False
        raise err
    try:
        is_folder = stat.S_ISDIR(os.fstat(fd).st_mode)
    except OSError:
        os.close(fd)
        raise
    if is_folder:
        os.close(fd)
        raise folder_error(path)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return False
        data = fh.read(limit + 1)
    return data if len(data) <= limit else False


def read_policy(path, limit):
    """(text, why) of the user-level CLAUDE.md: text None and why '' when there
    is none.

    Unlike read_plain, a link is followed, as Claude Code follows it: the file
    often lives in a dotfiles repository. The file is opened without waiting, so
    a named pipe or a device at the end of the path cannot hold the loop up;
    anything but a regular file of at most `limit` bytes, or a link to nothing,
    gives the reason in `why`. Only this file is read through a link.
    """
    flags = getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0)
    try:
        fd = os.open(path, os.O_RDONLY | flags)
    except FileNotFoundError:
        return None, "a link to a missing file" if os.path.islink(path) else ""
    except IsADirectoryError:
        return None, "a folder, not a file"
    except OSError as exc:
        return None, (exc.strerror or type(exc).__name__).lower()
    try:
        mode = os.fstat(fd).st_mode
        if stat.S_ISDIR(mode):
            return None, "a folder, not a file"
        if stat.S_ISFIFO(mode):
            return None, "a named pipe, not a regular file"
        if not stat.S_ISREG(mode):
            return None, "not a regular file"
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(fd, limit + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError as exc:
        return None, (exc.strerror or type(exc).__name__).lower()
    finally:
        os.close(fd)
    if size > limit:
        return None, f"larger than {size_text(limit)}"
    return b"".join(chunks).decode("utf-8", "replace"), ""


def write_atomic(path, data: bytes):
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        raise folder_error(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def ensure_ignored(ctx):
    """docs/loops/ is in the exclude file once, so it stays ignored when other
    rules that ignore it change."""
    path = Path(ctx.git.out("rev-parse", "--git-path", "info/exclude"))
    if not path.is_absolute():
        path = ctx.root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_bytes() if path.exists() else b""
    if b"docs/loops/" not in old.splitlines():
        lead = b"\n" if old and not old.endswith(b"\n") else b""
        with open(path, "ab") as fh:
            fh.write(lead + b"docs/loops/\n")
    if ctx.git.code("check-ignore", "-q", "docs/loops/x") != 0:
        say(
            "note: a .gitignore rule takes docs/loops/ back in; never stage it "
            "(git add with explicit paths only)."
        )


def user_home():
    home = os.environ.get("CLAUDE_HOME")
    if home:
        return Path(home), "$CLAUDE_HOME/CLAUDE.md"
    return Path(os.path.expanduser("~")) / ".claude", "~/.claude/CLAUDE.md"


def agents_dir():
    """The installed agent files: <skill dir>/../../agents."""
    return Path(os.path.abspath(__file__)).parent.parent.parent / "agents"


def skill_dir():
    return Path(os.path.abspath(__file__)).parent


def utc_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


# State ------------------------------------------------------------------------

STATE_TYPES = {
    "schema": int,
    "kind": str,
    "name": str,
    "branch": str,
    "base": str,
    "base_ref": str,
    "base_sha": str,
    "base_source": str,
    "panel": list,
    "panel_reason": str,
    "panel_forced": str,
    "budget": int,
    "switches": list,
    "agents": str,
    "plan_loop": dict,
    "pending": dict,
    "rounds": list,
    "items": dict,
    "streak": int,
    "notes": list,
    "outcome": str,
    "commit": str,
    "skip": dict,
}
HEX64 = re.compile(r"[0-9a-f]{64}")


def is_type(value, kind):
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, kind)


def is_number(value):
    return (is_type(value, int) or isinstance(value, float)) and math.isfinite(value)


def sha_or_empty(value, empty_ok=True):
    return (empty_ok and value == "") or bool(SHA.fullmatch(value))


def good_branch(git, name):
    if not name or name.startswith("-"):
        return False
    proc = git.run("check-ref-format", "--branch", name, ok=None)
    return proc.returncode == 0 and os.fsdecode(proc.stdout).strip() == name


def modes_ok(modes, panel):
    return isinstance(modes, dict) and all(
        r in panel and m in MODES for r, m in modes.items()
    )


def models_ok(models, panel):
    """{role: {"model": ..., "why": ...}} of the judges briefed on a round."""
    return isinstance(models, dict) and all(
        r in panel
        and isinstance(v, dict)
        and set(v) == {"model", "why"}
        and v["model"] in JUDGE_MODELS
        and is_type(v["why"], str)
        for r, v in models.items()
    )


def tokens_ok(value, absent_ok=True):
    if value is None:
        return absent_ok
    return is_type(value, int) and 0 <= value <= MAX_TOKENS


def panel_field_ok(st, kind):
    """The panel kind of the pending round or a counted one: optional; combined
    only in a full-panel loop, else the kind of the loop's panel."""
    if kind is None:
        return True
    if kind == "combined":
        return combines(st)
    return kind == panel_kind(st["panel"])


def round_extras_ok(rnd, panel):
    """The fields of a counted round that the amendment added; each optional."""
    if "modes" in rnd and not modes_ok(rnd["modes"], panel):
        return False
    if "models" in rnd and not models_ok(rnd["models"], panel):
        return False
    t3 = rnd.get("t3", [])
    if not (isinstance(t3, list) and all(is_type(r, str) for r in t3)):
        return False
    read = rnd.get("read", {})
    if not (
        isinstance(read, dict)
        and all(r in panel and v in READS for r, v in read.items())
    ):
        return False
    for key in ("win", "risk"):
        levels = rnd.get(key, {})
        if not (
            isinstance(levels, dict)
            and all(r in panel and v in LEVELS for r, v in levels.items())
        ):
            return False
    skipped = rnd.get("skipped", {})
    if not (
        isinstance(skipped, dict)
        and all(
            r in panel and is_type(m, int) and 1 <= m < rnd["n"]
            for r, m in skipped.items()
        )
    ):
        return False
    tokens = rnd.get("tokens", {})
    if not (
        isinstance(tokens, dict)
        and all(r in panel and tokens_ok(v, False) for r, v in tokens.items())
    ):
        return False
    if not tokens_ok(rnd.get("fix_tokens")):
        return False
    given = rnd.get("given", {})
    if not (
        isinstance(given, dict)
        and all(r in panel and is_number(v) and 0 <= v <= 10 for r, v in given.items())
    ):
        return False
    counts = rnd.get("items", {"open": 0, "closed": 0, "new": 0})
    return isinstance(counts, dict) and all(
        is_type(counts.get(k), int) and counts[k] >= 0
        for k in ("open", "closed", "new")
    )


def skip_ok(st):
    skip = st["skip"]
    if st["outcome"] != "skip":
        return not skip
    return (
        is_type(skip.get("reason"), str)
        and all(is_type(skip.get(k), int) and skip[k] >= 0 for k in ("files", "lines"))
        and is_type(skip.get("user_ok"), bool)
    )


STACK_PR_BRANCH = re.compile(r"[a-z]+/[1-9][0-9]{0,8}-[A-Za-z0-9._-]+")


def heads_ok(heads, prs):
    return isinstance(heads, dict) and all(
        k in prs and is_type(v, str) and SHA.fullmatch(v) for k, v in heads.items()
    )


def stack_entry_ok(entry):
    return (
        isinstance(entry, dict)
        and is_type(entry.get("pr"), int)
        and entry["pr"] > 0
        and is_type(entry.get("issue"), int)
        and entry["issue"] > 0
        and is_type(entry.get("branch"), str)
        and bool(STACK_PR_BRANCH.fullmatch(entry["branch"]))
    )


LATER_TEXT = ("problem", "evidence", "fix", "check")


def later_ok(entry, rounds):
    return (
        isinstance(entry, dict)
        and is_type(entry.get("round"), int)
        and 1 <= entry["round"] <= rounds
        and isinstance(entry.get("judge"), str)
        and (entry["judge"] in ALL_ROLES or is_combined(entry["judge"]))
        and entry.get("role") in covers(entry["judge"])
        and isinstance(entry.get("id"), str)
        and bool(ITEM_ID.fullmatch(entry["id"]))
        and all(
            isinstance(entry.get(f), str) and len(entry[f]) <= MAX_FIELD
            for f in LATER_TEXT
        )
        and ("pr" not in entry or (is_type(entry["pr"], int) and entry["pr"] > 0))
    )


def is_issue(value):
    return is_type(value, int) and value > 0


def issue_snapshot_ok(record):
    if not isinstance(record, dict):
        return False
    issues, owners = record.get("issues"), record.get("owners", [])
    return (
        isinstance(issues, list)
        and all(is_issue(n) for n in issues)
        and isinstance(owners, list)
        and all(is_issue(n) for n in owners)
        and set(owners) <= set(issues)
    )


def issue_fields_ok(st):
    """The issue numbers of items and later items, settled done, and the
    finished record; each optional."""
    for item in st["items"].values():
        if "issue" in item and not is_issue(item["issue"]):
            return False
        if not is_type(item["settled"].get("done", False), bool):
            return False
    for entry in st.get("later") or []:
        if "issue" in entry and not is_issue(entry["issue"]):
            return False
        if not is_type(entry.get("done", False), bool):
            return False
    finished = st.get("finished", {"commit": "", "issues": []})
    return (
        issue_snapshot_ok(finished)
        and is_type(finished.get("commit"), str)
        and ("abandoned_report" not in st or issue_snapshot_ok(st["abandoned_report"]))
    )


def closed_fields_ok(st):
    """The closed list, its later items and the loop's scope; each optional."""
    rounds = len(st["rounds"])
    closed = st.get("closed", 0)
    if not (is_type(closed, int) and 0 <= closed <= rounds):
        return False
    later = st.get("later", [])
    if not (isinstance(later, list) and all(later_ok(e, rounds) for e in later)):
        return False
    scope = st.get("scope", {"to": "cap", "why": ""})
    return (
        isinstance(scope, dict)
        and scope.get("to") in ("ten", "cap")
        and isinstance(scope.get("why"), str)
        and len(scope["why"]) <= MAX_FIELD
    )


def stack_fields_ok(st):
    """The fields of a stack loop and of waiting; each optional."""
    stack, prs = st.get("stack"), set()
    if stack is not None:
        if not (
            isinstance(stack, dict)
            and stack.get("base") == st["base"]
            and isinstance(stack.get("prs"), list)
            and 0 < len(stack["prs"]) <= STACK_MAX_PRS
            and all(stack_entry_ok(entry) for entry in stack["prs"])
            and stack["prs"][-1]["branch"] == st["branch"]
        ):
            return False
        prs = {str(entry["pr"]) for entry in stack["prs"]}
        if len(prs) != len(stack["prs"]):
            return False
    if "heads" in st["pending"] and not heads_ok(st["pending"]["heads"], prs):
        return False
    if any("heads" in rnd and not heads_ok(rnd["heads"], prs) for rnd in st["rounds"]):
        return False
    if any(
        "pr" in it and not (is_type(it["pr"], int) and str(it["pr"]) in prs)
        for it in st["items"].values()
    ):
        return False
    waiting = st.get("waiting")
    return waiting is None or (
        isinstance(waiting, dict)
        and is_type(waiting.get("since"), str)
        and is_type(waiting.get("note"), str)
        and is_type(waiting.get("until", ""), str)
        and tokens_ok(waiting.get("fix_tokens"))
    )


def held_texts_ok(item):
    if "held_texts" not in item:
        return True
    held = item["held_texts"]
    if not isinstance(held, dict) or not held or held.keys() - {"primary", "others"}:
        return False

    def valid(text, primary=False):
        return (
            isinstance(text, dict)
            and all(
                is_type(text.get(k, "" if primary else None), str) for k in LATER_TEXT
            )
            and is_type(text.get("text_round"), int)
            and item["first"] <= text["text_round"] <= item["last"]
            and (
                (not primary and "refused" not in text)
                or (is_type(text.get("refused"), int) and text["refused"] > 0)
            )
            and text.get("judge") in ALL_ROLES + COMBINED
            and is_type(text.get("pr", 0), int)
        )

    others = held.get("others", [])
    return (
        isinstance(others, list)
        and all(valid(text) for text in others)
        and ("primary" not in held or valid(held["primary"], True))
    )


def held_ok(held):
    """One serious item that a refused answer named."""
    return (
        isinstance(held, dict)
        and held.get("role") in ALL_ROLES
        and is_type(held.get("id"), str)
        and bool(ITEM_ID.fullmatch(held["id"]))
        and held.get("kind") in ("blocking", "improvement")
        and held.get("label") in LABELS
        and held.get("about", "other") in ABOUTS
        and all(is_type(held.get(key), str) for key in LATER_TEXT)
        and is_type(held.get("pr", 0), int)
        and is_type(held.get("key", ""), str)
    )


def refused_entry_ok(entry):
    """One answer save refused, in a .meta file or in the state."""
    return (
        isinstance(entry, dict)
        and is_type(entry.get("round"), int)
        and entry["round"] >= 1
        and entry.get("judge") in ALL_ROLES + COMBINED
        and is_type(entry.get("answer"), int)
        and entry["answer"] >= 1
        and all(is_type(entry.get(k), str) for k in ("briefed", "reason", "missing"))
        and tokens_ok(entry.get("tokens"))
        and isinstance(entry.get("items"), list)
        and all(held_ok(held) for held in entry["items"])
    )


def refused_ok(st):
    """The answers save refused in this loop; optional."""
    listed = st.get("refused", [])
    return isinstance(listed, list) and all(refused_entry_ok(e) for e in listed)


def budget_fields_ok(st):
    """The token budget: optional, but a loop stopped at it has one."""
    budget = st.get("token_budget")
    if budget is None:
        return st.get("outcome") != "spent"
    return (
        isinstance(budget, dict)
        and set(budget) == {"limit", "input"}
        and is_type(budget["limit"], int)
        and is_type(budget["input"], int)
        and MIN_TOKEN_BUDGET <= budget["limit"] <= MAX_TOKENS
        and 0 <= budget["input"] <= MAX_TOKENS
    )


SWEEP_STATES = ("waiting", "saved", "fixed", "skipped", "not needed")
SWEEP_KEYS = {"step", "state", "items", "sha256", "tokens", "note", "changed"}


def sweep_step_ok(step, which):
    if not (isinstance(step, dict) and set(step) <= SWEEP_KEYS):
        return False
    changed = step.get("changed", 0)
    return (
        step.get("step") == which
        and step.get("state") in SWEEP_STATES
        and is_type(step.get("items"), int)
        and step["items"] >= 0
        and is_type(step.get("sha256", ""), str)
        and is_type(step.get("note", ""), str)
        and tokens_ok(step.get("tokens"))
        and is_type(changed, int)
        and 0 <= changed <= 100
    )


def sweep_fields_ok(st):
    """The sweep: optional (older loops have none); a first step, then at most
    a final one once the first is done."""
    sweep = st.get("sweep")
    if sweep is None:
        return True
    if not (isinstance(sweep, dict) and set(sweep) == {"share", "off", "steps"}):
        return False
    steps = sweep["steps"]
    if not (
        is_type(sweep["share"], int)
        and 1 <= sweep["share"] <= 100
        and is_type(sweep["off"], bool)
        and isinstance(steps, list)
        and 1 <= len(steps) <= 2
    ):
        return False
    names = ("first", "final")[: len(steps)]
    if not all(sweep_step_ok(s, w) for s, w in zip(steps, names, strict=True)):
        return False
    if steps[0]["state"] == "not needed":
        return False
    return len(steps) == 1 or steps[0]["state"] not in ("waiting", "saved")


def stop_fields_ok(st):
    """The labels of items and rounds, the final round choice and the stop rule
    that ended the loop; each optional."""
    if any(it.get("label", "nit") not in LABELS for it in st["items"].values()):
        return False
    names = (*LABELS, "unlabelled")
    for rnd in st["rounds"]:
        labels = rnd.get("labels", {})
        if not isinstance(labels, dict) or not all(
            k in names and is_type(v, int) and v >= 0 for k, v in labels.items()
        ):
            return False
    if not is_type(st.get("full_final", True), bool):
        return False
    if not is_type(st.get("high_risk", False), bool):
        return False
    passed = st.get("passed_stops", [])
    if not isinstance(passed, list) or not all(r in STOP_RULES for r in passed):
        return False
    stop = st.get("stop")
    return stop is None or (
        isinstance(stop, dict)
        and stop.get("rule") in STOP_RULES
        and is_type(stop.get("round"), int)
        and stop["round"] >= 1
        and is_type(stop.get("why"), str)
        and tokens_ok(stop.get("fix_tokens"))
    )


def new_fields_ok(st):
    """The fields of schema 2: what each item is about, the serious items of each
    round, the items the user accepted and the extra round; the last two are
    optional. ship_judged.py holds a copy."""
    if not new_loop(st):
        return True
    entries = [*st["items"].values(), *st.get("later", [])]
    accepted = st.get("accepted_open", {})
    extra = st.get("extra", {"round": 1, "why": "t3"})
    return (
        all(entry.get("about") in ABOUTS for entry in entries)
        and all(
            isinstance(rnd.get("serious"), list)
            and all(is_type(key, str) for key in rnd["serious"])
            for rnd in st["rounds"]
        )
        and isinstance(accepted, dict)
        and all(
            isinstance(took, dict)
            and set(took) == {"kind", "about"}
            and took["kind"] in ("blocking", "improvement")
            and took["about"] in ABOUTS
            for took in accepted.values()
        )
        and isinstance(extra, dict)
        and set(extra) == {"round", "why"}
        and is_type(extra["round"], int)
        and extra["round"] >= 1
        and extra["why"] in ("money", "t3")
    )


def tier3_ok(t3):
    """The T3 record: empty, or the round that called T3 and why."""
    if not isinstance(t3, dict):
        return False
    return not t3 or (
        is_type(t3.get("round"), int)
        and t3["round"] >= 1
        and isinstance(t3.get("reasons"), list)
        and all(is_type(r, str) for r in t3["reasons"])
    )


def state_ok(st, kind, name, git):
    """True when a loaded state holds every field with a fitting value."""
    if any(not is_type(st.get(k), t) for k, t in STATE_TYPES.items()):
        return False
    build = st["kind"] == "build"
    checks = [
        st["kind"] == kind and st["name"] == name and NAME.fullmatch(name),
        st["outcome"] in OUTCOMES,
        st["panel"] and all(r in ALL_ROLES for r in st["panel"]),
        len(set(st["panel"])) == len(st["panel"]),
        st["panel_forced"] in ("", "single", "full"),
        st["agents"] in ("kit", "fallback"),
        st["budget"] >= 1 and st["streak"] >= 0,
        sha_or_empty(st["commit"]) and sha_or_empty(st["base_sha"], not build),
        not build or st["branch"],
        is_type(st.get("final", False), bool),
        is_type(st.get("answer_forms", False), bool),
        skip_ok(st),
        tier3_ok(st.get("tier3", {})),
    ]
    if not all(checks):
        return False
    if (st["base"] or build) and not good_branch(git, st["base"]):
        return False
    ref = st["base_ref"]
    if ref and ref != f"refs/heads/{st['base']}":
        if not (ref.startswith("refs/remotes/") and ref.endswith(f"/{st['base']}")):
            return False
        if git.code("check-ref-format", ref) != 0:
            return False
    plan_loop = st["plan_loop"]
    if plan_loop and not (
        is_type(plan_loop.get("name"), str)
        and NAME.fullmatch(plan_loop["name"])
        and is_type(plan_loop.get("sha256"), str)
        and HEX64.fullmatch(plan_loop["sha256"])
        and ("issues" not in plan_loop or issue_snapshot_ok(plan_loop))
    ):
        return False
    pending = st["pending"]
    if pending:
        if not is_type(pending.get("round"), int):
            return False
        if build and not (
            is_type(pending.get("commit"), str)
            and SHA.fullmatch(pending["commit"])
            and is_type(pending.get("base_sha"), str)
            and SHA.fullmatch(pending["base_sha"])
        ):
            return False
        if not build and not (
            is_type(pending.get("sha256"), str) and HEX64.fullmatch(pending["sha256"])
        ):
            return False
        if not panel_field_ok(st, pending.get("panel")):
            return False
        judges = judges_of(st, pending.get("panel"))
        if not modes_ok(pending.get("modes", {}), judges):
            return False
        if not models_ok(pending.get("models", {}), judges):
            return False
        named = pending.get("named", {})
        if not isinstance(named, dict) or not all(
            judge in judges
            and pending.get("modes", {}).get(judge) != "skipped"
            and isinstance(keys, list)
            and all(
                isinstance(key, str)
                and key in st["items"]
                and key.partition(":")[0] in covers(judge)
                for key in keys
            )
            and len(set(keys)) == len(keys)
            for judge, keys in named.items()
        ):
            return False
        if not tokens_ok(pending.get("fix_tokens")):
            return False
    for i, rnd in enumerate(st["rounds"], 1):
        if not isinstance(rnd, dict) or rnd.get("n") != i:
            return False
        for key in ("commit", "base_sha", "plan_sha256", "questions_sha256"):
            if not is_type(rnd.get(key), str):
                return False
        if build and not (
            SHA.fullmatch(rnd["commit"]) and SHA.fullmatch(rnd["base_sha"])
        ):
            return False
        if not build and (rnd["commit"] or not HEX64.fullmatch(rnd["plan_sha256"])):
            return False
        scores, results = rnd.get("scores"), rnd.get("results")
        if not (isinstance(scores, dict) and isinstance(results, dict)):
            return False
        if not panel_field_ok(st, rnd.get("panel")):
            return False
        judges = judges_of(st, rnd.get("panel"))
        combined = rnd.get("panel") == "combined"
        names = COMBINED + EXTRA_ROLES if combined else ALL_ROLES
        if not all(r in names and is_number(v) for r, v in scores.items()):
            return False
        if not all(is_type(v, str) for v in results.values()):
            return False
        if not (is_number(rnd.get("average")) and is_type(rnd.get("blocking"), int)):
            return False
        if not round_extras_ok(rnd, judges):
            return False
    for key, item in st["items"].items():
        role, _, item_id = key.partition(":")
        if (
            role not in ALL_ROLES
            or not ITEM_ID.fullmatch(item_id)
            or not isinstance(item, dict)
            or item.get("judge", COMBINED[0]) not in COMBINED
        ):
            return False
        if item.get("kind") not in ("blocking", "improvement"):
            return False
        if not all(is_type(item.get(k), str) for k in ("problem", "evidence", "fix")):
            return False
        if not is_type(item.get("check", ""), str):
            return False
        if not is_type(item.get("needed", True), bool):
            return False
        if not all(is_type(item.get(k), int) for k in ("first", "last")):
            return False
        if not held_texts_ok(item):
            return False
        if "text_round" in item and not (
            is_type(item["text_round"], int)
            and item["first"] <= item["text_round"] <= item["last"]
        ):
            return False
        settled = item.get("settled")
        if not is_type(item.get("open"), bool) or not isinstance(settled, dict):
            return False
        if settled and not (
            is_type(settled.get("round"), int)
            and is_type(settled.get("user_ok"), bool)
            and is_type(settled.get("note"), str)
            and is_type(settled.get("raised_again"), int)
        ):
            return False
    if not all(
        isinstance(note, dict)
        and is_type(note.get("round"), int)
        and note["round"] >= 0
        and is_type(note.get("action"), str)
        and is_type(note.get("text"), str)
        for note in st["notes"]
    ):
        return False
    if not all(isinstance(entry, dict) for entry in st["switches"]):
        return False
    return (
        closed_fields_ok(st)
        and stack_fields_ok(st)
        and budget_fields_ok(st)
        and refused_ok(st)
        and sweep_fields_ok(st)
        and stop_fields_ok(st)
        and issue_fields_ok(st)
        and new_fields_ok(st)
    )


class Loop:
    """One loop folder, docs/loops/<name>/<kind>, and its state."""

    def __init__(self, ctx, kind, name):
        self.ctx, self.kind, self.name = ctx, kind, name
        self.rel = f"docs/loops/{name}/{kind}"
        self.st = None
        # what this command changed in the folder, oldest first, so that a state
        # too big to save can put it back: ("mkdir", path, None), ("write",
        # path, old bytes or None) and ("move", from, to)
        self.undo = []

    def path(self, sub=""):
        rel = f"{self.rel}/{sub}" if sub else self.rel
        return check_contained(self.ctx.root, rel, self.rel)

    def mkdir(self, sub=""):
        rel = f"{self.rel}/{sub}" if sub else self.rel
        here = self.ctx.root
        for part in Path(rel).parts:
            here = here / part
            check_contained(
                self.ctx.root, os.path.relpath(here, self.ctx.root), self.rel
            )
            if not os.path.lexists(here):
                os.mkdir(here)
                self.undo.append(("mkdir", here, None))
        return self.path(sub)

    def read(self, sub, limit=MAX_TEXT_FILE):
        data = read_plain(self.path(sub), limit)
        if data is False:
            raise link_error(f"{self.rel}/{sub}", self.rel)
        return data

    def text(self, sub):
        data = self.read(sub)
        return data.decode("utf-8", "replace") if data else ""

    def write(self, sub, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        parent = os.path.dirname(sub)
        self.mkdir(parent)
        path = self.path(sub)
        try:
            with open(path, "rb") as fh:
                old = fh.read()
        except (FileNotFoundError, IsADirectoryError):
            old = None
        write_atomic(path, data)
        self.undo.append(("write", path, old))

    def remove(self, sub):
        """Remove a loop file, retaining its contents until the next save."""
        old = self.read(sub)
        if old is not None:
            path = self.path(sub)
            path.unlink()
            self.undo.append(("write", path, old))

    def move(self, src, dst):
        """Move a file or folder of the loop, so that put_back can move it back."""
        os.replace(src, dst)
        self.undo.append(("move", src, dst))

    def put_back(self):
        """Undo what this command wrote, moved and made, last first.

        The number of files put back and the paths that could not be."""
        done, failed = set(), []
        while self.undo:
            what, path, old = self.undo.pop()
            try:
                if what == "mkdir":
                    os.rmdir(path)
                    continue
                if what == "move":
                    os.replace(old, path)
                elif old is None:
                    os.unlink(path)
                else:
                    write_atomic(path, old)
                done.add(path)
            except OSError:
                if what != "mkdir" and path not in failed:
                    failed.append(path)
        return len(done - set(failed)), failed

    def put_back_words(self):
        """Put back this command's changes; the words that say how it went."""
        done, failed = self.put_back()
        if failed:
            shown = ", ".join(
                show_path(os.path.relpath(p, self.ctx.root)) for p in failed[:3]
            )
            more = ", ..." if len(failed) > 3 else ""
            return (
                f"the saved one is kept, but {count(len(failed), 'other file')} this "
                f"command changed could not be put back ({shown}{more})"
            )
        if done == 1:
            return (
                "the saved one is kept and the other file this command changed is "
                "put back as it was"
            )
        if done:
            return (
                f"the saved one is kept and the {done} other files this command "
                "changed are put back as they were"
            )
        return "the saved one is kept and this command changed no other file"

    def exists(self, sub=""):
        return os.path.lexists(self.path(sub))

    def load(self):
        rel = f"{self.rel}/state.json"
        tracked = self.ctx.git.run("ls-files", "-z", "--", rel).stdout
        if tracked:
            raise link_error(rel, self.rel)
        unreadable = Exit(
            2,
            f"Error: {show_path(rel)} is not a readable loop state. "
            f"Next: move the folder {show_path(self.rel)} away, then loop.py start "
            "again.",
        )
        data = read_plain(self.path("state.json"), MAX_STATE)
        if not data:
            raise unreadable
        try:
            st = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise unreadable from None
        if not isinstance(st, dict):
            raise unreadable
        if is_type(st.get("schema"), int) and st["schema"] not in SCHEMAS:
            raise Exit(
                2,
                f"Error: {show_path(rel)} was written by another version of the kit. "
                "Next: run the installer.",
            )
        try:
            fits = state_ok(st, self.kind, self.name, self.ctx.git)
        except (TypeError, ValueError, KeyError, AttributeError):
            fits = False
        if not fits:
            raise unreadable
        self.st = st
        return st

    def keep_items(self, results=False):
        """The next step that keeps the open items after a refused save;
        results says the refused round's results are stored in judge/."""
        rel = show_path(self.rel)
        kept = f" (the refused round's results stay in {rel}/judge/)" if results else ""
        return (
            "loop.py leftovers --dir to keep the open items"
            f"{kept}, file each as an issue, then move the folder {rel} away and "
            "loop.py start again."
        )

    def check_size(self, after=None):
        """The state as save writes it; refused when load could not read it back.

        Called before the files written next to state.json, so a refusal mostly
        finds nothing to undo; what this command did change in the folder is
        put back. after is the next step, by default the one that keeps the open
        items."""
        data = (json.dumps(self.st, indent=1, sort_keys=True) + "\n").encode("utf-8")
        if len(data) > MAX_STATE:
            rel = show_path(self.rel)
            after = after or self.keep_items()
            raise Exit(
                2,
                f"Error: the new {rel}/state.json would be {len(data):,} bytes, over "
                f"the {MAX_STATE:,} bytes loop.py reads back; "
                f"{self.put_back_words()}. Next: tell the user; {after}",
            )
        return data

    def save(self, after=None):
        data = self.check_size(after)
        ensure_ignored(self.ctx)
        self.write("state.json", data)
        self.undo.clear()

    def mtime(self):
        return os.lstat(self.path("state.json")).st_mtime_ns


def scan(ctx, load=True):
    """Every loop folder of the checkout: docs/loops/<name>/<kind> with a state."""
    folder = check_contained(ctx.root, "docs/loops", "docs/loops")
    if not folder.is_dir():
        return []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except PermissionError:
        raise Exit(
            2,
            "Error: docs/loops cannot be read (permission denied). Next: make the "
            "folder readable (chmod u+rwx docs/loops), then the same command.",
        ) from None
    found = []
    for entry in entries:
        if entry.is_symlink():
            raise link_error(f"docs/loops/{entry.name}", f"docs/loops/{entry.name}")
        if not entry.is_dir() or not NAME.fullmatch(entry.name):
            continue
        for kind in KINDS:
            loop = Loop(ctx, kind, entry.name)
            if os.path.lexists(loop.path("state.json")):
                found.append(loop)
    if load:
        for loop in found:
            loop.load()
    return found


QUALIFY = []
START_NEXT = "loop.py start plan --name <issue>-<slug> or loop.py start build."
NO_OPEN = f"Refused: no loop is open here. Next: {START_NEXT}"
NO_LOOP = f"Open: no loop here. Next: {START_NEXT}"
NO_SUCH = "Refused: no such loop here. Next: loop.py status."


def lenient(loop):
    """The outcome and branch of a state, read without the full check; None
    when they cannot be read."""
    try:
        data = read_plain(loop.path("state.json"), MAX_STATE)
        st = json.loads(data.decode("utf-8")) if data else None
    except (Exit, OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(st, dict):
        return None
    outcome, branch = st.get("outcome"), st.get("branch")
    if not (is_type(outcome, str) and outcome in OUTCOMES and is_type(branch, str)):
        return None
    plan_loop = st.get("plan_loop")
    name = plan_loop.get("name") if isinstance(plan_loop, dict) else None
    plan_loop = name if is_type(name, str) else ""
    finished = isinstance(st.get("finished"), dict)
    return {
        "outcome": outcome,
        "branch": branch,
        "plan_loop": plan_loop,
        "finished": finished,
        "rounds": len(st["rounds"]) if isinstance(st.get("rounds"), list) else 0,
        "agents": st["agents"] if is_type(st.get("agents"), str) else "kit",
    }


def left_out(loops, args):
    """One notice per other loop whose state cannot be read; stderr beside --json."""
    for lp in loops:
        rel = show_path(lp.rel)
        say(
            f"note: {rel}/state.json is not a readable loop state and is left out; "
            f"move the folder {rel} away when it is not needed.",
            err=getattr(args, "json", False),
        )


def pick(ctx, args, command):
    """The loop a command means. Only that loop's state is checked in full; the
    others are read for their outcome and branch, and one that cannot be read
    is left out with a notice. With nothing unfinished, status and leftovers
    take the build loop of the checked-out branch; the newest state decides
    only when the branch has none."""
    found = scan(ctx, load=False)
    if len(found) > 1:
        QUALIFY.append(True)
    kind, name = getattr(args, "kind", None), getattr(args, "name", None)
    if kind or name:
        found = [
            lp
            for lp in found
            if (not kind or lp.kind == kind) and (not name or lp.name == name)
        ]
        if not found:
            raise Exit(2, NO_SUCH)
        if len(found) == 1:
            return chosen(found[0])
    seen = {lp: lenient(lp) for lp in found}
    damaged = [lp for lp in found if seen[lp] is None]
    found = [lp for lp in found if seen[lp]]
    own = [
        lp
        for lp in found
        if ctx.branch and lp.kind == "build" and seen[lp]["branch"] == ctx.branch
    ]
    if own:
        found = [lp for lp in found if lp.kind == "plan" or lp in own]
    unfinished = [lp for lp in found if seen[lp]["outcome"] in UNFINISHED]
    loop = None
    if len(unfinished) == 1:
        loop = unfinished[0]
    elif len(unfinished) > 1:
        left_out(damaged, args)
        names = ", ".join(f"{lp.kind} {lp.name}" for lp in unfinished)
        raise Exit(
            2,
            f"Refused: more than one loop is open ({names}). "
            "Next: the same command with --kind and --name.",
        )
    elif command in ("status", "leftovers", "settle", "finish") and found:
        # the branch's own build first: a file time moves with a copied folder
        # or a clock that steps back, so it decides only among the rest
        loop = max(own or found, key=lambda lp: lp.mtime())
    elif command == "resume" and own:
        # a loop a stop rule ended can be resumed; cmd_resume refuses the rest
        loop = max(own, key=lambda lp: lp.mtime())
    if loop is None:
        for lp in damaged:
            lp.load()  # nothing else is meant: the damaged loop may be the one
        raise (
            Exit(0, NO_LOOP) if command in ("status", "leftovers") else Exit(2, NO_OPEN)
        )
    left_out(damaged, args)
    return chosen(loop)


def chosen(loop):
    loop.load()
    if QUALIFY:
        QUALIFY.append((loop.kind, loop.name))
    return loop


QUALIFIED = re.compile(
    r"(loop\.py (?:brief|save|round|status|diagnosed|resume|accept|abandon|settle"
    r"|leftovers|close|finish))"
    r"(?![\w-])"
)


def qualify_next(text):
    """The text after "Next: ", its commands naming the loop when there are two."""
    if len(QUALIFY) < 2:
        return text
    kind, name = QUALIFY[-1]
    return QUALIFIED.sub(lambda m: f"{m.group(1)} --kind {kind} --name {name}", text)


def qualify(line):
    """With more than one loop folder, every Next: command names its loop."""
    if " Next: " not in line:
        return line
    head, tail = line.split(" Next: ", 1)
    return f"{head} Next: {qualify_next(tail)}"


def check_branch(loop):
    st = loop.st
    if loop.kind == "build" and loop.ctx.branch != st["branch"]:
        mine = show_branch(st["branch"])
        other = show_branch(loop.ctx.branch) if loop.ctx.branch else "no branch"
        raise Exit(
            2,
            f"Refused: this loop is for {mine}, {other} is checked out. "
            f"Next: check out {mine}, or loop.py start build here.",
        )
