"""Exercise CLAUDE.md updates through the installer and directly."""
from collections import Counter
import os
import random
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from merge_claude import merge

LOCAL = "\n## Local\n\n"
ROW = "| Render | `render` | user installs |"
TABLE = "| Mine | CLI | Install |\n|----------|-----|---------|\n" + ROW
FRONT = "---\ntitle: Mine\n\n\nowner: me\n---"
PRE = "<pre>\n\n\n## Example\n\n</pre>"


class Install(unittest.TestCase):
    def install(self):
        return subprocess.run(
            ["bash", "scripts/install.sh", "--no-serena"], cwd=ROOT, env=self.env,
            capture_output=True, check=True, text=True).stderr

    def test_merge(self):
        with tempfile.TemporaryDirectory() as home:
            md = Path(home, ".claude", "CLAUDE.md")
            self.env = dict(os.environ, HOME=home, CLAUDE_HOME=str(md.parent),
                            GIT_CONFIG_GLOBAL=home + "/.gitconfig", PIPELINEKIT_GIT_HOOKS="0",
                            PIPELINEKIT_STATE_DIR=home + "/state", XDG_CONFIG_HOME=home + "/.config")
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

            for text in ("<!-- open", "use `<!--` here", "    <!--", TABLE, "```", "## Design",
                         FRONT, PRE):
                check(text, add(text), kit + LOCAL + text + "\n")
            for block in (PRE, FRONT):
                check("local " + block, add("mine") + LOCAL + block + "\n",
                      kit + LOCAL + block + "\n\nmine\n")
            check("adjacent table", kit + TABLE + "\n", kit + LOCAL + TABLE + "\n")
            check("later comment", add("<!-- open") + LOCAL + "<!-- ok -->\n",
                  kit + LOCAL + "<!-- ok -->\n\n<!-- open\n")
            for title in ("Two line\nheading\n---", "Git: my rules\n---", "Note: my rules\n==="):
                check(title, add("mine") + LOCAL + title + "\n",
                      kit + LOCAL + "mine\n\n" + title + "\n")
            check("parents", add("### Child\nBody", add("## Other"), "## Directories"),
                  kit + LOCAL + "### Child\nBody\n\n## Other\n")
            check("nested", add("### Free", add("## Parent\n### Nested"), "## Directories")
                  + LOCAL + "# Later\n## Kept\n",
                  kit + LOCAL + "### Free\n\n## Parent\n### Nested\n\n# Later\n## Kept\n")
            check("early Local", add("## Local\n\nmine"), kit + LOCAL + "mine\n")
            check("closing hashes", add("mine") + "\n## Local ##\n\nold\n",
                  kit + "\n## Local ##\n\nold\n\nmine\n")
            check("CRLF", add("mine").replace("\n", "\r\n"),
                  (kit + LOCAL + "mine\n").replace("\n", "\r\n"))

            original = kit + LOCAL + "one\n## Local\ntwo\n"
            md.write_bytes(original.encode())
            warning = self.install()
            self.assertEqual(md.read_bytes(), original.encode())
            self.assertEqual(md.with_suffix(".md.new").read_bytes(), kit.encode())
            self.assertIn("untouched", warning)


class RandomMerge(unittest.TestCase):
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
                        heading = title + "\nsecond line\n" + ("===" if rank == 1 else "---")
                    text = rng.choice([heading, heading + "\nbody", TABLE, FRONT, PRE,
                                       "~~~md\n## Design\n~~~", "<!--\n# Hidden\n-->",
                                       "- list item", "use `<!--` here", "plain"])
                    lines = (text + rng.choice(["", "  ", "\t"])).split("\n")
                    chunks.setdefault(rng.choice(places + [len(kit)+1]), []).extend([""] + lines)
                    own.extend(lines)
                old = kit + ["## Local"]
                for pos in sorted(chunks, reverse=True):
                    old[pos:pos] = chunks[pos]
                result, *_ = merge(old, kit, kit, kit)
                self.assertEqual(result[:len(kit)], kit)
                self.assertEqual(result.count("## Local"), 1)
                self.assertEqual(Counter(filter(None, result)), Counter(filter(None, kit + own + ["## Local"])))
                again, *_ = merge(result, kit, kit, kit)
                self.assertEqual("\n".join(result).encode(), "\n".join(again).encode())


if __name__ == "__main__":
    unittest.main()
