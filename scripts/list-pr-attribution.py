#!/usr/bin/env python3
"""Print the URL of each open, closed or merged PR with attribution in its body."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "claude" / "hooks"))
from prattribution import has_attribution  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", metavar="OWNER/REPO")
    args = parser.parse_args()
    # Have gh emit one JSON pair per line, even for multiline Markdown bodies.
    cmd = [
        "gh",
        "api",
        f"repos/{args.repo}/pulls?state=all&per_page=100",
        "--paginate",
        "--jq",
        ".[] | [.html_url, .body] | @json",
    ]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE)
    except OSError as exc:
        sys.exit(f"Could not run gh: {exc}")
    if result.returncode:
        return result.returncode
    for line in result.stdout.splitlines():
        url, body = json.loads(line)
        if has_attribution(body or ""):
            print(url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
