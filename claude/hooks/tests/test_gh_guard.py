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
    ("gh api $E", "allow"),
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
def test_gh_api_writes(cmd, expected, tmp_path):
    # as settings.json runs it for `gh *`, and with every group
    assert verdict(cmd, ["gh", "gh"], tmp_path) == expected
    assert verdict(cmd, [], tmp_path) == expected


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
        "gh pr new --body 'Built by: Claude Opus'",
        r"gh pr edit 7 --body 'Fix\nBuilt by: Claude Opus'",
        "gh pr edit 7 -b '_Generated by [Claude Code](https://example.invalid)_'",
        "gh issue edit 12 --body 'Generated with Codex'",
        "gh issue comment 12 -b 'Built by: Codex'",
        "gh pr comment 12 --body 'Built by: Codex'",
        "gh pr review 12 -a -b 'Built by: Codex'",
        "gh release create v1 -d -n 'Built by: Codex'",
        "gh release edit v1 --notes='Built by: Codex'",
        "gh api -X PATCH repos/o/r/pulls/1 -f body='Fix\n\nBuilt by: Claude Opus'",
        "gh api repos/o/r/pulls -ftitle=x -fbody='Built by: Claude Opus'",
        "gh api /repos/o/r/issues --raw-field='title=Generated with Codex'",
        "gh api repos/o/r/issues/1/comments -F body='Built by: Claude Opus'",
        "gh api -XPATCH 'repos/{owner}/{repo}/issues/comments/9' -f body='Codex'",
        "gh api repos/o/r/pulls/1/reviews -f 'comments[][body]=Built by: Codex'",
        "gh api repos/o/r/releases -f body='Built by: Codex'",
        "gh api repos/o/r/pulls -f body=\"$(cat <<'EOF'\nBuilt by: Codex\nEOF\n)\"",
        "gh api graphql -f query='mutation{updatePullRequest(input:{pullRequestId:"
        '"x",body:"Fix\\nBuilt by: Claude Opus"}){clientMutationId}}\'',
        "gh pr edit 2 -b 'Author: `Claude Opus`'",
        "gh pr create -b 'Author: _Claude Opus_'",
        "gh issue create -b 'Author: [Claude Code](https://example.org/a_(b))'",
        "gh issue create -b 'Author: Claude Opus 4.6 via Claude Code'",
        "gh api graphql -f 'query=mutation {addComment(input:{"
        'subjectId:"x",body:"Author: Claude"}){clientMutationId}}\'',
        "gh api graphql -f 'query=mutation($text:String!){addComment(input:{"
        "subjectId:\"x\",body:$text}){clientMutationId}}' -f 'text=Codex'",
        "gh pr edit 2 -b 'Author: Claude Opus (high effort (default))'",
        "gh api -f 'query=mutation{addComment(input:{"
        'subjectId:"x",body:"Built by: Claude"}){clientMutationId}}\' -- graphql',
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
        "gh pr review 12 -r -b 'Rename this'",
        "gh release create v1 -p -n 'First release' --target 'Built by hand'",
        "gh api repos/o/r/pulls -f title=Fix -f body='Quote `$PATH`' -f base=main",
        "gh api -X POST repos/o/r/issues/1/labels -f 'labels[]=built by hand'",
        'gh api -X PATCH repos/o/r/pulls/1 -f state="$S"',
        "gh api 'repos/o/r/pulls?per_page=5' --jq '.[] | select(.b == \"Built by\")'",
        "echo 'Built by: Claude' && gh pr edit 12 --add-label docs",
        'gh api graphql -f \'query=query{search(query:"Built by",'
        "type:ISSUE,first:1){issueCount}}'",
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
        "api --input -",
        "api --input missing.json",
        "api --input bad.json",
        'api --input "$FILE"',
        "api -F body=@missing",
        "api -F body=@-",
        'api -f body="$BODY"',
        'api -f "$FIELD"',
    ],
)
def test_uncheckable_text_is_refused(flags, tmp_path):
    os.mkfifo(tmp_path / "pipe")
    (tmp_path / "bad.json").write_text("not JSON")
    cmd = f"gh pr edit 7 {flags}"
    if flags.startswith("api "):
        cmd = f"gh api -X PATCH repos/o/r/pulls/7 {flags[4:]}"
    assert verdict(cmd, ["gh", "gh"], tmp_path) == UNPARSABLE


@pytest.mark.parametrize(
    "send",
    [
        "gh api -X PATCH repos/o/r/pulls/7 --input body.json",
        "gh api repos/o/r/issues --input=body.json",
        "cd sub && gh api repos/o/r/pulls/7/reviews --input body.json",
    ],
)
def test_the_json_a_gh_api_write_sends(send, tmp_path):
    folder = tmp_path / "sub" if "sub " in send else tmp_path
    folder.mkdir(exist_ok=True)
    file = folder / "body.json"
    for data in (
        {"body": "Fix\n\nBuilt by: Claude Opus"},
        {"title": "Generated with Codex"},
        {"comments": [{"path": "a.py", "body": "Built by: Codex"}]},
    ):
        file.write_text(json.dumps(data))
        assert verdict(send, ["gh", "gh"], tmp_path) == "block gh.attribution"
    file.write_text(json.dumps({"body": "Closes #7", "head": "built by hand"}))
    assert verdict(send, ["gh", "gh"], tmp_path) == "allow"


def test_the_text_of_a_field_read_from_a_file(tmp_path):
    cmd = "gh api -X PATCH repos/o/r/pulls/7 -F body=@body.md"
    (tmp_path / "body.md").write_text("Fix\n\nBuilt by: Claude Opus\n")
    assert verdict(cmd, ["gh", "gh"], tmp_path) == "block gh.attribution"
    (tmp_path / "body.md").write_text("Fix\n\nCloses #7\n")
    assert verdict(cmd, ["gh", "gh"], tmp_path) == "allow"


def test_a_gh_check_leaves_nothing_beside_the_hooks(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    names = (
        "bash-guard.py",
        "shellwords.py",
        "ghguard.py",
        "mergeguard.py",
        "prattribution.py",
    )
    for name in names:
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
    assert sorted(f.name for f in hooks.iterdir()) == sorted(names)


def test_without_ghguard_a_gh_command_is_refused(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for name in ("bash-guard.py", "shellwords.py"):
        shutil.copy(HOOKS / name, hooks / name)
    e = dict(os.environ, PIPELINEKIT_LOG="0")

    def run(cmd: str) -> int:
        payload = json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)})
        return subprocess.run(
            [str(hooks / "bash-guard.py")],
            input=payload,
            capture_output=True,
            text=True,
            env=e,
        ).returncode

    assert run("gh api repos/o/r/pulls") == 2
    assert run("git status") == 0


# The merge rule reads mergeguard.py, also for a command name known only at
# run time; without it, the rule refuses rather than lets a merge through.
@pytest.mark.parametrize("cmd", ["gh pr merge 1", '"$GH" pr merge 1'])
def test_without_mergeguard_the_merge_rule_refuses(tmp_path, cmd):
    for name in ("bash-guard.py", "shellwords.py", "ghguard.py"):
        shutil.copy(HOOKS / name, tmp_path / name)
    payload = json.dumps({"tool_input": {"command": cmd}, "cwd": str(tmp_path)})
    p = subprocess.run(
        [str(tmp_path / "bash-guard.py"), "merge"],
        input=payload,
        capture_output=True,
        text=True,
        env=dict(os.environ, PIPELINEKIT_LOG="0"),
    )
    assert p.returncode == 2 and "[internal.crash]" in p.stderr, p.stderr


@pytest.mark.parametrize(
    "credit,blocked",
    [
        ("Built  by: Claude", True),
        ("Built by: CursorTools", False),
        ("Built by:\nClaude Code setup works", False),
        ("Built by: GPT-4o", True),
    ],
)
def test_commit_model_credit(tmp_path, credit, blocked):
    msg = tmp_path / "msg"
    msg.write_text(f"fix: handle input\n\n{credit}\n")
    result = subprocess.run(
        [HOOKS.parent / "git-hooks" / "commit-msg", msg],
        capture_output=True,
        text=True,
        env=dict(os.environ, PIPELINEKIT_LOG="0"),
    )
    assert result.returncode == int(blocked)
    assert ("[commit-msg.ai-attribution]" in result.stderr) == blocked
