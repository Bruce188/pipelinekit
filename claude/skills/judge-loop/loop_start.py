"""Switch lines, the base, the size, the panel, the agents and start."""

# ruff: noqa: F403, F405
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

import loop_state
from loop_budget import *
from loop_state import *

# Switch lines -----------------------------------------------------------------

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
FENCE = re.compile(r"( {0,3})(`{3,}|~{3,})(.*)")
LIST_ITEM = re.compile(r"( {0,3})([-*+]|\d{1,9}\.)( +)(.*)")
HTML_OPEN = re.compile(r" {0,3}<([A-Za-z][A-Za-z0-9-]*)(\s[^>]*)?>")
# Raw HTML that runs to its closing tag; any other tag ends at a blank line.
RAW_TAGS = frozenset(("pre", "script", "style", "textarea"))
# The HTML block names of CommonMark: a line that opens or closes one of them
# starts raw HTML whatever follows on the line, up to the next blank line.
BLOCK_OPEN = re.compile(r" {0,3}</?([A-Za-z][A-Za-z0-9]*)(?=[ \t>]|/>|$)")
BLOCK_NAMES = (
    "address article aside base basefont blockquote body caption center col "
    "colgroup dd details dialog dir div dl dt fieldset figcaption figure footer "
    "form frame frameset h1 h2 h3 h4 h5 h6 head header hr html iframe legend li "
    "link main menu menuitem nav noframes ol optgroup option p param search "
    "section summary table tbody td tfoot th thead title tr track ul"
)
BLOCK_TAGS = frozenset(BLOCK_NAMES.split())


def switch_value(key, value):
    """The value of a switch line and the names it dropped; None: not valid."""
    if key in ("Judge loop", "Stacks"):
        return ("off" if value.lower() == "off" else None), []
    if key == "Judge budget":
        return parse_tokens(value), []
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


def markdown_lines(text):
    """(line number, text) of each Markdown line outside code, comments and HTML
    blocks; a list item gives its text. A line with a control character or an
    odd blank is left out."""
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
        yield number, content


def parse_switches(text):
    """Every switch line of a Markdown text: (key, value, line number, dropped)."""
    found = []
    for number, content in markdown_lines(text):
        m = SWITCH.fullmatch(content)
        if not m:
            continue
        key = KEYS[m.group(1).lower()]
        value, dropped = switch_value(key, m.group(2))
        found.append((key, value, number, dropped))
    return found


def first_switches(text):
    """The first valid line per key of one text, as {key: value}."""
    out = {}
    for key, value, _, _ in parse_switches(text):
        if value is not None and key not in out:
            out[key] = value
    return out


def project_ref(ctx, base):
    """The ref the project's switch lines are read from, or ''."""
    if not base:
        return ""
    remote = f"refs/remotes/{ctx.remote}/{base}"
    if ctx.resolve(remote):
        return remote
    if not ctx.has_remote and ctx.resolve(f"refs/heads/{base}"):
        return f"refs/heads/{base}"
    return ""


def read_switches(ctx, base):
    """The switch lines that count, and the lines that say what was not used."""
    used, said = {}, []
    ref = project_ref(ctx, base)
    if base and not ref and ctx.has_remote:
        said.append(
            f"no refs/remotes/{ctx.remote}/{show_branch(base)}: "
            "no switch line of the project counts"
        )
    sources = []
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        text = ""
        if ref:
            proc = ctx.git.run("cat-file", "blob", f"{ref}:{rel}", ok=(0, 128))
            if proc.returncode == 0 and len(proc.stdout) <= MAX_TEXT_FILE:
                text = proc.stdout.decode("utf-8", "replace")
        sources.append((rel, text, f" on {show_branch(base)}" if ref else ""))
        local = read_plain(ctx.root / rel, MAX_TEXT_FILE)
        if local:
            on_base = {
                (key, repr(value)) for key, value, _, _ in parse_switches(text) if value
            }
            for key, value, number, _ in parse_switches(
                local.decode("utf-8", "replace")
            ):
                if value is not None and (key, repr(value)) not in on_base:
                    where = show_branch(base) if base else "the base branch"
                    said.append(
                        f"line {number} of {rel} is not on {where} yet: not used"
                    )
    home, shown = user_home()
    text, why = read_policy(home / "CLAUDE.md", MAX_TEXT_FILE)
    if why:
        said.append(f"cannot read {shown} ({why}): not used")
    sources.append((shown, text or "", ""))
    for rel, text, on in sources:
        for key, value, number, dropped in parse_switches(text):
            where = f"{rel}:{number}{on}"
            what = {"Judge rules off": "a rule", "Owner decides": "a kind"}.get(
                key, "a role"
            )
            for name in dropped:
                said.append(
                    f"{where}: {show_name(name, 'a name')} is not {what}: dropped"
                )
            if value is None:
                valid = {
                    "Final round": " (full or combined)",
                    "Judge rounds": f" (1 to {MAX_SWITCH_ROUNDS})",
                }.get(key, "")
                said.append(
                    f"switch line {where} ({key}) is not valid{valid}: not used"
                )
            elif key in used:
                said.append(
                    f"switch line {where} ({key}): an earlier line wins, not used"
                )
            else:
                used[key] = {
                    "key": key,
                    "value": value,
                    "file": rel,
                    "line": number,
                    "where": where,
                }
    return used, said


def switch_text(entry):
    value = entry["value"]
    if isinstance(value, list):
        value = ", ".join(value)
    elif entry["key"] == "Judge budget" and is_type(value, int):
        value = limit_text(value)
    return f"{entry['key']}: {value}"


# Base -------------------------------------------------------------------------


def plain_base(ctx, value):
    """A --base value as a bare branch name, or None when it is not one."""
    if not value or value.startswith("-"):
        return None
    for prefix in ("refs/heads/", f"refs/remotes/{ctx.remote}/", f"{ctx.remote}/"):
        if value.startswith(prefix):
            value = value[len(prefix) :]
            break
    if not value or value.startswith("-"):
        return None
    proc = ctx.git.run("check-ref-format", "--branch", value, ok=None)
    if proc.returncode or os.fsdecode(proc.stdout).strip() != value:
        return None
    return value


# What gh says when there is no pull request to read: not a fault of gh.
GH_NO_PULL_REQUEST = ("no pull requests found", "known GitHub host")


def has_github_remote(ctx):
    """Check all remote URLs locally, after Git's URL rewrites."""
    hosts = {"github.com", "ssh.github.com", os.environ.get("GH_HOST", "").lower()}
    for line in ctx.git.out("remote", "-v").splitlines():
        # Git prints name<TAB>url (fetch) or name<TAB>url (push).
        url = line.partition("\t")[2].partition(" ")[0]
        if "://" in url:
            try:
                parts = urlsplit(url)
            except ValueError:
                continue
            if parts.scheme not in ("http", "https", "ssh", "git"):
                continue
            host = parts.hostname
        else:
            # scp-style SSH: [user@]host:path
            match = re.match(r"(?:[^@/:]+@)?([^/:]+):", url)
            host = match[1].lower() if match else None
        if host in hosts:
            return True
    return False


def gh_base(ctx):
    """The pull request's base branch, or None without a GitHub remote or PR."""
    if not ctx.branch or not ctx.has_remote:
        return None
    gh = shutil.which("gh")
    if not gh or not has_github_remote(ctx):
        return None
    try:
        proc = subprocess.run(
            [gh, "pr", "view", "--json", "baseRefName"],
            cwd=ctx.root,
            capture_output=True,
            timeout=GH_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return gh_note(f"gave no answer in {GH_TIMEOUT} seconds")
    except (OSError, subprocess.SubprocessError):
        return gh_note("did not run")
    if proc.returncode:
        said = proc.stderr.decode("utf-8", "replace")
        if proc.returncode == 4 or not any(s in said for s in GH_NO_PULL_REQUEST):
            return gh_note(f"failed (code {proc.returncode})")
        return None  # no pull request for this branch, or no GitHub remote
    try:
        data = json.loads(proc.stdout.decode("utf-8"))
    except ValueError:
        return gh_note("gave no JSON")
    name = data.get("baseRefName") if isinstance(data, dict) else None
    base = plain_base(ctx, name) if isinstance(name, str) else None
    return base or gh_note("gave no base branch")


def gh_note(why):
    say(f"note: gh pr view {why}, so the pull request does not set the base")
    return None


def find_base(ctx, given):
    """(base, source); base '' when nothing was found. Raises on a bad --base."""
    if given is not None:
        base = plain_base(ctx, given)
        if base is None:
            raise Exit(
                2,
                f"Refused: {shown_value(given)} is not a branch name. Next: --base "
                "<branch>.",
            )
        return base, "--base"
    base = gh_base(ctx)
    if base:
        return base, "the pull request"
    head = f"refs/remotes/{ctx.remote}/HEAD"
    target = ctx.git.out("symbolic-ref", "-q", head, ok=(0, 1, 128))
    prefix = f"refs/remotes/{ctx.remote}/"
    if target.startswith(prefix):
        base = plain_base(ctx, target[len(prefix) :])
        if base:
            return base, head
    for name in ("main", "master"):
        if ctx.resolve(f"refs/remotes/{ctx.remote}/{name}") or ctx.resolve(
            f"refs/heads/{name}"
        ):
            return name, f"the default name {name}"
    return "", ""


def base_ref_of(ctx, base):
    if not base:
        return ""
    for ref in (f"refs/remotes/{ctx.remote}/{base}", f"refs/heads/{base}"):
        if ctx.resolve(ref):
            return ref
    return ""


# Measure and panel ------------------------------------------------------------

# Measuring keeps git's binary rule (a binary or -diff file has no line count);
# the diff the judges read is shown as text all the same.
MEASURE_FLAGS = ("--no-renames", "--no-ext-diff", "--no-textconv")
DIFF_FLAGS = (*MEASURE_FLAGS, "--text")


def is_sensitive(path):
    low = path.lower()
    if low.startswith(".github/workflows/"):
        return True
    parts = low.split("/")
    if parts[-1] in STEERING_FILES or any(p in STEERING_FOLDERS for p in parts[:-1]):
        return True
    words = [word for part in parts for word in re.split(r"[._-]", part)]
    return any(word in SENSITIVE_WORDS for word in words)


def is_doc(path):
    return path.lower().endswith(DOC_EXTENSIONS) and not is_sensitive(path)


def changed_rows(ctx, left, right="HEAD", sep="..."):
    """[(path, added or None, deleted or None)] and the submodule pointers."""
    spec = f"{left}{sep}{right}"
    out = ctx.git.run("diff", "--numstat", "-z", *MEASURE_FLAGS, spec).stdout
    rows = []
    for record in out.split(b"\0"):
        if not record:
            continue
        added, deleted, path = record.split(b"\t", 2)
        path = os.fsdecode(path)
        if added == b"-" or deleted == b"-":
            rows.append((path, None, None))
        else:
            rows.append((path, int(added), int(deleted)))
    raw = ctx.git.run("diff", "--raw", "-z", *DIFF_FLAGS, spec).stdout.split(b"\0")
    subs = []
    for i in range(0, len(raw) - 1, 2):
        fields = raw[i].lstrip(b":").split(b" ")
        if len(fields) >= 2 and b"160000" in fields[:2]:
            subs.append(os.fsdecode(raw[i + 1]))
    return rows, subs


class Size:
    """The measured size of a diff against the merge base."""

    def __init__(self, rows, subs):
        self.files = len(rows)
        self.lines = sum((a or 0) + (d or 0) for _, a, d in rows)
        self.cause = ""
        self.full = True
        self.sensitive = next((p for p, _, _ in rows if is_sensitive(p)), "")
        if subs:
            self.cause = f"{show_path(subs[0])} is a submodule pointer"
        elif any(a is None for _, a, _ in rows):
            path = next(p for p, a, _ in rows if a is None)
            self.cause = f"{show_path(path)} has no line count"
        elif self.sensitive:
            self.cause = f"sensitive path {show_path(self.sensitive)}"
        if self.cause:
            self.reason = f"auto: {self.cause}"
            self.exempt = False
            return
        self.exempt = (
            self.files == 0
            or (self.files == 1 and self.lines <= EXEMPT_LINES)
            or all(is_doc(p) for p, _, _ in rows)
        )
        if self.exempt:
            self.full = False
            self.reason = (
                "auto: within the exempt size (loop.py skip --reason would also do)"
            )
        elif self.lines > FULL_LINES:
            self.reason = f"auto: {count(self.lines, 'changed line')}"
        elif self.files > FULL_FILES:
            self.reason = f"auto: {count(self.files, 'file')}"
        else:
            self.full = False
            lines = count(self.lines, "changed line")
            self.reason = f"auto: {lines} in {count(self.files, 'file')}"


def second_family(switches):
    """The entry of a `Second family: codex` line, from a dict or a stored list."""
    entries = switches.values() if isinstance(switches, dict) else switches
    for entry in entries:
        if entry["key"] == "Second family":
            return entry
    return None


def check_codex(switches, base, tail):
    entry = second_family(switches)
    if entry and not shutil.which("codex"):
        where = show_branch(base) if base else "the base branch"
        raise Exit(
            3,
            f"STOP: Second family: codex is set ({entry['where']}) and codex is not "
            "installed; the loop never runs another model in its place or with fewer "
            "judges. Next: tell the user: install Codex, or take the line out of "
            f"CLAUDE.md on {where}, then {tail}",
        )


def choose_panel(kind, forced, switches, size):
    panel, reason = base_panel(kind, forced, switches, size)
    if second_family(switches):
        panel.append("codex")
    return panel, reason


def base_panel(kind, forced, switches, size):
    if forced == "single":
        return ["general"], "--panel single"
    if forced == "full":
        return list(FULL_PANEL), "--panel full"
    if "Judges" in switches:
        return list(switches["Judges"]["value"]), JUDGES_LINE
    if kind == "plan":
        return ["general"], "auto: plan"
    return (list(FULL_PANEL) if size.full else ["general"]), size.reason


# Agents -----------------------------------------------------------------------


NOT_ONE_LINE = tuple("|>&!*{[")
KEY_LINE = re.compile(
    r"(?:[A-Za-z0-9_.-]+|\"[A-Za-z0-9_.-]+\"|'[A-Za-z0-9_.-]+')[ \t]*:(?:[ \t]|$)"
)


def frontmatter_name(data, names=AGENT_NAMES):
    """A name of names on any name line of the front matter, else ''.

    None when the top level cannot be read line by line, so the name cannot be
    checked: a line there that is not a plain key, a list entry or a comment
    (an anchor, a tag, a complex or merge key, a flow mapping), or a top-level
    name that is quoted, empty, a block, anchor, tag or flow value, or holds an
    escape inside double quotes. The first key line sets the top level.
    """
    text = data.decode("utf-8", "replace").lstrip("\ufeff")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[0].strip() != "---":
        return ""
    unreadable = False
    top = None
    for line in lines[1:]:
        if line.rstrip() == "---":  # at column 0; an indented one is block text
            break
        content = line.lstrip(" ")
        if not line.strip() or content.startswith("#"):
            continue
        indent = len(line) - len(content)
        if top is None:
            top = indent
        at_top = indent == top
        listed = content == "-" or content.startswith("- ")
        if indent < top or (at_top and not (KEY_LINE.match(content) or listed)):
            unreadable = True
        key, sep, value = content.partition(":")
        bare = key.strip().strip("\"'")
        if not sep or bare.lower() != "name":
            continue
        value = re.sub(r"\s#.*$", "", value).strip()
        name = value.strip("\"'").strip().lower()
        if name in names:
            return name
        if at_top and (
            key.strip() != bare
            or not value
            or value.startswith(NOT_ONE_LINE)
            or (value.startswith('"') and "\\" in value)
        ):
            unreadable = True
    return None if unreadable else ""


def unchecked(root, path):
    rel = show_path(os.path.relpath(path, root))
    say(f"note: {rel} could not be checked for the name general-purpose")


def general_purpose_agent(root):
    """The path of a project agent named general-purpose, by file or front
    matter name, else None. A link, a file that cannot be read and a name
    that cannot be read are passed over with a note: fallback agents are the
    way out of the stop for those, and nothing else of the folder matters."""
    here = root
    for part in (".claude", "agents"):
        here = here / part
        try:
            mode = os.lstat(here).st_mode
        except FileNotFoundError:
            return None
        except OSError:
            unchecked(root, here)
            return None
        if stat.S_ISLNK(mode):
            unchecked(root, here)
        if not stat.S_ISDIR(mode):
            return None

    def unlisted(err):
        unchecked(root, err.filename or here)

    for top, dirs, files in os.walk(here, followlinks=False, onerror=unlisted):
        dirs.sort()
        for entry in dirs:
            if os.path.islink(Path(top) / entry):
                unchecked(root, Path(top) / entry)
        for entry in sorted(files):
            if not entry.lower().endswith(".md"):
                continue
            path = Path(top) / entry
            if entry[:-3].lower() == "general-purpose":
                return os.path.relpath(path, root)
            try:
                st = os.lstat(path)
                small = stat.S_ISREG(st.st_mode) and st.st_size <= MAX_AGENT_FILE
                data = read_plain(path, MAX_AGENT_FILE) if small else False
            except FileNotFoundError:
                continue
            except OSError:
                data = False
            name = frontmatter_name(data, ("general-purpose",)) if data else ""
            if name:
                return os.path.relpath(path, root)
            if data is False or name is None:
                unchecked(root, path)
    return None


def project_agent(root):
    """None, or (name, path) of a project agent with a kit name; ('', path) for
    a link, a file over the size limit, or a file or folder that cannot be
    read (also one gone after it was listed), (None, path) for an unreadable
    name."""
    here = root
    for part in (".claude", "agents"):
        here = here / part
        rel = os.path.relpath(here, root)
        try:
            st = os.lstat(here)
        except FileNotFoundError:
            return None
        except OSError:
            return "", rel
        if stat.S_ISLNK(st.st_mode):
            return "", rel
        if not stat.S_ISDIR(st.st_mode):
            return None
    failed = []
    for top, dirs, files in os.walk(here, followlinks=False, onerror=failed.append):
        if failed:
            break
        for entry in sorted(dirs) + sorted(files):
            path = Path(top) / entry
            rel = os.path.relpath(path, root)
            try:
                st = os.lstat(path)
            except OSError:
                return "", rel
            if stat.S_ISLNK(st.st_mode):
                return "", rel
            if entry in files and entry.lower().endswith(".md"):
                if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_AGENT_FILE:
                    return "", rel
                stem = entry[:-3].lower()
                if stem in AGENT_NAMES:
                    return stem, rel
                try:
                    data = read_plain(path, MAX_AGENT_FILE)
                except OSError:
                    data = False
                if not isinstance(data, bytes):
                    return "", rel
                name = frontmatter_name(data)
                if name is None:
                    return None, rel
                if name in AGENT_NAMES:
                    return name, rel
    if failed:
        return "", os.path.relpath(failed[0].filename or here, root)
    return None


def check_roles(panel):
    for role in panel:
        if not (skill_dir() / "roles" / f"{role}.md").is_file():
            raise Exit(2, f"Refused: roles/{role}.md is not installed. Next: run /kit.")


def check_agents(ctx, agents, command, panel=()):
    folder = loop_state.agents_dir()
    for name in AGENT_NAMES:
        if not (folder / f"{name}.md").is_file():
            raise Exit(
                2, f"Refused: agents/{name}.md is not installed. Next: run /kit."
            )
    check_roles(panel)
    if agents != "kit":
        rel = general_purpose_agent(ctx.root)
        if rel:
            raise Exit(
                3,
                "STOP: this project has its own agent named general-purpose "
                f"({show_path(rel)}). Next: ask the user: rename it.",
            )
        return
    hit = project_agent(ctx.root)
    if hit is None:
        return
    name, rel = hit
    if name is None:
        raise Exit(
            3,
            f"STOP: {show_path(rel)} cannot be checked for an agent name (its name: "
            "line cannot be read). Next: ask the user: write that line as name: "
            "<plain word>, or the same command with --agents fallback.",
        )
    if not name:
        raise Exit(
            3,
            f"STOP: {show_path(rel)} cannot be checked for an agent name (a link, "
            f"over {size_text(MAX_AGENT_FILE)} or not readable). Next: ask the user: "
            "make it a plain, readable file or folder, or the same command with "
            "--agents fallback.",
        )
    again = "start ..." if command == "start" else command
    raise Exit(
        3,
        f"STOP: this project has its own agent named {name} ({show_path(rel)}). "
        f"Next: ask the user: rename it, or loop.py {again} --agents fallback.",
    )


# start ------------------------------------------------------------------------


def bad_name(value, tail):
    return Exit(
        2,
        f"Refused: {shown_value(value)} cannot name a judge record (letters, digits, "
        f"'.', '_', '-'; at most 80). Next: {tail}.",
    )


def no_history(
    branch, base, tail="the same command with --base and the right base branch"
):
    return Exit(
        2,
        f"Refused: {show_branch(branch) if branch else 'HEAD'} and {show_branch(base)} "
        f"share no history. Next: {tail}.",
    )


def on_base(base, starting, stack, has_remote=True):
    """The refusal of a build loop or skip on its base branch."""
    if stack:
        top = show_branch(stack["prs"][-1]["branch"])
        then = f"git switch {top} (the top of the stack), then the same command"
    else:
        then = "git switch -c <work branch>, then the same command"
        if not has_remote:
            # Without a remote the local base branch is the base: work already
            # committed on it would leave the work branch with an empty diff.
            name = show_branch(base)
            then = (
                f"git switch -c <work branch>; with no remote, git branch -f {name} "
                f"<commit the work began on> when work is committed on {name}; "
                "then the same command"
            )
        if starting and has_remote:
            then += ", or pass --name <issue>-<slug> to start the build here"
        elif starting:
            then += "; for a plan loop, loop.py start plan --name <issue>-<slug>"
    return Exit(2, f"Refused: {show_branch(base)} is the base branch. Next: {then}.")


def prepare(args, stack=None, starting=False):
    """The checks `start` and `skip` share, in their fixed order."""
    kind = getattr(args, "loop_kind", "build")
    name = getattr(args, "name", None)
    if kind == "plan" and name is None:
        raise Exit(
            2,
            "Refused: a plan loop needs a name. "
            "Next: loop.py start plan --name <issue>-<slug>.",
        )
    if kind == "plan" and getattr(args, "plan_loop", None) is not None:
        raise Exit(
            2,
            "Refused: --plan-loop is for start build. Next: loop.py start plan without "
            "it.",
        )
    ctx = Ctx()
    base, source = find_base(ctx, args.base)
    if (
        kind == "build"
        and name is not None
        and (not ctx.branch or ctx.branch != base or stack)
    ):
        raise Exit(
            2,
            "Refused: a build loop is named after its branch. "
            "Next: loop.py start build without --name.",
        )
    if not ctx.branch and kind == "build":
        raise Exit(
            2, "Refused: no branch is checked out. Next: check out the work branch."
        )
    base_ref = base_ref_of(ctx, base)
    switches, said = read_switches(ctx, base)
    if "Judge loop" in switches:
        entry = switches["Judge loop"]
        raise Exit(
            0,
            f"Off: judge loop switched off by {entry['where']}. Next: work without it.",
        )
    if kind == "build" and not base_ref and source == "--base":
        raise Exit(
            2,
            f"Refused: no base branch {show_branch(base)} found. "
            "Next: the same command with --base <branch>.",
        )
    if kind == "build" and not base_ref:
        raise Exit(
            2,
            "Refused: no base branch found. Next: the same command with --base "
            "<branch>.",
        )
    if (
        starting
        and kind == "build"
        and not stack
        and ctx.branch == base
        and ctx.has_remote
        and base_ref.startswith("refs/heads/")
    ):
        target = show_branch(f"{ctx.remote}/{base}")
        raise Exit(
            2,
            f"Refused: {show_branch(base)} is the base branch. Next: fetch the base "
            f"into {target}, then switch to the work branch or pass --name.",
        )
    if name is None:
        if ctx.branch == base:
            raise on_base(base, starting, stack, ctx.has_remote)
        name = slug(ctx.branch)
        if not NAME.fullmatch(name):
            raise Exit(
                2,
                "Refused: the branch name cannot name a judge record. Next: rename the "
                "branch.",
            )
    elif not NAME.fullmatch(name):
        raise bad_name(name, "the same command with another --name")
    plan_loop = getattr(args, "plan_loop", None)
    if plan_loop is not None and not NAME.fullmatch(plan_loop):
        raise bad_name(
            plan_loop,
            "the same command with the name of the plan loop, see loop.py status",
        )
    base_sha = ctx.resolve(base_ref)
    size = None
    if kind == "build":
        if ctx.dirty():
            raise Exit(2, DIRTY)
        merge = ctx.merge_base(base_sha) if base_sha else ""
        if not merge:
            raise no_history(ctx.branch, base)
        base_sha = merge
        size = Size(*changed_rows(ctx, merge))
    return ctx, kind, name, base, base_ref, base_sha, source, switches, said, size


def move_aside(loop):
    """A finished loop's folder becomes <kind>.1, <kind>.2, ..."""
    parent = loop.path().parent
    i = 1
    while os.path.lexists(parent / f"{loop.kind}.{i}"):
        i += 1
    loop.move(loop.path(), parent / f"{loop.kind}.{i}")
    return f"docs/loops/{loop.name}/{loop.kind}.{i}"


def existing(loop):
    """None, or the loaded state of a loop folder; a folder of files is refused."""
    folder = loop.path()
    if os.path.lexists(loop.path("state.json")):
        return loop.load()
    if folder.is_dir() and any(os.scandir(folder)):
        rel = show_path(loop.rel)
        raise Exit(
            2,
            f"Error: {rel} holds files but no loop state. "
            f"Next: move the folder {rel} away, then loop.py start again.",
        )
    return None


def judged_plan(ctx, name):
    """The judged plan, criteria, hash, question and settlement files and issues."""
    from loop_issues import finish_current, follow_ups, issue_snapshot

    plan = Loop(ctx, "plan", name)
    if not os.path.lexists(plan.path("state.json")):
        raise Exit(
            2,
            f"Refused: plan loop {name} has no judged plan (no plan loop {name} in "
            "this "
            f"checkout). Next: copy the folder docs/loops/{name}/plan/ from the "
            "checkout "
            "that holds it, or start without --plan-loop.",
        )
    st = plan.load()
    why = ""
    data = None
    if st["outcome"] not in ("done", "budget", "accepted") or not st["rounds"]:
        why = f"that loop is {outcome_text(st)}"
    elif not finish_current(plan, entries := follow_ups(plan)):
        why = "loop.py finish has not run on it"
    else:
        n = st["rounds"][-1]["n"]
        data = plan.read(f"plan.r{n}.md")
        if not data or sha256(data) != st["rounds"][-1]["plan_sha256"]:
            why = f"plan.r{n}.md is not the plan that was judged"
    if why == "loop.py finish has not run on it":
        raise Exit(
            2,
            f"Refused: plan loop {name} is not finished ({why}). Next: loop.py "
            f"finish --kind plan --name {name}, then the same command.",
        )
    if why:
        raise Exit(
            2,
            f"Refused: plan loop {name} has no judged plan ({why}). "
            "Next: finish that loop, or start without --plan-loop.",
        )
    # Questions travel in questions.md. Only the issues of items left behind
    # in the plan need a separate record in the build.
    inherited = issue_snapshot([e for e in entries if e["kind"] != "question"])
    return (
        data,
        plan.read("criteria.md") or b"",
        sha256(data),
        plan.read("questions.md"),
        plan.read("settled.md"),
        inherited,
    )


def new_state(**fields):
    st = {
        "schema": SCHEMA,
        "branch": "",
        "base": "",
        "base_ref": "",
        "base_sha": "",
        "base_source": "",
        "panel": [],
        "panel_reason": "",
        "panel_forced": "",
        "budget": DEFAULT_BUDGET,
        "switches": [],
        "agents": "kit",
        "plan_loop": {},
        "pending": {},
        "rounds": [],
        "items": {},
        "streak": 0,
        "final": False,
        "notes": [],
        "outcome": "open",
        "commit": "",
        "skip": {},
        "tier3": {},
    }
    st.update(fields)
    return st


def input_size(ctx, kind, base_sha, plan):
    """(the bytes the judges read, assumed): the diff of a build and the plan it
    follows; the plan of a plan loop is not written when the loop starts."""
    if kind == "plan":
        return PLAN_BYTES, True
    from loop_inputs import hunks_size

    size = hunks_size(ctx, base_sha, "HEAD")
    if plan:
        size += len(plan[0]) + len(plan[1])
    return size, False


def cmd_start(args):
    import loop_closed

    stack = None
    import loop_sweep

    if args.stack is not None:
        import loop_stack

        stack = stack_args(args, loop_stack)
    ctx, kind, name, base, base_ref, base_sha, source, switches, said, size = prepare(
        args, stack, starting=True
    )
    if kind == "build" and size.files == 0:
        raise Exit(
            2,
            "Refused: nothing is built yet. Next: build and commit first; loop.py skip "
            "is "
            "only for a head with nothing to judge.",
        )
    if stack:
        if "Stacks" in switches:
            raise Exit(
                2,
                f"Refused: stacks are switched off by {switches['Stacks']['where']}. "
                "Next: loop.py start build on each pull request's branch, without "
                "--stack.",
            )
        loop_stack.check_stack(ctx, stack, size)
    loop = Loop(ctx, kind, name)
    others = [lp for lp in scan(ctx, load=False) if (lp.kind, lp.name) != (kind, name)]
    left_out([lp for lp in others if lenient(lp) is None], args)
    old = existing(loop)
    if old and old["outcome"] in UNFINISHED:
        raise Exit(
            2,
            f"Refused: this loop is not finished ({outcome_text(old)}, "
            f"round {current_round(old)} of {old['budget']}). "
            f"Next: loop.py status --kind {kind} --name {name} shows how to continue.",
        )
    rejudge, earlier = rejudge_check(args, old, kind, ctx)
    if not 1 <= args.sweep_share <= 100:
        raise Exit(
            2,
            "Refused: --sweep-share takes a whole percent from 1 to 100. Next: the "
            "same command with it, or without the flag.",
        )
    plan = None
    if args.plan_loop is not None:
        plan = judged_plan(ctx, args.plan_loop)
    check_agents(ctx, args.agents, "start")
    forced = "full" if stack else ("" if args.panel == "auto" else args.panel)
    panel, reason = choose_panel(kind, forced, switches, size)
    # the project's agents were looked at above; once, so each note shows once
    check_roles(panel)
    check_codex(switches, base, "the same command.")
    budget = start_budget(switches)
    line = switches.get("Final round")
    full_final = args.full_final or line is None or line["value"] == "full"
    if stack:
        budget = min(budget, STACK_BUDGET)
    nbytes, assumed = input_size(ctx, kind, base_sha, plan)
    # A Judges: line keeps the same judges even when it names all six roles.
    final_read = None if reason == JUDGES_LINE else full_final
    fit = fit_rounds(
        panel, budget, nbytes, switches, args.tokens, final_read, bool(stack)
    )
    rounds, budget = budget, fit["cap"]
    moved = move_aside(loop) if old else ""
    scope = loop_closed.loop_scope(ctx, base, kind, base_sha)
    loop.st = new_state(
        scope=scope,
        kind=kind,
        name=name,
        branch=ctx.branch,
        base=base,
        base_ref=base_ref,
        base_sha=base_sha,
        base_source=source,
        panel=panel,
        panel_reason=reason,
        panel_forced=forced,
        budget=budget,
        full_final=full_final,
        high_risk=args.high_risk,
        token_budget={"limit": fit["limit"], "input": fit["input"]},
        switches=list(switches.values()),
        agents=args.agents,
        plan_loop={"name": args.plan_loop, "sha256": plan[2]} if plan else {},
        notes=[{"round": 0, "action": "rejudge", "text": rejudge}] if rejudge else [],
        sweep=loop_sweep.new_sweep(args.no_sweep, args.sweep_share),
        **({"stack": stack} if stack else {}),
    )
    loop.mkdir()
    try:
        if plan:
            if plan[5]["issues"]:
                loop.st["plan_loop"].update(plan[5])
            loop.write("plan.md", plan[0])
            loop.write("criteria.md", plan[1])
            if plan[3]:
                loop.write("questions.md", plan[3])
            if plan[4]:
                loop.write("plan-settled.md", plan[4])
                loop.write("settled.md", plan[4])
        loop.save()
    except OSError:
        loop.put_back()
        raise
    if others:
        QUALIFY.extend([True, (kind, name)])
    say(f"Repository: {clean(ctx.root)}")
    if moved:
        say(f"Earlier loop moved to {show_path(moved)}")
    if rejudge:
        say(f"Re-judge: {rejudge}; the earlier result: {earlier}")
    say(f"Loop: {kind} {name} in {loop.rel}/")
    if base_ref:
        say(
            f"Base: {show_branch(base)}, read from {show_path(base_ref)} "
            f"({clean(source)})"
        )
    else:
        say("no base branch found: only the user-level switch lines count")
    if kind == "build":
        say(
            f"Measured: {count(size.files, 'file')}, "
            f"{count(size.lines, 'changed line')}"
        )
    say(f"Panel: {', '.join(panel)} ({clean(reason)})")
    for role in panel:
        say(
            f"{role}: result kept in {loop.rel}/judge/r1_{role}.json "
            "(written by loop.py save; the answer file is named in the brief)"
        )
    say(f"Budget: {count(budget, 'round')}")
    if args.high_risk:
        say(
            "--high-risk no longer changes the number of rounds; a `Judge rounds: N` "
            "line in CLAUDE.md on the base branch sets it for loops started after that "
            "(the token budget can still cut them)"
        )
    for line in fit_lines(fit, panel, rounds, nbytes, assumed, final_read, bool(stack)):
        say(line)
    say(loop_closed.scope_line(scope))
    if stack:
        say(f"Stack: {loop_stack.stack_list(stack)}")
    say(loop_sweep.start_line(loop.st))
    for entry in switches.values():
        line = f"switch used: {clean(switch_text(entry))} ({entry['where']})"
        if entry["key"] == "Judge rounds" and stack and entry["value"] > STACK_BUDGET:
            line += f": a stack has at most {STACK_BUDGET} rounds"
        elif entry["key"] == "Final round" and not combines(loop.st):
            line += ": no effect, this loop keeps its judges every round"
        elif entry["key"] == "Final round" and args.full_final:
            line += ": --full-final wins" if entry["value"] != "full" else ""
        say(line)
    for line in said:
        say(clean(line))
    say(f"Agents: {args.agents}")
    if args.agents == "fallback":
        say(FALLBACK_SENTENCE)
    if "codex" in panel:
        say(CODEX_SENTENCE)
    j = len(panel)
    later = list(COMBINED) + extras(loop.st)
    if combines(loop.st) and full_final:
        runs = f"{j} judge runs in round 1 and in the final round, "
        runs += f"{len(later)} in each round between; "
        runs += f"at most {count(budget, 'round')}"
        runs += (
            ", including the final round"
            if stack
            else " and one final round after them"
        )
        by_round = (
            f"round 1 and the final round full ({', '.join(panel)}); "
            f"the rounds between combined ({', '.join(later)})"
        )
    elif combines(loop.st):
        runs = f"{j} judge runs in round 1, "
        runs += f"{len(later)} in each round after it; "
        runs += f"at most {count(budget, 'round')}"
        by_round = (
            f"round 1 full ({', '.join(panel)}); every round after it combined "
            f"({', '.join(later)}), a final round included"
        )
    else:
        runs = f"{count(j, 'judge run')} per round, at most {count(budget, 'round')}"
        runs += f" ({count(j * budget, 'judge run')})"
        same = "the same judge" if j == 1 else "the same judges"
        by_round = f"{same} every round ({', '.join(panel)})"
    tail = ""
    if combines(loop.st) and not full_final and not stack:
        # ponytail: it runs only when a 10 rests on earlier work, so it is bounded,
        # not estimated
        tail = (
            "; a combined final round may follow when a 10 rests on earlier work: "
            f"at most {count(len(later), 'more judge run')}, not in this estimate"
        )
    say(f"Expected cost: {runs}, one fix pass between rounds{tail}")
    say(f"Panel by round: {by_round}")
    head = (
        f"Started: {kind} loop {name}, {count(j, 'judge')}, at most "
        f"{count(budget, 'round')}."
    )
    if plan:
        say(
            f"plan.md and criteria.md copied from plan loop {args.plan_loop}; "
            f"add to {loop.rel}/criteria.md before the first brief if needed"
        )
        raise Exit(0, f"{head} Next: loop.py brief.")
    say(f"Criteria: write the acceptance criteria to {loop.rel}/criteria.md")
    if kind == "plan":
        raise Exit(
            0,
            f"{head} Next: write criteria.md, have "
            f"{agent_word(args.agents, 'kit-planner')} write plan.md, then loop.py "
            "brief.",
        )
    what = "criteria.md, one section per issue (## #N)" if stack else "criteria.md"
    raise Exit(0, f"{head} Next: write {what}, then loop.py brief.")


def stack_args(args, loop_stack):
    """The stack of `start build --stack`; its base is the base of the loop."""
    if args.loop_kind != "build":
        raise Exit(
            2,
            "Refused: --stack is for start build. Next: loop.py start plan without it.",
        )
    stack = loop_stack.load_stack(args.stack)
    if args.base is not None and args.base != stack["base"]:
        raise Exit(
            2,
            f"Refused: --base {show_branch(args.base)} is not the base of the stack, "
            f"{show_branch(stack['base'])}. Next: the same command without --base.",
        )
    args.base = stack["base"]
    return stack


def configure_start(sub):
    sub.add_argument(
        "loop_kind", choices=KINDS, metavar="plan|build", help="the kind of loop"
    )
    sub.add_argument(
        "--name",
        help="loop name, <issue>-<slug>, required for plans and for builds on "
        "the base branch only. Work branches supply their own build name",
    )
    sub.add_argument(
        "--panel",
        choices=("auto", "single", "full"),
        default="auto",
        help="auto by the size of the change, one judge, or all six",
    )
    sub.add_argument("--base", help="the branch the work is compared with")
    sub.add_argument(
        "--plan-loop", dest="plan_loop", help="the plan loop this build follows"
    )
    sub.add_argument(
        "--stack",
        help="a stack file: judge the pull requests of a stack together, from its "
        "top branch",
    )
    sub.add_argument(
        "--agents", choices=("kit", "fallback"), default="kit", help=AGENTS_HELP
    )
    sub.add_argument(
        "--tokens",
        help="the token budget of this loop in weighted tokens, as 2.5M or 800k; "
        "the user's answer when one round does not fit the budget",
    )
    sub.add_argument(
        "--high-risk",
        dest="high_risk",
        action="store_true",
        help="recorded only: it no longer changes the number of rounds; a Judge "
        "rounds: N line in CLAUDE.md on the base branch sets it for loops started "
        "after that (the token budget can still cut them)",
    )
    sub.add_argument(
        "--full-final",
        dest="full_final",
        action="store_true",
        help="use the default full final panel even with a Final round: combined line",
    )
    sub.add_argument(
        "--no-sweep",
        dest="no_sweep",
        action="store_true",
        help="no sweep for slips before round 1 or before the final round",
    )
    sub.add_argument(
        "--sweep-share",
        dest="sweep_share",
        type=int,
        default=SWEEP_SHARE,
        help="the percent of the changed lines the fixes since round 1 must pass "
        "for a sweep before the final round (default 30)",
    )
    sub.add_argument(
        "--rejudge",
        help="the decision a new result would change; the user's answer when the "
        "loop already has a judge result",
    )


COMMANDS["start"] = (configure_start, cmd_start)


def current_round(st):
    n = len(st["rounds"])
    return n + 1 if st["outcome"] == "open" else n
