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
        "on: pull_request\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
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
    called = "on: workflow_call\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
    assert set(found(sb, called)) == {TIMEOUT}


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
        "on: pull_request\nconcurrency:\n  group: a\n  cancel-in-progress: false\n",
        "on: pull_request\nconcurrency:\n  group: a\n  cancel-in-progress:\n",
        "on: pull_request\nconcurrency: {group: a, cancel-in-progress: false}\n",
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
        "on: pull_request\nconcurrency:\n  group: a\n  cancel-in-progress: 'true'\n",
        # an expression cannot be judged
        "on: pull_request\nconcurrency:\n  group: a\n"
        "  cancel-in-progress: ${{ github.ref != 'x' }}\n",
        'on: pull_request\nconcurrency: {cancel-in-progress: "${{ a }}", group: a}\n',
    ],
)
def test_no_finding_where_nothing_is_superseded_or_it_may_be_cancelled(sb, on):
    assert found(sb, on + JOBS) == {}


def test_cancel_may_stand_on_the_job(sb):
    extra = "    concurrency:\n      group: a\n      cancel-in-progress: true\n"
    text = "on: pull_request\n" + JOBS + extra
    assert found(sb, text) == {}
    # one job that goes on is enough, unless its condition may keep it out
    second = "  b:\n    runs-on: x\n    timeout-minutes: 5\n"
    assert set(found(sb, text + second)) == {CANCEL}
    assert set(found(sb, text + second + extra.replace("true", "false"))) == {CANCEL}
    assert found(sb, text + second + extra) == {}
    assert found(sb, text + second + "    if: github.event_name == 'push'\n") == {}
    called = "  b:\n    uses: org/repo/x.yml@v1\n"
    assert found(sb, text + called) == {}


def test_an_action_that_cancels_counts_for_the_workflow(sb):
    step = "    steps:\n      - uses: styfle/cancel-workflow-action@0.12.1\n"
    second = "  b:\n    runs-on: x\n    timeout-minutes: 5\n"
    assert found(sb, "on: pull_request\n" + JOBS + step + second) == {}


# ---------------------------------------------------------------- caches

SETUPS = [
    ("actions/setup-node@v5", "npm ci"),
    ("actions/setup-node@v5", "npm install --no-audit"),
    ("actions/setup-node@v5", "yarn --frozen-lockfile"),
    ("actions/setup-node@v5", "pnpm install --frozen-lockfile"),
    ("actions/setup-node@v5", "npm install --prefix web"),
    ("actions/setup-node@v5", "npm --prefix web ci"),
    ("actions/setup-node@v5", "yarn"),
    ("actions/setup-node@v5", "CI=1 yarn --silent --immutable && yarn build"),
    ("actions/setup-node@v5", "yarn --cwd web install"),
    ("actions/setup-python@v6", "pip install -r requirements.txt"),
    ("actions/setup-python@v6", "python -m pip install -e '.[dev]'"),
    ("actions/setup-python@v6", "pip install ."),
    ("actions/setup-python@v6", "poetry install"),
    ("actions/setup-dotnet@v5", "dotnet test"),
    ("actions/setup-dotnet@v5", "dotnet pack app.csproj"),
    ("actions/setup-dotnet@v5", "dotnet run --project app"),
    ("actions/setup-dotnet@v5", "dotnet tool restore"),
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


CONFIG = "${{ github.ref == 'refs/heads/main' && 'Release' || 'Debug' }}"
LOGGER = r'"dotnet test --logger \"trx;LogFileName=r.trx\"'
FILTER = "'dotnet test --filter ''A|B''"
DOTNET_CASES = [
    ("dotnet test --no-build", set()),
    ("dotnet test 2>&1 --no-build", set()),
    ("dotnet test >&2 --no-restore", set()),
    ("dotnet test &>log --no-build", set()),
    ('dotnet test &>> "test & build.log" --no-restore', set()),
    ("dotnet test > --no-build", {CACHE}),
    ("dotnet test 2>&$FD", set()),
    ("dotnet test 2>&$FD && dotnet restore", {CACHE}),
    ("dotnet test --no-restore", set()),
    ("dotnet build --no-restore", set()),
    ("dotnet publish --no-build", set()),
    ("dotnet publish app.csproj -c Release --no-restore -o out", set()),
    ("dotnet pack --no-build", set()),
    ("dotnet pack --no-restore", set()),
    ("dotnet run --no-build", set()),
    ("dotnet run --no-restore", set()),
    ('dotnet test --logger "trx;LogFileName=r.trx" --no-build', set()),
    ('dotnet test --filter "A|B" --no-build', set()),
    ('dotnet test --filter "Category!=Slow&Category!=Db" --no-restore', set()),
    ("dotnet test --logger 'console;verbosity=normal' --no-build", set()),
    ('dotnet publish "-p:A=1;B=2" --no-build', set()),
    ("(dotnet build --no-restore)", set()),
    ("|\n          dotnet test `\n            --no-build", set()),
    ("|\n          dotnet publish ^\n            --no-restore", set()),
    ('dotnet test --filter "a --no-build b"', {CACHE}),
    ("dotnet build '-p:Name=a --no-restore b'", {CACHE}),
    ('dotnet pack --no-build && dotnet run --filter "A|B"', {CACHE}),
    ("dotnet run --no-restore | dotnet pack", {CACHE}),
    ("dotnet tool restore; dotnet build --no-restore", {CACHE}),
    ('|\n          echo "unfinished\n          dotnet test', set()),
    ("dotnet build --no-restore && dotnet test --no-build", set()),
    ("dotnet restore && dotnet test --no-build", {CACHE}),
    ("dotnet build && dotnet test --no-build", {CACHE}),
    ("dotnet test --no-restore; dotnet publish", {CACHE}),
    ("|\n          dotnet test\n          dotnet publish --no-build", {CACHE}),
    ("dotnet test --no-build\n      - run: dotnet restore", {CACHE}),
    ("dotnet pack", {CACHE}),
    ("dotnet run", {CACHE}),
    ("dotnet tool restore", {CACHE}),
    ("dotnet tool restore --no-build", set()),
    ("dotnet tool restore --no-restore", set()),
    ("dotnet run -- --no-build", {CACHE}),
    ("dotnet test bin/T.dll", set()),
    ('dotnet test "dir with spaces/T.dll"', set()),
    ("dotnet test --help", set()),
    ("dotnet pack -h", set()),
    ("dotnet restore --version", set()),
    (f"dotnet test -c {CONFIG} --no-build", set()),
    (f"dotnet test -c {CONFIG}", {CACHE}),
    (LOGGER + ' --no-build"', set()),
    (LOGGER + '"', {CACHE}),
    (FILTER + " --no-build'", set()),
    (FILTER + "'", {CACHE}),
    (r'"dotnet test --filter \x22A|B\x22"', {CACHE}),
    (r'"dotnet test --filter \x22A|B\x22 --no-build"', set()),
    ("dotnet test '--no-restore'", set()),
    ("dotnet run -- --help", {CACHE}),
    ("dotnet test ${{ inputs.opts && '--no-build' || '' }}", set()),
    ("dotnet test ${{ inputs.opts || 'x'; dotnet build", set()),
    ("dotnet test $(echo $(echo x); dotnet pack)", set()),
    ("dotnet test <(dotnet pack)", set()),
    ("dotnet test `echo --no-build`; dotnet pack", {CACHE}),
    ("|\n          echo x # ignored \\\n          dotnet build", {CACHE}),
    ('dotnet te"st" --no-"build"', set()),
    ("dotnet 'te'st", {CACHE}),
    ("dotnet test ${{ inputs.flags }}", set()),
    ('dotnet test "$FLAGS"', set()),
    ("dotnet test --no-${{ inputs.skip }}", set()),
    ("dotnet build $env:FLAGS", set()),
    ("dotnet test %FLAGS%", set()),
    ("dotnet ${{ inputs.command }}", set()),
    ("${{ inputs.tool }} test", set()),
    ("dotnet test $(echo --no-build)", set()),
    ("echo $(dotnet restore)", set()),
    ("echo `dotnet restore`", set()),
    ("dotnet test $(flags) && dotnet restore", {CACHE}),
    ("dotnet test $FLAGS || dotnet pack", {CACHE}),
    ('dotnet test "unfinished', set()),
    ("dotnet restore; echo 'unfinished", {CACHE}),
    ("|\n          cat <<EOF\n          dotnet build\n          EOF", set()),
    (
        "|\n          cat <<'END'\n          x\n          END\n          dotnet test",
        {CACHE},
    ),
    ("dotnet test # --no-restore", {CACHE}),
    ("echo dotnet restore", set()),
    ("|\n          dotnet test \\\n            --no-restore", set()),
]


@pytest.mark.parametrize(
    "setup, run, keys",
    [("dotnet", run, keys) for run, keys in DOTNET_CASES]
    + [
        ("node", 'echo "npm ci"', set()),
        ("node", "echo npm ci", set()),
        ("node", "echo ok # npm ci", set()),
        ("node", "echo ${{ 'a; npm ci || b' }}", set()),
        ("node", "npm ${{ inputs.command }}", set()),
        ("node", "npm ci ${{ inputs.options }}", set()),
        ("node", "npm ci --registry=${{ inputs.registry }}", {CACHE}),
        ("node", "npm ${{ inputs.command }}=ci", set()),
        ("node", 'echo x && npm --prefix "ui; kit" ci', {CACHE}),
        ("node", "npm ci --help", set()),
        ("node", "env --help npm ci", set()),
        ("node", "npm ci ${{ inputs.extra }} && npm ci", {CACHE}),
        ("node", "npm ci & echo ok # npm install", {CACHE}),
        ("node", "npm ci 2>&1 | tee log", {CACHE}),
        ("node", "npm install 2>&1 | tee log", {CACHE}),
        ("node", "2>err npm >>out install <input", {CACHE}),
        ("node", "npm install>log 2>&1", {CACHE}),
        ("node", 'npm install "2">err', set()),
        ("node", "npm install &>>log package", set()),
        ("node", "npm install 2>&1 & npm ci --help", {CACHE}),
        ("node", "echo ok &&>log npm ci", {CACHE}),
        ("node", "npm ci 2>&", set()),
        ("node", "npm ci 2>&bad", set()),
        ("node", "npm ci > >log", set()),
        ("node", "npm ci &> ${{ inputs.log }}", set()),
        ("node", "npm ci >$LOG & npm install", {CACHE}),
        ("node", 'npm ci <<< "$input" && npm install', {CACHE}),
        ("node", "echo 'unfinished\n      - run: npm ci", {CACHE}),
        (
            "node",
            "if ok; then CI=1 sudo nice -n 5 time env X=y exec npm ci; fi",
            {CACHE},
        ),
        ("node", "for x in a; do ! yarn; done", {CACHE}),
        ("node", "echo $(echo 'x) ; npm ci')", set()),
        ("node", "echo $(oops; npm ci", set()),
        ("node", "echo ${{ '}}; npm ci; ' }}", set()),
        ("node", "echo ${{ inputs.x }} & npm ci", {CACHE}),
        ("node", ">\n          npm\n          ci", {CACHE}),
        ("python", "echo 'pip install -r file'", set()),
        ("python", "echo pip install .", set()),
        ("python", "echo ${{ 'x && poetry install' }}", set()),
        ("python", "pip install ruff # -r file", set()),
        ("python", "pip install -- -r file", set()),
        ("python", "pip install -r req --version", set()),
        ("python", "python3 -m pip install '-r' requirements.txt", {CACHE}),
        ("python", "echo x | uv sync", {CACHE}),
        ("python", "pip install --requirement=${{ matrix.file }}", {CACHE}),
        ("java", "chmod +x gradlew", set()),
        ("java", "echo mvn verify", set()),
        ("java", "echo './gradlew build'", set()),
        ("java", "echo ${{ 'x || mvn test' }}", set()),
        ("java", "chmod +x gradlew # build", set()),
        ("java", "mvn -h", set()),
        ("java", "mvn test -Dmode=${{ inputs.mode }}", {CACHE}),
        ("java", 'chmod +x gradlew && "./gradlew" build', {CACHE}),
        ("ruby", "echo bundle install", set()),
        ("ruby", 'echo "bundle install"', set()),
        ("ruby", "echo ${{ 'x; bundle install' }}", set()),
        ("ruby", "echo ok # bundle install", set()),
        ("ruby", "bundle install --help", set()),
        ("ruby", "bundle install --jobs=${{ inputs.jobs }}", {CACHE}),
        ("ruby", "echo ok || bundle 'install'", {CACHE}),
        ("caller", None, set()),
        ("called", "dotnet test", {CACHE}),
    ],
)
def test_only_commands_that_install_need_a_cache(sb, setup, run, keys):
    if setup == "caller":
        text = "on: push\njobs:\n  a:\n    uses: org/repo/.github/workflows/ci.yml@v1\n"
    else:
        called = setup == "called"
        if called:
            setup = "dotnet"
        owner = "ruby" if setup == "ruby" else "actions"
        steps = (
            f"      - uses: {owner}/setup-{setup}@v4\n"
            "      - uses: actions/download-artifact@v4\n"
            f"      - run: {run}\n"
        )
        text = job(steps)
        if called:
            text = text.replace("on: push", "on: workflow_call")
    sb.write(CI, text)
    scan = sb.scan_json()
    assert scan["friction"]["workflows"]["unread"] == 0
    assert {f["key"] for f in scan["findings"] if f["key"] in KEYS} == keys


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
        # yarn is what is installed, or not the install
        "      - uses: actions/setup-node@v5\n      - run: npm install -g yarn\n",
        "      - uses: actions/setup-node@v5\n      - run: |\n"
        "          npm install -g \\\n            yarn\n",
        "      - uses: actions/setup-node@v5\n      - run: >\n"
        "          npm install -g\n          yarn\n",
        "      - uses: actions/setup-node@v5\n      - run: yarn --version\n",
        "      - uses: actions/setup-node@v5\n      - run: yarn --cwd web build\n",
        "      - uses: actions/setup-node@v5\n"
        "      - run: npm install --prefix web tool\n",
        # an input that may turn the cache on
        "      - uses: actions/setup-node@v5\n        with:\n"
        "          cache: ${{ inputs.cache }}\n      - run: npm ci\n",
        # an action the scan does not know may cache
        "      - uses: org/setup@v1\n      - uses: actions/setup-node@v5\n"
        "      - run: npm ci\n",
        "      - uses: actions/setup-node@v5\n      - uses: org/setup@v1\n"
        "      - run: npm ci\n",
        "      - uses: pnpm/action-setup@v4\n        with:\n          cache: true\n"
        "      - uses: actions/setup-node@v5\n      - run: pnpm install\n",
    ],
)
def test_no_cache_finding_when_there_is_a_doubt(sb, steps):
    assert found(sb, job(steps)) == {}


NODE = "      - uses: actions/setup-node@v5\n      - run: npm ci\n"
PYTHON = (
    "      - uses: actions/setup-python@v6\n"
    "      - run: pip install -r requirements.txt\n"
)


def node(*inputs, version="v5"):
    """setup-node with these inputs, and an install."""
    given = "".join(f"          {line}\n" for line in inputs)
    return NODE.replace("v5\n", f"{version}\n        with:\n{given}")


@pytest.mark.parametrize(
    "line",
    [
        "cache: false",
        "cache: ''",
        "cache:",
        "package-manager-cache: false",
        "package-manager-cache: true",
        "cache-dependency-path: web/package-lock.json",
    ],
)
def test_an_input_that_turns_no_cache_on_is_none(sb, line):
    assert set(found(sb, job(node(line)))) == {CACHE}


def test_uv_sync_suggests_a_cache_outside_setup_python(sb):
    steps = "      - uses: actions/setup-python@v6\n      - run: uv sync\n"
    assert "actions/cache" in found(sb, job(steps))[CACHE]["change"]


def test_a_cached_setup_does_not_hide_another_one(sb):
    evidence = found(sb, job(node("cache: npm") + PYTHON))[CACHE]["evidence"]
    assert evidence == f"1 job: {CI}:11"
    # the second setup-node uses what the first one restored
    assert found(sb, job(node("cache: npm") + NODE)) == {}


def test_a_docker_layer_cache_keeps_no_dependencies(sb):
    docker = (
        "      - uses: docker/build-push-action@v6\n        with:\n"
        "          cache-from: type=gha\n"
    )
    assert set(found(sb, job(docker + NODE))) == {CACHE}
    assert set(found(sb, job(NODE + docker))) == {CACHE}


def test_actions_that_cache_nothing_leave_no_doubt(sb):
    before = (
        "      - uses: actions/checkout@v5\n      - uses: pnpm/action-setup@v4\n"
        "        with:\n          version: 10\n"
    )
    after = "      - uses: org/report@v1\n"
    assert set(found(sb, job(before + NODE + after))) == {CACHE}


@pytest.mark.parametrize(
    "runs_on",
    [
        "[self-hosted, linux]",
        "[ubuntu-latest, gpu]",
        "gpu-box",
        "ubuntu-gpu-box",
        "\n      group: big",
        "\n      labels: ubuntu-latest",
        "{group: big}",
        "${{ vars.RUNNER }}",
        "${{ inputs.runner }}",
        "${{ vars.CI_RUNNER || 'ubuntu-latest' }}",
        "${{ matrix.os }}",
    ],
)
def test_a_runner_not_known_to_be_githubs_may_keep_a_cache(sb, runs_on):
    assert found(sb, job(NODE, runs_on=runs_on)) == {}


@pytest.mark.parametrize(
    "runs_on",
    ["ubuntu-24.04-arm", "[windows-2025]", "\n      - macos-15", "'macos-latest'"],
)
def test_the_runners_of_github_keep_none(sb, runs_on):
    assert set(found(sb, job(NODE, runs_on=runs_on))) == {CACHE}


@pytest.mark.parametrize(
    "matrix, keys",
    [
        ("os: [ubuntu-latest, 'windows-latest']", {CACHE}),
        ("os:\n          - ubuntu-latest\n          - gpu-box", set()),
        ("os: ${{ fromJSON(inputs.os) }}", set()),
        ("node: [22, 24]", set()),
        ("include:\n          - os: macos-15\n            node: 22", {CACHE}),
        ("os: [ubuntu-latest]\n        include:\n          - os: gpu-box", set()),
        ("os: [ubuntu-latest]\n        include:\n          - node: 22", {CACHE}),
        ("os: [ubuntu-latest]\n        include: ${{ fromJSON(inputs.x) }}", set()),
        ("os: [ubuntu-latest]\n        include:\n          - {os: big}", set()),
    ],
)
def test_a_runner_from_the_matrix_is_looked_up(sb, matrix, keys):
    runs_on = f"${{{{ matrix.os }}}}\n    strategy:\n      matrix:\n        {matrix}"
    assert set(found(sb, job(NODE, runs_on=runs_on))) == keys


NPM = '{"packageManager": "npm@11.0.0"}'
PNPM = '{"packageManager": "pnpm@10.0.0"}'
ENGINES = '{"devEngines": {"packageManager": {"name": "npm", "version": "11"}}}'
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(
    "package, version, keys",
    [
        (NPM, "v4", {CACHE}),
        (NPM, "v5", set()),
        (NPM, "v6.1.0", set()),
        (NPM, COMMIT, set()),
        # v5 caches for every manager in packageManager, later ones for npm only
        (PNPM, "v4", {CACHE}),
        (PNPM, "v5", set()),
        (PNPM, "v6", {CACHE}),
        (PNPM.replace("pnpm", "yarn"), "v6", {CACHE}),
        (PNPM, COMMIT, set()),
        (ENGINES, "v5", {CACHE}),
        (ENGINES, "v6", set()),
        (ENGINES.replace("npm", "pnpm"), "v6", {CACHE}),
        ('{"devEngines": {"runtime": {"name": "node"}}}', "v6", {CACHE}),
        ('{"devEngines": [], "packageManager": 1}', "v6", {CACHE}),
        ("[]", COMMIT, {CACHE}),
        ("{", COMMIT, {CACHE}),
        ("[" * 100_000, "v6", {CACHE}),
    ],
)
def test_setup_node_caches_by_itself_for_some_managers(sb, package, version, keys):
    sb.write("package.json", package)
    assert set(found(sb, job(NODE.replace("v5", version)))) == keys


def test_a_node_that_caches_by_itself_does_not_hide_another_setup(sb):
    sb.write("package.json", NPM)
    assert set(found(sb, job(NODE + PYTHON))) == {CACHE}
    assert set(found(sb, job(node("package-manager-cache: false")))) == {CACHE}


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
        "      - uses: actions/checkout@v5\n        with:\n          hosts:\n"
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
    for line in (
        "dotnet test " * 20_000 + "--no-build",
        "dotnet test " + "2>&1 " * 20_000 + "--no-build",
        'dotnet pack "x;y|z&w" ' * 15_000 + "--no-restore",
    ):
        steps = f"      - uses: actions/setup-dotnet@v4\n      - run: {line}\n"
        assert found(sb, job(steps)) == {}
    line = "a " * 60_000 + "pip install " * 5_000
    steps = f"      - uses: actions/setup-python@v6\n      - run: {line}\n"
    assert found(sb, job(steps)) == {}
    for line in ("npm install" + " --prefix a -b" * 20_000, "npm" + " -/npm" * 60_000):
        steps = f"      - uses: actions/setup-node@v5\n      - run: {line} yarn\n"
        assert found(sb, job(steps)) == {}


# ---------------------------------------------------------------- the reference page

PAGE = GARDEN / "references" / "fast-ci.md"


def test_the_skill_points_to_the_reference_page():
    skill = (GARDEN / "SKILL.md").read_text(encoding="utf-8")
    assert "${CLAUDE_SKILL_DIR}/references/fast-ci.md" in skill
    rules = (REPO / "claude" / "CLAUDE.md.template").read_text(encoding="utf-8")
    assert "`references/fast-ci.md` of the `garden` skill" in rules


def test_the_reference_page_explains_how_to_cache_uv():
    rows = PAGE.read_text(encoding="utf-8").splitlines()
    assert any("astral-sh/setup-uv" in row and "uv.lock" in row for row in rows)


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


@pytest.mark.parametrize(
    "trigger, keys",
    [
        ("{push: {branches: [pull_request]}}", set()),
        ("{pull_request: {types: [opened, synchronize]}}", {CANCEL}),
        ("{pull_request: {types: [closed]}, push: {branches: [synchronize]}}", set()),
        ("{push: {branches: [main]}, pull_request: {}}", {CANCEL}),
    ],
)
def test_inline_events_use_only_the_pull_request_filter(sb, trigger, keys):
    assert set(found(sb, f"on: {trigger}\n" + JOBS)) == keys


@pytest.mark.parametrize(
    "script, keys",
    [
        (
            "|\n          cat <<EOF\n            EOF\n          npm ci\n          EOF",
            set(),
        ),
        ('|\n          echo "start\n          # end"\n          npm ci', {CACHE}),
        (">\n          echo ok\n\n          npm ci", {CACHE}),
        (">\n          echo ok\n          # npm ci\n          npm ci", set()),
        (
            "|\n          cat <<EOF\n          EOF  \n          npm ci\n          EOF",
            set(),
        ),
    ],
)
def test_block_commands_keep_yaml_whitespace(sb, script, keys):
    assert set(found(sb, job(NODE.replace("npm ci", script)))) == keys


@pytest.mark.parametrize(
    "text",
    [
        "on: push\nname: CI\n",
        "on: push\njobs:\n  test:\n",
        "name:\tCI\non: pull_request\n" + JOBS,
        "env: {A: &val x, B: *val}\non: pull_request\n" + JOBS,
    ],
)
def test_unsupported_workflow_counts_as_unread(sb, text):
    assert not found(sb, text)
    assert sb.scan_json()["friction"]["workflows"]["unread"] == 1


@pytest.mark.parametrize(
    "runner", ["ubuntu-99.99", "windows-2099", "macos-77", "ubuntu-24.04-intel"]
)
def test_unknown_runner_versions_may_be_private(sb, runner):
    assert not found(sb, job(NODE, runner))


@pytest.mark.parametrize(
    "steps",
    [
        NODE.replace("npm ci", "npm ci --dry-run"),
        PYTHON.replace("pip install", "pip install --dry-run"),
    ],
)
def test_dry_runs_do_not_install(sb, steps):
    assert not found(sb, job(steps))


@pytest.mark.parametrize("scope", ["workflow", "job", "step", "pwsh"])
def test_script_comments_are_not_commands(sb, scope):
    script = "|\n          /*\n          npm ci\n          */"
    if scope == "pwsh":
        script = "|\n          <#\n          npm ci\n          #>"
    text = job(NODE.replace("npm ci", script))
    if scope == "workflow":
        text = "defaults:\n  run:\n    shell: node {0}\n" + text
    elif scope == "job":
        text += "    defaults:\n      run:\n        shell: node {0}\n"
    else:
        text += "        shell: " + ("pwsh" if scope == "pwsh" else "node {0}") + "\n"
    assert not found(sb, text)


def test_go_parallel_example_supplies_a_worker_count():
    page = PAGE.read_text(encoding="utf-8")
    assert "`go test -parallel 4 ./...`" in page
