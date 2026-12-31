"""GitHub MCP calls through the installed PreToolUse matchers."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GROUPS = json.loads((ROOT / "config/settings.template.json").read_text())["hooks"][
    "PreToolUse"
]


def call(state, tool, **args):
    entries = [
        h
        for group in GROUPS
        if re.search(group["matcher"], tool)
        for h in group["hooks"]
    ]
    assert len(entries) <= 1
    if not entries:
        return 0, ""
    entry = entries[0]
    command = entry["command"].replace("${CLAUDE_HOME}", str(ROOT))
    result = subprocess.run(
        [command, *entry["args"]],
        input=json.dumps({"tool_name": tool, "tool_input": args}),
        text=True,
        capture_output=True,
        env=dict(os.environ, PIPELINEKIT_STATE_DIR=str(state), PIPELINEKIT_LOG="1"),
    )
    assert not result.stdout
    return result.returncode, result.stderr


def refusal(tmp_path, tool, args, command, rule):
    rc, message = call(tmp_path, tool, **args)
    assert rc == 2
    assert (rc, message) == call(tmp_path / "bash", "Bash", command=command)
    (line,) = (tmp_path / "events.jsonl").read_text().splitlines()
    event = json.loads(line)
    assert (event["kind"], event["rule"]) == ("block", rule)
    assert "private content" not in line
    return message


@pytest.mark.parametrize("server", ["github", "github-enterprise"])
def test_merge(tmp_path, server):
    message = refusal(
        tmp_path,
        f"mcp__{server}__merge_pull_request",
        {"pullNumber": 7},
        "gh pr merge 7",
        "gh.pr-merge",
    )
    assert "ship.py merge" in message


WRITES = [
    "create_or_update_file",
    "delete_file",
    "push_files",
    "update_pull_request_branch",
]


@pytest.mark.parametrize("name", WRITES)
@pytest.mark.parametrize("branch", ["main", "master", "refs/heads/main"])
def test_protected_write(tmp_path, name, branch):
    refusal(
        tmp_path,
        f"mcp__github__{name}",
        {"branch": branch, "content": "private content"},
        "gh api -X PUT repos/o/r/contents/file -f branch=main",
        "gh.refs-write",
    )


@pytest.mark.parametrize("name", WRITES)
def test_feature_write(tmp_path, name):
    assert call(tmp_path, f"mcp__github__{name}", branch="feat/main") == (0, "")
    assert not (tmp_path / "events.jsonl").exists()


def test_reads_and_unrelated_tools(tmp_path):
    for tool in ("mcp__github__get_file_contents", "mcp__other__merge_pull_request"):
        assert call(tmp_path, tool, branch="main") == (0, "")
    assert not (tmp_path / "events.jsonl").exists()


@pytest.mark.parametrize("name", ["create_or_update_file", "delete_file", "push_files"])
@pytest.mark.parametrize("args", [{}, {"branch": ""}, {"branch": None}])
def test_default_branch_write(tmp_path, name, args):
    refusal(
        tmp_path,
        f"mcp__github__{name}",
        args,
        "gh api -X PUT repos/o/r/contents/file",
        "gh.refs-write",
    )


def test_update_by_number(tmp_path):
    tool = "mcp__github__update_pull_request_branch"
    assert call(tmp_path, tool, pullNumber=7) == (0, "")
    assert not (tmp_path / "events.jsonl").exists()
