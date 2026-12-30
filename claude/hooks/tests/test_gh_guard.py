"""bash-guard.py's gh group: protected writes and attribution in GitHub text."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
GUARD = HOOKS / "bash-guard.py"
REFS, RULES, PROT = (
    "block gh.refs-write",
    "block gh.ruleset-write",
    "block gh.protection-write",
)
UNPARSABLE = "block parse.unparsable"
REF = "repos/o/r/git/refs/heads/main"

CASES = [
    (
        "curl -X PUT https://api.github.com/repos/o/r/contents/F "
        '-d \'{"branch":"main"}\'',
        REFS,
    ),
    (
        "curl -X PUT https://api.github.com/repos/o/r/contents/F "
        '-d \'{"branch":"feat"}\'',
        "allow",
    ),
    (
        "gh api graphql -f query='mutation($b:String!){createCommitOnBranch("
        "input:{branch:{branchName:$b}}){clientMutationId}}' -f b=master",
        REFS,
    ),
    (
        "gh api graphql -f query='mutation($b:String!){createCommitOnBranch("
        "input:{branch:{branchName:$b}}){clientMutationId}}' -f b=feat",
        "allow",
    ),
    ("gh api repos/o/r/pulls --jq $Q", UNPARSABLE),
    ('gh api "`echo endpoint`"', "allow"),
    ("gh api `echo endpoint`", UNPARSABLE),
    # writes to a ref, in every spelling of the method
    (f"gh api -X PATCH {REF} -F sha=abc -F force=true", REFS),
    (f"gh api --method PATCH {REF} -f sha=abc", REFS),
    (f"gh api --method=patch {REF}", REFS),
    (f"gh api -XDELETE {REF}", REFS),
    (f"gh api -iXDELETE {REF}", REFS),
    (f"gh api {REF} -X DELETE", REFS),
    (f"gh api /{REF} -X DELETE", REFS),
    (f"gh api https://api.github.com/{REF} -X DELETE", REFS),
    ("gh api 'repos/{owner}/{repo}/git/refs/heads/main?x=1' -X DELETE", REFS),
    ("gh api repos/o/r/git/refs -f ref=refs/heads/x -f sha=abc", REFS),
    (f"gh api {REF} --input body.json -X PATCH", REFS),
    (f"gh api -H 'Accept: x' -X PATCH {REF}", REFS),
    (f"gh api -- {REF} -X PATCH", "allow"),  # after --, -X is no flag: a GET
    # rulesets and branch protection
    ("gh api -X POST repos/o/r/rulesets --input r.json", RULES),
    ("gh api -X PUT repos/o/r/rulesets/1 --input r.json", RULES),
    ("gh api -X DELETE repos/o/r/rulesets/29385424", RULES),
    ("gh api -X DELETE orgs/o/rulesets/1", RULES),
    ("gh api -X DELETE repos/o/r/branches/main/protection", PROT),
    ("gh api -X PUT repos/o/r/branches/main/protection --input p.json", PROT),
    (
        "gh api -X DELETE repos/o/r/branches/main/protection/allow_force_pushes",
        PROT,
    ),
    ("gh api repos/o/r/branches/main/protection/enforce_admins -X POST", PROT),
    # GraphQL mutations of the same things
    (
        "gh api graphql -f query='mutation { updateRef(input: {}) "
        "{ clientMutationId } }'",
        REFS,
    ),
    ("gh api graphql -f query='mutation{deleteRef(input:{refId:\"x\"}){x}}'", REFS),
    ("gh api graphql -f query='mutation { updateRefs(input: {}) { x } }'", REFS),
    (
        "gh api graphql -f query='mutation { deleteBranchProtectionRule(input: {}) "
        "{ x } }'",
        PROT,
    ),
    (
        "gh api graphql -f query='mutation { updateRepositoryRuleset(input: {}) "
        "{ x } }'",
        RULES,
    ),
    ("gh api graphql -F query=@q.graphql", UNPARSABLE),
    ("gh api graphql --input q.json", UNPARSABLE),
    ("gh api graphql -F=query=@q.graphql", UNPARSABLE),
    ('gh api graphql -f query="$Q"', UNPARSABLE),
    ("gh api graphql -f query=$Q", UNPARSABLE),
    ('gh api graphql -f query="${Q}"', UNPARSABLE),
    ('gh api graphql -f query="$(cat m.graphql)"', UNPARSABLE),
    ("gh api graphql -f query=`cat m.graphql`", UNPARSABLE),
    ('gh api graphql -f "$F"', UNPARSABLE),
    (
        "gh api https://h/api/graphql -f query='mutation{deleteRef(input:{}){x}}'",
        REFS,
    ),
    ("gh api /graphql/ -f query='mutation{deleteRef(input:{}){x}}'", REFS),
    # a flag before api: cobra still finds the api command
    (f"gh --help=false api -X PATCH {REF} -F force=true", UNPARSABLE),
    ("gh -h=false api -X DELETE repos/o/r/rulesets/1", UNPARSABLE),
    ("gh --version", "allow"),
    ("gh -h", "allow"),
    ("gh pr list", "allow"),
    # pflag reads -X=PATCH as -X PATCH
    ("gh api -X=GET repos/o/r/rulesets", "allow"),
    ("gh api -X=DELETE repos/o/r/rulesets/1", RULES),
    # xargs adds the endpoint, the method or fields at run time
    (f"echo {REF} | xargs gh api -X DELETE", UNPARSABLE),
    ("xargs -I{} gh api -X DELETE {}", UNPARSABLE),
    (f"echo -X DELETE | xargs gh api {REF}", UNPARSABLE),
    ("xargs gh api graphql", UNPARSABLE),
    ("xargs gh api", UNPARSABLE),
    ("xargs gh api repos/o/r/pulls", "allow"),
    ("gh api -X DELETE {}", UNPARSABLE),
    ("gh api -X DELETE", UNPARSABLE),
    # known only at run time
    ("gh api -X PATCH $E", UNPARSABLE),
    (f"gh api -X $M {REF}", UNPARSABLE),
    # through a wrapper, a shell or after another command
    (f"cd /tmp && gh api -X DELETE {REF}", REFS),
    (f"bash -c 'gh api -X DELETE {REF}'", REFS),
    (f"timeout 5 gh api -X DELETE {REF}", REFS),
    (f"echo $(gh api -X DELETE {REF})", REFS),
    # reads pass
    ("gh api repos/{owner}/{repo}/pulls", "allow"),
    ("gh api repos/o/r/rulesets", "allow"),
    ("gh api repos/o/r/rulesets/1 --jq .rules", "allow"),
    ("gh api repos/o/r/rules/branches/main", "allow"),
    ("gh api repos/o/r/branches/main/protection", "allow"),
    (f"gh api {REF}", "allow"),
    (f"gh api -X GET {REF} -f per_page=1", "allow"),
    ("gh api --paginate repos/o/r/git/refs/heads", "allow"),
    ("gh api graphql -f query='query { viewer { login } }'", "allow"),
    ('gh api graphql -f query=\'{ repository(owner:"o", name:"r") { id } }\'', "allow"),
    ("gh api $E", UNPARSABLE),
    ('gh api "$E"', "allow"),
    ('gh api repos/o/r/pulls --jq "$Q"', "allow"),
    ('M="-X PUT"; gh api $M repos/o/r/pulls/7/merge', UNPARSABLE),
    (f"gh api $M {REF}", UNPARSABLE),
    ("gh api repos/o/r/rulesets/1 $M", UNPARSABLE),
    ("gh api graphql $ARGS", UNPARSABLE),
    ("gh api graphql -f $KEY=x", UNPARSABLE),
    ("gh api graphql -f query='{viewer{login}}' -F n=$PR", "allow"),
    ("gh api graphql -f query='{viewer{login}}' -F owner=\"$OWNER\"", "allow"),
    ("gh api graphql -f query='{viewer{login}}' -F body=@note.md", "allow"),
    ("gh api graphql -f query='{viewer{login}}' -f title='deleteRef fails'", "allow"),
    ("gh alias set rmrule 'api -X DELETE repos/o/r/rulesets/1'", RULES),
    ("gh alias set rmrule '!gh api -X DELETE repos/o/r/rulesets/1'", RULES),
    ("gh alias set co 'pr checkout'", "allow"),
    ("gh repo sync o/r --force", REFS),
    ("gh repo sync o/r", "allow"),
    ("gh api -X PUT repos/o/r/contents/F -f branch=main", REFS),
    ("gh api -X DELETE repos/o/r/contents/F -f branch=master", REFS),
    ("gh api -X GET repos/o/r/contents/F -f branch=main", "allow"),
    ("gh api -X PUT repos/o/r/contents/F -f branch=feat", "allow"),
    (
        "gh api graphql -f query='mutation{createCommitOnBranch(input:"
        '{branch:{branchName:"main"}}){clientMutationId}}\'',
        REFS,
    ),
    (
        "gh api graphql -f query='mutation{createCommitOnBranch(input:"
        '{branch:{branchName:"feat"}}){clientMutationId}}\'',
        "allow",
    ),
    (
        'curl -X DELETE -H "Authorization: Bearer $GH_TOKEN" '
        "https://api.github.com/repos/o/r/rulesets/1",
        RULES,
    ),
    (f"curl -X PATCH https://api.github.com/{REF} -d '{{}}'", REFS),
    ("curl -X PUT https://api.github.com/repos/o/r/branches/main/protection", PROT),
    ("wget --method=DELETE https://api.github.com/repos/o/r/rulesets/1", RULES),
    ("curl -d x https://api.github.com/repos/o/r/rulesets", RULES),
    ("curl -X DELETE https://example.org/repos/o/r/rulesets", "allow"),
    ("curl https://api.github.com/repos/o/r/rulesets/1", "allow"),
    (f"curl -X GET https://api.github.com/{REF}", "allow"),
    ("wget https://api.github.com/repos/o/r/branches/main/protection", "allow"),
    (
        "gh api graphql -f query='query($o:String!)"
        '{repository(owner:$o,name:"r"){id}}\' -F o=x',
        "allow",
    ),
    # other writes and other gh commands are not this group's business
    ("gh api -X POST repos/o/r/issues -f title=x", "allow"),
    ("gh api -X PATCH repos/o/r/pulls/1 -f state=closed", "allow"),
    ("gh pr create --draft --title x --body y", "allow"),
    ("gh ruleset list", "allow"),
    ("gh repo view --json defaultBranchRef", "allow"),
]


def verdict(cmd: str, groups: list[str], cwd: Path) -> str:
    """'allow', 'ask <rule>' or 'block <rule>'."""
    e = dict(os.environ, PIPELINEKIT_LOG="0")
    payload = json.dumps({"tool_input": {"command": cmd}, "cwd": str(cwd)})
    p = subprocess.run(
        [str(GUARD), *groups],
        input=payload,
        capture_output=True,
        text=True,
        env=e,
        timeout=10,
    )
    if p.returncode == 2:
        first = p.stderr.splitlines()[0]
        assert first.startswith("BLOCKED: ") and first.endswith("]"), p.stderr
        assert p.stderr.splitlines()[-1].startswith("Next: "), p.stderr
        return "block " + first[first.rindex("[") + 1 : -1]
    assert p.returncode == 0, p.stderr
    if not p.stdout:
        return "allow"
    out = json.loads(p.stdout)["hookSpecificOutput"]
    return f"{out['permissionDecision']} {out['permissionDecisionReason']}"


@pytest.mark.parametrize("cmd,expected", CASES, ids=[c for c, _ in CASES])
def test_gh_api_writes(cmd, expected, tmp_path, guard_verdict):
    # the group on its own, and every group, as settings.json runs it
    assert guard_verdict(cmd, tmp_path, {"gh"}) == expected
    assert guard_verdict(cmd, tmp_path) == expected


def test_other_groups_leave_gh_alone(tmp_path):
    assert verdict(f"gh api -X DELETE {REF}", ["git", "git"], tmp_path) == "allow"


@pytest.mark.parametrize(
    "cmd",
    [
        "gh pr create --draft --title fix --body 'Summary\n\nBuilt by: Claude Opus'",
        "gh pr edit 12 --body='Changes\nco-authored-by: Codex'",
        "gh issue create --title 'Fix (Generated with Claude Code)' --body ok",
        "gh pr --repo o/r create --title='BUILT BY a bot'",
        "gh pr edit 7 -b 'Details\n\nAuthor: Claude Sonnet 4.6'",
        "gh issue create -t'Generated with Copilot'",
        "gh pr create -dt=Fix -b'Fix\n— GPT-6.3 Astra through Codex (xhigh effort)'",
        "gh pr edit --body $'Summary\\n\\nClaude Opus'",
        "gh issue create --body 'Summary\n**By:** ChatGPT'",
        "gh issue create --label '--title' --body 'Built by: Claude Opus'",
        "gh pr edit 2 --body 'Fix\n\nSigned-off-by: GPT-5.3-Codex'",
        "gh pr edit 4 --body 'Author: Claude Opus <bot@example.invalid>'",
        "gh issue create --body 'Details\n\n\U0001f916 Claude Code'",
        "gh pr edit 7 --body 'Notes\nClaude 3.5 Sonnet'",
        "gh pr create --body 'Notes\n— Claude Opus and GPT-6.3 Astra'",
        "gh pr create --body \"$(cat <<'EOF'\nBuilt by: Claude Opus\nEOF\n)\"",
    ],
)
def test_attribution_in_title_or_body(cmd, tmp_path):
    assert verdict(cmd, ["gh", "gh"], tmp_path) == "block gh.attribution"
    assert verdict(cmd, [], tmp_path) == "block gh.attribution"


@pytest.mark.parametrize(
    "cmd",
    [
        "gh pr create --title 'Fix Claude Code setup' --body 'Closes #7'",
        "gh pr edit 7 --body 'Claude Opus and GPT-6.3 work.\nCodex tests pass.'",
        "gh issue create --body 'Compare Gemini and Claude' --label 'Built by hand'",
        "gh pr edit 7 --add-label '--body-file' --title 'Fix'",
        "gh pr create --title 'Fix $HOME expansion' --body 'Quote `$PATH`'",
        "gh pr create --body \"$(cat <<'EOF'\nSummary\n\nCloses #7\nEOF\n)\"",
        "gh pr list --search 'Built by: Codex'",
        "gh issue edit 12 --body 'Generated with Codex'",
        "echo 'Built by: Claude' && gh pr edit 12 --add-label docs",
    ],
)
def test_clean_or_unrelated_text(cmd, tmp_path):
    assert verdict(cmd, ["gh", "gh"], tmp_path) == "allow"


@pytest.mark.parametrize(
    "cmd",
    [
        "gh pr create --body-file 'pr text.md'",
        "gh pr edit 7 --body-file='pr text.md'",
        "gh issue create -F'pr text.md'",
        "cd sub && gh pr create -F 'pr text.md'",
        "env -C sub gh pr edit --body-file 'pr text.md'",
    ],
)
def test_body_file_in_command_directory(cmd, tmp_path):
    folder = tmp_path / "sub" if "sub " in cmd else tmp_path
    folder.mkdir(exist_ok=True)
    body = folder / "pr text.md"
    body.write_text("Summary\n\nGenerated with Copilot\n")
    assert verdict(cmd, ["gh", "gh"], tmp_path) == "block gh.attribution"
    body.write_text("Summary\n\nCloses #7\n")
    assert verdict(cmd, ["gh", "gh"], tmp_path) == "allow"


@pytest.mark.parametrize(
    "flags",
    [
        "--body-file missing",
        "--body-file -",
        "-F pipe",
        '--body-file="$FILE"',
        '--body "$BODY"',
        '--title="$(cat title)"',
    ],
)
def test_uncheckable_text_is_refused(flags, tmp_path):
    os.mkfifo(tmp_path / "pipe")
    cmd = f"gh pr edit 7 {flags}"
    assert verdict(cmd, ["gh", "gh"], tmp_path) == UNPARSABLE


# What bash-guard.py loads for every command.
BASE_FILES = (
    "bash-guard.py",
    "guardcore.py",
    "gitconfigguard.py",
    "shellrun.py",
    "shellwords.py",
)


def test_a_gh_check_leaves_nothing_beside_the_hooks(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    copied = (*BASE_FILES, "ghguard.py", "mergeguard.py", "prattribution.py")
    for name in copied:
        shutil.copy(HOOKS / name, hooks / name)
    payload = json.dumps(
        {"tool_input": {"command": f"gh api -X DELETE {REF}"}, "cwd": str(tmp_path)}
    )
    e = dict(os.environ, PIPELINEKIT_LOG="0")
    p = subprocess.run(
        [str(hooks / "bash-guard.py"), "gh", "gh"],
        input=payload,
        capture_output=True,
        text=True,
        env=e,
    )
    assert p.returncode == 2 and "[gh.refs-write]" in p.stderr
    assert sorted(f.name for f in hooks.iterdir()) == sorted(copied)


@pytest.mark.parametrize("missing", ["ghguard.py", "mergeguard.py"])
@pytest.mark.parametrize("broken", [None, "", "def unfinished("])
def test_cannot_load_helper(tmp_path, missing, broken):
    for name in (*BASE_FILES, "ghguard.py", "mergeguard.py", "kitlog.py"):
        if name != missing:
            shutil.copy(HOOKS / name, tmp_path)
    if broken is not None:
        (tmp_path / missing).write_text(broken)
    e = dict(os.environ, PIPELINEKIT_STATE_DIR=str(tmp_path))

    def run(cmd):
        return subprocess.run(
            [str(tmp_path / "bash-guard.py")],
            input=json.dumps({"tool_input": {"command": cmd}}),
            capture_output=True,
            text=True,
            env=e,
        )

    assert run("git status").returncode == 0
    p = run("gh pr merge 1")
    assert p.returncode == 2 and "[internal.crash]" in p.stderr
    assert f"cannot load {missing}" in p.stderr
    assert f"cannot load {missing}" in (tmp_path / "events.jsonl").read_text()


@pytest.mark.parametrize("prefix", ["", "!gh "])
def test_saved_write_alias(tmp_path, monkeypatch, prefix):
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yml").write_text(
        f"aliases:\n    rmrule: '{prefix}api -X DELETE repos/o/r/rulesets/1'\n"
    )
    assert verdict("gh rmrule", [], tmp_path) == RULES


@pytest.mark.parametrize("folder", [".claude", "custom"])
def test_installed_merge_step(tmp_path, folder):
    home = tmp_path / folder
    hooks = home / "hooks"
    hooks.mkdir(parents=True)
    for name in (*BASE_FILES, "ghguard.py", "mergeguard.py"):
        shutil.copy(HOOKS / name, hooks)
    ship = home / "skills/ship/ship.py"
    ship.parent.mkdir(parents=True)
    shutil.copy(HOOKS.parent / "skills/ship/ship.py", ship)
    p = subprocess.run(
        [str(hooks / "bash-guard.py")],
        input=json.dumps({"tool_input": {"command": "gh pr merge 5"}}),
        capture_output=True,
        text=True,
        env=dict(os.environ, HOME=str(tmp_path), CLAUDE_HOME=str(home)),
    )
    assert p.returncode == 2
    assert f"python3 ~/{folder}/skills/ship/ship.py merge <pr>" in p.stderr


def test_saved_shell_alias_checks_pr_text(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yml").write_text(
        "aliases:\n    publish: '!gh pr create --body \"$1\"'\n"
    )
    assert (
        verdict("gh publish 'Built by a bot'", [], tmp_path) == "block gh.attribution"
    )
    assert verdict("gh publish 'Release notes'", [], tmp_path) == "allow"


def test_defining_a_shell_alias_does_not_read_a_future_body_file(tmp_path):
    cmd = """gh alias set publish '!gh pr create --body-file "$1"'"""
    assert verdict(cmd, [], tmp_path) == "allow"
