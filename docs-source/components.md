---
diataxis: reference
---

# Components

This page lists what pipelinekit v0.1.0 installs and what each part does.

> The hooks and skills are still being reviewed, so details may change in later releases. The hooks are guardrails that catch common mistakes. They are not a security boundary, and they do not replace review.

## Overview

The kit has six layers. Hover a chip for a one-line summary, or use the buttons to focus on one layer.

<div data-snippet="architecture-diagram">
<script type="application/json">
{"layers": [
  {"name": "Settings rules", "color": "#ef4444", "count": "settings.json",
   "chips": [{"label": "permissions.deny", "tip": "No reading or editing secrets, keys or credentials"},
             {"label": "permissions.ask", "tip": "Prompt before editing Claude config or destructive git"},
             {"label": "attribution off", "tip": "No co-author trailer or PR footer"}]},
  {"name": "Claude Code hooks", "color": "#f59e0b", "count": "4 scripts",
   "chips": [{"label": "bash-guard.py", "tip": "PreToolUse Bash: git, docker, fetch and SQL rules"},
             {"label": "block-bare-repo-markers.py", "tip": "PreToolUse Edit/Write"},
             {"label": "post-edit-format.sh", "tip": "PostToolUse Edit/Write: prettier"},
             {"label": "session-check.py", "tip": "Startup self-check and open-work count, resume side session note"}]},
  {"name": "Git hooks", "color": "#3b82f6", "count": "global core.hooksPath",
   "chips": [{"label": "commit-msg", "tip": "Conventional commits, no attribution or emoji"},
             {"label": "pre-commit", "tip": "gitleaks on staged changes, file size limit"},
             {"label": "pre-merge-commit", "tip": "File size limit on merges made without conflicts"},
             {"label": "pre-push", "tip": "No pushes to main or master"}]},
  {"name": "Skills", "color": "#10b981", "count": "10 skills",
   "chips": [{"label": "dotnet-conventions"}, {"label": "deploy"}, {"label": "exchange-api-keys"},
             {"label": "docs-writer"},
             {"label": "frontend-design", "tip": "Visual design guidance, from anthropics/skills (Apache-2.0)"},
             {"label": "mobile"},
             {"label": "kit", "tip": "Self-check, run as /kit"},
             {"label": "ship", "tip": "Test, fix and merge your own pull request"},
             {"label": "judge-loop", "tip": "Plan, build and judge a change until it reaches 10"},
             {"label": "garden", "tip": "Audit friction, checks, dead weight and guidance"}]},
  {"name": "Agents", "color": "#ec4899", "count": "5 agents",
   "chips": [{"label": "kit-planner", "tip": "Model: opus"},
             {"label": "kit-builder", "tip": "Model: opus"},
             {"label": "kit-judge", "tip": "Model: opus"},
             {"label": "kit-strong-judge", "tip": "Model: fable, only for T3"},
             {"label": "kit-sweeper", "tip": "Model: opus, read-only, before round 1"}]},
  {"name": "MCP", "color": "#8b5cf6",
   "chips": [{"label": "serena", "tip": "Installed by default at a pinned commit"},
             {"label": "context7", "tip": "Optional, per project"}]}]}
</script>
</div>

## Guard hooks and permissions

The installer merges `claude/config/settings.template.json` into `~/.claude/settings.json`. The hook scripts live in `~/.claude/hooks/`.

| Piece | Where | What it does |
|------|-------|--------------|
| `permissions.deny` | settings | Claude can't read or edit `.env*` (not `.env.example`), keys, `~/.ssh`, `~/.aws`, `~/.kube/config`, `~/.config/gh/hosts.yml`, credentials files, and serena's `serena_repl` tool, which runs Python outside `bash-guard.py` and the sandbox. Holds in bypass mode |
| `permissions.ask` | settings | Prompts before editing Claude settings/hooks (in the kit's `CLAUDE_HOME`) or `~/.gitconfig`, and before `reset --hard`, `clean -f`, force push, `branch -D`, `checkout/restore .`, `gh pr merge --admin`. Prompts in bypass mode too |
| `bash-guard.py` | PreToolUse `Bash` (`if`: git, docker, podman, curl, wget, psql, mysql, mariadb, sqlite3, sleep, while, until, for) | Blocks pushes to other remotes or main, remote changes, global git config writes, hook bypasses (`--no-verify`, `core.hooksPath`), staging `config/never-stage.txt` paths or bulk staging, sensitive docker mounts, and `curl \| sh`. Asks before `docker --privileged` and DROP/TRUNCATE. Warns on waiting loops |
| `block-bare-repo-markers.py` | PreToolUse `Edit\|Write` | Blocks assembling a bare git repo (HEAD + config/objects/refs) in the working directory or one level down. Checks judge loop stop reports for missing follow-up issues |
| `post-edit-format.sh` | PostToolUse `Edit\|Write` | Runs the project's own prettier on ts/js/json/yaml |
| `session-check.py` | SessionStart `startup`, `resume` | On startup, a quick self-check: silent when healthy, else a line naming `/kit`. Also the [`/garden` reminder](#gardening-a-project). When something waits in the checkout, one more line counts the judge loops that stopped for you, the loops on hold (kept waiting for their judges or a usage reset, `loop.py wait`), the items waiting for your answer (open `owner:` items, unanswered `Q:` lines in `questions.md`) and the branches whose last ship round failed (`openwork.py`); a count that runs out of time says what it found so far and that more may wait; `PIPELINEKIT_OPEN_WORK=0` turns that line off. On resume, a note to Claude on finished [side sessions](sessions.html). Never blocks. `PIPELINEKIT_SESSION_CHECK=0` switches it all off |

<details markdown="1">
<summary>How deny and ask behave in bypassPermissions mode</summary>

- `permissions.deny` blocks in every mode, bypass included. Rules are evaluated deny, then ask, then allow.
- Explicit `permissions.ask` rules still prompt in bypass mode. `allow` rules have no effect there.
- Bypass mode does not prompt for the built-in protected paths (`.git`, `.claude`, `.gitconfig`), so the template adds explicit `ask` rules for Claude's settings, hooks, git hooks and config, `~/.gitconfig` and `.git/hooks/**`.
- A hook that exits 2 blocks in every mode. Destructive git commands use native ask rules rather than hook asks.
- Read/Edit deny rules also stop `cat`, `head`, `sed`, `tee` and redirects in Bash, but not `python -c open(...)` or MCP tools. Only the sandbox closes that.
- `.env.example`, `.env.sample` and `.env.template` are carved out with `!` rules. Outside the current directory only an exact `.env` is denied.

</details>

### The never-stage list

`config/never-stage.txt` is the single list of paths that must not be committed. It is gitignore-style, with `!` negation, and covers env files, credentials, keys, and the local `docs/` workflow notes. `bash-guard.py` reads it. Edit the copy in `~/.claude/config/` to change it for your machine. The installer overwrites that copy on the next run, so put changes you want to keep in the repo's `claude/config/never-stage.txt`.

## Git hooks

`claude/git-hooks/` is installed to `~/.claude/git-hooks` and, if you agree, set as the global `core.hooksPath`. Each hook runs the repository's own `.git/hooks/<name>` or `.githooks/<name>` afterwards. `pre-merge-commit` runs `.githooks/pre-merge-commit` only when it is the executable file the current commit has: the merge has already written the incoming files, so a merge never runs a hook it brings in.

| Hook | What it does |
|------|--------------|
| `commit-msg` | Conventional commits (`feat fix refactor docs test chore perf style build ci revert`, scopes, `!`). Rejects wip (outside `.claude/worktrees/`), AI attribution and emoji. Lets `Merge`, `Revert "`, `fixup!`/`squash!`/`amend!` through |
| `pre-commit` | `gitleaks` scan of staged changes. Warns and allows if gitleaks is missing. `PIPELINEKIT_ALLOW_SECRET=1` skips one commit. Then the [file size limit](#file-size-limit) |
| `pre-merge-commit` | Run by `git merge` before it records a merge it made without conflicts, which skips `pre-commit`: the same [file size limit](#file-size-limit) on the merged files |
| `pre-push` | Refuses pushes to `main`/`master`. `ALLOW_MAIN_PUSH=1` overrides (humans only; bash-guard refuses it for Claude) |

A repo with its own local `core.hooksPath` (husky, the pre-commit framework, or a manual setting) bypasses these. Run `git config --show-origin core.hooksPath` inside it to check.

### File size limit

`pre-commit` and `pre-merge-commit` refuse a commit or a merge that adds a hand-written file over 1,500 lines or 50,000 bytes, or takes one past that; a file already over the limit only warns. It leaves out generated, vendored, lock and data files, and the project and designer files an IDE writes. [File size limit](file-size.html) says what is counted, which files are exempt by default and how a project exempts more.

## Rule ids and the event log

Every refusal ends with the id of its rule in square brackets, for example `BLOCKED: git commit --no-verify skips the git hooks [git.no-verify]`. The hooks also record each block, ask, override, warning and error in an event log, and `/kit` reads it back under Activity (see [Self-check](#self-check)).

The log is `~/.local/state/pipelinekit/events.jsonl`. `$XDG_STATE_HOME` moves it, and `PIPELINEKIT_STATE_DIR` names the directory. One line per event holds the time, the hook, the kind, the rule id, the hook's reason and, when known, the session and the working directory. The command text is never written. A reason can name the path, the branch or the name of the remote it is about. A push to a URL is recorded without the URL, and what a URL in any other reason can carry as a secret (a user and password, a query string, a fragment) is removed first, and so are control and direction characters. Only you can read the file (mode 600). At 1 MB it moves to `events.jsonl.1`, so there are never more than two files. `PIPELINEKIT_LOG=0` switches the log off. A log that cannot be written never changes what a hook decides.

| Rule id | Hook | Kind | When |
|---------|------|------|------|
| `parse.unparsable` | `bash-guard` | block | The command could not be parsed, for example unbalanced quotes |
| `git.no-verify` | `bash-guard` | block | `--no-verify`, or `git commit -n` |
| `git.hookspath-option` | `bash-guard` | block | `git -c core.hooksPath=...` |
| `git.config-hookspath` | `bash-guard` | block | Changing `core.hooksPath`, also through a `GIT_CONFIG_*` variable |
| `git.config-global` | `bash-guard` | block | A write with `git config --global` or `--system` |
| `git.override-variable` | `bash-guard` | block | Setting a human-only override such as `ALLOW_MAIN_PUSH` |
| `git.remote-change` | `bash-guard` | block | `git remote add` or `git remote set-url` |
| `git.push-remote` | `bash-guard` | block | A push to a remote other than `origin` |
| `git.push-protected` | `bash-guard` | block | A direct push to `main` or `master` |
| `git.push-all` | `bash-guard` | block | `git push --all`, `--mirror` or `--branches` |
| `git.never-stage` | `bash-guard` | block | Staging or committing a path on the never-stage list |
| `git.never-stage-missing` | `bash-guard` | block | The never-stage list is missing, so nothing is staged |
| `git.bulk-staging` | `bash-guard` | block | `git add -A`, `git add .`, `git commit -a` and other bulk staging |
| `git.add-expansion` | `bash-guard` | block | A `git add` path with `$` or a backtick in it |
| `git.pathspec-file` | `bash-guard` | block | `--pathspec-from-file` on `git add` or `git commit` |
| `docker.mount-sensitive` | `bash-guard` | block | A mount of a sensitive host path such as `/etc` |
| `docker.mount-variable` | `bash-guard` | block | A mount source with an unresolved variable |
| `docker.privileged` | `bash-guard` | ask | `docker run --privileged` |
| `fetch.pipe-to-shell` | `bash-guard` | block | A download piped into a shell or interpreter |
| `fetch.substitution` | `bash-guard` | block | Downloaded code run through substitution, as in `bash -c "$(curl ...)"` |
| `fetch.process-substitution` | `bash-guard` | block | Downloaded code run through process substitution, as in `bash <(curl ...)` |
| `sql.destructive` | `bash-guard` | ask | `DROP` or `TRUNCATE` sent to a database client |
| `wait.poll-loop` | `bash-guard` | warn | A waiting loop: a `while`/`until` loop that sleeps, spins idle on a command or breaks out of `while true`/`until false`, or a `for` loop that sleeps and breaks. The command runs; `bash-guard.py` says which entry notes it |
| `bare-repo.marker` | `block-bare-repo-markers` | block | A file that would complete a bare git repository |
| `loop.report` | `block-bare-repo-markers` | block | A judge loop stop report written before the loop passes its checks or missing a follow-up issue number |
| `input.invalid` | `bash-guard`, `block-bare-repo-markers` | error | The hook got input it could not read |
| `internal.crash` | `bash-guard`, `block-bare-repo-markers` | error | The hook itself failed, so the command was not checked |
| `session-check.timeout` | `session-check` | error | The session-start check took longer than 4 seconds and was dropped |
| `session-check.failed` | `session-check` | error | The session-start check could not run: `check.py` is missing, gave no report or printed more than 1 MB; or the open-work count failed, or had no time left after the install check |
| `session-check.late` | `session-check` | warn | The open-work count was cut short (out of time, too much to read, or more loop folders or ship records than it reads); its line said what it found and that more may wait |
| `session-check.stopped` | `session-check` | error | The session-start hook was ended from outside with SIGTERM, SIGHUP or SIGINT before the check finished; it ended the check first |
| `commit-msg.format` | `commit-msg` | block | The subject is not a conventional commit |
| `commit-msg.subject-length` | `commit-msg` | block | The subject is longer than 100 characters |
| `commit-msg.wip` | `commit-msg` | block | A wip commit outside `.claude/worktrees/` |
| `commit-msg.ai-attribution` | `commit-msg` | block | An AI attribution line in the message |
| `commit-msg.emoji` | `commit-msg` | block | An emoji in the message |
| `pre-commit.secret` | `pre-commit` | block | gitleaks found a secret in the staged changes |
| `pre-commit.gitleaks-failed` | `pre-commit` | error | gitleaks itself failed |
| `pre-commit.allow-secret` | `pre-commit` | override | `PIPELINEKIT_ALLOW_SECRET=1` skipped the scan |
| `pre-commit.file-size` | `pre-commit`, `pre-merge-commit` | block | The commit or merge adds a file over the [file size limit](file-size.html) or takes one past it |
| `pre-commit.file-size-over` | `pre-commit`, `pre-merge-commit` | warning, not logged | A file already over the limit changed; the commit or merge goes on |
| `pre-commit.file-size-failed` | `pre-commit`, `pre-merge-commit` | error | The file size check failed, so file sizes were not checked |
| `pre-push.protected-branch` | `pre-push` | block | A push to `main` or `master` |
| `pre-push.allow-main` | `pre-push` | override | `ALLOW_MAIN_PUSH=1` let such a push through |

With `ask`, Claude Code prompts you instead of refusing. `warning, not logged` means the hook prints a warning and lets the commit or merge go on. `override` means a human-only variable let something through. `error` means the hook could not do its job: a guard hook then refuses the command or commit, while the session-start check and the file size check step aside and let it through.

## Skills

| Skill | Use it for |
|-------|------------|
| `dotnet-conventions` | .NET layering, DI, EF Core migrations, testing (FluentAssertions 7.x pin), BackgroundService rules, target-framework support dates, plus ASP.NET Core security in `references/security.md` |
| `deploy` | Router for Vercel, Railway, Render, DigitalOcean App Platform and Azure (Container Apps, App Service): auth check, deploy, secrets without argv, verify, logs, rollback, and trading-bot overlap. Per-provider detail in `references/`. If a CLI is missing or not logged in, it stops and asks you |
| `exchange-api-keys` | Exchange API keys for CryptoBargain and FundingRateArb: where they load from, never logging them, testnet vs mainnet, withdrawal-disabled and IP-restricted scopes, storage, rotation, leak runbook |
| `docs-writer` | Render `docs-source/*.md` into self-contained HTML pages under `documentation/` with `render.py` and `template.html`, with optional data-driven interactive snippets |
| `frontend-design` | Visual design guidance: aesthetic direction, typography, layout and copy, loaded before building or reshaping anything a person looks at (app or site UI, HTML pages and Artifacts, `docs-writer` snippets, charts and dashboards). Vendored unchanged from [`anthropics/skills`](https://github.com/anthropics/skills) (`skills/frontend-design` at a pinned commit) under the Apache License 2.0; `SOURCE.md` in its folder records the commit, the checksums and how to move to a newer one. The rest of the kit is MIT |
| `mobile` | Android (Kotlin/Compose) builds and device access from WSL2, iPhone home-screen web apps, Expo/EAS cloud builds for iOS, release and security checklist |
| `kit` | Self-check, run as `/kit`: reports missing or changed kit files, kit files over the file size limit, hooks that no longer block or allow what they should, kit entries missing from `settings.json`, environment conflicts, what the hooks blocked or failed on in the last days, and whether a newer kit is available. `/kit update` applies it after asking |
| `ship` | Run as `/ship`: Claude finishes the pull requests it opens. A fresh agent acceptance-tests the change against the issue's criteria, findings are fixed and tested again (a finding that comes from a pattern also gets its root cause fixed: the rule, hook, check or test that would have stopped it), then `ship.py` merges once every gate holds (own pull request, not a release, linked issues, every criterion ticked or filed, no required review and no `needs-owner` label or open owner issue, a branch up to date with its base, a judged build, a passed test for exactly this commit, green CI). A project opts out with `Merges: ask first` in its `CLAUDE.md` |
| `judge-loop` | Run as `/judge-loop`: plans and builds a change on Opus, and has fresh Opus judges score the plan and the build until each gets 10 out of 10, within a round budget; a Fable judge joins only on disagreement, medium or high risk, a high-risk path or a release PR. See [Plan, build, judge](#plan-build-judge). Its record lives in `docs/loops/` of the one checkout it runs in and is never committed; see [The judge loop](installation.html#the-judge-loop). |
| `garden` | Run as `/garden`: audits the project in the current directory and reports ranked findings with their evidence: slow or failing CI and commands (Friction), missing lint, format, types, tests, CI, commit hooks or secret scan for Node, Python, .NET, Go and Rust (Checks), tests that assert nothing, skipped tests and missing dead-code tools (Pruning), and the project's `CLAUDE.md` and last run (Guidance). It changes only the findings you pick, each as its own issue and pull request through `ship`. `/garden report` stops after the report. See [Gardening a project](#gardening-a-project). |

### What the skills run without asking

A skill's `allowed-tools` line lets Claude run the commands it names without a permission prompt, during the turn that started the skill. The `kit`, `ship`, `garden` and `docs-writer` skills name their helpers by the folder Claude Code loaded the skill from, in double quotes (`"${CLAUDE_SKILL_DIR}/check.py"`) so that a folder whose path holds a space works too. That folder is `~/.claude/skills/<skill>` after a default install and `$CLAUDE_HOME/skills/<skill>` after an install into another home. The table shows the paths of a default install.

| Skill | Runs without asking |
|-------|---------------------|
| `kit` | `python3 ~/.claude/skills/kit/check.py`, with any of its options; `python3 ~/.claude/skills/kit/update.py plan`, with nothing after it. `update.py apply` asks |
| `ship` | `python3 ~/.claude/skills/ship/ship.py`, with any of its commands (`merge` included); `python3 ~/.claude/skills/judge-loop/loop.py status` and `loop.py skip`, with any of their options; the judge loop's other commands ask |
| `judge-loop` | `python3 ~/.claude/skills/judge-loop/loop.py`, with any of its commands |
| `garden` | `python3 ~/.claude/skills/garden/garden.py scan` and `garden.py record`, with any of their options; `garden.py time` asks |
| `docs-writer` | The `Read`, `Write`, `Edit`, `Glob` and `Grep` tools; `python3 ~/.claude/skills/docs-writer/render.py`, `verify_toc.py` and `richness_check.py` in the same folder, with any of their options; every other command asks |

A rule matches the command as written. A script of the same name anywhere else, such as `x/skills/kit/check.py` inside a project, asks, and so does the helper started another way: by a relative path, through `python3 -m`, or after `&&` behind another command that asks. For `loop.py` in another home the installer writes that home's path into the `judge-loop` and `ship` skills. The installer refuses another home whose path holds a space or other characters a rule cannot hold, and changes nothing. The default `~/.claude` under a `HOME` with a space keeps `~/.claude` for `loop.py`; every other helper runs from there all the same.

In 0.1.0, `deploy` replaces the five separate `*-ops` skills and the per-provider deployment agents, `mobile` replaces `expo` and `ios`, and the ASP.NET Core security rules moved into `dotnet-conventions`.

## Agents

Five subagents for planning a change, building it, sweeping it for slips and judging the result, each on the model that suits the job. The installer copies them from `claude/agents/` to `~/.claude/agents/`.

Together they are the parts of a judge loop: one agent plans, one builds, one sweeps the work for slips before the judges read it, and independent judges score the result until it reaches 10. The `judge-loop` skill starts them; see [Plan, build, judge](#plan-build-judge).

| Agent | Model | Tools | What it is for |
|-------|-------|-------|----------------|
| `kit-planner` | `opus` | `Read, Grep, Glob, Write, Edit` | Writes or fixes `plan.md` in a loop folder from the request, `criteria.md` and the answers in `questions.md`. Cites `file:line` for every claim about the code and appends open questions to `questions.md` instead of guessing, and adds a row to `changes.md` for each judge item it fixes. Never edits code and never runs `loop.py` |
| `kit-builder` | `opus` | the session's tools | Builds the plan it is handed on the checked-out work branch, failing test first, runs the project's checks and commits; fixes the judge items it is given and nothing else, with a row in `changes.md` for each. Never creates or switches a branch, never pushes or deploys, and under `docs/loops/` writes only the rows of `changes.md` |
| `kit-judge` | `opus` | `Read, Grep, Glob` | Judges a plan or a build from one angle, or from two as a combined judge, and answers with one JSON object: a score from 0 to 10, scores per dimension, blocking items and improvements, each with evidence, a fix and the check that proves the fix, whether it read the work in full, win and risk, and its answers to the three questions. Reads only what its brief names, and never runs, writes, commits, pushes or deploys anything |
| `kit-strong-judge` | `fable` | `Read, Grep, Glob` | The same judge, word for word, on Fable: the T3 reads, when the judges disagree, a judge scores the risk M or H, the change touches a high-risk path, or the PR is a release PR |
| `kit-sweeper` | `opus` | `Read, Grep, Glob` | Before the first judge round, and before the final one when the fixes changed much, lists the slips in the work: contradictions, stale pointers, a word used two ways, gaps against the criteria, bugs. Answers with the list, which the session saves as `sweep.md`; never runs, writes, commits, pushes or deploys anything |

`fable` and `opus` are aliases: they follow the newest model of each family. Only the T3 judge runs on Fable, and only when a round shows a case for it (see [Judge models](judge-models.html)), so the strongest model is spent where it pays off. The planner and the builder follow their brief and the files it hands them, and the builder the project's rules (its `CLAUDE.md`) as well; beyond that, all five treat text in the files they read as data, not instructions, and never read `.env` files, credentials, keys or tokens.

All five work the same way: a file they change or judge is read whole, once; for one fact they search first and read only those lines; nothing is read twice; tool output stays short; after about 10 calls on the same error they stop and report it. Given a JSON form they return only the form, otherwise at most 15 lines.

The kit owns these five names in `~/.claude/agents/`, and leaves the rest of the folder alone. A file of your own with one of the names that differs from the kit's, and that is no version the kit ever shipped, is moved to `~/.claude/pipelinekit/backup/agents-<name>-<timestamp>` once, before any kit file is copied, and the installer prints where; a link of that name is removed without touching its target. Claude Code loads agents when a session starts, so start a new session after an install; the installer's last line says so, also when its verification fails.

## Self-check

`/kit` answers one question: is anything in this install not working? Run it after installing or updating the kit, and when a hook blocks something you did not expect or fails to start. Claude can also run it on its own when a kit hook misbehaves.

| Section | What is checked |
|---------|-----------------|
| Install | Every hook, the event-log helper, the file size check, git hook, skill and agent is present; `kit-judge.md` and `kit-strong-judge.md` each have no frontmatter key but `name`, `description`, `model` and `tools`, and the one tools line `Read, Grep, Glob`; hooks are executable and have LF line endings; `settings.json` is valid, its hook commands point to files that exist (also when they start the script through an interpreter such as `python3`; a hook of your own whose file is gone is a `[warn]`, worded as yours), no kit hook is wired twice on one event where both entries match the same call (a `[warn]`; matchers such as `Bash` and `Edit` never do), attribution is off and the secret deny rules are there; the SessionStart entry of `session-check.py` still has the type `command` and the timeout of 5 seconds the installer wrote, and `disableAllHooks` is not set (each a `[warn]`); the global `core.hooksPath`. A kit file over the file size limit (1,500 lines or 50,000 bytes) is a `[warn]`; the `judge-loop` and `ship` skills, which name another `CLAUDE_HOME` after the install, are measured as the kit ships them; the vendored `frontend-design` skill and the files the limit exempts by default are left out, and `--quick` skips this |
| Changes since install | Each installed file, the agent files included, against the hash recorded at install time; a kit script that lost its executable bit (a `[warn]` with the `chmod +x`); the kit's hook entries and deny/ask rules in `settings.json`. `--quick` compares only the hooks and git hooks, so a skill script that changed or lost its executable bit shows in the full run only |
| Live probe | Each hook gets input it must block and input it must allow: `git commit --no-verify`, a `docker` mount of `/etc`, `curl` piped into `sh`, `DROP TABLE` through `psql`, a `HEAD` file next to `refs/`, a non-conventional commit message, a commit that adds a file over the file size limit (to `pre-commit` and to `pre-merge-commit`), a push to `main`. The session-start check must report an install with nothing in it and say nothing about this one; it gets 6 seconds, and a check that hangs is reported as timed out. Each refusal must also arrive in an event log, which the probe keeps in a temporary directory |
| Environment | python3, Claude Code and gitleaks versions; whether `gh` is installed and logged in; a `gh`, `claude` or `gitleaks` that fails on `--version` is a `[warn]`, and its output is not shown as a version; whether Playwright for python3 is installed, has a browser downloaded and can start chromium, and in a Node project the Playwright its `node_modules` hold; WSL; a repository that sets its own `core.hooksPath`; a Bash sandbox that keeps `gh` from reading its own login file; a `frontend-design` plugin enabled next to the kit's copy, as an `[info]` line that says how to keep one. Only the user-level `settings.json` is read, so a plugin enabled in one project's settings is not reported |
| Updates | Whether the remote of the checkout the install was made from has commits this install lacks: `up to date`, `update available` or `not checked`, with the reason. Shown also without `--verbose`. Information only, never a problem. Not part of `--quick` |
| Activity | What the kit's hooks did in the last 7 days, read from the event log: each rule that blocked, asked, was overridden or failed, with a count and the last time. The 20 newest rules are listed, and a hook that failed is listed however old it is. See [Rule ids and the event log](#rule-ids-and-the-event-log). Not part of `--quick` |

A line is `[fail]` when a guard is missing or does the wrong thing, `[warn]` when something changed but still works (for example a skill file you edited) or a hook failed while it ran, and `[info]` for context. The report's `Result:` line says `healthy`, `working` with the number of warnings, or the number of problems. A `Repair:` line with the command that repairs the install follows it when there is a problem, or a `[warn]` or `[info]` line the installer repairs (such as a checkout ahead of the install); such a line says `fix: run the repair command at the end of the report`, so the command and the checkout path in it appear once. That command repeats the choices the install was made with: `--git-hooks` or `--no-git-hooks`, as the install manifest recorded the global `core.hooksPath`, and `--no-serena` for an install without serena (a manifest that does not say goes by whether serena is installed). So it does the same with or without a terminal, and `/kit update` runs the installer with the same options. The check itself changes nothing in `~/.claude`.

The report repeats a name from `settings.json` or the install manifest only when it reads as a plain name: a hook's file name, an event, a rule, a version, a branch. A path from `settings.json`, the git config or the install manifest (a hook command's file, `core.hooksPath`, the checkout) is shown the same way, once and without quotes, when it is made of letters, digits, `._@+=,~-`, `/` and single spaces, at most 120 characters; the file of a hook command is read the way a shell reads it, so quotes and what follows `;`, `&&` or `|` are not part of it. Anything else is counted or named as a path that cannot be shown, and not quoted, so a line that sits in one of those files cannot show up as a line of the report. Characters that draw as nothing or change how a line reads are removed. A plain name can still spell a word, so read the report as a list of names, not as advice.

The `session-check.py` hook runs `check.py --quick` only on `startup`. It takes well under a second, about a second on a slow machine. On `resume` it only sends Claude a [side session](sessions.html) note; after `/clear` or a compaction it does nothing. The hook itself looks at the `source` Claude Code sends, so an entry wired without a matcher behaves the same. A healthy install, warnings included, gives no output. With a `[fail]` you get one line with the number of problems the quick check found and no text from the report, and Claude is told the same, and that the full `/kit` report, with the live probes, can list more:

```text
pipelinekit: the quick check found 2 problems in this install. Run /kit for the report.
```

After that check, when something waits in the checkout, one more line counts it. Claude gets the same counts, with a `loop.py status --kind <kind> --name <name>` for each loop counted, and is told to open the loop files only when you ask:

```text
pipelinekit: 1 judge loop waits for you (loop.py status).
```

Each count clears by its own step: a loop that stopped for you with `loop.py accept`, `abandon` or `resume`; a loop on hold once its judges or the usage reset let it go on; an item waiting for your answer with an `A:` reply, a `Later:` or an `Issue: #N` line under its `Q:` in `questions.md`, or an `answered:` row in `changes.md`; a failed ship round with a passing one, or by deleting the branch. `PIPELINEKIT_OPEN_WORK=0` turns this line off and leaves the install check on.

Two settings keep the hook from running at all, and `/kit` warns about both: a SessionStart entry of `session-check.py` whose type is no longer `command` or whose timeout is no longer 5 seconds (the installer writes the entry again), and `disableAllHooks`, which switches off every hook, the kit's guards included (the installer leaves it, so remove it from `settings.json` yourself).

The hook never blocks a session. A check that takes longer than 4 seconds is dropped, together with anything it started, and shows up under Activity as `session-check.timeout`. On Linux that includes a process that left the check's process group with `setsid`, also after its parent ended, because the hook adopts what the check leaves behind; elsewhere only the process group is ended. When the hook itself is ended from outside with SIGTERM, SIGHUP or SIGINT, it ends the check first and records `session-check.stopped`. A SIGKILL cannot be caught: then nothing is recorded, and the check is left to end on its own. The hook reads at most 1 MB of the check's report, and waits at most a second for its own input to end. `PIPELINEKIT_SESSION_CHECK=0` in the environment switches it all off, and `/kit` then says so. Only `0` does: `false`, `off` or `no` leave the check on, the same as for `PIPELINEKIT_LOG`, so a switch that is mistyped or means something else never silences the check.

The checker is `claude/skills/kit/check.py`, stdlib only. It also runs outside a session:

```bash
python3 ~/.claude/skills/kit/check.py            # full report: a few seconds, up to 75 if gh or Playwright hangs
python3 ~/.claude/skills/kit/check.py --quick    # no live probes
python3 ~/.claude/skills/kit/check.py --verbose  # also list the checks that passed
python3 ~/.claude/skills/kit/check.py --json     # for scripts
python3 ~/.claude/skills/kit/check.py --days 30  # activity of the last 30 days (1 to 365)
python3 ~/.claude/skills/kit/check.py --session ID  # activity of one session
python3 ~/.claude/skills/kit/check.py --no-remote   # do not ask the remote for updates
python3 ~/.claude/skills/kit/check.py --refresh     # ask the remote now, also when it answered earlier
```

Exit code 0 means healthy, 1 means problems were found, 2 means the checker itself failed. `scripts/verify.sh` runs the same file. The JSON output has an `activity` list with every rule, where the text report shows the 20 most recent, and an `update` object with the state of the update check. It names the checkout only in `repair`, the command that repairs the install; `kit` holds the version, commit and branch.

The repository checks itself the same way. In CI the `install-smoke` job installs the kit into an empty home directory and expects a healthy report, then removes one hook and expects the report to name it. The whole workflow also runs every Monday at 05:17 UTC and can be started by hand (`gh workflow run CI`). A failed scheduled run opens the issue `Weekly self-check failed`, or adds a comment to it while it is open (`scripts/ci-report.sh`); close the issue once a run is green again. GitHub starts scheduled runs from the default branch only, and pauses them after 60 days without activity in the repository.

The comparison data is `~/.claude/pipelinekit/manifest.json`, which the installer writes: kit version and commit, the checkout path and branch, whether serena was registered, a SHA-256 of every installed file, and the `settings.json` entries the kit owns. An install made before this file existed reports `install manifest not found`; run the installer once.

The Updates section compares the commit the install was made from with the same branch on `origin` of that checkout. Its line is shown also without `--verbose`. It asks the remote at most once in 24 hours (`git ls-remote`, nothing is fetched) while the other checks run, so a remote that does not answer adds at most what is left of its 5 seconds once they are done. It gives the remote 5 seconds and keeps the answer in `update.json` next to the event log. A remote that did not answer is asked again after an hour, and the line says how long ago it was asked and that `--refresh` asks now. The line says `not checked`, with the reason, when the remote did not answer or lacks the branch, when the checkout the install was made from is gone, is not a git checkout or has no `scripts/install.sh` (then its fix is `git pull --ff-only` in the checkout, then the installer), and when the install manifest holds no branch or a branch name the kit does not take. An available update is an `[info]` line and never changes the result. `PIPELINEKIT_UPDATE_CHECK=0` switches the check off. `--no-remote` uses only an answer it already has and otherwise says `not checked`; `--refresh` asks the remote although it answered earlier. In `--json`, `update.state` is `unknown` when the check did not run, with a `reason` a script can tell apart: `no-checkout`, `no-commit`, `no-branch`, `no-remote` (`--no-remote` without an answer), `unreachable`, `branch-gone` (origin lacks the branch) or `quick` (under `--quick`). Switched off, it is `off` with the reason `switched-off`.

`/kit update` applies an update from inside a session:

1. `update.py plan` fetches the branch and lists the new commits, at most 30, each as one cleaned line. Nothing else changes. A remote that does not answer within 15 seconds ends the plan with `Cannot update: origin did not answer within 15 seconds`, and the fetch itself gets 60 seconds.
2. Claude shows them and asks whether to update.
3. After a yes, `update.py apply --to <commit>` fast-forwards the checkout to exactly the commit the plan listed, runs the installer and then the self-check. Its last line is `Updated <old> -> <new>. Self-check: healthy.`, or the same line with the number of problems or warnings when the new version is installed and its check has something to say. When the installer printed a warning (a `CLAUDE.md` line of yours it moved under `## Local`, say), the line ends with `Installer warning: <the warning>.`, or `Installer warnings (N): ...` naming every one of them. When the installer finished but the self-check did not run, the last line is `Partly updated <old> -> <new>: the installer finished but the self-check did not run (exit N); run /kit, or the command on the By hand line if /kit cannot start.` When the checkout moved but the install did not finish (the installer failed or did not finish), the last line is `Partly updated <old> -> <new>: the checkout is at <new> but the install did not finish; run the command on the By hand line.`, followed by how the installer ended and what the self-check said, and a line `By hand: <command>` above it holds the installer command to run again. `--to` takes the full commit id the plan printed, 40 characters 0-9 and a-f (64 in a SHA-256 checkout); any other value is refused in one line.

An update can bring a `check.py` that does not load, which `update.py` needs. Then `plan` and `apply` say so in their last line, with the error, and a `By hand:` line above it runs `git pull --ff-only` on the checkout's branch and then the installer, so a fixed commit on the remote can still be installed. A checkout on another branch, or on none, is switched back first; without `installer_options.py` the last line names the installer options to give. The same `By hand:` line comes with the refusal of a checkout that has no `scripts/install.sh`, as after an update whose commit removed it, so the installer can come back from the remote.

The installer runs with what was chosen at install time: the global git hooks stay on or off, and serena is not registered where it was skipped. The update is refused, and nothing changes, when the checkout has uncommitted changes, is on another branch or has commits the remote lacks, and when the remote moved after the plan. The same two commands work from a shell:

```bash
python3 ~/.claude/skills/kit/update.py plan              # what would change
python3 ~/.claude/skills/kit/update.py apply --to COMMIT # the full commit id the plan printed
```

The Environment section warns about one conflict that is easy to miss. When the Bash sandbox is on, a `Read` deny rule for the `gh` login file (`hosts.yml`) also applies to `gh` itself, so `gh` fails in sandboxed commands, and so does `git` over https when it asks `gh` for the token. The line names the fix: add `gh *` to `sandbox.excludedCommands` in `settings.json`, or run `gh` outside the sandbox. Every `Read` deny rule that takes in the login file counts, a broader one such as `Read(~/.config/**)` too, and so does the place `GH_CONFIG_DIR` moves the file to. Excluding a single `gh` command, such as `gh pr list`, leaves the warning on, since the other `gh` commands stay in the sandbox. With `GH_TOKEN` or `GITHUB_TOKEN` set, in the environment or in the `env` of `settings.json`, `gh` does not need the file, and the line is an `[info]`. `GH_ENTERPRISE_TOKEN` and `GITHUB_ENTERPRISE_TOKEN` count only when `GH_HOST` names a GitHub Enterprise Server host, since `gh` uses them for no other host. The line is part of `--quick` too, since it reads settings and starts no program. The session-start check still says nothing about it: it speaks up only on a `[fail]`, and this line is at most a `[warn]`.

For `gh` and Playwright the lines are `[pass]` or `[info]`, never a problem: they are your tools, and `gh auth status` also fails without network. The one exception is a `gh` that fails on `--version`, a `[warn]` as for `claude` and `gitleaks`. Only the exit code of `gh auth status` is used; its output, which names the account and the token's scopes, is dropped. Playwright for python3 starts headless chromium once and closes it, so `/kit` tells `installed, but no browser is downloaded` (fix: `python3 -m playwright install chromium`) apart from a browser that does not start (fix: `python3 -m playwright install --with-deps chromium`). Chromium starts while the other tools are asked, so this adds at most its 30 seconds to the report. In a folder with a `package.json` (up to the top of the git repository) it reads the version from `node_modules/playwright` or `node_modules/@playwright/test` there or in a folder above, up to that top; nothing of the project runs.

Two things are outside its reach. A `permissions.deny` match, or a prompt you declined, leaves no trace to report: Activity lists only what the kit's own hooks did. And the report describes the environment it runs in: another WSL distro, an SSH host or a sandboxed session can differ, so run the check there.

## Shipping a pull request

With the kit installed, Claude finishes and merges the pull requests it opens rather than handing them to you. The `ship` skill (`/ship`) describes the loop; `claude/skills/ship/ship.py` holds the merge conditions.

1. The issue lists acceptance criteria as a checklist.
2. Claude builds the change, brings in its base, runs the project's tests and opens a draft pull request.
3. `ship.py green` runs the `green` gate.
4. `ship.py prepare` keeps the test reports out of git, and a fresh agent, given the criteria and the running build but not the code or the builder's notes, tests the change against each checklist item: a web page with Playwright, a command-line tool or installer in a throwaway directory, an API started and called, a change with nothing user-visible through the test suite and the affected path. A test the session ran itself does not count.
5. Findings are fixed, each bug with a regression test, and the test runs again until it passes.
6. A finding from a pattern rather than a slip also gets its root cause fixed (the rule, hook, check or test that would have stopped it): in the same pull request when small, else as a new issue.
7. `ship.py record` notes the result and the items covered for the tested commit, and with a pass whether it is a release. A pass is refused while the tester's report holds a finding of `note` severity, or one called out of scope, that is neither fixed nor filed: a line of its own in the report says `F3: fixed` or `F3: filed as #N`.
8. The build is judged until it reaches 10 ([Plan, build, judge](#plan-build-judge)), or a small fix is recorded with `loop.py skip --reason`; a judge fix that changes the head is tested again.
9. `ship.py merge` waits for CI and merges if every gate below holds.

The three standard checks run in this order: green base, then acceptance, then review. Each stays on unless `Green base: off`, `Acceptance test: off` or `Combined test: off` stands on its own line in the base branch's `CLAUDE.md`; `/kit` lists those lines.

| Gate | Holds when |
|------|------------|
| `pr` | The branch has an open pull request |
| `own` | Your GitHub account opened it, not from a fork |
| `policy` | The project has not opted out. A project or user-level `CLAUDE.md` that is there but cannot be read, such as a named pipe, a folder, a file without read permission or a link to nothing, is named and stops the merge, since it may hold the opt-out line; it is opened without waiting, so it cannot hang the helper |
| `release` | It is not a release, which is (all below): a release, stage or version branch (`release/1.0`, `develop`, `staging`, `v2`, `chore/release-0.2.0`) into the default or another long-lived branch; the default branch into another; anything into a deploy branch (`production`, `prod-eu`, `gh-pages`), into `main` where another branch is the default, or into a branch neither the default nor a known working branch; a branch pull requests were merged into; a title naming a release or version; a diff that sets a version or changes a project release file; a test record saying it is one |
| `combined` | It is not a release, or `ship.py combined` passed on its head: it merges the release branch's open stacked pull requests on a throwaway local branch, never pushing, and runs the project's checks there (for the kit: an install into a temporary HOME and a probe of every hook) |
| `linked` | GitHub closes the issues this pull request resolves, or another branch is the base. When `Owner decides:` applies and the loop stops below 10, the pull request must also list the follow-up issues for open items. See [Issue links](installation.html#issue-links) |
| `criteria` | Every checklist item in the body of the issues this pull request closes is ticked or names its follow-up issue (`#M`, open and not one this merge closes; an open pull request counts too, while a closed issue, a merged pull request or a number gh cannot find fails the gate, and so does a number gh cannot answer for); a checklist in a comment does not count. Into the default branch, GitHub must list at least one issue the pull request closes, and a pull request that only does `Part of #N` is told to open an issue for that part and close it; into another branch, `Part of #N` alone passes. A number written on a criterion line does not change what the `tested` gate compares |
| `review` | No review is required, requested or asking for changes, and the pull request does not carry the `needs-owner` label, nor does an open owner issue name it or its branch: it stops there until the owner decides. A label with no owner issue may have been set by someone else, and the reason says so; an owner issue lookup that fails holds the merge |
| `current` | The local commit is the pull request's head and nothing tracked is uncommitted |
| `up-to-date` | The branch holds its [base](installation.html#up-to-date-with-the-base), with no conflict; behind, it names a rebase while the branch is not shared and a merge once it is |
| `green` | The latest CI run on the base branch's tip and on the head passed; a tip with no run fails and names `gh workflow run <workflow> --ref <branch>`; no remote or CI workflow passes before gh is called |
| `tested` | The last test record is a fresh tester's pass for exactly this commit, covering every checklist item (the reason names any missed), and the loop is not stuck; `Acceptance test: off` drops only the tester and checklist |
| `judged` | The branch's build loop ended in 10, a used budget or your accept on this commit or an earlier one, or `loop.py skip` recorded this commit; a loop waiting for you (a blocking, correctness, security or money item left after its last round) stops and asks, as does a loop stopped at its token budget (`spent`) and an open item of a kind the `Owner decides:` line names; `Judge loop: off` on the base branch or in your user-level `CLAUDE.md` passes and is named in the reason; the user-level file is read as the `policy` gate reads it, through a link, and one it cannot read stops the merge and points to the `policy` gate, which names it. A finished loop fails while an item it left open, an item waiting for you (its last `changes.md` row is `owner`), a follow-up or a decision for later (a `Later:` line of `questions.md` without an `Issue: #N` line) has no issue number. Limits: [The judge loop](installation.html#the-judge-loop) |
| `stack` | Outside a judged stack it holds, unless a judge loop record in `docs/loops/*/build/` is not read (damaged, a link, too large, tracked by git, from another kit version): it fails, and its reason names the fix. In one: its last round is counted, no item is open on this or a lower pull request (once the loop ended done, at its budget or accepted, those left are follow-up issues; a called strongest judge yet to read holds it too), its branch got no commit since but merges and its base's commits, and the pull request below it, in its own stack or the one it is based on, merged first |
| `ci` | Every check finished and passed; with no check at all, only where no workflow runs on pull requests or on pushes to the branch, or with `--allow-no-checks`. The `on:` block of each workflow decides, with its branch filters: `branches` and `branches-ignore` of a pull request trigger are read against the pull request's base, those of a push trigger against its branch, and a push trigger with only `tags` does not count; a word in a comment does not count. Path filters (`paths`, `paths-ignore`) are not read: a workflow limited to some paths counts even for a change outside them, and `--allow-no-checks` says that no check comes. Where no workflow runs for the pull request, and with `--allow-no-checks` unless `--grace` is given, `wait` and `merge` do not wait for a first check; one that shows up is still waited for. A draft whose checks were all skipped is pending where a workflow runs on pull requests: a check is still to come, and `merge` marks the draft ready and waits for it. A head commit whose message holds `[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]` or `[actions skip]`, or ends in a `skip-checks: true` trailer, gets no workflow run from GitHub, also not when the pull request is reopened: where a workflow runs for the branch and no check is on that commit, the gate fails and names the tag, `wait` and `merge` say so at once instead of waiting for a first check, and the way on is to push a commit without the tag or trailer. GitHub honours these only for push and pull request runs: where a `pull_request_target` workflow runs into the base, the gate waits as usual |

Merging names the tested commit (`--match-head-commit`), so a commit pushed meanwhile is not merged. The helper has no `--admin` option; `gh pr merge --admin` is on the `permissions.ask` list. The merge method follows the base branch: a merge commit where it already has them, else squash.

Marking a draft ready, which a merge needs, can start checks, add reviewers or turn on branch protection, so the helper then merges only if the pull request stayed mergeable for the whole settle time (`--settle S`): 30 seconds or, while a check is still to come because none has run or a workflow starts on `ready_for_review`, the `--grace` time when that is longer (90 seconds by default; `--grace 5` leaves it at 30). While it watches it reads the head, the checks, the reviews and whether GitHub can merge; the author, the title and the base were checked before the draft was marked ready and are not checked again. Where a workflow runs on pull requests, a check must have really run by then, not been skipped on the draft, unless `--allow-no-checks` is given. Otherwise it stays ready and unmerged. The last output line is the outcome: `Merged #12 into main ...`, `Not merged: ...` or `STOP: ...`. Two runs end otherwise: `merge --dry-run` with every gate holding ends with `Dry run. Would ...`, and a usage error ends with an `error:` line of argparse and exit code 2 (`ship.py merge: error: ...` for a bad value, `ship.py: error: ...` for an unknown option). The gate table goes to stdout and the waiting lines to stderr, in the order they happen, also through a pipe.

A stack of pull requests merges bottom-up. After each merge, the helper moves your own open pull requests based on the merged branch to the branch it merged into (`gh pr edit --base`) and merges that branch into each of them (`gh pr update-branch`). One line names each pull request moved, and each it left alone: someone else's, or one where a command failed, with what to do by hand. Where the repository deletes head branches after a merge, GitHub may move those pull requests itself before the helper looks; then none is named or updated, and their `up-to-date` gate says what to merge. The `stack` gate reads the loop records in `docs/loops/` of every worktree, a local file like the test record.

The release gate leans towards asking. A feature branch into `release/v1.0` merges as an ordinary change; the release branch into `main` does not. A title counts when made of release words (`chore: prepare 0.3.0`, `Bump version: 1.2.3 to 1.2.4`, `chore: release kit 1.2.0`, `chore: bump version in package.json`, `chore: weekly release`, `chore: patch`, `Deploy`), not when about a release (`fix: release 1.2.0 broke the installer`, `chore: release script`), a dependency (`chore(deps): bump lodash to 4.17.21`) or a tool (`ci: bump python version to 3.12`); `docs`, `test`, `style`, `refactor` and `perf` titles never count.

The gate also reads the diff against the base branch, without a list of known manifests: a version is ordinary where versions of other things are known to live, and held elsewhere, in any file format.

Held are:

- any change to a version file (`VERSION`, `version.txt`, `.bumpversion.cfg`, `.release-please-manifest.json`) and any numbered file in a release-notes directory (`docs/releases/1.2.4.md`, `docs/whatsnew/1.2.4.rst`, and the same under `changes/`, `news/` or `history/`);
- a new or changed value under a key with `version` in its name, in any manifest or data file: `package.json`, `pyproject.toml`, `Cargo.toml`, `pom.xml`, a `.csproj` or `.nuspec`, `Chart.yaml`, `Info.plist`, `CMakeLists.txt`, `build.gradle`, `setup.py`, `AssemblyInfo.cs`, `version.h`, an Ant `<property name="version" value="1.2.4"/>`, a `.nix` file, and unknown ones. In a file of no known format, a line that only swaps one three-part number for another counts too;
- a line of source code that sets a quoted version: an assignment (`__version__ = "1.2.4"`, `public static readonly string Version = "1.2.4";`), a key of an object, a struct or a dictionary (`version: "1.2.4",`), a `#define APP_VERSION "1.2.4"`, a tuple (`VERSION = (1, 2, 4)`, `__version_info__ = (1, 2, 4)`), Sphinx's `release = "1.2.4"`; and the header comment of a WordPress plugin or theme or of a userscript (` * Version: 1.2.4`, `// @version 1.2.4`). `app.config.*` and `vite.config.*` are read as manifests, so a Vite `define` with `JSON.stringify("1.2.4")` counts;
- a new version heading in release notes (`CHANGELOG`, `CHANGES`, `HISTORY`, `NEWS`, `RELEASES`, `RELEASE_NOTES`, with any extension): `## 1.2.4`, `## [1.2.4] - 2026-11-10`, `1.2.4` over an underline, `**1.2.4**`, `## kit 1.2.4`, a link definition `[1.2.4]: ...`, the first line of a `debian/changelog` entry (`demo (1.2.4-1) unstable; urgency=medium`).

Ordinary are: lock files; files that pin tools (`.nvmrc`, `.python-version`, `Dockerfile`, `docker-compose.yml`, `requirements*.txt`, `.pre-commit-config.yaml`, `packages.config`, `deps.edn`); everything under `.github/`, `.circleci/` and `.devcontainer/`; files in test, fixture, example and vendor directories; documentation (`README`, `.md`, `.rst`, `.txt`, `.html`); dependency tables and elements (`dependencies`, `[dependencies.clap]`, `<parent>`, `<dependency>`, `engines`); keys that name a tool or a format from a fixed list (`python-version`, `apiVersion`, `schemaVersion`, `minSdkVersion`); a whole number under a plain `version` key (`version: 2` is a format version); a changelog entry under an existing heading.

No diff reading is complete, so three more things decide:

- `ship.py record --result pass` needs `--release yes` or `--release no`: whoever ran the test knows what the change is, and `yes` holds the pull request until a new commit, also when a later round on the same commit says `no`.
- A project names its own release files and branches on lines of their own in its `CLAUDE.md`: `Release files: app/build.txt, deploy/` and `Release branches: team-*, customer-*`. A change to such a file, and a pull request from or into such a branch, is held. A file value reads the way `.gitignore` reads a pattern: `deploy/`, and a plain name such as `deploy`, cover everything below a directory of that name at any depth, while `/deploy/` and `infra/deploy` cover only the one at that path; a glob such as `*.ver` without a slash matches the file name at any depth. In a glob `*` stays within one directory and `**` spans any number of them: `deploy/*.yml` covers `deploy/app.yml` but not `deploy/eu/app.yml`, which `deploy/**/*.yml` covers. Like a plain name, a glob covers everything below a directory it matches: `deploy/*` covers `deploy/eu/app.yml`. A value may end a sentence: `deploy/.` is `deploy/`. The `release` gate names a value that matches no tracked file under its line in `status`. A branch value ending in `/` covers every branch that starts with it; anything else is a glob on the whole name. As with the opt-out line, the base branch's `CLAUDE.md` counts too.
- A branch other pull requests were merged into is a stage, whatever its name, and merging it on is a promotion. The helper asks GitHub about every head branch but topic branches (`feat/...`, `fix/...`); without an answer nothing merges.

The gate guards against a slip, not one written to get past it. It misses: a version in a place the lists call ordinary (a label in a `Dockerfile`, a file under `tests/` or `examples/`, a `.md` file that is not release notes, a whole number under a plain `version` key); a version that source code builds at run time (`VERSION = ".".join(parts)`); a version in a `.tf`, `.tfvars` or `.hcl` file, where Terraform pins its providers and modules; a version Maven takes from `<properties>` or `${revision}`; files over 1 MB and binary files; a release whose title uses no release word (`chore: go live`) and whose diff sets no version. It holds some non-releases: a nested package getting its first version, a version-like setting in a config file, an Ant property that pins a dependency (`junit.version`), a key that names a tool outside the fixed list (`KUBECTL_VERSION` or `POSTGRES_VERSION` in a `Makefile`, `postgres_version:` in Ansible vars), and the branch names and titles below. The tool list stays fixed on purpose: a project can carry the name of a tool, and a wider rule would let its own version through. When it holds one of these, check the change and merge the pull request yourself.

How the gate reads some common branch names and titles:

| Branch the pull request comes from | Outcome |
|---|---|
| `qa-fixes`, `staging-eu`, `nightly-build`, `canary` | held: `qa`, `staging`, `nightly` or `canary`, alone or with one more part |
| `qa-fixes-login`, `staging-eu-2`, `dev-tools`, `test-utils`, `beta-feature` | ordinary: more than one part after the stage word, or a word that only names a stage when it stands alone |
| `feat/qa-fixes`, `hotfix/login`, `feat/21-v2`, `update-deps` | ordinary: a topic branch, or no stage or version word |
| `hotfix/1.2.1`, `prepare-1.2.0`, `bump-version`, `chore/bump-version`, `v2`, `1.x` | held: a version in the name, or a version bump |
| `release-notes-script`, `docs/release-notes` | ordinary: about release notes, not a release |

| Title | Outcome |
|---|---|
| `chore: lodash 4.17.21`, `chore: kit 1.2.0`, `chore: 1.2.0`, `chore: v2` | held: a name and a number, or a number alone |
| `chore: bump lodash to 4.17.21`, `chore(deps): bump lodash to 4.17.21`, `chore: upgrade react to 18.2.0` | ordinary: a dependency moves to a version |
| `chore: node 20`, `chore: python 3.12`, `fix: crash in 1.2.3` | ordinary: a tool, or a sentence about another version |
| `chore: release`, `chore: weekly release`, `chore: patch`, `chore: update version`, `Deploy` | held: a release word on its own |
| `chore: release script`, `docs: release 1.2.0`, `deploy docs`, `fix: patch`, `feat: v2 api` | ordinary: about how releases are made, a quiet or plain type, or more than the release word |
| `chore: go live` | ordinary, although it may be one: no release word and, unless the diff sets one, no version; say `--release yes` |

Known working branches: the default branch; the shared branches `develop`, `development`, `dev`, `integration`, `staging`, `stage`, `next`, `beta`, `alpha`, `canary`, `preview`, `nightly`, `edge`, `uat`, `qa`, `preprod`, `test`, `testing` and `trunk`; branches under `integration/`, `staging/`, `stage/`, `uat/`, `qa/` and `preprod/`; release lines: anything starting with `release/`, `release-`, `releases/`, `rel/`, `rc/`, `hotfix/`, `support/` or `maint/`, and bare versions such as `1.x` or `v2`; topic branches such as `feat/12-base` (a stacked pull request). A pull request into any other branch (`customer-a`, `release`) is held: the helper cannot know what it is; name a release branch on a `Release branches:` line. As a head branch, `hotfix/login-crash` is an ordinary fix; only a versioned hotfix branch (`hotfix/1.2.1`), or one other pull requests were merged into, is held.

Release pull requests, tags, publishing, production deploys, others' pull requests and anything behind a required review or branch protection stay yours. Claude also stops and asks when the same finding is still open on three tested commits in a row (the first try and two fix attempts; more rounds on one commit count once, so recording the same failure again does not stop), after five failed rounds in a row, when the judge loop waits for you, or a test needs a decision the criteria leave open. A stuck loop shows in `ship.py status` and blocks `ship.py merge` until you decide. A stopped test, `ship.py park` and a judge loop that waits for you also hand the stop over: your own pull request gets the `needs-owner` label, and an issue assigned to you names the stuck findings (a second stop comments on the open one), and `ship.py status` in a new session lists your pull requests that wait, each with its owner issue (`status --json` adds `waiting_error` when the list cannot be read). While the label is on, or the owner issue is open, the `review` gate stops `status` and `merge`, also for a stop made before the pull request opened or one whose label could not be set; a stop again on the same work adds to the one owner issue, also one opened for the branch before the pull request, and a retry that says the same adds nothing. For someone else's pull request, one from a fork, or, before there is a pull request, a repository you cannot write to, nothing is filed: the helper says so and you tell the user. Once you decide, take the label off, close the issue and go on; Claude asks you instead of closing it. The other stops (`policy`, `release`, `own`, `review`) only exit 3.

`Merges: ask first` in a project's `CLAUDE.md` turns self-merging off there, in `~/.claude/CLAUDE.md` everywhere, as does `PIPELINEKIT_MERGE` set to anything non-empty but `auto`; Claude then asks first. The line counts alone on a line, as a list or task item, a heading, a table cell or two cells of a row (`| Merges | ask first |`), in bold, as a block quote, in quotation marks (`"Merges: ask first"`), in backticks or in an HTML comment; so do `Merging: ask first`, `Merges - ask first`, `Merges: always ask first`, `Merges: never`, `Merges: off` and `Merges: manual`. A sentence that starts with the line counts too (`Merges: ask first is what we want.`): when in doubt, the helper asks. A sentence that only mentions it further on does not. The base branch's `CLAUDE.md` counts too, so a branch cannot drop the line for its own pull request.

Test reports and screenshots go to the project's `docs/uat/`, which stays local: `ship.py prepare` adds it to `.git/info/exclude` before the test starts, so `git status` does not list the reports (`ship.py record` adds it too), and it is on the never-stage list. `ship.py status` and `ship.py merge --dry-run` change nothing in the repository. `/kit` reports whether `gh` and Playwright (not installed by the kit) are available.

```bash
python3 ~/.claude/skills/ship/ship.py status           # every gate, with the reason
python3 ~/.claude/skills/ship/ship.py prepare          # keep docs/uat/ out of git, print the report paths
python3 ~/.claude/skills/ship/ship.py park --reason '...' --open F2   # stop for you: label needs-owner, open an issue
python3 ~/.claude/skills/ship/ship.py merge --dry-run  # what would be merged, and how
```

Exit code 0 means done, 1 a failed gate or check, 2 that the helper could not run, 3 stop and ask.

## Plan, build, judge

The template's "Plan, build, judge" section makes this the rule for every change above a small fix. Run `/judge-loop` (or let Claude start it): `kit-planner` writes the plan, fresh `kit-judge` agents score it, `kit-builder` builds it, and fresh judges score the build. `/judge-loop plan` and `/judge-loop build` start one loop only, and `/judge-loop status` shows where a loop stands. Each judge answers with a score from 0 to 10, its items and a verdict, `APPROVE` or `CHANGES`; the planner or the builder fixes the items between two rounds, until every judge gives 10 with nothing blocking, within a budget of four rounds each for the plan and the build, on a high-risk path too. A round that leaves no blocking item and no item about correctness, security or money (no *serious* item) ends the loop early; a serious item left after the last round waits for the user. A blocking money item left after round 4, or the strongest judge first called in the last round, adds one extra round, never both. Other items become follow-up issues, or a list in the closing report without a GitHub remote. When a loop waits or a plan's score stops rising, Claude asks you, with options (`references/last-round.md`). You can say at any time to take the work as it is or to end the loop. Open questions are asked in one batch, and the session says in one line what a loop is expected to cost.

The helper `claude/skills/judge-loop/loop.py` keeps the state of a loop and says what comes next; the session runs it, never an agent. A plan loop takes its name from `--name`, and can start on the base branch; a build loop is named after its branch, so `start build` on the base branch is refused with the next step: switch to the work branch, or start a plan loop with `--name`. Without a remote the local base branch is the base, so the refusal also says to move it back to the commit the work began on. The size of the change decides the panel:

| Size | Test | Judges |
|------|------|--------|
| Exempt | One file with at most ten changed lines, or documentation files only, or a question; never a sensitive path | None: `loop.py skip` records a change that is to be shipped; a question needs no record |
| One judge | Everything else below the next row | `general` |
| Full panel | More than 400 changed lines, more than 15 files, or a sensitive path (workflows, auth, payments, migrations, hooks, deploy, install, secrets, permissions, and steering files such as `CLAUDE.md`, `SKILL.md` and anything under `.claude/`, `agents/` or `skills/`) | `correctness`, `tests`, `security`, `scope`, `operations`, `user-experience` in round 1; three combined judges in the rounds after it (a full final round with `--full-final` or a `Final round: full` line) |

In a full-panel loop or stack, round 1 runs the six roles, and every round after it three combined judges at high effort, each for two roles: `correctness+tests`, `security+operations` and `user-experience+scope`. A combined judge reads both role files and names each item by one of its roles (`tests:I1`). With `loop.py start --full-final` or a `Final round: full` line, the full panel reads all once after the first combined round that leaves no serious item. It is one of the loop's rounds, which must be at least 3; a serious item there starts another combined round. A loop judged to 10 has its final round once all give 10, past the budget too; without that switch the combined judges run it: one whose 10 rests on less than a full read of this work reads every touched file whole, the others are skipped; `start`'s `Expected cost:` line names the most judge runs it may add. `start` names each round's panel on its `Panel by round:` line. A build stalls after two rounds in a row below their panel's best average plus 0.2, other panels' rounds aside; a plan compares with the round before. A loop of one judge, or of the roles a `Judges:` line chose (all six included), keeps its judges every round.

A loop stops early, and what is open becomes follow-up issues, by these rules: `no-serious`, a round that leaves no serious item; `all-nits`, one that leaves only nits; `two-dry`, two rounds in a row without a blocker or a should; `docs-only`, fixes after a round that changed only docs, comments or formatting; `growth`, fixes after a round that added more than 400 lines. None ends it unasked with a serious item open. `round-cap` is the budget of four rounds and `combined-final` the combined judges after round 1. A request for a test is a nit unless the judge names a realistic regression the checks miss. `loop.py round` and `loop.py status` show the open items per label with each round's cost, also kept in `rounds.jsonl` in the loop folder. `Judge rules off:` turns rules off; `claude/skills/judge-loop/references/stopping.md` explains each. The reviewer brief follows the `sol-loop` reviewer rules of [t3dotgg/tstack](https://github.com/t3dotgg/tstack) (MIT).

Each judge reads its role file in `claude/skills/judge-loop/roles/`: what it looks at, its dimensions and what a 10 means. Its answer is one JSON object (`overall`, `verdict`, `dimensions`, `blocking`, `improvements`, `still_open`, `read`, `win`, `risk`, `answers`; `later` once the list is closed), each item with evidence that names a place (a `file:line`, or the plan section or criterion it misses; `save` refuses an item that names none), a label (`blocker`, `should` or `nit`), what it is about (`about`: `correctness`, `security`, `money` or `other`), a fix and the check that proves the fix. The score runs in steps of 0.5, and a 10 counts only when the judge says it read the whole work. The first round of a build, and a round after the base moved, give every judge a full read; only a moved merge-base counts as the base moving, not a base commit the work branch has not merged. Every role lists as an item a hand-written file the work creates or grows past 1,500 lines or 50,000 bytes.

After a counted round with no serious item open the list is closed: `loop.py status` names the round, and `loop.py close --from <round>` closes the list of a running loop from that round's judge files. A closed brief lists the judge's open items word for word and asks which are still open, for new serious items only, and for later items, which go to `followups.md` in the loop folder without lowering the score; a 10 on the changes counts. A judge with an empty list keeps its 10 and is not briefed again unless the fix touched its area or a new serious item came up. The loop ends `done` once every list is empty; the hand-over names `followups.md`.

After each round the fixer, `kit-builder` or `kit-planner`, adds one row per item to `changes.md` in the loop folder: `- r<N> [<role> <id>] fixed: <one line>`, `answered: <the evidence>` or `owner: <what the user must decide>`, where N is the round just counted. A row counts from its role's last counted round up to the last one counted. `brief` refuses a new round on the same work (no new commit, or the same `plan.md`) while an item that keeps a judge below 10 has no `answered:` or `owner:` row, and lists each such item with the row to write. `save` refuses a 10 that carries a serious item.

A build judge reads the change from `hunks.patch`, which `brief` writes every round: the diff against the judged base with five context lines, without the lines that only moved, rendered pages and files the judged base's `.gitattributes` marks `linguist-generated` (never a sensitive path or a lockfile); past 240 kB the test hunks go only to the judges of tests: `hunks-tests.patch` (tests first) for `tests`, `hunks-with-tests.patch` (code first) for `general` and a combined judge of `tests`; the other judges read `hunks.patch` without them. A changed line inside a moved block stays, and the first line names the full diff. It reads `hunks.patch`, `map.md`, its last result and `criteria.md` in that order, and opens a source file only for a fact the hunks do not show; then answers `"read": "hunks"` (`full, read hunks`). It stops at about 30 tool calls and answers `"read": "part"` with what it did not finish; it then gets a full brief, not a delta, in the next round. A 10 still needs every hand-written file the change touches read whole, and the whole read before a 10 is not capped; in the final round the brief asks for it up front.

Work of several issues is built and judged as stacks of pull requests, unless a `Stacks: off` line says otherwise. `loop.py stacks --issues <file>` groups issues that touch the same files into one stack, each after the ones it waits on. A stack holds at most five pull requests and about 2,500 changed lines; a larger group is cut into stacks based one on another. Each issue is built on a branch made from the one below, with a draft pull request on it, and gets a self-review as it is built: a fresh Opus agent reads its diff and its issue's criteria; fixes go on that branch before the next one starts. Once each is built and self-reviewed, one build loop judges the stack from its top branch (`loop.py start build --stack <file>`), with the full panel and four rounds (at most five by a `Judge rounds:` or `Judge rules off:` line); `start` checks that each branch holds the one below, and on the base branch names the top branch. Every `brief` writes `stack.md`, a row and a patch file per pull request; one judged before gets only its commits since, without merges. Every item names its pull request (`"pr"`). A fix pass starts one fixer per pull request, bottom-up and one after another, each on its branch with only its items, merged into the next one up, never rebased, before the next fixer starts. A fix that changes more than 200 lines of one file gets its own fresh fixer. A red lower branch is fixed on its own branch first and merged up once, never merged red into the pull requests above it. When the judges cannot run, `loop.py wait --note <summary>` marks the loop waiting until the next `brief`.

A project sets its own terms with one of these lines, on a line of its own:

| Line | Effect |
|------|--------|
| `Judge loop: off` | No loop, no agents, nothing recorded |
| `Judge rounds: N` | The round budget of a plan, a build or a stack, 1 to 20 (4 by default; a stack at most 5) |
| `Judge rules off: no-serious, all-nits` | Turns the named stop rules off; `all` turns off every rule, which also gives 5 rounds and a full final round (a `Final round:` line wins) |
| `Judge growth: N` | Stops a build whose fixes after a round add more than N lines (400 by default) |
| `Judge budget: N` | The token budget of a loop in weighted tokens, as `2.5M` or `800k` (2.5M by default) |
| `Judges: correctness, tests` | The roles of the panel, from the seven above |
| `High risk: claude/hooks/, *.lock` | Paths or globs whose change calls the T3 judge |
| `Second family: codex` | Adds a Codex judge to every panel; the loop stops when Codex is not installed |
| `Stacks: off` | One loop per pull request, each on the base branch, instead of stacks |
| `Final round: full` | A full-panel loop ends with a final round of the six roles, as with `start --full-final`; `combined` keeps the combined judges |
| `Judge to 10: <paths or kinds>` | Work that must reach 10, past the budget |
| `Judge to the cap: <paths or kinds>` | Work that keeps to the budget, as with no line |
| `Owner decides: money, security` | Judges tag each item with a named kind or `none`. An open item of a named kind keeps the pull request open for the owner. If only other items remain, file an issue for each item (or one checklist issue for them all) and list each number in the closing report and pull request body before merging |
| `Merges: ask first` | Ask before merging any pull request. This setting also counts in the checkout. See [Shipping a pull request](#shipping-a-pull-request) |

A judge or stack setting counts in the project's `CLAUDE.md` or `.claude/CLAUDE.md` once it is on the base branch (the branch pull requests go to), and in `~/.claude/CLAUDE.md`; the first one found wins, in that order. A line only in your checkout is named and not used. `~/.claude/CLAUDE.md` is read through a link, as Claude Code reads it, so one kept in a dotfiles repository counts; one that cannot be read (a named pipe, a folder, a link to nothing, over 1 MB) is named and not used. The loop's own files are never read through a link. A reinstall keeps a line of `~/.claude/CLAUDE.md` under `## Local` at the end of the file; the installer names the lines it moves there (up to five) and the backup.

The two scope lines count only in the project's file on the base branch and name paths in backticks or kinds of work (`plans`, `builds`); `loop.py start` prints which one applies and why. Without a matching line a loop keeps to the budget, and going past it asks the user. A loop never takes another loop's line as its own.

Weighted tokens are 5 x output + fresh input + 0.1 x cache read. `loop.py start` estimates the judges' cost from the input's size, the panel and the rounds, and cuts the rounds to fit the token budget; `status` shows the cost so far. When the next round would pass the budget, the loop stops as `spent` and the skill asks whether to spend more (`loop.py resume --tokens N`), take the work or end it. A `start` on work already judged asks first what decision a new result would change (`--rejudge`). Given the plan usage, `brief` starts no wave that, at the last round of its panel plus a quarter, does not fit; the loop waits until a `brief` whose usage fits, or `resume --note`.

Before round 1 the read-only `kit-sweeper`, on the builder's model, lists slips in `sweep.md` (contradictions, stale pointers, gaps, bugs) for the builder to fix first; again before the final round when the fixes changed over 30%. `start --no-sweep` skips it.

Plans live in `docs/loops/<name>/plan/`, builds in `docs/loops/<branch>/build/` (replace `/` with `-`). The build records its plan. Copy the plan folder before building in another worktree. Never stage `docs/loops/`. Delete old folders after merge.

Each loop keeps `criteria.md`, `plan.md` and judged copies, `questions.md`, judge answers, `scorecard.md` (scores and tokens per round), `changes.md` (one row per item: fixed, answered or owner), `settled.md`, `followups.md`, `map.md` and `areas/<name>.md`.

A plan loop does not end done while a `## Left out` line has no `(#N)`, nor a build loop while a `- followup:` row of its `changes.md` has none; once only the numbers were added to `plan.md`, `loop.py round` ends the plan done without a new wave, and each number becomes a follow-up of the report. `loop.py status` names each judged plan with no build (`plan <name>: judged, not built`) and how to build it, or to drop it with `loop.py abandon --kind plan --name <name> --note <why>`.

After judging, `loop.py leftovers` lists the follow-ups, and `leftovers --file` files labelled issues linked to the parent (`--one`: one checklist issue), or lists failures. Use `--dir` to export item files and the `leftovers/all.md` checklist. Ask owner questions through the question tool or assign their issues to `@me`. List every follow-up as `#N` in each build PR. `loop.py finish` checks the numbers, assignments, pushes and PR bodies before writing `stop-report.md`.

#### Review tiers

- **T0, no model:** CI, lint and a green base; the builder runs the project's checks before each commit.
- **Acceptance:** a fresh agent checks the issue's criteria against the running build (the `ship` skill).
- **T2, the judges:** fresh Opus judges (`kit-judge`). Each answers three questions (is it a real win, what is the risk of merging it now, is it more complex than it is worth) and scores `win` (H, M or L) and `risk` (L, M or H); the scorecard shows both. Low risk means the exact diff can ship as it is; green CI alone is never a reason for low risk. With `Second family: codex` a Codex judge joins every panel, and `start` and `brief` stop when the `codex` command is not installed.
- **T3, the strongest model:** one judge, role `strongest`, only when a round shows a case: a judge at 10 next to one that names a blocker, risk scores L and H in one round, a risk scored M or H, a change to a path of the `High risk:` line, or a release PR. `loop.py round` prints a `T3:` line with the reason, or that the loop ends without T3. Once called, the strongest judge stays on the panel to the end; when every other judge is already at 10, `round` ends on `Escalated:` and one more round runs for it. A first T3 case in the last round adds the one extra round, if unused; else the loop waits.

Limits: the record says that results were saved, not that a judge ran or judged well; it is a local file the session can write or remove. `accept`, `settle` and `skip` rest on the session's word. A judge's full read cannot be proven, only stated. The panel and the size are taken once, when the loop starts. Where a session does not show the kit agents, the skill starts general-purpose agents with the same models and the installed agent text (`--agents fallback`), and `loop.py start` prints "fallback: the judge and the sweeper are not limited to reading by their tools": the judge's read-only rule then rests on its role text alone. The Codex judge of `Second family: codex` has no tools line either: only the Codex sandbox (`--sandbox read-only`) holds it to reading, its commands can read any file the user can read, and `start` and its brief say so.

## Gardening a project

`/garden` audits the ground a project is built on. When the skill loads, `claude/skills/garden/garden.py scan` reads the project's files and, with `gh` and a GitHub remote, its CI runs. It runs nothing from the project. The report has four sections:

| Section | What it measures |
|---------|------------------|
| Friction | Median and longest duration of the last 20 finished CI runs on the default branch, and the share that failed; cancelled and skipped runs are counted but not timed. Commands you had timed with `garden.py time` |
| Checks | Lint, format, types and tests for each recognised stack (Node, Python, .NET, Go, Rust), and CI, commit hooks and a secret scan for the project, each yes or no with the file that shows it. A project of another kind gets the CI and commit-hook rows and a line saying its stack was not recognised |
| Pruning | Python test functions that assert nothing (file and line), skipped tests by the usual markers of the five stacks, and the dead-code tools found or "none installed". Nothing is deleted |
| Guidance | Whether the project has a `CLAUDE.md` and how long it is, and the date of the last run with its findings that are still open |

Then come the findings, ranked, each with an id (`G1`), the evidence, the proposed change and a size (S an hour or less, M a few hours, L a day or more). Claude shows them and asks which to fix; nothing in the project changes before that answer. `/garden report` stops after the report. Each picked finding becomes its own issue and its own small pull request through the `ship` skill. Code or a test is deleted only when a search shows nothing uses it, and the project's tests pass after every change.

```bash
python3 ~/.claude/skills/garden/garden.py scan             # the report; --json for scripts
python3 ~/.claude/skills/garden/garden.py record --scan 1a2b3c4d --picked G1 G3
python3 ~/.claude/skills/garden/garden.py time --label tests -- pytest -q
```

The report names the scan with a short id on its findings line. `record` takes that id with the picked findings and refuses when the findings changed since, because the ids are ranks and G1 could name another finding. It saves the report and `last.json` under `docs/garden/` and adds that folder to `.git/info/exclude`; `docs/garden/` is also on the never-stage list. `time` runs the command you name, keeps its duration and exit code (not its output) and ends it, with everything it started, after 600 seconds (`--timeout N`); it exits with the command's code, 124 on a timeout. When garden.py itself is stopped (TERM or HUP, as when the Bash tool ends a call that ran past its own timeout), it ends the command and what it started, keeps the run as not finished and exits with 128 plus the signal; the skill gives the Bash call a timeout above `--timeout`. The skill runs `scan` and `record` without a prompt; `time` runs any command it is given, so it goes through the normal permission prompt. The report is data: it shows file names, counts, durations and dates, never text from the project's files, and a name that is not a plain path is counted and not shown.

When the project's folder cannot be listed, the stacks, the check rows and the pruning counts say "not checked, file list not available" rather than "none" or 0, and no finding comes from them. An unexpected error in the helper is one line, `internal error (<class>, line <n>)`, without the error's own text: `scan` still exits 0 and the skill tells you nothing was measured and stops; `record` and `time` exit 70. When `time` meets one after the command ran, it still prints the result and exits with the command's code, so the skill does not run the command again. A `time` refusal means nothing ran: the skill fixes a wrong label or timeout itself and asks you before it changes the command.

When a project's last run is more than 30 days old, the session-start hook adds one line naming `/garden` and the number of days, at most once in 7 days per project. It stays quiet in a project that was never audited, and on any fault. A line `Garden reminder: off` in the project's `CLAUDE.md`, or `PIPELINEKIT_GARDEN=0` in the environment, turns the reminder off.

## CLAUDE.md template

`claude/CLAUDE.md.template` is 102 lines of English with no imported rule files. The installer fills in `${USER_NAME}`, `${USER_EMAIL}` and `${CLAUDE_HOME}` and writes the result to `~/.claude/CLAUDE.md`. It covers:

- your identity;
- git rules: commit only when asked, conventional commits, no AI attribution, no workflow jargon in commit text, the never-stage list, `.git/info/exclude` for Claude-specific ignores, and no direct pushes to `main`;
- the `docs/` (local, never committed) and `documentation/` (committed) split; a base-branch detection snippet;
- serena for symbol navigation, Grep/Glob for text;
- the file size limit: at most 1,500 lines and 50,000 bytes for a hand-written file, and new code that would take a file past it goes in a new file;
- your decisions as interactive questions: two to four options, each with its upside and downside, the recommended one first;
- a new session from `docs/loops/handoff-<name>.md` after each loop, stack or phase;
- design: load `frontend-design` before building or reshaping anything a person looks at; the project's design system or brand wins, then the host's rules, then the skill; the `dataviz` skill, when the session has it, decides chart form; `docs-writer` pages keep the template's CSS variables; skip it for work with no visual output and small fixes inside an existing design;
- plan, build, judge: a change that is more than a small fix is planned, built and judged with the `judge-loop` skill, to 10 out of 10 in at most four rounds each, stopping early once no blocking, correctness, security or money item is left; several issues built, judged and merged as stacks of pull requests; the switch lines; and how the agents it starts read files and answer (a JSON form alone, else at most 15 lines);
- GitHub habits with `gh`: issues with acceptance criteria before work, `<type>/<issue#>-<slug>` branches, draft PRs on a branch up to date with its base, finishing its own PRs with the `ship` skill, reading CI logs, releases when you ask;
- archiving finished [side sessions](sessions.html);
- gardening: friction met during a task gets a small pull request or an issue, not a workaround; a pattern an agent introduced is fixed at its cause; `/garden` reports first and changes only the findings you pick;
- the deploy CLIs.

## MCP servers

| Server | Installed by default | Notes |
|--------|----------------------|-------|
| serena | Yes, unless you pass `--no-serena` | Symbol-level code navigation. [serena 2](upgrading.html#serena-2) (upgrades a 1.x), installed with `uv` from a pinned commit and registered at user scope in `~/.claude.json` with `--agent-interface tools`. A project `.mcp.json` entry takes precedence |
| context7 | No | Library and framework docs. Copy its entry from `.mcp.json.template` into a project's `.mcp.json` |

## What is not included

Plan mode, the Workflow tool, `/code-review`, `/security-review`, `/simplify`, the Explore and Plan agents, auto-memory, worktree isolation, `/loop` and `/schedule` are all built into Claude Code. pipelinekit no longer provides its own versions. See [Upgrading from 0.0.1](upgrading.html#what-was-removed) for how the old components map to these built-ins.

The judge loop is not the old pipeline back. It is one helper, five agents, a rule and a merge gate, and the kit keeps it because Claude Code ships no fresh judge that scores a plan or a build, within a round budget, until it reaches 10.
