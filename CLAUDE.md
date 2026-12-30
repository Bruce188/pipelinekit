# pipelinekit

Small Claude Code config kit: guard hooks, permission rules, global git hooks, a few skills, an installer.
Project-specific rules only; user-global rules live in `~/.claude/CLAUDE.md`.

## Map

| Path | Purpose |
|------|---------|
| `claude/hooks/` | Claude Code hooks (`bash-guard.py`, `guardcore.py`, `block-bare-repo-markers.py`, `post-edit-format.py`, and `session-check.py`, which runs the self-check when a session starts), `openwork.py`, which counts the open loops, owner questions and failed ship rounds it names, `kitlog.py`, the event log they and the git hooks write to, `guardcore.py`, which runs the full Bash checks, `shellwords.py` and `shellrun.py`, which read a command line and what it runs for `bash-guard.py`, `waitloop.py`, its warn-only check for waiting loops, `ghguard.py`, its check of `gh api` writes to refs, rulesets and branch protection, `mergeguard.py`, its refusal of pull request merges outside `ship.py merge`, `gitconfigguard.py`, its check of git config and git aliases, `filesize.py`, the file size limit `pre-commit` and `pre-merge-commit` run, `mergecheck.py`, which picks the scan rules of a merge and finds what it takes from a base branch, `outgoing.py` for outgoing commits, `dockerguard.py` for container checks, `prattribution.py` for GitHub text, and `pr_merge_guard.py`, the open pull request check `pre-push` runs; tests for these and the git hooks in `claude/hooks/tests/` |
| `claude/git-hooks/` | Global git hooks (`commit-msg`, `pre-commit`, `pre-merge-commit`, `pre-push`) installed to `~/.claude/git-hooks` |
| `claude/skills/` | `dotnet-conventions`, `deploy`, `exchange-api-keys`, `docs-writer`, `frontend-design` (vendored from `anthropics/skills`, see its `SOURCE.md`; do not edit), `mobile`, `kit` (self-check: `check.py` and its `check_*.py` modules, `hook_command.py`, which finds the script a hook command runs (the installer uses it too), `installer_options.py`, the installer options the repair command and `update.py` share; update: `update.py`, `/kit protect`: `protect.py`, tests in `claude/skills/kit/tests/`), `ship` (test, fix and merge your own pull request: `ship.py` and its `ship_*.py` modules, tests in `claude/skills/ship/tests/`), `judge-loop` (plan, build and judge a change until the judges give 10: `loop.py` and its `loop_*.py` modules, the judges' role files in `roles/`, tests in `claude/skills/judge-loop/tests/`), `garden` (audit a project's friction, checks, dead weight and guidance: `garden.py` and its `garden_*.py` modules, tests in `claude/skills/garden/tests/`) |
| `claude/agents/` | `kit-planner.md` (model `opus`), `kit-builder.md` (`opus`), `kit-judge.md` (`opus`), `kit-strong-judge.md` (`fable`) and `kit-sweeper.md` (`opus`), the last three with tools `Read, Grep, Glob` only, installed to `~/.claude/agents/` and started by the `judge-loop` skill; listed in `KIT_AGENTS` in `check_base.py` and `scripts/install.sh`, text tests in `claude/skills/kit/tests/test_agents.py` |
| `claude/config/never-stage.txt` | Paths `bash-guard.py` refuses to stage and the `pre-commit` and `pre-merge-commit` git hooks refuse to commit (through `bash-guard.py pre-commit`) |
| `claude/config/settings.template.json` | Hooks, permissions, env and attribution merged into `~/.claude/settings.json` |
| `claude/CLAUDE.md.template` | Rendered to `~/.claude/CLAUDE.md` by the installer |
| `scripts/install.sh` | In-place overlay into `~/.claude`, settings merge, global git hooks, serena registration |
| `scripts/verify.sh` | Post-install checks: runs `claude/skills/kit/check.py`, then greps for personal paths |
| `scripts/ci-report.sh` | Opens or updates the issue for a failed scheduled CI run (the `report` job in `.github/workflows/ci.yml`); test in `tests/test_ci_report.sh` |
| `conftest.py` | The lock that keeps a second full test run waiting for the first (`PIPELINEKIT_TEST_LOCK` names another lock file, `PIPELINEKIT_TEST_LOCK_WAIT` the wait limit); test in `claude/skills/kit/tests/test_suite_lock.py` |
| `tests/test_install.sh` | Installer test in a throwaway HOME |
| `tests/test_install_serena.sh` | The installer's serena step, against a fake `uv` and `serena` |
| `tests/test_install_edges.sh` | Installer cases `tests/test_install.sh` has no room for |
| `docs-source/` | Markdown sources for the docs site |
| `documentation/` | Rendered HTML docs; regenerate with `python3 claude/skills/docs-writer/render.py` |

## Rules

- Hooks stay stdlib-only (bash, python3); no new runtime deps.
- Every hook change runs its test in `claude/hooks/tests/`.
- A refusal carries a rule id (`group.name`) and is logged through `kitlog.py`, never with the command text. Every id is listed in `docs-source/hooks.md`; a test holds that.
- Installer changes run `bash tests/test_install.sh`, `bash tests/test_install_serena.sh` and `bash tests/test_install_edges.sh`.
- Self-check changes run `python3 -m pytest -q claude/skills/kit/tests`. A new hook or skill goes into the lists at the top of `check_base.py`, with a live probe for a hook in `check_core.py`. The update check only informs: it never adds a `[fail]` or `[warn]`, and `update.py` changes a checkout by fast-forward only. The gh login and Playwright checks (`check_tools.py`) add `[pass]` or `[info]` lines only.
- Changes to the ship skill run `python3 -m pytest -q claude/skills/ship/tests`. `ship.py` gets no way past a review or branch protection (no `--admin`); a test holds that.
- Changes to the judge-loop skill run `python3 -m pytest -q claude/skills/judge-loop/tests`.
- Changes to the garden skill run `python3 -m pytest -q claude/skills/garden/tests`. The scan runs nothing from the project it reads; a test holds that.
- Never commit personal paths; `scripts/verify.sh` greps for leaks.

Checks: `python3 -m pytest -q claude/hooks/tests claude/skills/kit/tests claude/skills/ship/tests claude/skills/judge-loop/tests claude/skills/garden/tests` `bash tests/test_install.sh` `bash tests/test_install_serena.sh` `bash tests/test_install_edges.sh` `bash claude/hooks/tests/test_git_hooks.sh`

## Judging

Judge to 10: the guard hooks and git hooks (`bash-guard.py`, `guardcore.py`, `block-bare-repo-markers.py`, `never-stage.txt`, `filesize.py`, `mergecheck.py`, `pr_merge_guard.py`, `outgoing.py`, `dockerguard.py`, `prattribution.py`, `ghguard.py`, `mergeguard.py`, `gitconfigguard.py`, the `commit-msg`, `pre-commit`, `pre-merge-commit` and `pre-push` hooks), the permission and sandbox rules the installer writes into `settings.json`, and anything else that decides what an agent may run, stage or push.

High risk: claude/hooks/bash-guard.py, claude/hooks/guardcore.py, claude/hooks/block-bare-repo-markers.py, claude/hooks/filesize.py, claude/hooks/mergecheck.py, claude/hooks/pr_merge_guard.py, claude/hooks/outgoing.py, claude/hooks/dockerguard.py, claude/hooks/prattribution.py, claude/hooks/ghguard.py, claude/hooks/mergeguard.py, claude/hooks/gitconfigguard.py, claude/config/never-stage.txt, claude/config/settings.template.json, claude/git-hooks/, scripts/install.sh, claude/skills/ship/ship.py, claude/skills/ship/ship_gates.py, claude/skills/ship/ship_judged.py, claude/skills/ship/ship_base.py, claude/agents/, claude/skills/judge-loop/loop*.py

Judge to the cap: skills and their helpers (`judge-loop`, `ship`, `docs-writer`, `kit`, `garden`), the installer's other steps, docs, README, CHANGELOG and tests.

Work under "to 10" runs until every judge gives 10. Everything else stops at the round budget (4 rounds) or earlier by the rules in `claude/skills/judge-loop/references/stopping.md`, and what is still open becomes follow-up issues. Work that matches neither line stops at the budget; ask the user before going past it.