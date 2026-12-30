"""The commands the kit's skills pre-approve (allowed-tools) name the
installed helper only.

Claude Code fills in ${CLAUDE_SKILL_DIR} in a skill's text and in the Bash
rules of its allowed-tools with the folder it loaded the skill from. A Bash
rule matches the whole command text; `*` stands for any text, and a trailing
` *` that is the rule's only wildcard also matches the bare command
(code.claude.com/docs/en/permissions, "Wildcard patterns"). A compound
command (&&, ||, ;, |, &) is allowed only when each of its parts is. The folder is
filled in as it is, so a command holds it in double quotes: a space in a
home such as `/home/u/kit home` would split the path otherwise.
"""

import html
import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]
SKILL_NAMES = sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md"))
# The folders a skill is loaded from: a default install and other homes.
HOMES = ("/home/u/.claude", "/opt/kit-home", "/home/u/kit home")


def skill_text(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def rules_in(text):
    """The rules of the allowed-tools in a skill's text, inline or as a YAML
    list."""
    head = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
    m = re.search(r"^allowed-tools:(.*(?:\n[ \t]*- .*)*)", head, re.M)
    if not m:
        return []
    value = re.sub(r"\n[ \t]*- ", ", ", m.group(1))
    return re.findall(r"[A-Za-z]+(?:\([^()]*\))?", value)


def allowed_tools(name):
    return rules_in(skill_text(name))


def every_bash_command(rule):
    """A rule that lets any Bash command run: Bash, Bash() or Bash(*)."""
    return re.fullmatch(r"Bash(?:\(\s*\**\s*\))?", rule) is not None


def bash_rules(name, skill_dir):
    return [
        r[5:-1].replace("${CLAUDE_SKILL_DIR}", skill_dir)
        for r in allowed_tools(name)
        if r.startswith("Bash(")
    ]


def matches(rule, command):
    """Whether a Bash allow rule covers one command, as the docs describe."""
    # A wildcard for arguments cannot approve a command nested inside them.
    if "$(" in command or "`" in command:
        return False
    if "*" not in rule:
        return command == rule
    if rule.endswith(" *") and rule.count("*") == 1 and command == rule[:-2]:
        return True
    pattern = ".*".join(re.escape(part) for part in rule.split("*"))
    return re.fullmatch(pattern, command, re.S) is not None


def subcommands(command):
    """The commands of a compound command, split at &&, ||, ;, |, & and
    newlines outside quotes, as Claude Code splits it before matching each."""
    parts, part, quote, i = [], "", "", 0
    while i < len(command):
        c = command[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < len(command):
                part, i = part + command[i : i + 2], i + 2
                continue
            quote = "" if c == quote else quote
        elif c == "\\" and i + 1 < len(command):
            part, i = part + command[i : i + 2], i + 2
            continue
        elif c in "'\"":
            quote = c
        elif c in ";|&\n":
            parts.append(part)
            part = ""
            i += 2 if command[i : i + 2] in ("&&", "||") else 1
            continue
        part += c
        i += 1
    parts.append(part)
    return [p.strip() for p in parts if p.strip()]


def allowed(name, skill_dir, command):
    if any(every_bash_command(r) for r in allowed_tools(name)):
        return True
    rules = bash_rules(name, skill_dir)
    parts = subcommands(command)
    return bool(parts) and all(any(matches(r, p) for r in rules) for p in parts)


def preload(name, skill_dir):
    """The command a skill runs when it loads (its !`...` line)."""
    lines = re.findall(r"^!`(.*)`$", skill_text(name), re.M)
    assert len(lines) == 1, name
    return lines[0].replace("${CLAUDE_SKILL_DIR}", skill_dir)


def helper_calls(name, skill_dir):
    """Every `python3 "${CLAUDE_SKILL_DIR}/..."` call in a skill's text."""
    calls = re.findall(r'`(python3 "\$\{CLAUDE_SKILL_DIR\}/[^`]*)`', skill_text(name))
    return [c.strip().replace("${CLAUDE_SKILL_DIR}", skill_dir) for c in calls]


def fenced_commands(name, skill_dir):
    """Every command of the ```bash blocks in a skill's text, as written and
    with its trailing comment left off, with the placeholders filled in."""
    text = skill_text(name)
    blocks = re.findall(r"^ *```bash\n(.*?)^ *```", text, re.S | re.M)
    commands = []
    for line in (line.strip() for block in blocks for line in block.splitlines()):
        if not line or line.startswith("#"):
            continue
        line = (
            line.replace("${CLAUDE_SKILL_DIR}", skill_dir)
            .replace("<page>", "guide")
            .replace("/path/to/repo", "/work/repo")
        )
        commands.append(line)
        bare = re.sub(r"\s+#.*$", "", line)
        if bare != line:
            commands.append(bare)
    return commands


def test_the_matcher_follows_the_documented_examples():
    assert matches("npm run *", "npm run build")
    assert matches("npm run *", "npm run")
    assert not matches("npm run *", "npm install")
    assert matches("ls *", "ls -la")
    assert not matches("ls *", "lsof")
    assert matches("ls*", "lsof")
    assert matches("* --help *", "npm --help x")
    assert not matches("* --help *", "npm --help")
    assert matches("npm run build", "npm run build")
    assert not matches("npm run build", "npm run build --watch")


def test_a_compound_command_is_allowed_only_when_each_part_is():
    assert subcommands("a && b || c; d | e & f\ng") == list("abcdefg")
    assert subcommands("echo 'a && b' \"c; d\"") == ["echo 'a && b' \"c; d\""]
    skill_dir = "/home/u/.claude/skills/docs-writer"
    render = f'python3 "{skill_dir}/render.py"'
    assert allowed("docs-writer", skill_dir, f"{render} && {render} --check")
    assert allowed("docs-writer", skill_dir, f"{render} 'a && b'")
    assert not allowed("docs-writer", skill_dir, f"{render} && rm -rf build")


@pytest.mark.parametrize("home", HOMES)
@pytest.mark.parametrize("substitution", ["$(pwd)", "`pwd`"])
def test_command_substitution_in_helper_arguments_asks(home, substitution):
    skill_dir = f"{home}/skills/docs-writer"
    render = f'python3 "{skill_dir}/render.py"'
    assert not allowed("docs-writer", skill_dir, f"{render} {substitution}")
    assert not allowed("docs-writer", skill_dir, f'{render} --title "{substitution}"')


@pytest.mark.parametrize(
    "head",
    [
        "---\nname: x\nallowed-tools: Read, Bash\n---\n",
        "---\nname: x\nallowed-tools:\n  - Read\n  - Bash\n  - Grep\n---\n",
        "---\nname: x\nallowed-tools: Read, Bash(*)\n---\n",
        "---\nname: x\nallowed-tools:\n  - Bash()\n---\n",
        "---\nname: x\nallowed-tools:\n- Read\n- Bash\npaths:\n  - docs/**\n---\n",
    ],
)
def test_a_rule_for_every_bash_command_is_found_inline_and_in_a_list(head):
    assert any(every_bash_command(r) for r in rules_in(head)), rules_in(head)
    assert not every_bash_command('Bash(python3 "${CLAUDE_SKILL_DIR}/render.py" *)')


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_no_skill_lets_every_bash_command_run(name):
    rules = allowed_tools(name)
    assert not [r for r in rules if every_bash_command(r)], (name, rules)


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_no_bash_rule_starts_with_a_wildcard_before_the_path(name):
    for rule in bash_rules(name, "${CLAUDE_SKILL_DIR}"):
        assert not rule.startswith("*"), (name, rule)
        program, _, rest = rule.partition(" ")
        path = rest.split(" ", 1)[0] if program == "python3" else program
        assert "*" not in path, (name, rule)
        # The one wildcard a rule may hold takes the arguments, after a space.
        assert rule.count("*") <= 1, (name, rule)
        assert "*" not in rule or rule.endswith(" *"), (name, rule)


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_no_skill_pre_approves_every_command(name):
    # A bare `Bash`, or a rule that is only a wildcard, takes any command.
    assert not {"Bash", "Bash()", "Bash(*)"} & set(allowed_tools(name)), name


def test_docs_writer_runs_its_own_scripts_and_nothing_else_unasked():
    skill_dir = "/home/u/.claude/skills/docs-writer"
    calls = re.findall(
        r'^\s*(python3 "\$\{CLAUDE_SKILL_DIR\}/[^#\n]*)',
        skill_text("docs-writer"),
        re.M,
    )
    assert len(calls) >= 5, calls
    for call in calls:
        command = call.strip().replace("${CLAUDE_SKILL_DIR}", skill_dir)
        assert allowed("docs-writer", skill_dir, command), command
    for command in ("ls", "git push", "python3 docs-writer/render.py", "rm -r docs"):
        assert not allowed("docs-writer", skill_dir, command), command


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_a_command_holds_the_skill_folder_in_double_quotes(name):
    # In a rule, in the load command and in the text: a path the Read tool
    # takes as it is needs none.
    found = re.findall(
        r'(?:python3|bash) ("?)\$\{CLAUDE_SKILL_DIR\}/[^\s"`)]*("?)', skill_text(name)
    )
    assert all(quotes == ('"', '"') for quotes in found), (name, found)


def test_kit_and_ship_name_their_helper_by_the_skill_folder():
    assert allowed_tools("kit") == [
        'Bash(python3 "${CLAUDE_SKILL_DIR}/check.py" *)',
        'Bash(python3 "${CLAUDE_SKILL_DIR}/update.py" plan)',
        'Bash(python3 "${CLAUDE_SKILL_DIR}/protect.py" plan)',
    ]
    assert allowed_tools("ship") == [
        'Bash(python3 "${CLAUDE_SKILL_DIR}/ship.py" *)',
        'Bash(python3 "${CLAUDE_SKILL_DIR}/ship_stack.py" update *)',
        "Bash(python3 ~/.claude/skills/judge-loop/loop.py status *)",
        "Bash(python3 ~/.claude/skills/judge-loop/loop.py skip *)",
    ]


def test_ship_runs_only_the_status_and_skip_of_the_judge_loop_unasked():
    skill_dir = "/home/u/.claude/skills/ship"
    loop = "python3 ~/.claude/skills/judge-loop/loop.py"
    for command in ("status", "status --json", 'skip --reason "a typo"'):
        assert allowed("ship", skill_dir, f"{loop} {command}"), command
    for command in ("start x", "accept", "settle", "statusx", "skipped"):
        assert not allowed("ship", skill_dir, f"{loop} {command}"), command


@pytest.mark.parametrize("home", HOMES)
@pytest.mark.parametrize("name", ["kit", "ship"])
def test_the_helper_runs_without_a_prompt_from_any_home(name, home):
    skill_dir = f"{home}/skills/{name}"
    assert allowed(name, skill_dir, preload(name, skill_dir)), preload(name, skill_dir)
    calls = helper_calls(name, skill_dir)
    assert len(calls) >= 6, calls
    for call in calls:
        assert allowed(name, skill_dir, call), call


@pytest.mark.parametrize("home", HOMES)
def test_the_update_itself_still_asks(home):
    skill_dir = f"{home}/skills/kit"
    assert "`update.py apply --to`" in skill_text("kit")
    assert "protect.py apply OWNER/NAME" in skill_text("kit")
    for call in (
        f'python3 "{skill_dir}/update.py" apply --to {"0" * 40}',
        f'python3 "{skill_dir}/update.py" plan --to abc',
        f'python3 "{skill_dir}/update.py" planx',
        f'python3 "{skill_dir}/update.py"',
        f'python3 "{skill_dir}/protect.py" apply o/r',
        f'python3 "{skill_dir}/protect.py" plan; gh api -X DELETE x',
        f'python3 "{skill_dir}/protect.py"',
    ):
        assert not allowed("kit", skill_dir, call), call


@pytest.mark.parametrize("home", HOMES)
def test_a_lookalike_helper_in_a_project_asks(home):
    for name, script, args in (
        ("kit", "check.py", ""),
        ("kit", "update.py", " plan"),
        ("kit", "protect.py", " plan"),
        ("ship", "ship.py", " status"),
    ):
        skill_dir = f"{home}/skills/{name}"
        for path in (
            f"/work/project/x/skills/{name}",
            f"x/skills/{name}",
            f"./skills/{name}",
            f"{skill_dir}/../../../work/x/skills/{name}",
            f"{skill_dir}x",
            f"{home}/skills/{name}-old",
        ):
            for command in (
                f"python3 {path}/{script}{args}",
                f'python3 "{path}/{script}"{args}',
            ):
                assert not allowed(name, skill_dir, command), command
    skill_dir = f"{home}/skills/kit"
    assert not allowed("kit", skill_dir, f'python3 "{skill_dir}/check.pyc"')
    assert not allowed("kit", skill_dir, f'python3 "{skill_dir}/check_core.py"')


def test_docs_writer_names_its_helpers_by_the_skill_folder():
    assert allowed_tools("docs-writer") == [
        "Read",
        "Write",
        "Edit",
        "Glob",
        "Grep",
        'Bash(python3 "${CLAUDE_SKILL_DIR}/render.py" *)',
        'Bash(python3 "${CLAUDE_SKILL_DIR}/verify_toc.py" *)',
        'Bash(python3 "${CLAUDE_SKILL_DIR}/richness_check.py" *)',
    ]


@pytest.mark.parametrize("home", HOMES)
def test_docs_writer_runs_its_commands_without_a_prompt_from_any_home(home):
    skill_dir = f"{home}/skills/docs-writer"
    commands = fenced_commands("docs-writer", skill_dir)
    assert len(commands) >= 8, commands
    for script in ("render.py", "verify_toc.py", "richness_check.py"):
        assert any(
            c.startswith(f'python3 "{skill_dir}/{script}" ') for c in commands
        ), script
    for script in ("render.py", "verify_toc.py"):
        assert f'python3 "{skill_dir}/{script}"' in commands, script
    # The tests stay in the kit's checkout, not in the installed skill: they
    # ask, as any other command does.
    checkout = [c for c in commands if c.startswith("bash claude/skills/")]
    assert len(checkout) == 2, commands
    for command in commands:
        assert allowed("docs-writer", skill_dir, command) != (command in checkout), (
            command
        )


@pytest.mark.parametrize("home", HOMES)
def test_docs_writer_asks_for_any_other_command(home):
    skill_dir = f"{home}/skills/docs-writer"
    for command in (
        "rm -rf build",
        "git push origin main",
        "pip install markdown pygments",
        "python3 render.py",
        "python3 -m render",
        "python3 claude/skills/docs-writer/render.py",
        "python3 /work/project/x/skills/docs-writer/verify_toc.py",
        f'python3 "{skill_dir}/render.py/../../../../work/x.py"',
        f'python3 "{skill_dir}x/render.py"',
        f'python3 "{skill_dir}/render.pyc"',
        f'python3 "{home}/skills/docs-writer-old/richness_check.py" --all',
        f'bash "{skill_dir}/tests/other.sh"',
        f'bash "{skill_dir}/tests/test_render.sh"',
        f'bash "{skill_dir}/tests/test_render.sh"; rm -rf build',
        f'bash "{skill_dir}/tests/test_render.sh" x',
        f'python3 "{skill_dir}/render.py" && rm -rf build',
        f'python3 "{skill_dir}/render.py"; rm -rf build',
        f'python3 "{skill_dir}/render.py" || rm -rf build',
        f'python3 "{skill_dir}/render.py" | sh',
        f'python3 "{skill_dir}/render.py" & rm -rf build',
        f'python3 "{skill_dir}/render.py"\nrm -rf build',
        f"head -30 {skill_dir}/snippets/search-widget.html",
    ):
        assert not allowed("docs-writer", skill_dir, command), command


def table_rows(name):
    """The rows of a skill in docs-source/skills.md and documentation/skills.html,
    as plain text."""
    repo = SKILLS.parents[1]
    md = (repo / "docs-source" / "skills.md").read_text(encoding="utf-8")
    page = (repo / "documentation" / "skills.html").read_text(encoding="utf-8")
    md_rows = [line for line in md.splitlines() if line.startswith(f"| `{name}` |")]
    html_rows = [
        html.unescape(re.sub(r"<[^>]+>", "", row))
        for row in re.findall(r"<tr>(.*?)</tr>", page, re.S)
        if row.strip().startswith(f"<td><code>{name}</code></td>")
    ]
    return md_rows, html_rows


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_the_skills_table_names_every_helper_a_skill_runs_unasked(name):
    helpers = []
    for rule in bash_rules(name, "${CLAUDE_SKILL_DIR}"):
        words = rule.split(" ")
        if words[0] != "python3" or len(words) < 2:
            continue
        helper = words[1].strip('"').rsplit("/", 1)[-1]
        if len(words) > 2 and words[2] != "*":
            helper += " " + words[2]
        helpers.append(helper)
    if not helpers:
        return
    if name == "docs-writer":
        helpers.append("Any other Bash command asks")
    for rows in table_rows(name):
        flat = [row.replace("`", "") for row in rows]
        assert any(all(h in row for h in helpers) for row in flat), (name, helpers)
