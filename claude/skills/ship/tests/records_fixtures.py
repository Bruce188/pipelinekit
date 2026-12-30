"""Two machines and one remote for the tests of `ship.py export` and `import`.

`cloud` judged and tested the branch, `home` merges it. Both are clones of the
same local bare repository, which each reaches under a github.com address; the
fake gh answers for GitHub. Nothing reaches the network.
"""

import json
import subprocess
import sys

from ship_fixtures import BRANCH, SHIP, Sandbox

URL = "https://github.com/o/r.git"
SHA256 = "c" * 64
NAME = "feat-1-thing"
KEEP = object()


def item(text="a gap", **extra):
    return {
        "kind": "improvement",
        "problem": text,
        "evidence": "app.py:1",
        "fix": "fix it",
        "check": "run it",
        "about": "other",
        "label": "nit",
        "first": 1,
        "last": 1,
        "open": True,
        "settled": {},
        **extra,
    }


def round_of(n, commit, base_sha, score):
    return {
        "n": n,
        "panel": "single",
        "commit": commit,
        "base_sha": base_sha,
        "plan_sha256": "",
        "questions_sha256": "",
        "scores": {"general": score},
        "average": float(score),
        "blocking": 0,
        "results": {"general": SHA256},
        "modes": {"general": "full"},
        "models": {"general": {"model": "opus", "why": "a first read"}},
        "read": {"general": "full"},
        "win": {"general": "H"},
        "risk": {"general": "L"},
        "skipped": {},
        "tokens": {"general": 1000 * n},
        "items": {"open": 0, "closed": 0, "new": 0},
        "serious": [],
    }


class Machine:
    """One checkout of the remote, with a home of its own."""

    def __init__(self, two, name):
        self.two, self.sb = two, two.sb
        self.root = self.sb.tmp / name / "work"
        home = self.sb.tmp / name / "home"
        home.mkdir(parents=True)
        self.env = {
            **self.sb.env,
            "HOME": str(home),
            "CLAUDE_HOME": str(home / ".claude"),
        }
        self.env.pop("CLAUDE_CODE_REMOTE", None)
        self.sb.git("clone", "-q", URL, str(self.root), cwd=self.sb.tmp)
        self.git("checkout", "-q", BRANCH)

    def git(self, *args, check=True, data=None):
        done = subprocess.run(
            ["git", *args],
            cwd=self.root,
            env=self.env,
            input=data,
            capture_output=True,
            text=True,
            check=check,
        )
        return done.stdout.strip()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def commit(self, name="app.py", text="x = 1\n", push=True):
        (self.root / name).write_text(text)
        self.git("add", "--", name)
        self.git("commit", "-q", "-m", "feat: change")
        if push:
            self.git("push", "-q", "origin", "HEAD")
        self.two.refresh(self)
        return self.head()

    def ship(self, *args, **env):
        done = subprocess.run(
            [sys.executable, str(SHIP), *args],
            cwd=self.root,
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert "Traceback" not in done.stderr, done.stderr
        return done

    def loop(self, *args):
        return subprocess.run(
            [sys.executable, str(SHIP.parents[1] / "judge-loop/loop.py"), *args],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    @property
    def state_file(self):
        return self.root / "docs/loops" / NAME / "build/state.json"

    @property
    def test_file(self):
        return self.root / "docs/uat" / f"{NAME}.json"

    def state(self):
        return json.loads(self.state_file.read_text())

    def tests(self):
        return json.loads(self.test_file.read_text())

    def judged(self, *scores, outcome="done", commit=None, **fields):
        """Write a whole judge loop: one round per score, the last on the head."""
        commit = commit or self.head()
        base_sha = self.git("rev-parse", "origin/main")
        scores = scores or (9, 10)
        rounds = [
            round_of(n, commit, base_sha, score) for n, score in enumerate(scores, 1)
        ]
        state = {
            "schema": 2,
            "kind": "build",
            "name": NAME,
            "branch": BRANCH,
            "base": "main",
            "base_ref": "refs/remotes/origin/main",
            "base_sha": base_sha,
            "base_source": "the default branch",
            "panel": ["general"],
            "panel_reason": "small change",
            "panel_forced": "",
            "budget": 4,
            "switches": [],
            "agents": "kit",
            "plan_loop": {},
            "pending": {},
            "rounds": rounds,
            "items": {},
            "streak": 0,
            "notes": [],
            "outcome": outcome,
            "commit": commit,
            "skip": {},
        }
        state.update(fields)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(state))
        return state

    def tested(self, *results, commit=None, **fields):
        """Add rounds of the acceptance test on the head."""
        rounds = self.tests()["rounds"] if self.test_file.exists() else []
        for result in results or ("pass",):
            passed = result == "pass"
            rounds.append(
                {
                    "round": len(rounds) + 1,
                    "commit": commit or self.head(),
                    "result": result,
                    "tester": "agent",
                    "open": [] if passed else ["F1"],
                    "notes": "",
                    "release": "no" if passed else "",
                    "at": f"2026-01-01T00:00:{len(rounds):02d}Z",
                    **({"criteria": ["#1 it works"]} if passed else {}),
                    **fields,
                }
            )
        self.test_file.parent.mkdir(parents=True, exist_ok=True)
        data = {"schema": 1, "branch": BRANCH, "rounds": rounds}
        self.test_file.write_text(json.dumps(data))
        return rounds

    def ready(self):
        self.judged()
        self.tested()

    def records(self):
        """What an import may change, to show that a refused one changed nothing."""
        found = {}
        for folder in ("docs/loops", "docs/uat"):
            for path in sorted((self.root / folder).rglob("*")):
                if path.is_file():
                    found[str(path.relative_to(self.root))] = path.read_bytes()
        return found


class Two:
    """The cloud machine, the machine that merges, and GitHub between them."""

    def __init__(self, tmp):
        self.sb = Sandbox(tmp)
        origin = self.sb.tmp / "origin.git"
        (tmp / "gitconfig").write_text(
            f'[url "{origin}"]\n\tinsteadOf = {URL}\n[advice]\n\tdetachedHead = false\n'
        )
        self.origin = origin
        self.sb.git("remote", "set-head", "origin", "main")
        self.cloud = Machine(self, "cloud")
        self.home = Machine(self, "home")
        self.rest = {
            "repos/o/r": {"id": 7, "full_name": "o/r"},
            "repos/o/r/collaborators/me/permission": {
                "permission": "admin",
                "user": {"login": "me"},
            },
        }
        self.refresh(self.cloud)

    def refresh(self, machine, **state):
        """GitHub shows the pull request at this machine's head, CI green."""
        head = machine.head()
        main = self.sb.git("rev-parse", "main", cwd=self.origin)
        runs = {
            name: [
                {
                    "databaseId": 9,
                    "headSha": sha,
                    "status": "completed",
                    "conclusion": "success",
                    "url": "https://example.test/9",
                }
            ]
            for name, sha in (("main", main), (BRANCH, head))
        }
        rest = getattr(self, "rest", {})
        self.sb.state(
            **{
                "pr": self.sb.pr(headRefOid=head, isDraft=False,
                                 mergeStateStatus="CLEAN"),
                "rest": rest,
                "runs": runs,
                **state,
            }
        )  # fmt: skip

    def export(self, *args, code=0, **env):
        done = self.cloud.ship("export", *args, CLAUDE_CODE_REMOTE="true", **env)
        assert done.returncode == code, done.stdout + done.stderr
        return done

    def bring(self, *args, code=0):
        done = self.home.ship("import", *args)
        assert done.returncode == code, done.stdout + done.stderr
        return done

    def refused(self, *words):
        """An import refused for this reason, with nothing changed here."""
        before = self.home.records()
        done = self.bring(code=1)
        last = done.stdout.strip().splitlines()[-1]
        assert last.startswith("Not imported: "), done.stdout
        assert last.endswith("Nothing was changed."), last
        for word in words:
            assert word in last, last
        assert self.home.records() == before
        return last

    def ref(self):
        rows = self.sb.git("ls-remote", str(self.origin)).splitlines()
        found = [r.split("\t") for r in rows if "pipelinekit" in r]
        assert len(found) == 1, rows
        return found[0][1], found[0][0]

    def files(self):
        """{name: text} of the record on the remote."""
        _, sha = self.ref()
        names = self.sb.git("ls-tree", "--name-only", sha, cwd=self.origin)
        return {
            name: self.sb.git("cat-file", "blob", f"{sha}:{name}", cwd=self.origin)
            for name in names.splitlines()
        }

    def forge(self, change=None, drop=(), manifest=None, extra=None, mode="100644",
              seal=True, branch=BRANCH, parent=True):  # fmt: skip
        """Push a record somebody made by hand over the exported one.

        `change`: {name: function of the JSON value or text}; `seal`: list the
        new sizes and hashes, as a careful forger would.
        """
        import ship_records
        import ship_transfer

        ref, old = self.ref()
        files = {n: t + "\n" for n, t in self.files().items()}
        for name, edit in (change or {}).items():
            value = files[name]
            if name.endswith(".json"):
                value = json.loads(value)
                files[name] = ship_records.dump(edit(value) or value).decode()
            else:
                files[name] = edit(value)
        for name in drop:
            files.pop(name)
        files.update(extra or {})
        m = json.loads(files["manifest.json"]) if "manifest.json" in files else None
        if m is not None:
            if seal:
                m["files"] = {
                    n: {
                        "sha256": ship_records.digest(t.encode()),
                        "size": len(t.encode()),
                    }
                    for n, t in files.items()
                    if n != "manifest.json"
                }
            if manifest:
                manifest(m)
            files["manifest.json"] = ship_records.dump(m).decode()
        rows = []
        for name, text in files.items():
            blob = self.cloud.git("hash-object", "-w", "--stdin", data=text)
            rows.append(f"{mode} blob {blob}\t{name}\n")
        tree = self.cloud.git("mktree", data="".join(rows))
        more = ["-p", old] if parent else []
        sha = self.cloud.git("commit-tree", tree, *more, "-m", "x")
        target = ship_transfer.refs_of(branch)[0]
        assert branch != BRANCH or target == ref
        self.cloud.git("push", "-q", "-f", "origin", f"{sha}:{target}")
        return sha
