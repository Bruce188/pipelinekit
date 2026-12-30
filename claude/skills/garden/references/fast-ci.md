# Fast tests and CI without a weaker result

Read this before you fix a finding about slow tests or CI, or write a project's first workflow. The aim is the same tests and the same answer in less time. A run that is faster because it checks less is not an improvement.

## What must not change

- Every test and check runs as often as before. Do not move a check to a nightly run, narrow it to the changed files, or skip a slow test to win time.
- Every test keeps its assertions, and a test that failed for a reason still can.
- The runner is the project's choice. Do not propose a paid or larger runner as the default; name it as an option with its price when nothing else is left.

## Measure first

1. Time the suite as it is (the skill's "Timing a command"), or read the times of the last CI runs. Note the number of tests that ran, passed, failed and were skipped.
2. Find where the time goes before changing anything: `pytest --durations=20`, `dotnet test --logger "console;verbosity=normal"`, `vitest run --reporter=verbose`, `go test -json`, and the times of the steps in the CI run. Setup often costs more than the tests.
3. Make one change at a time.
4. Measure again and compare the number of tests and their results, not only the time. A lower number of tests is a fault until you can name each missing one. Run the suite a few times: a test that now fails now and then has lost its isolation.

## Build expensive setup once

A sandbox, database, container, git repository, browser or sign-in is built once per class, module or run and reused.

| Stack | Where the shared setup goes |
|-------|-----------------------------|
| pytest | a fixture with `scope="module"` or `"session"`; with `pytest-xdist` a session fixture runs once per worker |
| xUnit, NUnit | `IClassFixture` or `ICollectionFixture`; `[OneTimeSetUp]` |
| Vitest, Jest | `beforeAll`, `globalSetup` |
| Playwright | a setup project that signs in once and saves `storageState` |
| Go | `TestMain`, `sync.Once` |
| JUnit | `@BeforeAll`, one static container per run |

Sharing must not tie tests together. A test that only reads uses the shared copy. A test that changes shared data gets one of:

- its own copy: a copied folder, a database cloned from a template, a schema or tenant of its own;
- a transaction that is rolled back at the end;
- a reset to a known state before the next test.

Then no test depends on another, or on the order. Check it: run the suite in a random order, and run one test alone.

## Run in parallel

- One worker per core: `pytest -n auto`, `go test -parallel 4 ./...` on four cores for tests that call `t.Parallel()`, `vitest` and `jest` by default, xUnit's `maxParallelThreads`. Give each worker its own port, database and temporary folder.
- Split a long suite over jobs that run side by side when its parts do not need each other: `vitest --shard=1/4`, `playwright test --shard=1/4`, or a matrix over folders. Every part must be in the matrix; compare the total number of tests with the run before the split.
- Let independent jobs start together. Use `needs:` only where a job uses what another one made.
- Set `fail-fast: false` on a matrix whose other results you need to see.

## The workflow file

```yaml
on:
  push:
    branches: [main]
  pull_request:

concurrency:  # a newer commit cancels the older run of the same pull request only
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15  # about twice the usual time
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: 22
          cache: npm
      - run: npm ci
      - run: npm test
```

- **Time limit.** Without `timeout-minutes` a hung job runs for up to 6 hours.
- **Superseded runs.** Cancel for pull requests only: a run on the default branch or a release should finish, and a deploy must never be cancelled half way.
- **Cache on the lock file.** The key holds the lock file's hash, so a changed dependency installs afresh and nothing old is used. Cache the package manager's download folder rather than the installed folder.

| Setup | Cache |
|-------|-------|
| `actions/setup-node` | `cache: npm`, `yarn` or `pnpm` |
| `actions/setup-python` | `cache: pip`, `pipenv` or `poetry`, with `cache-dependency-path` when the file has another name |
| `uv sync` | Use the cache in `astral-sh/setup-uv` or cache uv's download folder with `actions/cache` keyed on `uv.lock`. `actions/setup-python` cannot cache uv. |
| `actions/setup-dotnet` | `cache: true` with a committed `packages.lock.json`; without one, `actions/cache` on `~/.nuget/packages` keyed on the project files |
| `actions/setup-java` | `cache: maven` or `gradle` |
| `ruby/setup-ruby` | `bundler-cache: true` |
| `actions/setup-go` | on by default |
| Rust, anything else | `actions/cache` with `hashFiles` of the lock file in the key |

Pin actions the way the project already does.

## What the scan cannot see

The scan names a job without a time limit, a pull request workflow that does not cancel superseded runs and a setup action whose install has no cache. A file the scan cannot read is counted as "not read" and gives no finding. The scan skips a job that calls a reusable workflow with `uses:` at job level because its steps are elsewhere. It checks jobs in a file with `on: workflow_call` like any other jobs. The scan reads each `run` command word by word. It reports no cache finding for a command it cannot read with certainty. It can miss rarer install commands.

There is no cache finding for a job on a runner not known to be GitHub's (any label other than its own `ubuntu-`, `windows-` and `macos-` names such as `ubuntu-24.04`, a runner group, an expression other than a plain `matrix` value), for a job with an action of the project itself (`uses: ./...`), an action that keeps a cache (`actions/cache`, `setup-uv`, `setup-gradle`) or inputs written in braces, for one where an action the scan does not know runs before the install (it may cache inside), for a `setup-node` that caches by itself or may (npm in `package.json` as the package manager, from v5 on; v5 also yarn and pnpm; any version when it is pinned to a commit), for an install inside a script and for a `pip install` of a named tool, which has no lock file to key a cache on. `cancel-in-progress: false`, or `true` on only some jobs, counts as not cancelling; an expression there cannot be judged and gives no finding, nor does a job with an `if:` beside jobs that cancel.

Shared setup, parallel tests and split suites are not measured at all: find those from the timings above.
