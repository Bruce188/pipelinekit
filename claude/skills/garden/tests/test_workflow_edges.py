"""Less common workflow commands and limits of the garden scan."""

import json

import pytest
from garden_testkit import GARDEN, Sandbox

CI = ".github/workflows/ci.yml"


def workflow(action, run):
    script = run.replace("\n", "\n          ")
    return f"""jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: {action}@v4
      - run: |
          {script}
"""


@pytest.mark.parametrize(
    "setup, run, installs",
    [
        ("node", "npm clean-install", True),
        ("dotnet", "dotnet pack /p:V=${{ inputs.version }}$FLAGS", False),
        ("python", "python3.12 -m pip install -r", False),
        ("python", "python -m pip --quiet install --requirement", False),
        ("python", "pip --quiet install -e --", False),
        ("python", "python3.12 -m pip install --requirement=", False),
        ("dotnet", "dotnet msbuild -t:Restore -help", False),
        ("dotnet", "dotnet msbuild -t:Restore /?", False),
        ("dotnet", "dotnet msbuild -t:Restore /Version", False),
        ("dotnet", "dotnet.exe build -?", False),
        ("dotnet", "dotnet.exe run -- -?", True),
        ("dotnet", "dotnet pack /p:V=${{ inputs.version }} -?", False),
        ("java", "./gradlew.bat --status", False),
        ("java", "gradlew.bat -m build", False),
        ("java", "./gradlew.bat -?", False),
        ("node", "npm.cmd ci --versions", False),
        ("node", "npm clean-install --versions", False),
        ("node", "npm install --workspace web --versions", False),
        ("node", "npm clean-install --dry-run=$DRY", False),
        ("node", "npm install --workspace web --dry-run=${{ inputs.preview }}", False),
        ("node", "npm install --loglevel error --dry-run=1", False),
        ("node", "npm clean-install --dry-run=false", True),
        ("node", "npm.cmd ci", True),
        ("node", "npm install 2>&1", True),
        ("node", "npm install --loglevel error", True),
        ("node", "npm install --workspace web", True),
        ("node", "npm install --workspace web pkg", False),
        ("node", "yarn --workspace web", False),
        ("node", "npm install --workspace --help", False),
        ("node", "cat <<< x\nnpm ci", True),
        ("node", 'bash -c "$SCRIPT; npm ci"', False),
        ("python", "python3.12 -m pip install -r r.txt", True),
        ("python", "python -m pip --quiet install -r r.txt", True),
        ("python", "python -m pip --quiet install tool", False),
        ("java", "./gradlew.bat build", True),
        ("java", "./gradlew --stop", False),
        ("java", "./gradlew -version", False),
        ("java", "gradle --version", False),
        ("java", "mvn -v", False),
        ("dotnet", "dotnet msbuild -t:Restore", True),
        ("dotnet", "dotnet msbuild -t:Build", False),
        ("dotnet", "dotnet.exe build", True),
        ("dotnet", "dotnet watch", True),
        ("dotnet", "dotnet format", True),
        ("dotnet", "dotnet watch --list", False),
        ("dotnet", "dotnet format --no-restore", False),
        ("dotnet", "dotnet pack /p:V=${{ inputs.version }}", True),
        ("dotnet", "dotnet pack /p:${{ inputs.property }}", False),
        ("dotnet", "dotnet build $FLAGS", False),
        ("ruby", "bundle", True),
        ("ruby", "bundle --version", False),
    ],
)
def test_cache_finding(tmp_path, setup, run, installs):
    sb = Sandbox(tmp_path)
    owner = "ruby" if setup == "ruby" else "actions"
    sb.write(CI, workflow(f"{owner}/setup-{setup}", run))
    keys = {f["key"] for f in sb.scan_json()["findings"]}
    assert ("friction.ci-no-cache" in keys) == installs


def test_unclosed_expansions(tmp_path):
    sb = Sandbox(tmp_path)
    sb.write(CI, workflow("actions/setup-node", "npm ci " + "${" * 204800))
    result = sb.garden("scan", "--json", timeout=2)
    keys = {f["key"] for f in json.loads(result.stdout)["findings"]}
    assert "friction.ci-no-timeout" in keys
    assert "friction.ci-no-cache" not in keys


@pytest.mark.parametrize(
    "group, finding",
    [
        ("${{ github.run_id }}", True),
        ("${{ github.event.pull_request.number || github.run_id }}", False),
    ],
)
def test_cancel_group(tmp_path, group, finding):
    sb = Sandbox(tmp_path)
    sb.write(
        CI,
        f"on: pull_request\nconcurrency:\n  group: {group}\n"
        "  cancel-in-progress: true\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
    )
    keys = {f["key"] for f in sb.scan_json()["findings"]}
    assert ("friction.ci-no-cancel" in keys) == finding


def test_workflow_limits():
    limits = (GARDEN / "SKILL.md").read_text(encoding="utf-8").split("## Limits")[1]
    for term in ("five", "--json", "bash -c", "$SLN"):
        assert term in limits
    assert "inline" in limits and "github.run_id" in limits
    assert "even when `cancel-in-progress` is an expression" in limits
