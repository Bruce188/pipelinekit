"""GitHub MCP tools checked by bash-guard.py before Claude calls the server."""

from __future__ import annotations

import ghguard
import mergeguard


def check(tool: str, args: object, Block: type) -> None:  # noqa: N803
    server, _, name = tool.rpartition("__")
    if "github" not in server.lower():
        return
    if name == "merge_pull_request":
        raise Block(mergeguard.REASON, "gh.pr-merge", step=mergeguard.STEP)
    if name in {
        "create_or_update_file",
        "delete_file",
        "push_files",
        "update_pull_request_branch",
    }:
        branch = args.get("branch") if isinstance(args, dict) else None
        if not isinstance(branch, str) or not branch.strip():
            # A PR number selects its head, not the repository default.
            if name == "update_pull_request_branch":
                return
            ghguard.check_path("git/refs", Block)
        elif branch.removeprefix("refs/heads/") in ("main", "master"):
            ghguard.check_path("git/refs", Block)
