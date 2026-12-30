"""Compare rewritten hooks with what sh actually starts."""

import os
import random
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_core as core  # noqa: E402
import check_runs  # noqa: E402
from check_fixtures import path_with, path_without  # noqa: E402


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

    def report(self, hooks, quick=True):
        c = core.Check(str(self.root), quick)
        group = {"matcher": "Bash", "hooks": hooks}
        c.settings = {"hooks": {"PreToolUse": [group]}}
        expected = {
            "event": "PreToolUse",
            "matcher": "Bash",
            "command": str(self.script),
            "args": ["git", "git"],
        }
        core.drift_settings(c, {"hooks": [expected]})
        return c.items

    def test_sibling_is_not_a_repair_target(self):
        other = {"type": "command", "command": str(self.script), "args": ["merge"]}
        self.assertEqual(self.report([other])[0]["fix"], core.REPAIR_FIX)
        edited = dict(other, command=self.command, args=["git", "git"])
        self.assertEqual(self.report([other, edited])[0]["fix"], core.KEPT_ARGS_FIX)

    def test_time_needs_shell_support_or_program(self):
        (self.root / "sh").symlink_to("/bin/sh")
        with mock.patch.dict(os.environ, PATH=str(self.root)):
            line = "time " + self.command
            result = subprocess.run(
                ["sh", "-c", line], input=b"input\n", capture_output=True
            )
            entry = {"command": line, "type": "command"}
            self.assertEqual(check_runs.invocation(entry).runs, result.returncode == 23)
            (self.root / "time").symlink_to("/usr/bin/env")
            self.assertTrue(check_runs.invocation(entry).runs)

    def test_wrappers(self):
        path = path_with(self.root / "bin", "timeout")
        patched = mock.patch.dict(os.environ, PATH=path)
        patched.start()
        self.addCleanup(patched.stop)
        for form, expected in [
            ("true && %s", "runs"),
            ("{ %s; }", "runs"),
            ("timeout 5 %s", "runs"),
            ("timeout --foreground -k 2s --signal=TERM 5s %s", "runs"),
            ("timeout -sTERM --kill-after=2 .5 %s", "runs"),
            ("timeout --help 5 %s", ""),
            ("timeout -k nonsense 5 %s", ""),
            ("timeout --unknown 5 %s", ""),
            ("nice -n 3 time-does-not-exist %s", ""),
            ("'{' %s; }", ""),
            ("{ %s; true; }", ""),
        ]:
            entry = {"command": form % self.command, "type": "command"}
            actual = check_runs.runs(entry, str(self.script), ["git", "git"])
            self.assertEqual(actual, expected, form)

    def test_missing_wrapper_is_read_but_never_runs(self):
        read = {
            "timeout": ["timeout 5 %s", "env timeout 5 %s", "bash -c 'timeout 5 %s'"],
            "nohup": ["nohup %s", "timeout 5 nohup %s"],
            "env": ["env A=1 %s", "exec env %s"],
        }
        unread = ["timeout --bad 5 %s", "timeout 5 echo %s", "no-such-wrapper %s"]
        for missing, forms in read.items():
            path = path_without(self.root / missing, missing)
            with mock.patch.dict(os.environ, PATH=path):
                for form in forms:
                    entry = {"command": form % self.command, "type": "command"}
                    call = check_runs.invocation(entry)
                    self.assertEqual(call.script, str(self.script), form)
                    self.assertEqual(call.args, ("git", "git"), form)
                    self.assertFalse(call.runs, form)
                    runs = check_runs.runs(entry, str(self.script), ["git", "git"])
                    self.assertEqual(runs, "", form)
                for form in unread:
                    entry = {"command": form % self.command, "type": "command"}
                    self.assertIsNone(check_runs.invocation(entry), form)

    def test_switches(self):
        for suffix in ("SESSION_CHECK", "OPEN_WORK", "GARDEN", "LOG"):
            switch = "PIPELINEKIT_" + suffix + "=0"
            for prefix in ("", "env "):
                entry = {"command": prefix + switch + " /hooks/session-check.py"}
                self.assertIn(switch, check_runs.switched_off(entry))
                entry["command"] = entry["command"].replace("=0", "=no")
                self.assertFalse(check_runs.switched_off(entry))

    def test_fields(self):
        entry = {
            "type": "command",
            "command": str(self.script),
            "args": ["git", "git"],
            "timeout": 15,
            "if": "Bash(git *)",
            "onFailure": "block",
        }
        for key, value in [
            ("type", "prompt"),
            ("if", "Never"),
            ("timeout", 0.001),
            ("async", True),
            ("shell", "powershell"),
            ("onFailure", "ignore"),
            ("future", {"nested": [1]}),
        ]:
            for quick in (True, False):
                changed = dict(entry, **{key: value})
                items = self.report([changed], quick)
                self.assertTrue(
                    any(
                        key in i["msg"] and i["level"] in ("warn", "fail")
                        for i in items
                    ),
                    (key, items),
                )
        for h in (entry, dict(entry, timeout=30), dict(entry, **{"async": False})):
            self.assertFalse([i for i in self.report([h]) if i["level"] != "pass"])

    def test_strong_copy_does_not_hide_an_unknown_field(self):
        guard = {
            "type": "command",
            "command": str(self.script),
            "args": ["git", "git"],
            "timeout": 15,
            "onFailure": "block",
        }
        items = self.report([guard, dict(guard, future=True)])
        self.assertTrue(any("future=true" in item["msg"] for item in items))
