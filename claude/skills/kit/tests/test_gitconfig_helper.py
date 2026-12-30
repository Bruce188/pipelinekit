"""The kit report explains which commands a missing helper stops."""

import json
import subprocess

import pytest
from check_fixtures import check

MERGE_LOSS = (
    "bash-guard.py cannot check for a merge, so it refuses every gh, curl and "
    "wget command, code fed to a shell or read from <(...), any line with "
    '"gh" or "merge" in it (git merge), and python3, perl, ruby and node in a '
    "line with a pipe, a variable or a wildcard"
)


@pytest.mark.parametrize(
    "helper,loss",
    [
        (
            "gitconfigguard.py",
            "bash-guard.py cannot start, so the commands it checks are refused, "
            "and commits and merges are not checked against the never-stage list",
        ),
        ("ghguard.py", MERGE_LOSS),
        ("mergeguard.py", MERGE_LOSS),
    ],
)
def test_missing_helper(kit, helper, loss):
    rc, out = check(kit, "--quick", "--verbose")
    assert rc == 0, out
    assert f"[pass] hook helper: {helper}" in out

    (kit["home"] / "hooks" / helper).unlink()
    rc, out = check(kit, "--quick")
    assert rc == 1, out
    assert f"  [fail] hook helper missing: {helper} ({loss})" in out.splitlines()


@pytest.mark.parametrize("helper", ["ghguard.py", "mergeguard.py"])
def test_missing_merge_helper_refusals(kit, helper):
    hooks = kit["home"] / "hooks"
    (hooks / helper).unlink()
    for command in (
        "gh version",
        "curl https://example.org",
        "wget https://example.org",
        "echo true | bash",
        "cat <(echo ok)",
        "echo gh",
        "git merge x",
        "echo ok | python3",
        'perl "$script"',
        "ruby *.rb",
        "node $file",
        "git status",
    ):
        result = subprocess.run(
            [str(hooks / "bash-guard.py")],
            input=json.dumps({"tool_input": {"command": command}}),
            capture_output=True,
            text=True,
            env=kit["env"],
            cwd=kit["root"],
        )
        assert result.returncode == (0 if command == "git status" else 2), (
            command,
            result.stderr,
        )
