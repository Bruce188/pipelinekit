"""Exercise CLAUDE.md updates through the installer and directly."""

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from merge_claude import merge

ROOT = Path(__file__).resolve().parents[1]
LOCAL = "\n## Local\n\n"
ROW = "| Render | `render` | user installs |"
TABLE = "| Mine | CLI | Install |\n|----------|-----|---------|\n" + ROW
FRONT = "---\ntitle: Mine\n\n\nowner: me\n---"
PRE = "<pre>\n\n\n## Example\n\n</pre>"


class Install(unittest.TestCase):
    def install(self):
        return subprocess.run(
            ["bash", "scripts/install.sh", "--no-serena"],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            check=True,
            text=True,
        ).stderr

    def test_merge(self):
        with tempfile.TemporaryDirectory() as home:
            md = Path(home, ".claude", "CLAUDE.md")
            self.env = dict(
                os.environ,
                HOME=home,
                CLAUDE_HOME=str(md.parent),
                GIT_CONFIG_GLOBAL=home + "/.gitconfig",
                PIPELINEKIT_GIT_HOOKS="0",
                PIPELINEKIT_STATE_DIR=home + "/state",
                XDG_CONFIG_HOME=home + "/.config",
            )
            self.install()
            self.assertEqual(md.read_text().splitlines().count("## Local"), 1)
            kit = md.read_text().split("\n## Local\n")[0]

            def add(text, base=kit, heading="## Git"):
                return base.replace(heading + "\n", heading + "\n\n" + text + "\n")

            def check(label, source, expected):
                with self.subTest(case=label):
                    md.write_bytes(source.encode())
                    warning = self.install()
                    if label == "early Local":
                        self.assertIn("Local", warning)
                    self.assertTrue(md.read_bytes() == expected.encode(), label)

            for text in (
                "<!-- open",
                "use `<!--` here",
                "    <!--",
                TABLE,
                "```",
                "## Design",
                FRONT,
                PRE,
            ):
                check(text, add(text), kit + LOCAL + text + "\n")
            check(
                "local pre",
                add("mine") + LOCAL + PRE + "\n",
                kit + LOCAL + PRE + "\n\nmine\n",
            )
            check(
                "local front matter",
                add("mine") + LOCAL + FRONT + "\n",
                kit + LOCAL + "mine\n\n" + FRONT + "\n",
            )
            check("adjacent table", kit + TABLE + "\n", kit + LOCAL + TABLE + "\n")
            check(
                "later comment",
                add("<!-- open") + LOCAL + "<!-- ok -->\n",
                kit + LOCAL + "<!-- ok -->\n\n<!-- open\n",
            )
            for title in (
                "Two line\nheading\n---",
                "Git: my rules\n---",
                "Note: my rules\n===",
            ):
                check(
                    title,
                    add("mine") + LOCAL + title + "\n",
                    kit + LOCAL + "mine\n\n" + title + "\n",
                )
            check(
                "parents",
                add("### Child\nBody", add("## Other"), "## Directories"),
                kit + LOCAL + "### Child\nBody\n\n## Other\n",
            )
            check(
                "nested",
                add("### Free", add("## Parent\n### Nested"), "## Directories")
                + LOCAL
                + "# Later\n## Kept\n",
                kit + LOCAL + "### Free\n\n## Parent\n### Nested\n\n# Later\n## Kept\n",
            )
            check("early Local", add("## Local\n\nmine"), kit + LOCAL + "mine\n")
            check(
                "closing hashes",
                add("mine") + "\n## Local ##\n\nold\n",
                kit + "\n## Local ##\n\nold\n\nmine\n",
            )
            check(
                "CRLF",
                add("mine").replace("\n", "\r\n"),
                (kit + LOCAL + "mine\n").replace("\n", "\r\n"),
            )

            original = kit + LOCAL + "one\n## Local\ntwo\n"
            md.write_bytes(original.encode())
            warning = self.install()
            self.assertEqual(md.read_bytes(), original.encode())
            self.assertEqual(md.with_suffix(".md.new").read_bytes(), kit.encode())
            self.assertIn("untouched", warning)

    def test_python_minimum(self):
        with tempfile.TemporaryDirectory() as home:
            stub = Path(home, "python3")
            stub.write_text("#!/bin/sh\nexit 1\n")
            stub.chmod(0o755)
            dest = Path(home, "dest")
            env = dict(
                os.environ,
                HOME=home,
                CLAUDE_HOME=str(dest),
                PATH=home + ":" + os.environ["PATH"],
            )
            run = subprocess.run(
                ["bash", "scripts/install.sh", "--no-serena"],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("3.9", run.stderr)
            self.assertFalse(dest.exists())

    def test_repair_and_restore(self):
        with tempfile.TemporaryDirectory() as home:
            md = Path(home, ".claude", "CLAUDE.md")
            self.env = dict(
                os.environ,
                HOME=home,
                CLAUDE_HOME=str(md.parent),
                USER_NAME="Test",
                USER_EMAIL="test@example.org",
                GIT_CONFIG_GLOBAL=home + "/.gitconfig",
                PIPELINEKIT_GIT_HOOKS="0",
                PIPELINEKIT_STATE_DIR=home + "/state",
                XDG_CONFIG_HOME=home + "/.config",
            )
            self.install()
            base = md.read_text()
            target = Path(home, "instructions")
            md.rename(target)
            md.symlink_to(target)
            target.write_text(base.replace("## Git\n", "## Git\n\nmine\n"))
            self.install()
            with self.subTest(case="symlink"):
                self.assertTrue(md.is_symlink())
                self.assertEqual(target.read_text(), base + "\nmine\n")
            with self.subTest(case="placeholder"):
                md.write_text(base.replace("## Git\n", "## Git\n\nkeep ${USER_NAME}\n"))
                self.install()
                self.assertEqual(md.read_text(), base + "\nkeep ${USER_NAME}\n")

            new = md.with_name("CLAUDE.md.new")
            new.write_bytes(b"personal")
            rev = subprocess.run(
                ["git", "rev-parse", "--verify", "519e950^{commit}"],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            old = base.split("\n## Local")[0]
            if not rev.returncode:
                commit = rev.stdout.strip()
                old = subprocess.check_output(
                    ["git", "show", commit + ":claude/CLAUDE.md.template"],
                    cwd=ROOT,
                    text=True,
                ).replace("${CLAUDE_HOME}", str(md.parent))
                old = old.replace("${USER_NAME}", "Test").replace(
                    "${USER_EMAIL}", "test@example.org"
                )
                manifest = md.parent / "pipelinekit/manifest.json"
                data = json.loads(manifest.read_text())
                data["commit"] = commit
                data.pop("claude_commit", None)
                manifest.write_text(json.dumps(data))
            repaired = old + LOCAL + "personal  "
            broken = (repaired + "\n## Local").replace("\n", "\r\n").encode()
            md.write_bytes(broken)
            self.install()
            self.assertEqual(md.read_bytes(), broken)
            if not rev.returncode:
                self.assertEqual(
                    json.loads(manifest.read_text())["claude_commit"], commit
                )
            with self.subTest(case="backup"):
                self.assertEqual(
                    [p.read_bytes() for p in md.parent.glob("CLAUDE.md.new.bak-*")],
                    [b"personal"],
                )
            for case in ("repair", "restore"):
                if case == "restore":
                    new.write_bytes(b"edited")
                md.write_text(repaired)
                self.install()
                with self.subTest(case=case):
                    self.assertEqual(md.read_text(), base + "\npersonal  \n")
                with self.subTest(cleanup=case):
                    if case == "repair":
                        self.assertFalse(new.exists())
                    else:
                        self.assertEqual(new.read_bytes(), b"edited")


class RandomMerge(unittest.TestCase):
    def test_rule_before_moved_front_matter(self):
        kit = (ROOT / "claude/CLAUDE.md.template").read_text().splitlines()
        old, *_ = merge(FRONT.splitlines() + kit, kit, kit, kit)
        old.insert(old.index("## Git") + 1, "plain rule")
        result, *_ = merge(old, kit, kit, kit)
        expected = ["", "## Local", "", "plain rule", "", *FRONT.splitlines()]
        self.assertEqual(result[len(kit) :], expected)
        self.assertEqual(merge(result, kit, kit, kit)[0], result)

    def test_open_fence_before_another_example(self):
        kit = (ROOT / "claude/CLAUDE.md.template").read_text().splitlines()
        start = kit.index("## Git") + 2
        end = kit.index("## Directories") - 1
        for marker in ("~~~", "```"):
            first = [marker, "unfinished"]
            second = [marker, "example", marker]
            old = kit[:start] + first + kit[start:end] + second + kit[end:]
            result, *_ = merge(old, kit, kit, kit)
            self.assertEqual(result[: len(kit)], kit)
            local = [line for line in result[len(kit) :] if line]
            self.assertEqual(local, ["## Local", *second, *first])
            self.assertEqual(merge(result, kit, kit, kit)[0], result)

    def test_sections_and_blocks(self):
        kit = (ROOT / "claude/CLAUDE.md.template").read_text()
        git, dirs, base = map(kit.index, ("## Git", "## Directories", "## Base"))
        example = kit[kit.index("```bash") : kit.index("\n```\n") + 4]
        edited = example.replace("bash\n", "bash\necho mine\n")
        extra = "```bash\necho mine\n```"
        for label, source, own in [
            ("moved", kit[:git] + kit[dirs:base] + kit[git:dirs] + kit[base:], ""),
            (
                "spaces",
                "\n".join(
                    s + "  " if s.startswith("- ") else s for s in kit.splitlines()
                )
                + "\nmine  ",
                "mine  ",
            ),
            (
                "open",
                kit.replace("## Git\n", "## Git\n\n~~~\nA\n") + LOCAL + "## B\nB",
                "## B\nB\n\n~~~\nA\n",
            ),
            (
                "comment",
                kit.replace("## Git\n", "## Git\n\nA <!--\n") + LOCAL + "B",
                "B\n\nA <!--\n",
            ),
            (
                "open section",
                kit.replace("## Git\n", "## Git\n\n## My\n~~~\nA\n")
                + LOCAL
                + "## B\nB",
                "## B\nB\n\n## My\n~~~\nA",
            ),
            ("adjacent", kit.replace(example, example + "\n" + extra), extra),
            ("edited", kit.replace(example, edited), edited),
            ("front", FRONT + "\n" + kit + "mine", "mine\n\n" + FRONT),
        ]:
            with self.subTest(case=label):
                lines = kit.splitlines()
                result, *_ = merge(source.splitlines(), lines, lines, lines)
                self.assertEqual(result, (kit + LOCAL + own).rstrip("\n").splitlines())

    def test_mixed_files(self):
        rng = random.Random(485)
        text = (ROOT / "claude/CLAUDE.md.template").read_text()
        kit = text.splitlines()
        header, *sections = text.split("\n## ")
        for trial in range(int(os.getenv("MERGE_TRIALS", "40"))):
            with self.subTest(trial=trial):
                rng.shuffle(sections)
                parts = [header]
                own = []
                for section in sections:
                    section = "## " + section
                    if "```bash" in section:
                        if rng.randrange(2):
                            section = section.replace("```bash", "```bash\necho edit")
                            own.append(
                                section[
                                    section.index("```bash") : section.index("\n```\n")
                                    + 4
                                ]
                            )
                        extra = "```bash\necho extra\n```"
                        section = section.replace("\n```\n", "\n```\n" + extra + "\n")
                        own.append(extra)
                    if rng.randrange(2):
                        chunk = rng.choice(
                            [
                                TABLE,
                                PRE,
                                "## A\n### Child\nbody",
                                "line  ",
                                "use `<!--` here",
                                "    <!--",
                                "~~~md\n## Design\n~~~",
                                "One\n---",
                                "Two\nlines\n===",
                                "<!--\n## Hidden\n-->",
                            ]
                        )
                        section += "\n" + chunk + "\n"
                        own.append(chunk)
                    parts.append(section)
                parts.insert(rng.choice([1, len(parts)]), "## Local\n\nlocal  \n")
                own.append("local  ")
                if rng.randrange(2):
                    parts.insert(0, FRONT + "\n")
                    own.append(FRONT)
                if rng.randrange(2):
                    parts.insert(1, "`````\nopen\n")
                    own.append("`````\nopen")
                old = [
                    s + rng.choice(["", "  ", "\t"]) if s.startswith("- ") else s
                    for s in "\n".join(parts).splitlines()
                ]
                result, *_ = merge(old, kit, kit, kit)
                self.assertEqual(result[: len(kit)], kit)
                expected = ["## Local"] + "\n".join(own).splitlines()
                self.assertEqual(
                    Counter(filter(None, result[len(kit) :])),
                    Counter(filter(None, expected)),
                )
                self.assertEqual(merge(result, kit, kit, kit)[0], result)

    def test_counts_and_stability(self):
        rng = random.Random(485)
        kit = (ROOT / "claude/CLAUDE.md.template").read_text().splitlines()
        places = [i + 1 for i, line in enumerate(kit) if line.startswith("## ")]
        for trial in range(400):
            with self.subTest(trial=trial):
                chunks = {}
                own = []
                for number in range(rng.randrange(3, 12)):
                    rank = rng.randint(1, 3)
                    title = f"Note: {trial}-{number}"
                    heading = "#" * rank + " " + title
                    if rank < 3 and rng.randrange(2):
                        heading = (
                            title + "\nsecond line\n" + ("===" if rank == 1 else "---")
                        )
                    text = rng.choice(
                        [
                            heading,
                            heading + "\nbody",
                            TABLE,
                            FRONT,
                            PRE,
                            "~~~md\n## Design\n~~~",
                            "<!--\n# Hidden\n-->",
                            "- list item",
                            "use `<!--` here",
                            "plain",
                        ]
                    )
                    lines = (text + rng.choice(["", "  ", "\t"])).split("\n")
                    chunks.setdefault(rng.choice(places + [len(kit) + 1]), []).extend(
                        [""] + lines
                    )
                    own.extend(lines)
                old = kit + ["## Local"]
                for pos in sorted(chunks, reverse=True):
                    old[pos:pos] = chunks[pos]
                result, *_ = merge(old, kit, kit, kit)
                self.assertEqual(result[: len(kit)], kit)
                self.assertEqual(result.count("## Local"), 1)
                self.assertEqual(
                    Counter(filter(None, result)),
                    Counter(filter(None, kit + own + ["## Local"])),
                )
                again, *_ = merge(result, kit, kit, kit)
                self.assertEqual("\n".join(result).encode(), "\n".join(again).encode())


if __name__ == "__main__":
    unittest.main()
