"""Compare rewritten hooks with what sh actually starts."""

import random
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_core as core  # noqa: E402
import check_runs  # noqa: E402


class Edits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.script = self.root / "bash-guard.py"
        self.script.write_text('#!/bin/sh\nread -r line\necho "$line:$*"\nexit 23\n')
        self.script.chmod(0o755)
        self.command = shlex.quote(str(self.script)) + " git git"

    def test_shell_sample(self):
        rng = random.Random(484)
        missing = self.root / "missing"
        prefixes = [
            "",
            "env ",
            "exec ",
            "command ",
            "A=1 ",
            "false && ",
            "echo ",
            f"cd {missing} && ",
            f"env -C {missing} ",
            f"cd {self.root} && ",
            f"env -C {self.root} ",
        ]
        healthy = 0
        for _ in range(300):
            line = rng.choice(prefixes) + rng.choice(["", "env ", "echo "])
            line += rng.choice([self.command, self.command, self.command + " extra"])
            line += rng.choice(["", "", ";", " || true", " </dev/null"])
            entry = {"command": line, "type": "command"}
            result = subprocess.run(
                ["sh", "-c", line],
                input="input\n",
                text=True,
                capture_output=True,
                timeout=2,
            )
            if check_runs.runs(entry, str(self.script), ["git", "git"]) == "runs":
                healthy += 1
                self.assertEqual(
                    (result.returncode, result.stdout), (23, "input:git git\n"), line
                )
        self.assertGreater(healthy, 10)
