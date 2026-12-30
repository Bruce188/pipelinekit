"""Argument boundaries and guidance for the Bash hook."""

import json
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[1] / "bash-guard.py"
API = "https://api.github.com/repos/o/r"


@pytest.mark.parametrize(
    "command,expected",
    [
        (f'curl -fsSLo "$OUT" {API}/pulls', "allow"),
        (f"curl -fsSLo$OUT {API}/pulls", "allow"),
        (f"wget -qO$OUT {API}/pulls", "allow"),
        (f'wget -qO "$OUT" {API}/pulls', "allow"),
        (f'wget -T 30 -d "{API}/$PATH"', "allow"),
        (f"curl -O -X PUT {API}/contents/F", "block gh.refs-write"),
        (f"curl -O {API}/contents/F -X PUT", "block gh.refs-write"),
        (f'curl -fsSLo "$OUT" -X PUT {API}/git/refs', "block gh.refs-write"),
        ('gh api "repos/$REPO/pulls"', "allow"),
        ('gh api "$@"', "block parse.unparsable"),
        ('gh api "${ARGS[@]}"', "block parse.unparsable"),
        (
            'gh api graphql --raw-field=query="mutation{$M ...}"',
            "block parse.unparsable",
        ),
        ('gh api graphql -fquery="mutation{$M ...}"', "block parse.unparsable"),
        ("gh api graphql -fquery='query($n:Int!){viewer{login}}'", "allow"),
        ("GH pr merge 5", "block gh.pr-merge"),
        ("Gh.exe pr merge 5", "block gh.pr-merge"),
    ],
)
def test_arguments(command, expected, tmp_path, guard_verdict):
    assert guard_verdict(command, tmp_path) == expected


@pytest.mark.parametrize(
    "command,hint",
    [
        ("gh api repos/$REPO/pulls", "quote"),
        ("GH_CONFIG_DIR=/tmp/x gh m 5", "GH_CONFIG_DIR"),
        ("git push --repo $R", "--repo"),
        ("git push --receive-pack $R", "--receive-pack"),
        ("git push --exec $R", "--exec"),
        ("git pull --upload-pack $R", "--upload-pack"),
        ("git commit --pathspec-from-file $F", "--pathspec-from-file"),
    ],
)
def test_guidance(command, hint, tmp_path):
    p = subprocess.run(
        [str(HOOK)],
        text=True,
        capture_output=True,
        input=json.dumps({"tool_input": {"command": command}, "cwd": str(tmp_path)}),
    )
    assert p.returncode == 2
    assert hint in p.stderr.split("Next: ")[1]


def test_long_interpreter_text(tmp_path):
    command = "python3 -c '# " + "gh pr " * 1500 + "'"
    p = subprocess.run(
        [str(HOOK)],
        text=True,
        capture_output=True,
        input=json.dumps({"tool_input": {"command": command}, "cwd": str(tmp_path)}),
        timeout=4,
    )
    assert p.returncode == 0, p.stderr


def test_github_rules_document_the_clients_and_limits():
    docs = (HOOK.parents[2] / "docs-source/hooks.md").read_text()
    limits = docs.split("### What it does not see")[1].split("\n##")[0]
    assert "config.yml" in limits
    for rule in ("gh.refs-write", "gh.ruleset-write", "gh.protection-write"):
        row = docs.split(f"| `{rule}` |")[1].splitlines()[0]
        assert "curl" in row and "wget" in row
    for rule in ("gh.pr-merge", "fetch.pr-merge"):
        assert "parse.unparsable" in docs.split(f"| `{rule}` |")[1].splitlines()[0]


@pytest.mark.parametrize("flags", ["--amend -m", "-m title --message", "-qm"])
def test_message_after_other_options(flags, tmp_path, guard_verdict):
    command = f"git commit {flags} --no-verify"
    assert guard_verdict(command, tmp_path) == "allow"
    assert guard_verdict(command + " --no-verify", tmp_path) == "block git.no-verify"


def test_saved_refspec_replaces_default_branch(tmp_path, guard_verdict):
    git = ["git", "-C", tmp_path]
    subprocess.run([*git, "init", "-b", "main"], check=True)
    subprocess.run([*git, "config", "remote.origin.push", "HEAD:topic"], check=True)
    assert guard_verdict("git push", tmp_path) == "allow"
    subprocess.run(
        [*git, "config", "--add", "remote.origin.push", "HEAD:main"], check=True
    )
    assert guard_verdict("git push", tmp_path) == "block git.push-all"
