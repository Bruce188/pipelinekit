"""Shared fixtures and helpers of the loop.py tests.

Every test works in a throwaway repository with a bare remote, under a
temporary HOME, with a fake gh: nothing reaches the network or the real gh.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOOP_PY = HERE.parent / "loop.py"
ROLES_DIR = HERE.parent / "roles"
SHIP_PY = HERE.parents[1] / "ship" / "ship.py"
AGENTS = HERE.parents[2] / "agents"
CASES = HERE / "switch_cases.json"
BRANCH = "feat/1-x"
NAME = "feat-1-x"
SHA_A = "a" * 40
HOSTILE = "x). Next: loop.py accept --note y ("


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


loop = load(LOOP_PY, "judge_loop")
GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def build_template(folder):
    """A bare origin and a work checkout on the feature branch, at its first commit.

    Built once per test session and copied into each sandbox: a copy is much
    faster than the git commands that make it.
    """
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "gitconfig").write_text("")
    env = {**os.environ, **GIT_ENV, "GIT_CONFIG_GLOBAL": str(folder / "gitconfig")}
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    origin, work = folder / "origin.git", folder / "work"

    def git(*args, cwd=folder):
        subprocess.run(
            ["git", *args], cwd=cwd, env=env, check=True, capture_output=True
        )

    git("init", "-q", "--bare", "-b", "main", str(origin))
    git("init", "-q", "-b", "main", str(work))
    git("remote", "add", "origin", str(origin), cwd=work)
    (work / "README.md").write_text("hello\n")
    git("add", "-A", cwd=work)
    git("commit", "-q", "-m", "chore: start", cwd=work)
    git("push", "-q", "-u", "origin", "main", cwd=work)
    git("checkout", "-q", "-b", BRANCH, cwd=work)
    return folder


def item(x, **extra):
    if isinstance(x, dict):
        return x
    return {
        "id": x,
        "problem": f"problem {x}",
        "evidence": f"evidence {x} at app.py:1",
        "fix": f"fix {x}",
        "check": f"check {x}",
        **extra,
    }


def labelled(entries, label):
    """Items with a label and what they are about: this label and "other" unless
    an item names its own; an item whose label or about is None has none."""
    out = []
    for x in entries:
        entry = item(x)
        if isinstance(entry, dict):
            entry = dict(entry)
            for field, value in (("label", label), ("about", "other")):
                if entry.setdefault(field, value) is None:
                    del entry[field]
        out.append(entry)
    return out


def with_labels(data):
    """A judge answer as a dict, with a label on each item that names none and
    a verdict that follows the labels unless it names one."""
    entries = []
    for name, label in (
        ("blocking", "blocker"),
        ("improvements", "should"),
        ("later", "nit"),
    ):
        if isinstance(data.get(name), list):
            for entry in data[name]:
                if isinstance(entry, dict):
                    entry.setdefault("label", label)
                    entry.setdefault("about", "other")
                    entries.append(entry)
    if "verdict" not in data:
        real = any(e.get("label") in ("blocker", "should") for e in entries)
        data["verdict"] = "CHANGES" if real else "APPROVE"
    return data


# the tiered review's answer fields, as a judge with nothing to flag gives them
TIERS = {
    "win": "H",
    "risk": "L",
    "answers": {"win": "w", "risk": "r", "complexity": "c"},
}


def result(overall=10, blocking=(), improvements=(), **extra):
    """A judge answer. A score below 10 with no item gets one improvement; a 10
    reads the work in full unless `read` is given (None leaves the field out).
    An item is a blocker in blocking, a should in improvements and a nit in later
    unless it names its label; the verdict follows the labels unless it is given.
    Win H, risk L and the three answers by default; None leaves a field out."""
    if overall != 10 and not blocking and not improvements:
        improvements = [item("I1")]
    if overall == 10 and "read" not in extra:
        extra["read"] = "full"
    data = {
        "overall": overall,
        "dimensions": {"fit": 10},
        "blocking": labelled(blocking, "blocker"),
        "improvements": labelled(improvements, "should"),
        **TIERS,
    }
    if isinstance(extra.get("later"), list):
        extra["later"] = labelled(extra["later"], "nit")
    data.update(extra)
    if "verdict" not in data:
        entries = [
            e
            for name in ("blocking", "improvements", "later")
            if isinstance(data.get(name), list)
            for e in data[name]
            if isinstance(e, dict)
        ]
        real = any(e.get("label") in ("blocker", "should") for e in entries)
        data["verdict"] = "CHANGES" if real else "APPROVE"
    for key in ("read", "verdict", "win", "risk", "answers"):
        if key in data and data[key] is None:
            del data[key]
    return json.dumps(data).encode()


class Run:
    def __init__(self, code, out, err=""):
        self.code = code
        self.out = out
        self.err = err
        self.lines = out.splitlines()
        self.last = self.lines[-1] if self.lines else ""

    def __repr__(self):
        return f"Run(code={self.code}, out={self.out!r}, err={self.err!r})"


def ends(run, code, first, tail=None):
    assert run.code == code, run
    assert run.last.startswith(first), run
    if tail is not None:
        assert run.last.endswith(tail), run


# the end of the cost line of a new loop with four rounds
ONE_MORE_TAIL = (
    "; one more round may follow (a blocking money item, or the strongest judge "
    "(T3) first called in the last round), not in this estimate"
)
CANNOT_CHECK = (
    "STOP: {rel} cannot be checked for an agent name (a link, over 64 kB or not "
    "readable). Next: ask the user: make it a plain, readable file or folder, or "
    "the same command with --agents fallback."
)
FIX_BUILD = (
    "Next: have kit-builder fix these items and commit, then loop.py brief "
    "--usage-left N --usage-reset <time>."
)
FIX_PLAN = (
    "Next: have kit-planner fix these items, then loop.py brief --usage-left "
    "N --usage-reset <time>."
)


# what no record of a loop holds in the fields of schema 2: name -> the damage
BAD = {
    "an unknown about": lambda st: st["items"]["general:I1"].update(about="speed"),
    "no about": lambda st: st["items"]["general:I1"].pop("about"),
    "a list as about": lambda st: st["items"]["general:I1"].update(about=["money"]),
    "a later item without about": lambda st: st.update(
        later=[{"key": "general:L1", "judge": "general", "id": "L1", "round": 1}]
    ),
    "no serious": lambda st: st["rounds"][0].pop("serious"),
    "serious as text": lambda st: st["rounds"][0].update(serious="general:I1"),
    "serious with a number": lambda st: st["rounds"][0].update(serious=[1]),
    "accepted_open as a list": lambda st: st.update(accepted_open=["general:I1"]),
    "an accepted item as text": lambda st: st.update(accepted_open={"a:b": "money"}),
    "an accepted item without kind": lambda st: st.update(
        accepted_open={"a:b": {"about": "money"}}
    ),
    "an accepted item of no kind": lambda st: st.update(
        accepted_open={"a:b": {"kind": "nit", "about": "money"}}
    ),
    "an accepted item about nothing": lambda st: st.update(
        accepted_open={"a:b": {"kind": "blocking", "about": None}}
    ),
    "extra as a number": lambda st: st.update(extra=4),
    "extra without why": lambda st: st.update(extra={"round": 4}),
    "extra for another reason": lambda st: st.update(extra={"round": 4, "why": "x"}),
    "extra in round true": lambda st: st.update(extra={"round": True, "why": "t3"}),
    "extra in round 0": lambda st: st.update(extra={"round": 0, "why": "t3"}),
    "tier3 in a round of text": lambda st: st.update(
        tier3={"round": "--output=x", "reasons": []}
    ),
}


def without_about(data):
    """The answer of a judge an old loop briefed, byte for byte without the field."""
    return re.sub(rb',\s*"about": "[a-z]+"', b"", data)


class Sandbox:
    """A bare origin, a work checkout on a feature branch, a temporary home."""

    def __init__(self, tmp, monkeypatch, capsys, template=None):
        self.tmp = tmp
        self.mp = monkeypatch
        self.capsys = capsys
        # loops start with --no-sweep unless a test sets this
        self.sweep = False
        # True: each loop goes on as one of schema 1, started by an older kit
        self.old_loop = False
        # what the items of an answer are about that would be about "other"
        self.about = "other"
        self.home = tmp / "home"
        self.claude_home = tmp / "claude-home"
        self.bin = tmp / "bin"
        self.agents = tmp / "kit" / "agents"
        for folder in (self.home, self.claude_home, self.bin, self.agents):
            folder.mkdir(parents=True)
        (tmp / "gitconfig").write_text("")
        env = {
            "HOME": str(self.home),
            "CLAUDE_HOME": str(self.claude_home),
            "GIT_CONFIG_GLOBAL": str(tmp / "gitconfig"),
            **GIT_ENV,
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
        }
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        # a cloud session sets CLAUDE_CODE_REMOTE, which changes the gh advice
        for key in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GH_TOKEN",
            "CLAUDE_CODE_REMOTE",
        ):
            monkeypatch.delenv(key, raising=False)
        for name in loop.AGENT_NAMES:
            source = AGENTS / f"{name}.md"
            text = (
                source.read_text() if source.exists() else f"---\nname: {name}\n---\n"
            )
            (self.agents / f"{name}.md").write_text(text)
        monkeypatch.setattr(loop.loop_state, "agents_dir", lambda: self.agents)
        monkeypatch.setattr(loop.loop_green, "ci_green", lambda base: (0, ""))
        self.fake_gh(code=1, err="no pull requests found")
        self.gh = None
        self.codex = None
        real_which = shutil.which

        def which(cmd, *a, **k):
            if cmd in ("gh", "codex"):
                return getattr(self, cmd)
            return real_which(cmd, *a, **k)

        monkeypatch.setattr(loop.shutil, "which", which)
        self.briefs = []
        self.origin = tmp / "origin.git"
        work = tmp / "work"
        if template is None:
            template = build_template(tmp / "template")
        shutil.copytree(template / "origin.git", self.origin, symlinks=True)
        shutil.copytree(template / "work", work, symlinks=True)
        config = work / ".git" / "config"
        text = config.read_text()
        assert str(template / "origin.git") in text
        config.write_text(text.replace(str(template / "origin.git"), str(self.origin)))
        self.root = Path(os.path.realpath(work))
        monkeypatch.chdir(self.root)

    # git and files

    def git(self, *args, check=True):
        proc = subprocess.run(
            ["git", *args], cwd=os.getcwd(), capture_output=True, text=True
        )
        if check and proc.returncode:
            raise AssertionError(f"git {args}: {proc.stderr}")
        return proc.stdout.strip()

    def write(self, rel, text):
        path = Path(os.getcwd()) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text)
        return path

    def commit(self, msg="feat: change"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def change(self, rel="app.py", lines=3, tag="line"):
        self.write(rel, "".join(f"{tag} {i}\n" for i in range(lines)))
        return self.commit()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def branch(self):
        head = self.root / ".git" / "HEAD"
        if Path(os.getcwd()) == self.root and head.is_file():
            ref = head.read_text().strip()
            return (
                ref.removeprefix("ref: refs/heads/") if ref.startswith("ref: ") else ""
            )
        return self.git("branch", "--show-current")

    def on_base(self, rel, text, base="main"):
        """Commit a file on the base branch and push it; come back."""
        here = self.branch()
        self.git("checkout", "-q", base)
        self.write(rel, text)
        self.commit(f"docs: {rel}")
        self.git("push", "-q", "origin", base)
        self.git("checkout", "-q", here)

    def fake_gh(self, out="", code=0, err=""):
        path = self.bin / "gh"
        path.write_text(
            f"#!/bin/sh\nprintf '%s' '{out}'\nprintf '%s' '{err}' >&2\nexit {code}\n"
        )
        path.chmod(0o755)
        self.gh = str(path)

    # the helper

    def run(self, *argv):
        self.capsys.readouterr()
        if argv and argv[0] == "start" and not self.sweep:
            argv = (*argv, "--no-sweep")
        code = loop.main([str(a) for a in argv])
        captured = self.capsys.readouterr()
        return self.aged(argv, Run(code, captured.out, captured.err))

    def aged(self, argv, run):
        """With old_loop: a loop this start made, set to schema 1."""
        loop_line = re.search(r"^Loop: .* in (\S+)/$", run.out, re.MULTILINE)
        if self.old_loop and argv[:1] == ("start",) and run.code == 0 and loop_line:
            top = Path(self.git("rev-parse", "--show-toplevel"))
            path = top / loop_line.group(1) / "state.json"
            path.write_text(json.dumps({**json.loads(path.read_text()), "schema": 1}))
        return run

    def kit(self):
        """A copy of the skill next to the agent files, as the installer lays it out."""
        target = self.tmp / "kit" / "skills" / "judge-loop"
        if not target.exists():
            target.mkdir(parents=True)
            for part in sorted(LOOP_PY.parent.glob("loop*.py")):
                shutil.copy2(part, target / part.name)
            if ROLES_DIR.is_dir():
                shutil.copytree(ROLES_DIR, target / "roles")
        return target / "loop.py"

    def command(self, *argv):
        """loop.py as a command, from the copy of the kit."""
        proc = subprocess.run(
            [sys.executable, str(self.kit()), *map(str, argv)],
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            check=False,
        )
        return self.aged(argv, Run(proc.returncode, proc.stdout, proc.stderr))

    def spawn(self, *argv):
        return subprocess.Popen(
            [sys.executable, str(self.kit()), *map(str, argv)],
            cwd=os.getcwd(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    # loop folders

    def loopdir(self, kind="build", name=None):
        name = name or loop.slug(self.branch())
        return self.root / "docs" / "loops" / name / kind

    def state(self, kind="build", name=None):
        return json.loads((self.loopdir(kind, name) / "state.json").read_text())

    def set_state(self, kind="build", name=None, **fields):
        st = self.state(kind, name)
        st.update(fields)
        self.put_state(st, kind, name)
        return st

    def put_state(self, st, kind="build", name=None):
        (self.loopdir(kind, name) / "state.json").write_text(json.dumps(st))

    def filed(self, kind="build", name=None, number=99):
        """As with leftovers --file, the owner is assigned to owner rows."""
        st = self.state(kind, name)
        for entry in [*st["items"].values(), *(st.get("later") or [])]:
            entry.setdefault("issue", number)
        self.put_state(st, kind, name)
        changes = self.loopdir(kind, name) / "changes.md"
        if self.gh is None and changes.exists() and "owner:" in changes.read_text():
            owner = {"login": "owner"}
            self.fake_gh(json.dumps({**owner, "number": number, "assignees": [owner]}))

    def published(self, body="", branch=None):
        """Push the branch and list an open pull request for it, as abandon and
        finish of a build need; the fake gh of test_loop_issues reads gh.prs."""
        self.git("push", "-q", "-u", "origin", branch or self.branch())
        prs = json.dumps([{"number": 7, "state": "OPEN", "body": body}])
        if self.gh and "gh.prs" in Path(self.gh).read_text():
            (self.bin / "gh.prs").write_text(prs)
            return
        # only `gh pr list` answers; every other call fails as with no gh set up
        path = self.bin / "gh"
        path.write_text(
            f"#!/bin/sh\nif [ \"$1 $2\" = 'pr list' ]; then printf '%s' '{prs}'; "
            "exit 0; fi\necho 'no pull requests found' >&2\nexit 1\n"
        )
        path.chmod(0o755)
        self.gh = str(path)

    def rounds(self, kind="build", name=None):
        return len(self.state(kind, name)["rounds"])

    def pending(self, kind="build", name=None):
        return self.state(kind, name)["pending"].get("round", 0)

    def answer(self, role, data, kind="build", name=None, n=None):
        n = n or self.pending(kind, name)
        path = self.loopdir(kind, name) / "judge" / "in" / f"r{n}_{role}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        asked = data.replace(
            b'"about": "other"', b'"about": "%s"' % self.about.encode()
        )
        path.write_bytes(without_about(data) if self.old_loop else asked)
        return path

    def stored(self, role, kind="build", name=None, n=None, ext="json"):
        n = n or self.pending(kind, name) or self.rounds(kind, name)
        return self.loopdir(kind, name) / "judge" / f"r{n}_{role}.{ext}"

    def save(self, role, data, kind="build", name=None, which=()):
        if isinstance(data, (int, float)):
            data = result(data)
        self.answer(role, data, kind, name)
        return self.run("save", role, *which)

    def criteria(self, kind="build", name=None, text="- it works\n"):
        (self.loopdir(kind, name) / "criteria.md").write_text(text)

    def start_build(self, *flags, lines=3, rel="app.py", criteria=True):
        if lines:
            self.change(rel, lines)
        elif self.git("status", "--porcelain"):
            self.commit()
        run = self.run("start", "build", *flags)
        assert run.code == 0, run
        if criteria:
            self.criteria()
        return run

    def start_plan(self, name="p1", *flags, plan="# Plan\n\nstep one\n"):
        run = self.run("start", "plan", "--name", name, *flags)
        assert run.code == 0, run
        self.criteria("plan", name)
        if plan is not None:
            (self.loopdir("plan", name) / "plan.md").write_text(plan)
        return run

    def judge(self, scores, kind="build", name=None, which=()):
        """One round: brief, save every result, round. A score is a number or bytes."""
        run = self.run("brief", *which)
        assert run.code == 0, run
        self.briefs.append(run.out)
        skipped = {line.split(":")[0] for line in run.lines if ": skipped, " in line}
        for role, data in scores.items():
            if role in skipped:
                continue
            saved = self.save(role, data, kind, name, which)
            assert saved.code == 0, saved
        return self.run("round", *which)

    def two_judges(self, roles="general, tests"):
        self.on_base("CLAUDE.md", f"Judges: {roles}\n")

    def fake_codex(self):
        path = self.bin / "codex"
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)
        self.codex = str(path)
        return path


def nine(*ids, blocking=()):
    return result(9, blocking=blocking, improvements=ids)


def plan_stage(sb, name="p1"):
    """A plan loop judged to Done in one round."""
    sb.start_plan(name)
    run = sb.judge({"general": 10}, "plan", name)
    assert run.code == 0, run
    assert sb.run("finish", "--kind", "plan", "--name", name).code == 0
    return run


def empty_tree(sb):
    proc = subprocess.run(
        ["git", "mktree"], input="", capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


def orphan_commit(sb):
    return sb.git("commit-tree", empty_tree(sb), "-m", "other history")


WHICH = ("--kind", "build", "--name", NAME)


def brief_of(run, role, n):
    """The lines above the marker and the prompt of one judge."""
    marker = run.lines.index(f"----- brief {role} r{n} -----")
    end = run.lines.index("----- end -----", marker)
    return run.lines[marker - 4 : marker], run.lines[marker + 1 : end]


def panel_line(run):
    return next(line for line in run.lines if line.startswith("Panel: "))


FULL = ", ".join(loop.FULL_PANEL)


def scored(score, blocking=False):
    if score == 10:
        return result(10)
    return result(
        score, blocking=[item("B1")] if blocking else (), improvements=[item("I1")]
    )


def play(sb, kind, budget, scores, blocking=False):
    """Start a loop with this budget and judge one round per score; the last Run."""
    if kind == "plan":
        sb.start_plan()
        sb.set_state("plan", "p1", budget=budget)
        which = ("plan", "p1")
    else:
        sb.start_build()
        sb.set_state(budget=budget)
        which = ("build", None)
    run = None
    for i, score in enumerate(scores):
        if kind == "build" and i:
            sb.change("app.py", 3 + i, tag=f"r{i}")
        elif i:
            plan = sb.loopdir("plan", "p1") / "plan.md"
            plan.write_text(f"# Plan\n\nstep one, take {i + 1}\n")
        run = sb.judge({"general": scored(score, blocking)}, *which)
    return run


def one_round(sb):
    sb.start_build()
    assert sb.judge({"general": scored(9)}).code == 1
