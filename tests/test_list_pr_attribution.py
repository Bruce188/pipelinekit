"""Exercise the read-only PR history scan without contacting GitHub."""

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "list-pr-attribution.py"


def scan(tmp_path, bodies, status=0):
    gh = tmp_path / "gh"
    gh.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> args\ncat results\nexit {status}\n"
    )
    gh.chmod(0o755)
    (tmp_path / "results").write_text(
        "".join(
            json.dumps([f"https://github.com/o/r/pull/{n}", body], ensure_ascii=False)
            + "\n"
            for n, body in enumerate(bodies, 1)
        )
    )
    return subprocess.run(
        [sys.executable, SCRIPT, "o/r"],
        cwd=tmp_path,
        env=dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}"),
        capture_output=True,
        timeout=5,
        text=True,
    )


def test_lists_only_matching_bodies_across_all_pages(tmp_path):
    p = scan(
        tmp_path,
        [
            "Changes\r\n\r\nBuilt by: Claude Opus",
            "Update Claude Code support",
            None,
            "Generated with Copilot\nCo-Authored-By: Codex",
            *(["clean"] * 100),
            "Notes\u2028\n— GPT-6.3 Astra through Codex (xhigh effort)",
        ],
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == [
        f"https://github.com/o/r/pull/{n}" for n in (1, 4, 105)
    ]
    assert (tmp_path / "args").read_text().splitlines() == [
        "api",
        "repos/o/r/pulls?state=all&per_page=100",
        "--paginate",
        "--jq",
        ".[] | [.html_url, .body] | @json",
    ]


def test_gh_failure_is_not_an_empty_report(tmp_path):
    p = scan(tmp_path, [], status=1)
    assert p.returncode != 0 and not p.stdout
    assert "Traceback" not in p.stderr
    assert (tmp_path / "args").exists()


def test_unclosed_markdown_in_a_pr_does_not_stall_the_scan(tmp_path):
    p = scan(tmp_path, ["[" * 60000, "Author: Claude"])
    assert p.returncode == 0
    assert p.stdout == "https://github.com/o/r/pull/2\n"
