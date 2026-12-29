"""Interrupt real checkouts in isolated process groups. No network required."""

import os
import random
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

SETUP = Path(__file__).resolve().parents[1] / "scripts/cloud/setup.sh"
SEED = 521

# Publish just the index and worktree for F3. For F2 simulate the short
# write and normal error exit that leaves no index.lock behind.
WRAPPER = """#!/bin/bash
if [[ $2 == checkout-index && $FAULT == retry ]]; then
    printf 'ol' >data
    printf x >/dev/full
    exit 1
fi
if [[ $3 == checkout ]]; then
    case "$FAULT" in
        limit)
            trap '' XFSZ
            ulimit -f "$BLOCKS"
            exec "$REAL" "$@" ;;
        published)
            "$REAL" -C "$2" read-tree --reset -u origin/next || exit 1
            kill -KILL 0 ;;
        short)
            printf 'new' >"$2/data"
            printf x >/dev/full
            exit 1 ;;
    esac
fi
exec "$REAL" "$@"
"""


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.dest = home / ".local/share/pipelinekit"
        self.src = home / "src"
        self.src.mkdir()
        self.env = dict(
            HOME=str(home),
            PATH=f"{home}:{os.environ['PATH']}",
            REAL=shutil.which("git"),
            PIPELINEKIT_REPO=str(self.src),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test",
            GIT_COMMITTER_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.org",
            GIT_COMMITTER_EMAIL="test@example.org",
        )
        wrapper = home / "git"
        wrapper.write_text(WRAPPER)
        wrapper.chmod(0o755)
        self.git(self.src, "init", "-qb", "main")
        self.write(
            "scripts/install.sh",
            """# --no-serena) --git-hooks)
git -C "$(dirname "$0")" rev-parse HEAD >"$HOME/installed"
git config --global core.hooksPath "$HOME/.claude/git-hooks"
""",
        )
        self.write(".gitignore", "private*\n")
        self.write("data", "old data")
        rng = random.Random(SEED)
        self.names = rng.sample(range(100, 999), 8)
        for i, name in enumerate(self.names):
            self.write(str(name), "@private" if i % 2 else rng.randbytes(64).hex())
        self.write("shape", "old file")
        self.write("link", "@../../../personal")
        self.personal = home / "personal"
        self.personal.mkdir()
        (self.personal / "0").write_bytes(rng.randbytes(64))
        self.original = (self.personal / "0").read_bytes()
        self.write("folder/child", "old child")
        self.write("convert", "@data")
        self.write("mode", "script")
        self.write("remove", "removed")
        self.write("rename", "renamed")
        self.commit()
        self.git(self.src, "switch", "-qc", "next")
        self.write("data", "new data")
        for name in ("shape", "link", "convert", "remove", "folder/child"):
            (self.src / name).unlink()
        (self.src / "folder").rmdir()
        self.write("folder", "flat")
        self.write("convert", "regular")
        (self.src / "mode").chmod(0o755)
        (self.src / "rename").rename(self.src / "moved")
        for name in self.names:
            (self.src / str(name)).unlink()
            self.write(f"{name}/child", rng.randbytes(64).hex())
        for directory in ("shape", "link"):
            for i in range(10):
                self.write(f"{directory}/{i}", rng.randbytes(64).hex())
        self.commit()
        self.new = self.git(self.src, "rev-parse", "HEAD")
        self.git(self.src, "switch", "-q", "main")
        self.clone()

    def write(self, name, data):
        file = self.src / name
        file.parent.mkdir(exist_ok=True)
        if data.startswith("@"):
            file.symlink_to(data[1:])
        else:
            file.write_text(data)

    def commit(self):
        self.git(self.src, "add", "-A")
        self.git(self.src, "commit", "-qm", "test: fixture")

    def git(self, cwd, *args):
        return subprocess.check_output(
            ["git", *args], env=self.env, cwd=cwd, text=True
        ).strip()

    def clone(self):
        self.git(self.src, "clone", "-q", self.src, self.dest)
        (self.dest / "private").write_text("mine")
        self.git(
            self.dest,
            "config",
            "filter.stop.smudge",
            'if test %f = "$STOP"; then kill -KILL 0; fi; cat',
        )

    def setup_run(self, fault="", stop="", killed=False):
        (self.dest / ".git/info/attributes").write_text(
            f"{stop} filter=stop\n" if stop else ""
        )
        result = subprocess.run(
            ["bash", SETUP, "next"],
            env=dict(self.env, FAULT=fault, STOP=stop),
            start_new_session=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(
            result.returncode,
            -signal.SIGKILL if killed else 0,
            result.stdout + result.stderr,
        )
        if not killed:
            self.assertEqual(len(result.stdout.splitlines()), 1)
        return result.stdout

    def check_repair(self):
        out = self.setup_run()
        log = Path(self.env["HOME"]) / ".local/state/pipelinekit/cloud-setup.log"
        self.assertIn(" installed", out, out + log.read_text())
        installed = Path(self.env["HOME"]) / "installed"
        self.assertEqual(installed.read_text().strip(), self.new)
        self.assertEqual(self.git(self.dest, "rev-parse", "HEAD"), self.new)
        self.assertEqual(self.git(self.dest, "status", "--porcelain"), "")
        self.assertEqual((self.dest / "private").read_text(), "mine")
        self.assertEqual((self.personal / "0").read_bytes(), self.original)
        return out

    def test_f1(self):
        self.setup_run(stop="shape/2", killed=True)
        self.assertTrue((self.dest / ".git/index.lock").exists())
        self.check_repair()

    def test_f2(self):
        self.assertIn("No space left", self.setup_run("short"))
        out = self.check_repair()
        (saved,) = self.dest.parent.glob("pipelinekit.saved.*")
        self.assertIn(str(saved), out)
        self.check_repair()
        self.assertEqual((saved / "data").read_text(), "new")

    def test_f3(self):
        self.git(self.src, "switch", "-qC", "next", "main")
        self.write("data", "new data")
        self.write("mode", "different")
        self.commit()
        self.new = self.git(self.src, "rev-parse", "HEAD")
        self.setup_run("published", killed=True)
        self.setup_run(stop="data", killed=True)
        self.check_repair()

    def test_short_git_write(self):
        # Limit the checkout process only. Git itself writes a prefix,
        # then receives EFBIG from the kernel and cleans up its lock.
        self.git(self.src, "switch", "-q", "next")
        self.write("large", "a" * 65536)
        self.commit()
        self.new = self.git(self.src, "rev-parse", "HEAD")
        self.env["BLOCKS"] = "20"
        self.assertIn("failed", self.setup_run("limit"))
        partial = (self.dest / "large").read_bytes()
        self.assertEqual(len(partial), 20 * 1024)
        self.assertFalse((self.dest / ".git/index.lock").exists())
        out = self.check_repair()
        (saved,) = self.dest.parent.glob("pipelinekit.saved.*")
        self.assertIn(str(saved), out)
        self.assertEqual((saved / "large").read_bytes(), partial)

    def test_exiting_git(self):
        # An exiting process is unreadable until the kernel has removed it.
        site = Path(self.env["HOME"]) / "site"
        site.mkdir()
        self.env["PYTHONPATH"] = str(site)
        git = subprocess.Popen(
            [self.env["REAL"], "cat-file", "--batch"],
            cwd=self.src,
            stdin=subprocess.PIPE,
        )
        self.addCleanup(git.communicate)
        hook = """import pathlib
real, left = pathlib.Path.readlink, [%d]
def readlink(path):
    if str(path) == "/proc/%d/cwd" and left[0]:
        left[0] -= 1
        raise PermissionError(13, "Permission denied", str(path))
    return real(path)
pathlib.Path.readlink = readlink
"""
        self.setup_run(stop="shape/2", killed=True)
        (site / "sitecustomize.py").write_text(hook % (10**9, git.pid))
        self.assertIn("cannot verify interrupted checkout", self.setup_run())
        (site / "sitecustomize.py").write_text(hook % (2, git.pid))
        self.check_repair()

    def test_retry(self):
        self.setup_run("published", killed=True)
        for name in ("HEAD", "refs/heads/next"):
            (self.dest / f".git/{name}.lock").touch()
        for _ in range(2):
            self.assertIn("No space left", self.setup_run("retry"))
            self.assertEqual((self.dest / "data").read_bytes(), b"ol")
        self.check_repair()

    def test_seeded(self):
        rng = random.Random(SEED)
        points = [f"{d}/{i}" for d in ("link", "shape") for i in range(10)]
        points += [f"{n}/child" for n in self.names]
        for i, point in enumerate(rng.sample(points, 12)):
            with self.subTest(seed=SEED, point=point):
                if i:
                    shutil.rmtree(self.dest)
                    self.clone()
                # A private commit reachable only through a local tag.
                commit = self.git(
                    self.dest, "commit-tree", "HEAD^{tree}", "-m", "private"
                )
                self.git(self.dest, "tag", "keep", commit)
                planted = self.dest / "private-note"
                note = rng.randbytes(42)
                planted.write_bytes(note)
                self.setup_run(stop=point, killed=True)
                if i % 3 == 0:
                    # An interrupted recovery writing an old regular file.
                    self.setup_run(stop="folder/child", killed=True)
                elif i % 3 == 1:
                    self.assertIn("No space left", self.setup_run("short"))
                else:
                    # A second interruption after Git publishes its index.
                    self.setup_run("published", killed=True)
                    self.setup_run(stop="data", killed=True)
                self.check_repair()
                self.assertEqual(planted.read_bytes(), note)
                self.assertEqual(self.git(self.dest, "rev-parse", "keep"), commit)

    def test_ignored_case_collision(self):
        (self.dest / ".git/info/exclude").write_text("MOVED\n")
        planted = self.dest / "MOVED"
        planted.write_text("mine")
        self.assertIn("ignored", self.setup_run())
        self.assertEqual(planted.read_text(), "mine")


if __name__ == "__main__":
    unittest.main()
