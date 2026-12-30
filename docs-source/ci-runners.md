---
diataxis: how-to
---

# CI runners

The workflow `.github/workflows/ci.yml` runs on GitHub's runners. Repository variables move its jobs to larger hosted runners, such as Blacksmith's, and back, without a change to the workflow. This page is for whoever runs CI on this repository or on a copy of it; an install of the kit does not need it.

## Jobs and variables

| Job | Runner without a variable | Variable |
|-----|---------------------------|----------|
| `lint` (includes the install smoke test), `tests (installer, ubuntu)`, `tests (installer updates, ubuntu)`, `tests (docs-writer, ubuntu)`, `report` | `ubuntu-24.04` | `CI_RUNNER` |
| `tests (ship and garden, ubuntu)`, `tests (self-check, ubuntu)`, `tests (judge loop, ubuntu)`, `tests (kit, ubuntu)`, `tests (hooks, ubuntu)` | `ubuntu-24.04` | `CI_RUNNER_LARGE` |
| `tests (shell, ship and hooks, macos)`, `tests (kit and judge loop, macos)` | `macos-latest` | `CI_RUNNER_MACOS` |
| `hooks-python39` | `ubuntu-24.04` | none: it needs an image that has Python 3.9 |

The Linux jobs share one default image. In [run 52739834655](https://github.com/bruce188-labs/pipelinekit/actions/runs/52739834655), the Python 3.9 job got Ubuntu 24.04 a full 3m31s before the first runner with the other Ubuntu image became available. Each variable changes its own jobs only. A pull request from a fork runs on GitHub's runners whatever the variables say.

On both systems the Python tests start one worker per core of the runner they get, so an 8 vCPU label runs 8 workers. The shell tests of a job run at the same time (`tests/side-by-side.sh`), so a new shell test belongs in a file of its own once a file takes much longer than the others. The official setup-python and cache actions cache pip downloads and the Playwright browser. The Python suite uses `tests/requirements-core.txt`. Only docs-writer installs the full `tests/requirements.txt`, so repeated self-checks do not launch a browser probe.

Every job has a time limit (`timeout-minutes`). A job that hangs would otherwise hold its runner for six hours, and on a paid runner use up the free minutes.

## Measuring a run

For each system, count from the first job starting to the last job finishing, including waits for more runners. In [run 52718811296](https://github.com/bruce188-labs/pipelinekit/actions/runs/52718811296), Ubuntu took 6m40s. The last job started 1m41s late and ran for 4m59s. The two Mac jobs ran in succession and took 33m28s together.

The targets are 6 minutes on Ubuntu and 25 on macOS. The Linux matrix lists the heavy jobs first, though GitHub controls start times. Installer updates and edge cases share a runner with the CI report test. The other installer tests run alongside the git hooks. On macOS one job runs the two shell groups in sequence, then the ship, garden and hook Python tests, then docs-writer. The other job runs the self-check, remaining kit and judge loop tests. Neither job runs shell scripts alongside pytest. The slowest 40 test phases appear in the pytest output.

## Labels that fit

| Variable | Recommended | Also possible |
|----------|-------------|---------------|
| `CI_RUNNER` | `blacksmith-2vcpu-ubuntu-2604` | `blacksmith-4vcpu-ubuntu-2604` |
| `CI_RUNNER_LARGE` | `blacksmith-8vcpu-ubuntu-2604` | `blacksmith-4vcpu-ubuntu-2604`, `blacksmith-16vcpu-ubuntu-2604`, `blacksmith-32vcpu-ubuntu-2604` |
| `CI_RUNNER_MACOS` | not set: GitHub's macOS runners are free for a public repository | `blacksmith-6vcpu-macos-latest`, `blacksmith-12vcpu-macos-latest` |

In a measured run of this repository, the installer and docs-writer jobs were no faster on the 2 vCPU label than on GitHub's runners, so `CI_RUNNER` can stay unset.

## What the free minutes cover

Blacksmith gives an organization 3,000 free minutes a month, counted in minutes of a 2 vCPU Linux runner. A larger runner uses them up faster:

| Runner | Counts | Free minutes a month on it |
|--------|--------|----------------------------|
| 2 vCPU Linux | 1x | 3,000 |
| 4 vCPU Linux | 2x | 1,500 |
| 8 vCPU Linux | 4x | 750 |
| 6 vCPU macOS | 20x | 150 |

With the recommended labels, add the minutes for the small jobs to four times the combined minutes for the five jobs on 8 vCPU. Check the total against Blacksmith's usage page after the first runs. macOS on Blacksmith would change that: 10 minutes on the 6 vCPU runner already count 200, so the free minutes cover about 15 runs.

Blacksmith bills for use beyond the free minutes unless you set a $0 limit that blocks new work. With a higher limit, jobs already running can finish and take spending a little past the limit. Prices and factors change, so compare them with [Blacksmith's documentation](https://docs.blacksmith.sh/blacksmith-runners/overview.md) first.

## Switch to Blacksmith

1. Install Blacksmith's GitHub app for the organization and give it this repository.
2. As an organization admin, set a limit in the *GitHub Actions* section of Blacksmith's *Settings, Spend limits*. Set *When reached* to *Block new work* because a new limit only notifies you and billing continues. At $0 with this setting, jobs run until the free minutes run out, with no charge for runner minutes.
3. Set the variables, under *Settings, Secrets and variables, Actions, Variables* or with `gh`:

```bash
gh variable set CI_RUNNER --body blacksmith-2vcpu-ubuntu-2604
gh variable set CI_RUNNER_LARGE --body blacksmith-8vcpu-ubuntu-2604
```

4. Start a run (`gh workflow run ci.yml --ref <branch>`) and read the runner's name in the first lines of a job's log.

A label nobody serves leaves its job waiting, so set the variables only after the app is installed.

## Switch back to GitHub

```bash
gh variable delete CI_RUNNER
gh variable delete CI_RUNNER_LARGE
gh variable delete CI_RUNNER_MACOS
```

New runs use GitHub's runners again. With *Block new work*, new Blacksmith jobs fail before their first step once spending reaches the limit. They do not switch to GitHub automatically. Blacksmith accepts new jobs again when you raise or delete the limit or the next billing period starts. Run CI again on the commits that failed.

## Which run cancels which

- A newer push to a pull request cancels the older run of that pull request.
- A newer run started by hand cancels the older one started by hand on the same branch.
- Nothing cancels a push to `main`, the scheduled run, or a run started by hand on `main` or a `release/` branch.

The two kinds do not cancel each other, because the merge gate of the `ship` skill refuses a pull request while a check on its last commit is cancelled. For the same reason, starting a second run by hand on the same commit blocks the merge until the cancelled one has run again: `gh run rerun <id>`.

## Run the tests as CI does

```bash
python3 -m pip install -r tests/requirements-core.txt
python3 -m pytest -q claude/hooks/tests claude/skills/kit/tests claude/skills/ship/tests claude/skills/judge-loop/tests claude/skills/garden/tests --numprocesses=logical --dist=worksteal
bash tests/side-by-side.sh claude/hooks/tests/test_*.sh tests/test_*.sh
python3 -m pip install -r tests/requirements.txt
python3 -m playwright install --with-deps --only-shell chromium
bash tests/side-by-side.sh claude/skills/docs-writer/tests/test_*.sh
```

Without `pytest-xdist`, leave out `--numprocesses` and `--dist`: the tests then run one after another. A second full run on the same machine waits for the first either way.
