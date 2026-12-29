"""bash-guard.py's gh group: `gh api` may read, but not change refs, rulesets
or branch protection on GitHub (#377)."""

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
        [str(GUARD), *groups], input=payload, capture_output=True, text=True, env=e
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


def test_a_gh_check_leaves_nothing_beside_the_hooks(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    copied = ("bash-guard.py", "guardcore.py", "shellrun.py", "shellwords.py")
    for name in (*copied, "ghguard.py", "mergeguard.py"):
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
    assert sorted(f.name for f in hooks.iterdir()) == [
        "bash-guard.py",
        "ghguard.py",
        "guardcore.py",
        "mergeguard.py",
        "shellrun.py",
        "shellwords.py",
    ]


def test_without_ghguard_a_gh_command_is_refused(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for name in ("bash-guard.py", "guardcore.py", "shellrun.py", "shellwords.py"):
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
    for name in (
        "bash-guard.py",
        "guardcore.py",
        "shellrun.py",
        "shellwords.py",
        "ghguard.py",
    ):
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
