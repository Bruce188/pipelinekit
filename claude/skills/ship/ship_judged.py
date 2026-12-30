"""The judged gate of ship.py: the build was judged before the acceptance test.

It reads the judge loop's record, docs/loops/<slug of the branch>/build/state.json,
and never imports or runs loop.py. The switch-line rule and the cleaning rule
below are copies of the judge loop's (loop_start.py and loop_text.py); a test runs
the loop's switch_cases.json against this copy. The switch parser is kept whole,
every key, although the gate reads only `Judge loop`: a trimmed copy would
no longer read a file the way the loop does, and the parity test could not hold it.
"""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import unicodedata
from pathlib import Path

from ship_base import *

# The schemas of a judge loop this gate reads; SCHEMAS in loop_text.py. In the
# second one each item says what it is about.
JUDGE_SCHEMAS = (1, 2)
SERIOUS = ("correctness", "security", "money")
ABOUTS = (*SERIOUS, "other")
ROLES = (
    "general",
    "correctness",
    "security",
    "tests",
    "operations",
    "user-experience",
    "scope",
)
# The judges the judge loop adds to a panel; its EXTRA_ROLES.
EXTRA_ROLES = ("codex", "strongest")
UNFINISHED = ("open", "stalled", "ask", "blocked", "spent")
FINISHED = ("done", "budget", "accepted", "abandoned", "skip")
OUTCOMES = UNFINISHED + FINISHED
MAX_SWITCH_ROUNDS = 20
STOP_RULES = (
    "no-serious",
    "all-nits",
    "two-dry",
    "docs-only",
    "growth",
    "round-cap",
    "combined-final",
)
MAX_GROWTH = 100_000
MAX_STATE = 5 * 1024 * 1024
MAX_TEXT_FILE = 1024 * 1024
LIMIT = 300
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
COMMIT = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
PLAIN_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+@-]{0,79}")
BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")
STATE_TYPES = {
    "kind": str,
    "branch": str,
    "base": str,
    "outcome": str,
    "commit": str,
    "budget": int,
    "panel": list,
    "panel_forced": str,
    "switches": list,
    "agents": str,
    "rounds": list,
    "items": dict,
    "skip": dict,
}

# ---------------------------------------------------------------- text


def clean(text, limit=LIMIT):
    """One line of characters that show (the rule of clean() in loop_text.py)."""
    out = []
    for ch in unicodedata.normalize("NFC", str(text)[: limit * 8]):
        kind = unicodedata.category(ch)
        if kind[0] in "CZ" or ch in BLANK:
            out.append(" ")
        elif kind not in ("Mn", "Me"):
            out.append(ch)
    return " ".join("".join(out).split())[:limit]


def show_branch(name):
    return name if PLAIN_BRANCH.fullmatch(name or "") else "another branch"


# ---------------------------------------------------------------- switch lines

SWITCH = re.compile(
    r"(judge loop|judge rounds|judge budget|judge rules off|judge growth|judges"
    r"|high risk|second family|stacks|owner decides|final round):[ \t]*(.*?)[ \t]*",
    re.I | re.A,
)
KEYS = {
    "judge loop": "Judge loop",
    "judge rounds": "Judge rounds",
    "judge budget": "Judge budget",
    "judge rules off": "Judge rules off",
    "judge growth": "Judge growth",
    "judges": "Judges",
    "high risk": "High risk",
    "second family": "Second family",
    "stacks": "Stacks",
    "owner decides": "Owner decides",
    "final round": "Final round",
}
# A kind of item an "Owner decides:" line names: one word, as money or
# public-text; "none" is what a judge tags any other item with.
OWNER_KIND = re.compile(r"[a-z][a-z0-9-]{0,29}")
# A Judge budget line: weighted tokens as 2.5M, 800k or 3000000, from 10k to
# 1000M, read as parse_tokens in the judge loop's loop_budget.py reads it.
BUDGET_TOKENS = re.compile(r"(\d{1,10})(?:\.(\d{1,3}))?([kKmM]?)", re.A)
BUDGET_UNITS = {"": 1, "k": 1000, "m": 1000 * 1000}
MIN_BUDGET_TOKENS = 10_000
MAX_BUDGET_TOKENS = 1_000_000_000
FENCE = re.compile(r"( {0,3})(`{3,}|~{3,})(.*)")
LIST_ITEM = re.compile(r"( {0,3})([-*+]|\d{1,9}\.)( +)(.*)")
HTML_OPEN = re.compile(r" {0,3}<([A-Za-z][A-Za-z0-9-]*)(\s[^>]*)?>")
RAW_TAGS = frozenset(("pre", "script", "style", "textarea"))
BLOCK_OPEN = re.compile(r" {0,3}</?([A-Za-z][A-Za-z0-9]*)(?=[ \t>]|/>|$)")
BLOCK_NAMES = (
    "address article aside base basefont blockquote body caption center col "
    "colgroup dd details dialog dir div dl dt fieldset figcaption figure footer "
    "form frame frameset h1 h2 h3 h4 h5 h6 head header hr html iframe legend li "
    "link main menu menuitem nav noframes ol optgroup option p param search "
    "section summary table tbody td tfoot th thead title tr track ul"
)
BLOCK_TAGS = frozenset(BLOCK_NAMES.split())


def budget_tokens(text):
    """An amount of weighted tokens, as 2.5M, 800k or 3000000; None: not one."""
    m = BUDGET_TOKENS.fullmatch(text or "")
    if not m:
        return None
    whole, part, unit = m.groups()
    if part and not unit:
        return None
    scale = BUDGET_UNITS[unit.lower()]
    value = int(whole) * scale
    if part:
        value += int(part.ljust(3, "0")) * scale // 1000
    return value if MIN_BUDGET_TOKENS <= value <= MAX_BUDGET_TOKENS else None


def switch_value(key, value):
    """The value of a switch line and the names it dropped; None: not valid."""
    if key in ("Judge loop", "Stacks"):
        return ("off" if value.lower() == "off" else None), []
    if key == "Judge budget":
        return budget_tokens(value), []
    if key == "Judge rounds":
        if re.fullmatch(r"\d{1,2}", value) and 1 <= int(value) <= MAX_SWITCH_ROUNDS:
            return int(value), []
        return None, []
    if key == "Judge growth":
        if re.fullmatch(r"\d{1,6}", value) and 1 <= int(value) <= MAX_GROWTH:
            return int(value), []
        return None, []
    if key == "High risk":
        # ship's `listed` reading: lowercased, no backticks, commas or spaces
        paths = re.split(r"[,\s]+", value.lower().replace("`", ""))
        return ([p for p in paths if p] or None), []
    if key == "Second family":
        return ("codex" if value.lower() == "codex" else None), []
    if key == "Final round":
        value = value.lower()
        return (value if value in ("full", "combined") else None), []
    names = (*STOP_RULES, "all") if key == "Judge rules off" else ROLES
    kept, dropped = [], []
    for name in value.split(","):
        name = name.strip().lower()
        if key == "Owner decides":
            known = bool(OWNER_KIND.fullmatch(name)) and name != "none"
        else:
            known = name in names
        if not known:
            dropped.append(name)
        elif name not in kept:
            kept.append(name)
    return (kept or None), dropped


def parse_switches(text):
    """Every switch line of a Markdown text: (key, value, line number, dropped)."""
    found = []
    fence = comment = None
    tag = None
    list_col = None
    for number, line in enumerate(text.split("\n"), 1):
        line = line.removesuffix("\r")
        if fence:
            m = FENCE.fullmatch(line)
            closes = m and m.group(2)[0] == fence[0] and len(m.group(2)) >= len(fence)
            if closes and not m.group(3).strip():
                fence = None
            continue
        if comment:
            if "-->" in line:
                comment = None
            continue
        if tag:
            ends = f"</{tag}" in line.lower() if tag in RAW_TAGS else not line.strip()
            if ends:
                tag = None
            continue
        if not line.strip():
            continue
        m = FENCE.fullmatch(line)
        if m and not (m.group(2)[0] == "`" and "`" in m.group(3)):
            fence = m.group(2)
            continue
        if "<!--" in line:
            if "-->" not in line.split("<!--", 1)[1]:
                comment = True
            continue
        m = BLOCK_OPEN.match(line)
        if m and m.group(1).lower() in BLOCK_TAGS:
            tag = m.group(1).lower()
            continue
        m = HTML_OPEN.match(line)
        if m and (m.group(1).lower() in RAW_TAGS or not line[m.end() :].strip()):
            name = m.group(1).lower()
            if name not in RAW_TAGS or f"</{name}" not in line.lower():
                tag = name
            continue
        indent = len(line) - len(line.lstrip(" "))
        if list_col is not None and indent >= list_col:
            continue
        if line.startswith("\t") or indent >= 4:
            list_col = None
            continue
        content = line
        m = LIST_ITEM.fullmatch(line)
        if m:
            spaces = len(m.group(3)) if len(m.group(3)) <= 4 else 1
            list_col = len(m.group(1)) + len(m.group(2)) + spaces
            if spaces < len(m.group(3)):
                continue  # five spaces or more: code inside the item
            content = m.group(4)
        else:
            list_col = None
            content = line.lstrip(" ")
        if any(
            unicodedata.category(ch)[0] == "C"
            or ch in BLANK
            or (unicodedata.category(ch)[0] == "Z" and ch != " ")
            for ch in content.replace("\t", " ")
        ):
            continue
        m = SWITCH.fullmatch(content)
        if not m:
            continue
        key = KEYS[m.group(1).lower()]
        value, dropped = switch_value(key, m.group(2))
        found.append((key, value, number, dropped))
    return found


# ---------------------------------------------------------------- files


def read_plain(path, limit):
    """The bytes of a regular file of at most `limit` bytes; None when missing.

    A link, a folder, a file of another type or a larger file gives False. The
    file is opened without waiting, so a named pipe cannot hold the gate up.
    """
    if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
        return False
    try:
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, os.O_RDONLY | flags)
    except FileNotFoundError:
        return None
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return False
        data = os.read(fd, limit + 1)
    except OSError:
        return False
    finally:
        os.close(fd)
    return data if len(data) <= limit else False


READ_FIX = "make it a readable regular file or remove it"


def cannot_read(name, why):
    return f"cannot read {name} ({why})"


def read_policy(path, limit=MAX_TEXT_FILE):
    """(text, why) of a CLAUDE.md: text None and why '' when there is none.

    Both the policy gate and the judged gate read a CLAUDE.md through this. A
    link is followed, as Claude Code follows it. The file is opened without
    waiting, so a named pipe or a device at the end of the path cannot hold the
    gate up; anything but a regular file of at most `limit` bytes, or a link to
    nothing, gives the reason in `why`.
    """
    # The type first: opening a device can do something (a tape rewinds), and a
    # cloned checkout decides where its CLAUDE.md link points.
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        return None, "a link to a missing file" if os.path.islink(path) else ""
    except OSError as exc:
        return None, (exc.strerror or type(exc).__name__).lower()
    if stat.S_ISDIR(mode):
        return None, "a folder, not a file"
    if stat.S_ISFIFO(mode):
        return None, "a named pipe, not a regular file"
    if not stat.S_ISREG(mode):
        return None, "not a regular file"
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
        return None, f"larger than {limit // (1024 * 1024)} MB"
    return b"".join(chunks).decode("utf-8", "replace"), ""


def user_file():
    """The user-level CLAUDE.md and the name it is shown by."""
    home = os.environ.get("CLAUDE_HOME")
    if home:
        return Path(home) / "CLAUDE.md", "$CLAUDE_HOME/CLAUDE.md"
    return Path(
        os.path.expanduser("~")
    ) / ".claude" / "CLAUDE.md", "~/.claude/CLAUDE.md"


def base_blob(repo, spec):
    """The bytes of a file on the base branch as git keeps them; None without one.

    Read raw: the output of try_git is stripped, which would move line numbers
    and turn an indented code line into a switch line.
    """
    try:
        done = subprocess.run(
            ["git", "cat-file", "blob", spec],
            cwd=repo.root,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def base_texts(repo, base):
    """(file, text, why) of each project CLAUDE.md on the base branch as the
    remote has it. Both the policy gate and the judged gate read them through
    this, with the limit read_policy keeps: a larger file comes with text None
    and `why`. The policy gate then stops, as it may hold the opt-out line; the
    judged gate leaves it out, so a `Judge loop: off` in it does not count."""
    if not base:
        return
    ref = f"refs/remotes/{repo.remote}/{base}"
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        data = base_blob(repo, f"{ref}:{rel}")
        if data is None:
            continue
        if len(data) > MAX_TEXT_FILE:
            yield rel, None, f"larger than {MAX_TEXT_FILE // (1024 * 1024)} MB"
        else:
            yield rel, data.decode("utf-8", "replace"), ""


def switch_sources(repo, base):
    """(sources, why): the texts switch lines count in, as (file, text, where),
    and why the user-level file cannot be read ('' when it can, or is not there).

    The project's files count on the base branch as the remote has it, then the
    user-level file, read as the policy gate reads it (read_policy)."""
    on = f" on {show_branch(base)}"
    sources = [(rel, text, on) for rel, text, _ in base_texts(repo, base) if text]
    path, shown = user_file()
    text, why = read_policy(path)
    if text:
        sources.append((shown, text, ""))
    return sources, cannot_read(shown, why) if why else ""


def off_line(repo, base):
    """(where `Judge loop: off` stands, why the user-level file cannot be read).

    Each is '' when there is nothing to say.

    The project's files count on the base branch as the remote has it, never in
    the checkout, so a branch cannot switch the judge off for its own pull
    request; without a base only the user-level file is read.
    """
    sources, unread = switch_sources(repo, base)
    for rel, text, on in sources:
        for key, value, number, _ in parse_switches(text):
            if key == "Judge loop" and value == "off":
                return f"{rel}:{number}{on}", ""
    return "", unread


# ---------------------------------------------------------------- the record


class Unreadable(Exception):
    """The record is there but is not one this gate can read."""


def items_ok(items):
    for item in items.values():
        if not isinstance(item, dict):
            return False
        settled = item.get("settled")
        if not (
            isinstance(item.get("open"), bool)
            and isinstance(item.get("kind"), str)
            and isinstance(settled, dict)
        ):
            return False
        if settled and not is_int(settled.get("raised_again")):
            return False
        if not isinstance(item.get("owner_kind", ""), str):
            return False
    return True


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def skip_ok(st):
    skip = st["skip"]
    if st["outcome"] != "skip":
        return True
    return (
        isinstance(skip.get("reason"), str)
        and all(is_int(skip.get(k)) and skip[k] >= 0 for k in ("files", "lines"))
        and isinstance(skip.get("user_ok"), bool)
    )


def tier3_ok(t3):
    """The T3 record: empty, or the round that called T3 and why."""
    if not isinstance(t3, dict):
        return False
    return not t3 or (
        is_int(t3.get("round"))
        and t3["round"] >= 1
        and isinstance(t3.get("reasons"), list)
        and all(isinstance(reason, str) for reason in t3["reasons"])
    )


def new_fields_ok(st):
    """The fields of schema 2, by the rule of new_fields_ok in loop_state.py; the
    shapes that function finds checked are checked here too."""
    if st["schema"] != 2:
        return True
    later, accepted = st.get("later", []), st.get("accepted_open", {})
    extra = st.get("extra", {"round": 1, "why": "t3"})
    if not isinstance(later, list):
        return False
    entries = [*st["items"].values(), *later]
    return (
        all(isinstance(e, dict) and e.get("about") in ABOUTS for e in entries)
        and all(
            isinstance(rnd, dict)
            and isinstance(rnd.get("serious"), list)
            and all(isinstance(key, str) for key in rnd["serious"])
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
        and is_int(extra["round"])
        and extra["round"] >= 1
        and extra["why"] in ("money", "t3")
        and tier3_ok(st.get("tier3", {}))
    )


def is_accepted(st, key):
    """True while an open item is what the user took with the work: raised again
    as blocking, or about another serious thing, it is open again."""
    took, item = st.get("accepted_open", {}).get(key), st["items"][key]
    if not took or (item["kind"] == "blocking" and took["kind"] != "blocking"):
        return False
    return item["about"] == "other" or item["about"] == took["about"]


def serious_open(st):
    """The items that wait for the user: open, not accepted, and blocking or about
    correctness, security or money; in schema 1 the open blocking ones."""
    return [
        key
        for key, item in st["items"].items()
        if effective_open(item)
        and (item["kind"] == "blocking" or item.get("about") in SERIOUS)
        and not (st["schema"] == 2 and is_accepted(st, key))
    ]


def t3_left(st):
    """True while T3 has a case from the newest round and has not read."""
    return st.get("tier3", {}).get("round") == len(st["rounds"])


def load_state(data):
    """The record as a dict; Unreadable when it is not one; None: another schema."""
    try:
        st = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise Unreadable from exc
    return checked(st)


def checked(st):
    """A record as it was read, once each field fits; as load_state gives it."""
    if not isinstance(st, dict) or not is_int(st.get("schema")):
        raise Unreadable
    if st["schema"] not in JUDGE_SCHEMAS:
        return None
    for key, kind in STATE_TYPES.items():
        value = st.get(key)
        if not (is_int(value) if kind is int else isinstance(value, kind)):
            raise Unreadable
    if st["kind"] not in ("plan", "build"):
        raise Unreadable
    if not (items_ok(st["items"]) and skip_ok(st)):
        raise Unreadable
    if not all(isinstance(entry, dict) for entry in st["switches"]):
        raise Unreadable
    if not new_fields_ok(st):
        raise Unreadable
    # a new loop ends as blocked, or takes the user's yes, while one is open
    ended = st["outcome"] in ("done", "budget", "accepted")
    if st["schema"] == 2 and ended and serious_open(st):
        raise Unreadable
    return st


def effective_open(item):
    return item["open"] and (
        not item["settled"] or bool(item["settled"]["raised_again"])
    )


def open_items(st):
    """Items still open, including settled ones only when raised again."""
    return {key: it for key, it in st["items"].items() if effective_open(it)}


def open_counts(st):
    items = open_items(st).values()
    return len(items), sum(1 for it in items if it["kind"] == "blocking")


def loop_owner_kinds(st):
    """The kinds of the loop's Owner decides: line; None when the entry is not
    a list of text."""
    for entry in st["switches"]:
        if entry.get("key") == "Owner decides":
            value = entry.get("value")
            ok = isinstance(value, list) and all(isinstance(k, str) for k in value)
            return value if ok else None
    return []


def base_owner_kinds(repo, base):
    """The kinds of the Owner decides: line where the switch lines count; the
    first valid line wins, as it does when a loop starts."""
    for _, text, _ in switch_sources(repo, base)[0]:
        for key, value, _, _ in parse_switches(text):
            if key == "Owner decides" and value is not None:
                return list(value)
    return []


def open_follow_ups(st):
    """Open items and later items the owner has not settled."""
    for key, it in sorted(st["items"].items()):
        if effective_open(it):
            role, _, item_id = key.partition(":")
            yield role, item_id, it
    for entry in st.get("later") or []:
        # Older settle --done records predate the decided flag.
        if not isinstance(entry, dict) or entry.get("done") is True:
            continue
        if not entry.get("decided"):
            yield entry.get("role"), entry.get("id"), entry


def owner_waits(st, kinds, every=False):
    """With every, hold even untagged items for a loop started before the line."""
    out = []
    for role, item_id, it in open_follow_ups(st):
        if every or it.get("owner_kind") in kinds:
            kind = clean(it.get("owner_kind") or "untagged")
            out.append(f"[{clean(role)} {clean(item_id)}] ({kind})")
    return out


def follow_up_issues(st):
    """Issues the pull request must list, or None until finish lists each one.
    One issue may hold several items (a checklist from leftovers --file --one)."""
    issues = [it.get("issue") for _, _, it in open_follow_ups(st)]
    if not issues:
        return []
    finished = st.get("finished")
    reported = finished.get("issues") if isinstance(finished, dict) else None
    if not isinstance(reported, list):
        return None
    if not all(is_int(n) and n > 0 for n in issues + reported):
        return None
    if not set(issues).issubset(reported):
        return None
    return list(dict.fromkeys(issues))


def settled_counts(st):
    settled = [
        it
        for it in st["items"].values()
        if it["settled"] and not it["settled"]["raised_again"]
    ]
    return len(settled), sum(1 for it in settled if it["kind"] == "blocking")


def linked(root, name):
    """True when a level of the record's path, the record included, is a link."""
    path = root
    for part in ("docs", "loops", name, "build", "state.json"):
        path = path / part
        try:
            if stat.S_ISLNK(os.lstat(path).st_mode):
                return True
        except OSError:
            return False
    return False


# ---------------------------------------------------------------- the gate


def judged(state, detail, stop=False):
    return gate("judged", state, detail, stop=stop)


def size_since(repo, span):
    """('3 files, 140 lines since', ''), or ('', why git failed).

    The size of the commits in `span`: the branch's own, without those merged in
    from the base. A file counts once; its lines are added up over the commits.
    """
    rc, out, err = repo.try_git(
        "log",
        "--numstat",
        "--format=",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        *span,
    )
    if rc:
        return "", clean(git_said(err or out, rc))
    files, lines = set(), 0
    for row in out.splitlines():
        parts = row.split("\t", 2)
        if len(parts) < 3:
            continue
        files.add(parts[2])
        lines += sum(int(n) for n in parts[:2] if n.isdigit())
    return f"{count(len(files), 'file')}, {count(lines, 'line')} since", ""


def judged_by(st):
    """Who gave the last 10: the combined judges and the extras of a combined
    last round, else the loop's panel. The record is untrusted: any other shape
    gives the panel count."""
    last = st["rounds"][-1] if st["rounds"] else None
    if not (
        isinstance(last, dict)
        and last.get("panel") == "combined"
        and isinstance(last.get("scores"), dict)
    ):
        return count(len(st["panel"]), "judge")
    scores = last["scores"]
    rest = [name for name in scores if name not in EXTRA_ROLES]
    # only the known names of the panel; it may hold anything
    extra = [
        name
        for name in st["panel"]
        if isinstance(name, str) and name in EXTRA_ROLES and name in scores
    ]
    names = [count(len(rest), "combined judge"), *dict.fromkeys(extra)]
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"


def pass_reason(st, sha, before):
    outcome = st["outcome"]
    at = (
        f"{short(sha)} ({count(before, 'commit')} before the head)"
        if before
        else short(sha)
    )
    if outcome == "done":
        rounds = count(len(st["rounds"]), "round")
        return f"done, 10 from {judged_by(st)} in {rounds} on {at}"
    if outcome == "budget":
        left, _ = open_counts(st)
        stop = st.get("stop")
        if (
            isinstance(stop, dict)
            and stop.get("rule") in STOP_RULES
            and stop.get("round") == len(st["rounds"])
        ):
            return (
                f"stopped early by {stop['rule']} after round {stop['round']}, "
                f"{count(left, 'item')} left, on {at}"
            )
        return f"budget used, {count(left, 'item')} left, on {at}"
    if outcome == "accepted":
        left, blocking = open_counts(st)
        counts = f"{blocking} blocking"
        if st["schema"] == 2:
            serious = sum(it["about"] in SERIOUS for it in open_items(st).values())
            counts += f", {serious} about correctness, security or money"
        return (
            f"accepted by the user in round {len(st['rounds'])} of {st['budget']} "
            f"with {count(left, 'item')} left ({counts}), on {at}"
        )
    skip = st["skip"]
    asked = ", user asked" if skip["user_ok"] else ""
    return (
        f"skipped on {at} ({count(skip['files'], 'file')}, "
        f"{count(skip['lines'], 'line')}{asked}): {clean(skip['reason'])}"
    )


def came_from(data):
    """'imported from <account>, ...' for a record `ship.py import` stored, or ''."""
    stamp = data.get("imported")
    if not isinstance(stamp, dict):
        return ""
    who, made, when = (stamp.get(k) for k in ("account", "made_in", "exported_at"))
    return f"imported from {clean(who, 40)}, {clean(made, 20)}, {clean(when, 20)}"


def additions(st):
    out = [came_from(st)] if came_from(st) else []
    n, blocking = settled_counts(st)
    if n:
        out.append(f"{n} settled ({blocking} blocking)")
    if st["panel_forced"] in ("single", "full"):
        out.append(f"panel forced: --panel {st['panel_forced']}")
    for entry in st["switches"]:
        value = entry.get("value")
        if entry.get("key") == "Judge rounds" and is_int(value):
            out.append(f"Judge rounds: {value}")
            break
    if st["agents"] == "fallback":
        out.append("agents: fallback")
    return out


def base_mismatch(st, base):
    """The reason when the record was made against another base, or ''."""
    if not base or st["base"] == base or st["outcome"] not in OUTCOMES:
        return ""
    was, now = show_branch(clean(st["base"])), show_branch(base)
    if st["outcome"] == "skip":
        return (
            f"skipped against {was}, the pull request goes to {now}: loop.py skip "
            f"again with --base {now}"
        )
    head = f"judged against {was}, the pull request goes to {now}"
    if st["outcome"] in UNFINISHED:
        return (
            f"{head}: /judge-loop (loop.py abandon, then loop.py start build "
            f"--base {now})"
        )
    return f"{head}: /judge-loop (loop.py start build --base {now})"


# Why a loop that waits for the owner stopped, for the owner's issue.
STOP_WHY = {
    "ask": "Its score stopped rising: the owner decides how to go on.",
    "blocked": "A blocking item was still open after its last round.",
    "spent": "It used its token budget: the owner resumes or accepts it.",
}


def stop_why(st):
    """Why this loop waits for the owner. A new loop is also blocked by an item
    about correctness, security or money, by a judge that has not read, or, with
    neither, until the owner says how it goes on."""
    why = STOP_WHY[st["outcome"]]
    if st["schema"] == 1:
        return why
    if st["outcome"] == "blocked":
        why = "The owner resumes or accepts it."
        if serious_open(st):
            why = (
                "An item that is blocking or about correctness, security or money "
                "is still open."
            )
    if t3_left(st):
        why += " The strongest judge was called and has not read the work."
    return why


# A row of changes.md, as the judge loop writes it; and an issue number.
ROW = re.compile(
    r"- r([0-9]{1,4}) \[([a-z-]+) ([A-Z][A-Za-z0-9_-]{0,19})\] "
    r"(fixed|answered|owner): \S.*"
)
ISSUE_NUMBER = re.compile(r"(?<![\w&])#\d{1,9}\b")
NOTES = ("changes.md", "leftovers/all.md", "questions.md")
# A builder's followup: row of changes.md and the (#N) that files it; copies of
# the judge loop's FOLLOWUP_ROW and FILED (loop_issues.py).
LIST_MARK = r"(?:[-*+]|[0-9]{1,3}[.)])\s+"
FOLLOWUP_ROW = re.compile(
    rf"\s*(?:{LIST_MARK})?"
    r"(?:r[0-9]{1,4}\s+)?(?:\[[^\]]{1,60}\]\s+)?\**follow[- ]?up\**:\**\s*\S.*",
    re.I,
)
FILED = re.compile(r"\(#([1-9][0-9]*)\)")
# The lines of questions.md, copies of the judge loop's Q_LINE, LATER_LINE and
# ISSUE_LINE (loop_issues.py); a test holds them equal.
MARK = r"(?:[-*]\s+)?"
Q_LINE = re.compile(MARK + r"Q[0-9]{0,3}:\s*\S.*")
LATER_LINE = re.compile(MARK + r"Later[0-9]{0,3}:\s*\S.*")
ISSUE_LINE = re.compile(MARK + r"Issue[0-9]{0,3}:\s*#([0-9]{1,9})\b.*")
# The issue a branch is for: feat/12-thing is for #12.
BRANCH_ISSUE = re.compile(r"[A-Za-z]+/([0-9]{1,9})(?:[-_]|$)")


def is_issue(value):
    return is_int(value) and value > 0


def unfiled_laters(lines):
    """[(number, Q line)] of the questions of questions.md with more `Later:`
    lines than `Issue:` lines, entries cut as the judge loop's question_entries
    cuts them; the Q line is '' for text before the first Q:."""
    entries = []  # [laters, issues, Q line] per entry
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if Q_LINE.fullmatch(line):
            entries.append([0, 0, line])
            continue
        if not entries:
            entries.append([0, 0, ""])
        if ISSUE_LINE.fullmatch(line):
            entries[-1][1] += 1
        elif LATER_LINE.fullmatch(line):
            entries[-1][0] += 1
    return [(n, q) for n, (later, issue, q) in enumerate(entries, 1) if later > issue]


def unfiled(root, folder, st, skip=()):
    """([names], problem): what a finished loop leaves open without an issue.

    These are the follow-ups the judge loop's `leftovers` lists, as far as ship
    reads them: an item still open when the loop ended, an owner row (the last
    row of an item in changes.md is `owner:`), a later item (followups.md), a
    builder's `followup:` row, and a decision for later (a `Later:` line in
    questions.md). An item or later item is filed when the record holds its
    issue number (`leftovers --file`, `settle --issue N`) or a line of
    changes.md or leftovers/all.md names it (`[role id]` or `role id`) next to
    an issue number; an owner row settled with `--done`, and a later item done,
    need none; a followup: row carries its `(#N)`, a decision for later an
    `Issue: #N` line under its question. Left out: a question still without an
    answer (the loop asks it before a brief), and the plan loop's issues, which
    are filed already. The numbers in `skip` (the branch's issue, the pull
    request) do not file anything: a row that names them is not a filing.
    """
    texts = {}
    for name in NOTES:
        data = read_plain(root / folder / name, MAX_TEXT_FILE)
        if data is False:
            return [], f"{folder}/{name} is not a readable file: {READ_FIX}"
        text = (data or b"").decode("utf-8", errors="replace")
        texts[name] = text.replace("\r\n", "\n").split("\n") if data else []
    lines = texts["changes.md"] + texts["leftovers/all.md"]
    last = {}  # the last row of each item in changes.md, as the loop reads it
    for line in texts["changes.md"]:
        m = ROW.fullmatch(line.rstrip())
        if m:
            key, rnd = (m.group(2), m.group(3)), int(m.group(1))
            if rnd >= last.get(key, (0, ""))[0]:
                last[key] = (rnd, m.group(4))
    wanted = {}  # (role, id): the issue number the record holds, or 0
    for key, it in open_items(st).items():
        role, _, item_id = key.rpartition(":")
        wanted[(role, item_id)] = it.get("issue", 0)
    for (role, item_id), (_, kind) in last.items():
        it = st["items"].get(f"{role}:{item_id}")
        if kind != "owner" or (role, item_id) in wanted:
            continue
        settled = it.get("settled") if it else None
        if it and not effective_open(it) and settled and settled.get("done") is True:
            continue
        wanted[(role, item_id)] = it.get("issue", 0) if it else 0
    for entry in st.get("later") or []:
        if not isinstance(entry, dict) or entry.get("done") is True:
            continue
        role, item_id = entry.get("role"), entry.get("id")
        if isinstance(role, str) and isinstance(item_id, str):
            wanted.setdefault((role, item_id), entry.get("issue", 0))
    numbered = [
        line
        for line in lines
        if any(int(m.group()[1:]) not in skip for m in ISSUE_NUMBER.finditer(line))
    ]
    left = []
    for (role, item_id), issue in sorted(wanted.items()):
        if is_issue(issue):
            continue
        said = f"{role} {item_id}" if role else item_id
        name = re.compile(rf"(?<![\w-]){re.escape(said)}(?![\w-])")
        if not any(name.search(line) for line in numbered):
            left.append(clean(f"[{said}]", 60))
    for line in texts["changes.md"]:
        if FOLLOWUP_ROW.fullmatch(line.rstrip()) and not FILED.search(line):
            left.append(f"followup row: {clean(line.strip(), 60)}")
    for n, q in unfiled_laters(texts["questions.md"]):
        said = f' ("{clean(q, 40)}")' if q else ""
        left.append(f"decision for later: question {n}{said}")
    return left, ""


def unfiled_detail(folder, left):
    return (
        f"the judge loop {folder} ended with {count(len(left), 'item')} that "
        f"{'has' if len(left) == 1 else 'have'} no issue ({', '.join(left)}): "
        "file them with /judge-loop (loop.py leftovers --file), or write each "
        f"number (#N) next to it in {folder}/changes.md or leftovers/all.md "
        "(for a decision for later, an `Issue: #N` line under it in questions.md)"
    )


# Each of these changes how git reads a pathspec; GIT_LITERAL_PATHSPECS turns
# the :(icase) magic off, so a tracked record would go unseen.
PATHSPEC_VARS = (
    "GIT_LITERAL_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
)


LOOP_PATHSPEC = ":(icase)docs/loops"


def untrack_loops(root):
    return (
        f"git -C {shlex.quote(str(root))} rm -r --cached {shlex.quote(LOOP_PATHSPEC)}"
    )


def tracked_loops(repo, root):
    """`git ls-files` for docs/loops of the worktree at `root`, in any case, with
    the pathspec variables of the environment set aside for that one call."""
    saved = {k: os.environ.pop(k) for k in PATHSPEC_VARS if k in os.environ}
    try:
        return repo.try_git("-C", str(root), "ls-files", "-z", "--", LOOP_PATHSPEC)
    finally:
        os.environ.update(saved)


def judged_gate(repo, head, base, pr_number=None):
    """The build loop of the branch ended on this commit or one before it, or a
    skip record stands on the head; the judge loop is off; or why not."""
    where, unread = off_line(repo, base)
    if where:
        return judged("pass", f"off ({clean(where)})")
    if unread:
        # It may hold `Judge loop: off`: only the user can tell. The policy
        # gate, listed before this one, names the cause and the fix.
        why = "your user-level CLAUDE.md cannot be read and may say `Judge loop: off`"
        return judged("fail", f"{why}: see the policy gate", stop=True)
    name = slug(repo.branch)
    if not NAME.fullmatch(name):
        return judged(
            "fail", "the branch name cannot name a judge record: rename the branch"
        )
    folder = f"docs/loops/{name}/build"
    record = f"{folder}/state.json"
    move = f"move the folder {folder} away and judge again"
    if linked(repo.root, name):
        return judged(
            "fail",
            f"the judge record is reached through a link ({record}): "
            f"replace the link with a plain folder, then {move}",
        )
    rc, out, err = tracked_loops(repo, repo.root)
    if rc:
        return judged(
            "fail",
            "git ls-files could not say whether files under docs/loops are tracked: "
            f"{clean(git_said(err or out, rc))}",
        )
    if out:
        return judged(
            "fail",
            "files under docs/loops are tracked by git; the judge record must be a "
            f"local file: {untrack_loops(repo.root)}, then judge again",
        )
    data = read_plain(repo.root / record, MAX_STATE)
    if data is None:
        return judged(
            "fail",
            f"no judge record ({record}, in this checkout): run "
            "/judge-loop (loop.py start build), or loop.py skip --reason for a "
            "change with nothing to judge",
        )
    unreadable = f"not a readable judge record ({record}): {move}"
    try:
        if data is False:
            raise Unreadable
        st = load_state(data)
    except Unreadable:
        return judged("fail", unreadable)
    if st is None:
        return judged(
            "fail",
            f"the judge record {record} was written by another version of the kit: "
            "run the installer",
        )
    if st["kind"] != "build":
        return judged("fail", f"the record {record} is for a plan loop: {move}")
    if st["branch"] != repo.branch:
        return judged(
            "fail",
            f"the record {record} is for {show_branch(clean(st['branch']))}: {move}",
        )
    why = base_mismatch(st, base)
    if why:
        return judged("fail", why)
    skip = {pr_number} if is_issue(pr_number) else set()
    m = BRANCH_ISSUE.match(repo.branch)
    if m:
        skip.add(int(m.group(1)))
    return outcome_gate(repo, st, head, base, unreadable, folder, skip)


def outcome_gate(repo, st, head, base, unreadable, folder, skip=()):
    outcome, rounds = st["outcome"], len(st["rounds"])
    if outcome in ("open", "stalled"):
        n = rounds + 1 if outcome == "open" else rounds
        result = judged(
            "fail",
            f"judge loop {folder} not finished (round {n} of {st['budget']}): "
            "loop.py status",
        )
        result["running"] = True
        return result
    if outcome in ("ask", "blocked", "spent"):
        # spent: stopped at its token budget, for the user to resume or accept
        why = stop_why(st)
        result = judged(
            "fail",
            f"the judge loop {folder} is waiting for the user. "
            f"{why[:-1]} (loop.py status)",
            stop=True,
        )
        # a new loop waits over its serious items, not over a nit beside them
        new = st["schema"] == 2 and outcome == "blocked"
        result["owner_findings"] = serious_open(st) if new else list(open_items(st))
        result["owner_why"] = why
        return result
    if outcome == "abandoned":
        return judged(
            "fail", f"judge loop {folder} abandoned: /judge-loop (loop.py start build)"
        )
    if outcome not in OUTCOMES or not COMMIT.fullmatch(st["commit"]):
        return judged("fail", unreadable)
    # checked() already enforces serious_open for schema 2, including acceptances.
    if st["schema"] == 1 and outcome in ("done", "budget") and open_counts(st)[1]:
        return judged("fail", unreadable)  # the loop ends as blocked then
    kinds = loop_owner_kinds(st) if outcome in ("done", "budget") else []
    if kinds is None:
        return judged("fail", unreadable)
    stale = outcome in ("done", "budget") and any(
        k not in kinds for k in base_owner_kinds(repo, base)
    )
    waits = owner_waits(st, kinds, every=stale) if kinds or stale else []
    if waits:
        why = " and this loop started before it" if stale else ""
        result = judged(
            "fail",
            f"waits for the owner, as the project's Owner decides: line asks{why}: "
            f"{', '.join(waits)}. Ask the owner, then record the answer with "
            "/judge-loop (loop.py settle <role> <id> --note <why> --issue N or "
            "--done)",
            stop=True,
        )
        result["owner_findings"] = waits
        return result
    sha = st["commit"]
    if outcome == "skip":
        if sha != head:
            return judged(
                "fail",
                "new commits since the skip: judge them with /judge-loop (loop.py "
                "start build), or skip again if there is still nothing to judge",
            )
        return judged("pass", pass_reason(st, sha, 0))
    left, problem = unfiled(repo.root, folder, st, skip)
    if problem or left:
        return judged("fail", problem or unfiled_detail(folder, left))
    gone = (
        f"the judged commit {short(sha)} is no longer on this branch (rebased or "
        "amended): judge again"
    )
    if sha != head:
        rc, _, err = repo.try_git("merge-base", "--is-ancestor", sha, head)
        if rc == 1:
            return judged("fail", gone)
        if rc:
            return judged("fail", f"{gone} ({clean(git_said(err, rc))})")
    if base:
        ref = f"refs/remotes/{repo.remote}/{base}"
        rc, _, err = repo.try_git("merge-base", "--is-ancestor", sha, ref)
        if rc == 0:
            return judged(
                "fail",
                f"the judged commit {short(sha)} is already on {show_branch(base)}: "
                "judge the branch's own commits with /judge-loop (loop.py start "
                "build)",
            )
        if rc != 1:
            return judged(
                "fail",
                f"git merge-base could not place {short(sha)} against "
                f"{show_branch(base)}: {clean(git_said(err, rc))}",
            )
    before, extra = 0, additions(st)
    if sha != head:
        span = [f"{sha}..{head}"]
        if base:
            span.append(f"^refs/remotes/{repo.remote}/{base}")
        rc, out, err = repo.try_git("rev-list", "--count", *span)
        if rc:
            size, why = "", clean(git_said(err or out, rc))
        elif not out.isdigit():
            size, why = "", "git rev-list gave no count"
        else:
            size, why = size_since(repo, span)
        if why:
            return judged(
                "fail", f"git could not measure the commits since {short(sha)}: {why}"
            )
        before = int(out)
        extra.append(size)
    reason = "; ".join([pass_reason(st, sha, before), *extra])
    result = judged("pass", reason)
    if outcome == "budget" and kinds:
        result["followups"] = follow_up_issues(st)
    return result
