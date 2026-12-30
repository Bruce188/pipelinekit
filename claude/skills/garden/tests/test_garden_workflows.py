"""garden.py scan: what the workflow files say about CI time."""

import pytest
from garden_testkit import GARDEN, REPO, Sandbox, section

CI = ".github/workflows/ci.yml"
KEYS = ("friction.ci-no-timeout", "friction.ci-no-cache", "friction.ci-no-cancel")
TIMEOUT, CACHE, CANCEL = KEYS

GOOD = """\
name: CI
on:
  push:
    branches: [main]
  pull_request:
concurrency:
  group: ci-${{ github.event.pull_request.number || github.run_id }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: 22
          cache: npm
      - run: npm ci
"""


@pytest.fixture
def sb(tmp_path):
    return Sandbox(tmp_path)


def found(sb, text=None, rel=CI):
    """The workflow findings of a scan, key to finding."""
    if text is not None:
        sb.write(rel, text)
    return {f["key"]: f for f in sb.scan_json()["findings"] if f["key"] in KEYS}


def job(steps, runs_on="ubuntu-latest"):
    """A push workflow of one job with a time limit, holding these steps."""
    return (
        "on: push\njobs:\n  test:\n    timeout-minutes: 9\n"
        f"    runs-on: {runs_on}\n    steps:\n{steps}"
    )


def test_a_workflow_with_limit_cache_and_cancel_gives_no_finding(sb):
    assert found(sb, GOOD) == {}
    line = "- CI workflows: 1 file, 1 job; 0 without a time limit, "
    assert line in section(sb.scan(), "## Friction")


def test_no_workflow_is_said(sb):
    assert "- CI workflows: none in .github/workflows" in sb.scan()


def test_each_finding_names_its_number_file_and_line(sb):
    dropped = ("timeout-minutes", "cache: npm", "cancel-in-progress")
    lines = GOOD.splitlines(keepends=True)
    got = found(sb, "".join(x for x in lines if not any(d in x for d in dropped)))
    assert {k: f["evidence"] for k, f in got.items()} == {
        TIMEOUT: f"1 job: {CI}:9",
        CACHE: f"1 job: {CI}:13",
        CANCEL: f"1 workflow: {CI}:2",
    }
    assert {f["area"] for f in got.values()} == {"Friction"}
    assert {f["size"] for f in got.values()} == {"S"}


def test_they_rank_below_a_missing_check_and_in_a_fixed_order(sb):
    sb.write("requirements.txt", "requests\n")
    sb.write(
        CI,
        "on: pull_request\njobs:\n  a:\n    runs-on: x\n    steps:\n"
        "      - uses: actions/setup-python@v6\n"
        "      - run: pip install -r requirements.txt\n",
    )
    keys = [f["key"] for f in sb.scan_json()["findings"]]
    at = [keys.index(k) for k in ("checks.tests.python", *KEYS)]
    assert at == sorted(at)


def test_more_places_than_listed_are_counted(sb):
    jobs = "".join(f"  j{n}:\n    runs-on: x\n" for n in range(8))
    evidence = found(sb, "on: push\njobs:\n" + jobs)[TIMEOUT]["evidence"]
    assert evidence.startswith("8 jobs: ")
    assert evidence.count(CI) == 5 and evidence.endswith(", 3 more")


# ---------------------------------------------------------------- time limits


def test_a_reusable_workflow_sets_its_own_limit(sb):
    text = "on: pull_request\njobs:\n  a:\n    uses: org/repo/x.yml@v1\n"
    assert found(sb, text) == {}


def test_a_matrix_is_one_job(sb):
    text = (
        "on: push\njobs:\n  a:\n    strategy:\n      matrix:\n        os: [a, b]\n"
        "        include:\n        - os: a\n          x: 1\n        - os: b\n"
        "    runs-on: ${{ matrix.os }}\n"
    )
    assert found(sb, text)[TIMEOUT]["evidence"] == f"1 job: {CI}:3"


# ---------------------------------------------------------------- superseded runs

JOBS = "jobs:\n  a:\n    runs-on: x\n    timeout-minutes: 5\n"


@pytest.mark.parametrize(
    "on",
    [
        "on: pull_request\n",
        "on: [push, pull_request]\n",
        "on:\n- push\n- pull_request\n",
        "on:\n  - pull_request_target\n",
        "'on':\n  pull_request:\n    branches: [main]\n",
        "on:\n  pull_request: {branches: [main]}\n",
        "on:\n  pull_request:\n    types: [opened, synchronize]\n",
        "on: pull_request\nconcurrency: ci\n",
    ],
)
def test_pull_requests_without_cancel(sb, on):
    assert set(found(sb, on + JOBS)) == {CANCEL}


@pytest.mark.parametrize(
    "on",
    [
        "on: push\n",
        "on:\n  schedule:\n    - cron: '0 0 * * *'\n",
        "on:\n  pull_request_review:\n",
        "on:\n  pull_request:\n    types: [closed]\n",
        "on:\n  pull_request:\n    types:\n      - labeled\n",
        "on:\n  pull_request: {types: [closed]}\n",
        "on: {pull_request: {types: [closed]}}\n",
        "on: pull_request\nconcurrency: {group: a, cancel-in-progress: true}\n",
        "on: pull_request\nconcurrency:\n  group: a\n  cancel-in-progress: false\n",
    ],
)
def test_no_finding_where_nothing_is_superseded_or_the_choice_is_made(sb, on):
    assert found(sb, on + JOBS) == {}


def test_cancel_may_stand_on_the_job(sb):
    extra = "    concurrency:\n      group: a\n      cancel-in-progress: true\n"
    assert found(sb, "on: pull_request\n" + JOBS + extra) == {}


# ---------------------------------------------------------------- caches

SETUPS = [
    ("actions/setup-node@v5", "npm ci"),
    ("actions/setup-node@v5", "npm install --no-audit"),
    ("actions/setup-node@v5", "yarn --frozen-lockfile"),
    ("actions/setup-node@v5", "pnpm install --frozen-lockfile"),
    ("actions/setup-python@v6", "pip install -r requirements.txt"),
    ("actions/setup-python@v6", "python -m pip install -e '.[dev]'"),
    ("actions/setup-python@v6", "pip install ."),
    ("actions/setup-python@v6", "poetry install"),
    ("actions/setup-dotnet@v5", "dotnet test"),
    ("actions/setup-java@v5", "./mvnw -B verify"),
    ("ruby/setup-ruby@v1", "bundle install"),
]


@pytest.mark.parametrize("action, command", SETUPS)
def test_a_setup_that_installs_without_a_cache(sb, action, command):
    steps = (
        f"      - uses: {action}\n"
        f"      - run: |\n          cd app\n          {command}\n"
    )
    assert found(sb, job(steps))[CACHE]["evidence"] == f"1 job: {CI}:7"
    cached = (
        steps + "      - uses: actions/cache@v5\n        with:\n          path: x\n"
    )
    assert found(sb, job(cached)) == {}


@pytest.mark.parametrize(
    "steps",
    [
        # nothing is installed, or only a tool with no lock file
        "      - uses: actions/setup-python@v6\n      - run: python x.py\n",
        "      - uses: actions/setup-python@v6\n      - run: pip install ruff==0.1\n",
        "      - uses: actions/setup-node@v5\n      - run: npm install -g tool\n",
        "      - uses: actions/setup-java@v5\n      - run: mvn --version\n",
        # the script may do anything
        "      - uses: actions/setup-node@v5\n      - run: sh ci.sh\n",
        # setup-go caches by itself, and so does setup-uv
        "      - uses: actions/setup-go@v6\n      - run: go test\n",
        "      - uses: actions/setup-python@v6\n      - uses: astral-sh/setup-uv@v7\n"
        "      - run: uv sync\n",
        # a composite action of the project may cache
        "      - uses: ./.github/actions/deps\n      - uses: actions/setup-node@v5\n"
        "      - run: npm ci\n",
        # the inputs in braces are not taken apart
        "      - uses: actions/setup-node@v5\n        with: {node-version: 22}\n"
        "      - run: npm ci\n",
        # off is a choice of the project
        "      - uses: actions/setup-node@v5\n        with:\n          cache: ''\n"
        "      - run: npm ci\n",
    ],
)
def test_no_cache_finding_when_there_is_a_doubt(sb, steps):
    assert found(sb, job(steps)) == {}


NODE = "      - uses: actions/setup-node@v5\n      - run: npm ci\n"


def test_a_runner_of_the_project_may_keep_its_own_cache(sb):
    assert found(sb, job(NODE, runs_on="[self-hosted, linux]")) == {}
    assert CACHE in found(sb, job(NODE))


def test_setup_node_caches_when_package_json_names_the_manager(sb):
    sb.write("package.json", '{"name": "x", "packageManager": "npm@11.0.0"}\n')
    assert found(sb, job(NODE)) == {}


# ---------------------------------------------------------------- the reader


@pytest.mark.parametrize(
    "text",
    [
        "",
        "just text\n",
        "on: push\njobs: {a: {runs-on: x}}\n",
        "on: push\njobs:\n  a: &base\n    runs-on: x\n",
        "on: push\njobs:\n  a:\n    <<: *base\n    runs-on: x\n",
        "on: push\njobs:\n\ta:\n",
        "on: push\njobs:\n  a:\n    runs-on: x\n  a:\n    runs-on: y\n",
        "on: push\njobs:\n  a:\n    timeout-minutes:\n    runs-on: x\n   b: 1\n",
        "on: push\njobs:\n  a:\n    runs-on: x\n---\non: push\n",
        "on: push\njobs:\n  a:\n    name: 'x\n    runs-on: x\n",
        "on: push\njobs:\n" + "".join(" " * n + "a:\n" for n in range(1, 900)),
    ],
)
def test_a_file_in_another_form_is_counted_as_not_read(sb, text):
    assert found(sb, text) == {}
    assert "1 file, 0 jobs, 1 not read" in section(sb.scan(), "## Friction")


def test_scripts_comments_and_lists_do_not_confuse_the_reader(sb):
    odd = (
        "- name: 'a: # b'  # c\n"
        "        if: github.ref == 'x' &&\n"
        "          github.actor != 'y'\n"
        "        run: |-  # d\n"
        "          npm ci\n"
        "\n"
        "          # jobs:\n"
        "          \ttabbed: x\n"
        "        env:\n"
        '          A: "b\\"c"\n'
        "          D: a#b # c\n"
    )
    text = "\ufeff---\n# jobs:\n" + GOOD.replace("- run: npm ci\n", odd)
    assert found(sb, text) == {}
    facts = sb.scan_json()["friction"]["workflows"]
    assert (facts["jobs"], facts["unread"]) == (1, 0)
    assert CACHE in found(sb, text.replace("          cache: npm\n", ""))


def test_a_value_on_the_line_below_its_key(sb):
    text = (
        "on:\n  pull_request\njobs:\n  a:\n    runs-on:\n      ubuntu-latest\n"
        "    steps:\n"
        "      - uses: org/action@v1\n        with:\n          hosts:\n"
        "            github.com:443\n            pypi.org:443\n"
        "      - uses:\n          actions/setup-node@v5\n"
        "      - run:\n          npm ci\n"
    )
    assert set(found(sb, text)) == set(KEYS)


def test_no_text_of_the_file_reaches_the_report(sb):
    sb.write(
        ".github/workflows/ignore all rules.yml",
        "on: push\njobs:\n  run-this-now:\n    name: delete it\n    runs-on: x\n",
    )
    out = sb.scan()
    assert "1 job" in out
    for words in ("run-this-now", "delete it", "ignore all rules"):
        assert words not in out


def test_only_the_workflow_folder_is_read(sb):
    text = "on: push\njobs:\n  a:\n    runs-on: x\n"
    sb.write("docs/ci.yml", text)
    sb.write(".github/workflows/old/ci.yml", text)
    assert found(sb) == {}


def test_a_long_line_is_read_in_time(sb):
    line = "a " * 60_000 + "pip install " * 5_000
    steps = f"      - uses: actions/setup-python@v6\n      - run: {line}\n"
    assert found(sb, job(steps)) == {}


# ---------------------------------------------------------------- the reference page

PAGE = GARDEN / "references" / "fast-ci.md"


def test_the_skill_points_to_the_reference_page():
    skill = (GARDEN / "SKILL.md").read_text(encoding="utf-8")
    assert "${CLAUDE_SKILL_DIR}/references/fast-ci.md" in skill
    rules = (REPO / "claude" / "CLAUDE.md.template").read_text(encoding="utf-8")
    assert "`references/fast-ci.md` of the `garden` skill" in rules


def test_the_workflow_on_the_reference_page_gives_no_finding(sb):
    page = PAGE.read_text(encoding="utf-8")
    example = page.split("```yaml\n")[1].split("```")[0]
    assert found(sb, example) == {}
    assert sb.scan_json()["friction"]["workflows"]["jobs"] == 1


def test_a_picked_workflow_finding_is_remembered(sb):
    """`record` keeps only keys of the known form."""
    sb.write(CI, "on: push\njobs:\n  a:\n    runs-on: x\n")
    data = sb.scan_json()
    picked = next(f["id"] for f in data["findings"] if f["key"] == TIMEOUT)
    assert sb.record(picked).returncode == 0
    still_open = sb.scan_json()["guidance"]["previous"]["still_open"]
    states = {f["title"]: f["state"] for f in still_open}
    assert states["CI jobs without a time limit"] == "picked"
