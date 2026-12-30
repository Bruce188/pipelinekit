---
diataxis: how-to
---

# CI runners

The workflow `.github/workflows/ci.yml` runs on GitHub's runners. Repository variables move its jobs to larger hosted runners, such as Blacksmith's, and back, without a change to the workflow. This page is for whoever runs CI on this repository or on a copy of it; an install of the kit does not need it.

## Jobs and variables

| Job | Runner without a variable | Variable |
|-----|---------------------------|----------|
| `lint`, `install-smoke`, `tests (installer, ubuntu)`, `tests (docs-writer, ubuntu)`, `report` | `ubuntu-latest` | `CI_RUNNER` |
| `tests (ship and hooks, ubuntu)`, `tests (kit and judge loop, ubuntu)` | `ubuntu-latest` | `CI_RUNNER_LARGE` |
| `tests (shell, ship and hooks, macos)`, `tests (kit and judge loop, macos)` | `macos-latest` | `CI_RUNNER_MACOS` |
| `hooks-python39` | `ubuntu-24.04` | none: it needs an image that has Python 3.9 |

Each variable changes its own jobs only. A pull request from a fork runs on GitHub's runners whatever the variables say.

The Python tests start one worker per core of the runner they get, so an 8 vCPU label runs 8 workers. The shell tests of a job run at the same time (`tests/side-by-side.sh`), so a new shell test belongs in a file of its own once a file takes much longer than the others. Python packages and Playwright are pinned in `tests/requirements.txt`; the packages are cached with the official action.

Every job has a time limit (`timeout-minutes`). A job that hangs would otherwise hold its runner for six hours, and on a paid runner use up the free minutes.

> A run takes two macOS jobs, because GitHub runs at most five of an account at once. They hold about the same amount of work: macOS is the slowest part of a run, so the longer of the two decides how long the run takes.

## Labels that fit

| Variable | Recommended | Also possible |
|----------|-------------|---------------|
| `CI_RUNNER` | `blacksmith-2vcpu-ubuntu-2604` | `blacksmith-4vcpu-ubuntu-2604` |
| `CI_RUNNER_LARGE` | `blacksmith-8vcpu-ubuntu-2604` | `blacksmith-4vcpu-ubuntu-2604`, `blacksmith-16vcpu-ubuntu-2604`, `blacksmith-32vcpu-ubuntu-2604` |
| `CI_RUNNER_MACOS` | not set: GitHub's macOS runners are free for a public repository | `blacksmith-6vcpu-macos-latest`, `blacksmith-12vcpu-macos-latest` |

## What the free minutes cover

Blacksmith gives an organization 3,000 free minutes a month, counted in minutes of a 2 vCPU Linux runner. A larger runner uses them up faster:

| Runner | Counts | Free minutes a month on it |
|--------|--------|----------------------------|
| 2 vCPU Linux | 1x | 3,000 |
| 4 vCPU Linux | 2x | 1,500 |
| 8 vCPU Linux | 4x | 750 |
| 6 vCPU macOS | 20x | 150 |

A full run with the recommended labels should use about 17 of them: about 5 for the small jobs and about 12 for the two jobs on 8 vCPU. The free minutes then cover about 175 full runs a month. This is an estimate from the times on GitHub's runners with 4 cores, so check it against Blacksmith's usage page after the first runs. macOS on Blacksmith would change that: 10 minutes on the 6 vCPU runner already count 200, so the free minutes cover about 15 runs.

Use above the free minutes is billed. Prices and factors change, so compare them with [Blacksmith's documentation](https://docs.blacksmith.sh/blacksmith-runners/overview.md) first.

## Switch to Blacksmith

1. Install Blacksmith's GitHub app for the organization and give it this repository.
2. Set a spend limit in Blacksmith before the first run. Without one, use above the free minutes is invoiced.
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

New runs use GitHub's runners again. Nothing falls back by itself: once the spend limit is reached, new jobs on Blacksmith fail until the variables are deleted. Then run CI again on the commits that failed.

## Which run cancels which

- A newer push to a pull request cancels the older run of that pull request.
- A newer run started by hand cancels the older one started by hand on the same branch.
- Nothing cancels a push to `main`, the scheduled run, or a run started by hand on `main` or a `release/` branch.

The two kinds do not cancel each other, because the merge gate of the `ship` skill refuses a pull request while a check on its last commit is cancelled. For the same reason, starting a second run by hand on the same commit blocks the merge until the cancelled one has run again: `gh run rerun <id>`.

## Run the tests as CI does

```bash
python3 -m pip install -r tests/requirements.txt
python3 -m pytest -q claude/hooks/tests claude/skills/kit/tests claude/skills/ship/tests claude/skills/judge-loop/tests claude/skills/garden/tests --numprocesses=logical --dist=worksteal
bash tests/side-by-side.sh claude/hooks/tests/test_*.sh tests/test_*.sh
```

Without `pytest-xdist`, leave out `--numprocesses` and `--dist`: the tests then run one after another. A second full run on the same machine waits for the first either way.
