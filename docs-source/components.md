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
             {"label": "session-check.py", "tip": "SessionStart: quick self-check, silent when healthy"}]},
  {"name": "Git hooks", "color": "#3b82f6", "count": "global core.hooksPath",
   "chips": [{"label": "commit-msg", "tip": "Conventional commits, no attribution or emoji"},
             {"label": "pre-commit", "tip": "gitleaks on staged changes, file size limit"},
             {"label": "pre-merge-commit", "tip": "Never-stage list, secret scan and file size limit on merges made without conflicts"},
             {"label": "pre-push", "tip": "No pushes to main or master"}]},
  {"name": "Skills", "color": "#10b981", "count": "9 skills",
   "chips": [{"label": "dotnet-conventions"}, {"label": "deploy"}, {"label": "exchange-api-keys"},
             {"label": "docs-writer"},
             {"label": "frontend-design", "tip": "Visual design guidance, from anthropics/skills (Apache-2.0)"},
             {"label": "mobile"},
             {"label": "kit", "tip": "Self-check, run as /kit"},
             {"label": "ship", "tip": "Test, fix and merge your own pull request"},
             {"label": "judge-loop", "tip": "Plan, build and judge a change until it reaches 10"}]},
  {"name": "Agents", "color": "#ec4899", "count": "3 agents",
   "chips": [{"label": "kit-planner", "tip": "Model: opus"},
             {"label": "kit-builder", "tip": "Model: opus"},
             {"label": "kit-judge", "tip": "Model: fable"}]},
  {"name": "MCP", "color": "#8b5cf6",
   "chips": [{"label": "serena", "tip": "Installed by default at a pinned commit"},
             {"label": "context7", "tip": "Optional, per project"}]}]}
</script>
</div>

## Guard hooks and permissions

The installer merges `claude/config/settings.template.json` into `~/.claude/settings.json`. The hook scripts live in `~/.claude/hooks/`.

| Piece | Where | What it does |
|------|-------|--------------|
| `permissions.deny` | settings | Claude can't read or edit `.env*` (not `.env.example`), keys, `~/.ssh`, `~/.aws`, `~/.kube/config`, `~/.config/gh/hosts.yml`, credentials files. Holds in bypass mode |
| `permissions.ask` | settings | Prompts before editing Claude settings/hooks or `~/.gitconfig`, and before `reset --hard`, `clean -f`, force push, `branch -D`, `checkout/restore .`, `gh pr merge --admin`. Prompts in bypass mode too |
| `bash-guard.py` | PreToolUse `Bash` (`if`: git, docker, podman, curl, wget, psql, mysql, mariadb, sqlite3, gh; with group `merge`, every Bash command) | Blocks pushes to other remotes or main, remote changes, global git config writes, hook bypasses (`--no-verify` or a prefix git takes of it, `core.hooksPath`, a git alias, include or config value that hides one, `HOME` or `GIT_CONFIG_*` changed for git), commits made without `git commit`, staging `config/never-stage.txt` paths or bulk staging, sensitive docker mounts, `curl \| sh`, and `gh api` writes to branch refs, rulesets and branch protection (checked by `ghguard.py`, which `bash-guard.py` loads for a `gh` command), and a pull request merged other than through `ship.py merge`: `gh pr merge` in any form, or the merge API through `gh api`, curl or wget (checked by `mergeguard.py`). Asks before a force push to any branch, `docker --privileged` and DROP/TRUNCATE |
| `block-bare-repo-markers.py` | PreToolUse `Edit\|Write` | Blocks assembling a bare git repo (HEAD + config/objects/refs) in the working directory or one level down |
| `post-edit-format.sh` | PostToolUse `Edit\|Write` | Runs the project's own prettier on ts/js/json/yaml |
| `session-check.py` | SessionStart `startup` | Runs the self-check in quick mode when a session starts. Says nothing when the install is healthy, otherwise one line with the number of problems that names `/kit`. Never blocks a session. `PIPELINEKIT_SESSION_CHECK=0` switches it off |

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

`config/never-stage.txt` is the single list of paths that must not be committed. It is gitignore-style, with `!` negation, and covers env files, credentials, keys, and the local `docs/` workflow notes. Two layers hold it:

- `bash-guard.py` refuses Claude's `git add` of a listed path (also with `-f`), a `git update-index --add` or `--cacheinfo` of one, and a `git commit -a` or `git commit <path>` that would stage one (`[git.never-stage]`).
- The global `pre-commit` git hook refuses any commit that adds or changes a listed path, however it was staged: from a terminal, by a tool that does not go through Claude Code, or earlier, so that it is already in the index (`[pre-commit.never-stage]`). The refusal names each path and the pattern it matches, and ends with a `Next: git restore --staged -- <path>` line; the files stay on disk. A commit that removes a tracked listed path goes through. When the hook cannot read the list it warns, records `[pre-commit.never-stage-failed]` and lets the commit through, as the file size check does; `/kit` reports the missing list. A `git merge` without conflicts runs `pre-merge-commit` instead, which refuses the same paths in what the merge brings in and leaves the merge unfinished, with a `Next: git merge --abort` line. Git runs neither hook for rebase, cherry-pick, revert, am or stash.

Where `core.ignorecase` is set, as git does on Windows and macOS, both layers match a path in any case, so `.ENV` counts as `.env`.

Edit the copy in `~/.claude/config/` to change it for your machine. The installer overwrites that copy on the next run, so put changes you want to keep in the repo's `claude/config/never-stage.txt`.

## Git hooks

`claude/git-hooks/` is installed to `~/.claude/git-hooks` and, if you agree, set as the global `core.hooksPath`. Each hook runs the repository's own `.git/hooks/<name>` or `.githooks/<name>` afterwards. `pre-merge-commit` runs `.githooks/pre-merge-commit` only when it is the executable file the current commit has: the merge has already written the incoming files, so a merge never runs a hook it brings in.

| Hook | What it does |
|------|--------------|
| `commit-msg` | Conventional commits (`feat fix refactor docs test chore perf style build ci revert`, scopes, `!`). Rejects wip (outside `.claude/worktrees/`), AI attribution and emoji. Lets `Merge`, `Revert "`, `fixup!`/`squash!`/`amend!` through |
| `pre-commit` | Refuses a commit that adds or changes a path on the [never-stage list](#the-never-stage-list). Then a `gitleaks` scan of staged changes. Warns and allows if gitleaks is missing. `PIPELINEKIT_ALLOW_SECRET=1` lets one commit through a finding or a failed scan; the scan still runs. Then the [file size limit](#file-size-limit) |
| `pre-merge-commit` | Run by `git merge` before it records a merge it made without conflicts, which skips `pre-commit`: the same never-stage list (through `bash-guard.py pre-merge-commit`), the same `gitleaks` scan of what the merge brings in, with the same `PIPELINEKIT_ALLOW_SECRET=1` override for one merge, and the same [file size limit](#file-size-limit) on the merged files. A refused merge is left unfinished. `git merge --no-verify` skips it, as `git commit --no-verify` skips `pre-commit` |
| `pre-push` | Refuses pushes to `main`/`master`. `ALLOW_MAIN_PUSH=1` overrides (humans only; bash-guard refuses it for Claude) |

A repo with its own local `core.hooksPath` (husky, the pre-commit framework, or a manual setting) bypasses these. Run `git config --show-origin core.hooksPath` inside it to check.

### File size limit

`pre-commit` and `pre-merge-commit` refuse a commit or a merge that adds a hand-written file over 1,500 lines or 50,000 bytes, or takes one past that; a file already over the limit only warns. It leaves out generated, vendored, lock and data files, and the project and designer files an IDE writes. [File size limit](file-size.html) says what is counted, which files are exempt by default and how a project exempts more.

## Rule ids and the event log

Every refusal names the id of its rule in square brackets and ends with one `Next:` line that names the step to take:

```text
BLOCKED: git commit --no-verify skips the git hooks [git.no-verify]
Next: run the command without --no-verify or -n, and fix what the hook reports.
```

A `/kit` run that finds a problem ends the same way, with the installer command to run. A warning or a question (an ask) has no `Next:` line. The hooks also record each block, ask, override and error in an event log, and `/kit` reads it back under Activity (see [Self-check](#self-check)).

The log is `~/.local/state/pipelinekit/events.jsonl`. `$XDG_STATE_HOME` moves it as usual, and `PIPELINEKIT_STATE_DIR` names the directory outright. One line per event holds the time, the hook, the kind, the rule id, the hook's reason and, when known, the session and the working directory. The command text is never written. A reason can name the path, the branch or the name of the remote it is about. A push to a URL is recorded without the URL, and what a URL in any other reason can carry as a secret is removed first: a user and a password, also a password that holds a `/`, a query string and a fragment, also written as `%3F` and `%23`, and path parameters such as `;tok=`. Control and direction characters go too, and so do letters that draw as nothing (the Hangul fillers, the Mongolian vowel separator, the blank Braille pattern). A session or working directory that is not a string is stored empty. The `commit-msg.emoji` reason does not name the emoji it found, so it is printed and logged the same under any locale. Only you can read the file (mode 600) and open its directory (mode 700); a log or a directory made before with a wider mode is narrowed to that, unless the directory is shared or holds other files. A leading `~` in either variable is expanded, and a relative path is not used, so the log never lands below the directory a hook runs in. At 1 MB the log moves to `events.jsonl.1`, so there are never more than two files. When it cannot be moved (a read-only directory, or something else at `events.jsonl.1`), it takes events until it holds 4 MB, and `/kit` warns about it. `PIPELINEKIT_LOG=0` switches the log off. A log that cannot be written never changes what a hook decides.

| Rule id | Hook | Kind | When |
|---------|------|------|------|
| `parse.unparsable` | `bash-guard` | block | The command could not be parsed, for example unbalanced quotes, or it holds a NUL character, or a command name, git subcommand, git setting or argument of a git command that runs hooks or pushes (other than an option's value, such as that of `-m`) that is only known at run time, or a `gh api` call the `gh` group cannot read in full (a flag before `api`, an endpoint, method or GraphQL query known only at run time, words `xargs` adds); for group `merge`, code fed to a shell that is made at run time (a printf format, `$(...)`, `base64 -d`, an unquoted heredoc with `$`), a gh command word with a glob or one `xargs` fills in, `gh alias import`, a write to gh's `config.yml` other than through `gh alias set`, and a curl or wget call to GitHub's API whose URL or body is known only at run time |
| `git.no-verify` | `bash-guard` | block | `--no-verify` or a prefix git takes of it (`--no-ver`), or `git commit -n`, also inside a git alias |
| `git.hookspath-option` | `bash-guard` | block | `git -c core.hooksPath=...` |
| `git.config-hookspath` | `bash-guard` | block | Changing `core.hooksPath`, also through a `GIT_CONFIG_*` variable or a git alias |
| `git.config-global` | `bash-guard` | block | A write with `git config --global` or `--system` |
| `git.config-environment` | `bash-guard` | block | `HOME`, `XDG_CONFIG_HOME` or a `GIT_CONFIG_*` variable set or changed in a command that runs git, or git run under `env -i`, `sudo` or `su`: git would read another config |
| `git.config-indirect` | `bash-guard` | block | What git would run cannot be seen: an alias that runs a shell command (`!`) or is read from a variable, an `include` setting, `git config --edit` or `--rename-section`, aliases nested too deeply |
| `git.override-variable` | `bash-guard` | block | Setting a human-only override such as `ALLOW_MAIN_PUSH`, naming one anywhere in a command that runs git, or a variable name built at run time |
| `git.remote-change` | `bash-guard` | block | `git remote add` or `git remote set-url` |
| `git.push-remote` | `bash-guard` | block | A push to a remote other than `origin` |
| `git.push-protected` | `bash-guard` | block | A direct push to `main` or `master` |
| `git.push-all` | `bash-guard` | block | `git push --all`, `--mirror` or `--branches`, or a refspec with a wildcard or a bare `:`, or, set with `-c` or written with `git config`, `push.default=matching`, a true `remote.<name>.mirror`, or a `remote.<name>.push` refspec with `+`, a wildcard, a bare `:` or main/master as its target |
| `git.force-push` | `bash-guard` | ask | A force push to any branch: `-f` in any option group (`-uf`), `--force`, `--force-with-lease`, `--force-if-includes` or a `+` refspec, also after `git -C` or through an alias |
| `git.hookless-commit` | `bash-guard` | block | `git commit-tree` or `git fast-import`, which make commits without the git hooks |
| `git.never-stage` | `bash-guard` | block | Staging a path on the never-stage list, also through `git commit -a`, `git commit <path>` or `git update-index` |
| `git.never-stage-missing` | `bash-guard` | block | The never-stage list is missing or is not a regular file (a named pipe, for example), so nothing is staged |
| `git.bulk-staging` | `bash-guard` | block | `git add -A`, `git add .`, `git commit -a` and other bulk staging |
| `git.add-expansion` | `bash-guard` | block | A `git add` path with `$` or a backtick in it |
| `git.pathspec-file` | `bash-guard` | block | `--pathspec-from-file` on `git add` or `git commit`, and `git update-index --stdin` or `--index-info` |
| `docker.mount-sensitive` | `bash-guard` | block | A mount of a sensitive host path such as `/etc` |
| `docker.mount-variable` | `bash-guard` | block | A mount source with an unresolved variable |
| `docker.privileged` | `bash-guard` | ask | `docker run --privileged` |
| `fetch.pipe-to-shell` | `bash-guard` | block | A download piped into a shell or interpreter |
| `fetch.substitution` | `bash-guard` | block | Downloaded code run through substitution, as in `bash -c "$(curl ...)"` |
| `fetch.process-substitution` | `bash-guard` | block | Downloaded code run through process substitution, as in `bash <(curl ...)` |
| `sql.destructive` | `bash-guard` | ask | `DROP` or `TRUNCATE` sent to a database client |
| `gh.refs-write` | `bash-guard` | block | `gh api` that creates, moves or deletes a git ref (`git/refs`, with `-X`/`--method` PATCH, PUT, POST or DELETE, or fields that make it a POST), or a GraphQL `createRef`, `updateRef(s)` or `deleteRef` mutation: a branch moved past the git hooks and the push rules |
| `gh.ruleset-write` | `bash-guard` | block | `gh api` that creates, changes or deletes a ruleset (`rulesets`, of a repository or an organization), or a GraphQL ruleset mutation |
| `gh.protection-write` | `bash-guard` | block | `gh api` that changes or removes classic branch protection (`branches/<branch>/protection` and below), or a GraphQL branch protection rule mutation |
| `gh.pr-merge` | `bash-guard` | block | `gh pr merge` in any form, `--auto` and `--admin` included; any `gh api` call to `pulls/<n>/merge`, including GET, or a write to `merges`; a GraphQL `mergePullRequest`, `enablePullRequestAutoMerge`, `enqueuePullRequest` or `mergeBranch` mutation; a gh alias that merges or leaves its subcommand open (`pr`, `api $1`), set now or read from gh's `config.yml`; any of these in code a shell or interpreter reads from stdin, `/dev/stdin`, `/dev/fd/N` or `<(...)` or is given with `-c` or `-e`, in text git runs (`-c` values, `git config`, `rebase --exec`, `bisect run`, `submodule foreach`, `GIT_EDITOR`), in a shell alias, in awk or sed code that runs commands, after a wrapper the guard does not know (`uv run gh ...`), or in a file the same command writes and then runs. `gh alias import` is refused as `parse.unparsable`. To check merge status, use `gh api repos/<o>/<r>/pulls/<n> --jq .merged`. A pull request merges only through `ship.py merge`, which runs the merge checks first |
| `fetch.pr-merge` | `bash-guard` | block | curl or wget sent to the same merge endpoints, or with the same mutations |
| `bare-repo.marker` | `block-bare-repo-markers` | block | A file that would complete a bare git repository |
| `input.invalid` | `bash-guard`, `block-bare-repo-markers` | error | The hook got input it could not read |
| `internal.crash` | `bash-guard`, `block-bare-repo-markers` | error | The hook itself failed, so the command was not checked |
| `session-check.timeout` | `session-check` | error | The session-start check took longer than 4 seconds and was dropped |
| `session-check.failed` | `session-check` | error | The session-start check could not run: `check.py` is missing or gave no report |
| `commit-msg.format` | `commit-msg` | block | The subject is not a conventional commit |
| `commit-msg.subject-length` | `commit-msg` | block | The subject is longer than 100 characters |
| `commit-msg.wip` | `commit-msg` | block | A wip commit outside `.claude/worktrees/` |
| `commit-msg.ai-attribution` | `commit-msg` | block | An AI attribution line in the message |
| `commit-msg.emoji` | `commit-msg` | block | An emoji in the message |
| `pre-commit.never-stage` | `pre-commit`, `pre-merge-commit` | block | The commit, or a merge without conflicts, adds or changes a path on the never-stage list, however it was staged |
| `pre-commit.never-stage-failed` | `pre-commit`, `pre-merge-commit` | error | The never-stage check failed, for example because the list is missing, so staged or merged paths were not checked |
| `pre-commit.secret` | `pre-commit`, `pre-merge-commit` | block | gitleaks found a secret in the staged changes or in what a merge brings in |
| `pre-commit.gitleaks-failed` | `pre-commit`, `pre-merge-commit` | error | gitleaks itself failed |
| `pre-commit.allow-secret` | `pre-commit`, `pre-merge-commit` | override | `PIPELINEKIT_ALLOW_SECRET=1` let a finding or a failed scan through. A clean scan logs nothing |
| `pre-commit.file-size` | `pre-commit`, `pre-merge-commit` | block | The commit or merge adds a file over the [file size limit](file-size.html) or takes one past it |
| `pre-commit.file-size-over` | `pre-commit`, `pre-merge-commit` | warning, not logged | A file already over the limit changed; the commit or merge goes on |
| `pre-commit.file-size-failed` | `pre-commit`, `pre-merge-commit` | error | The file size check failed, so file sizes were not checked |
| `pre-push.protected-branch` | `pre-push` | block | A push to `main` or `master` |
| `pre-push.allow-main` | `pre-push` | override | `ALLOW_MAIN_PUSH=1` let such a push through |

With `ask`, Claude Code prompts you instead of refusing. `warning, not logged` means the hook prints a warning and lets the commit or merge go on, with nothing in the event log. `override` means a human-only variable let something through. `error` means the hook could not do its job: a guard hook then refuses the command or commit, while the session-start check and the file size check step aside and let it through.

## Skills

| Skill | Use it for |
|-------|------------|
| `dotnet-conventions` | .NET layering, DI, EF Core migrations, testing (FluentAssertions 7.x pin), BackgroundService rules, target-framework support dates, plus ASP.NET Core security in `references/security.md` |
| `deploy` | Router for Vercel, Railway, Render, DigitalOcean App Platform and Azure (Container Apps, App Service): auth check, deploy, secrets without argv, verify, logs, rollback, and trading-bot overlap. Per-provider detail in `references/`. If a CLI is missing or not logged in, it stops and asks you |
| `exchange-api-keys` | Exchange API keys for CryptoBargain and FundingRateArb: where they load from, never logging them, testnet vs mainnet, withdrawal-disabled and IP-restricted scopes, storage, rotation, leak runbook |
| `docs-writer` | Render `docs-source/*.md` into self-contained HTML pages under `documentation/` with `render.py` and `template.html`, with optional data-driven interactive snippets |
| `frontend-design` | Visual design guidance: aesthetic direction, typography, layout and copy, loaded before building or reshaping anything a person looks at (app or site UI, HTML pages and Artifacts, `docs-writer` snippets, charts and dashboards). Vendored unchanged from [`anthropics/skills`](https://github.com/anthropics/skills) (`skills/frontend-design` at a pinned commit) under the Apache License 2.0; `SOURCE.md` in its folder records the commit, the checksums and how to move to a newer one. The rest of the kit is MIT |
| `mobile` | Android (Kotlin/Compose) builds and device access from WSL2, iPhone home-screen web apps, Expo/EAS cloud builds for iOS, release and security checklist |
| `kit` | Self-check, run as `/kit`: reports missing or changed kit files, kit files over the file size limit, hooks that no longer block or allow what they should, kit entries missing from `settings.json`, environment conflicts, what the hooks blocked or failed on in the last days, and whether a newer kit is available. `/kit update` applies it after asking; `/kit protect` adds a GitHub ruleset to the current repository's default branch after asking (see [Installation](installation.html#protect-the-default-branch-on-github)) |
| `ship` | Run as `/ship`: Claude finishes the pull requests it opens. A fresh agent acceptance-tests the change against the issue's criteria, findings are fixed and tested again, then `ship.py` merges once every gate holds (own pull request, not a release, linked issues, no required review, a branch up to date with its base, a judged build, a passed test for exactly this commit, green CI). A project opts out with `Merges: ask first` in its `CLAUDE.md`. See [Shipping a pull request](shipping.html) |
| `judge-loop` | Run as `/judge-loop`: plans and builds a change on Opus, and has fresh Fable judges score the plan and the build until each gets 10 out of 10, within a round budget. See [Plan, build, judge](#plan-build-judge). Its record lives in `docs/loops/` of the one checkout it runs in and is never committed; see [The judge loop](installation.html#the-judge-loop). |

In 0.1.0, `deploy` replaces the five separate `*-ops` skills and the per-provider deployment agents, `mobile` replaces `expo` and `ios`, and the ASP.NET Core security rules moved into `dotnet-conventions`.

## Agents

Three subagents for planning a change, building it and judging the result, each on the model that suits the job. The installer copies them from `claude/agents/` to `~/.claude/agents/`.

Together they are the parts of a judge loop: one agent plans, one builds, and independent judges score the result until it reaches 10. The `judge-loop` skill starts them; see [Plan, build, judge](#plan-build-judge).

| Agent | Model | Tools | What it is for |
|-------|-------|-------|----------------|
| `kit-planner` | `opus` | `Read, Grep, Glob, Write, Edit` | Writes or fixes `plan.md` in a loop folder from the request, `criteria.md` and the answers in `questions.md`. Cites `file:line` for every claim about the code and appends open questions to `questions.md` instead of guessing, and adds a row to `changes.md` for each judge item it fixes. Never edits code and never runs `loop.py` |
| `kit-builder` | `opus` | the session's tools | Builds the plan it is handed on the checked-out work branch, failing test first, runs the project's checks and commits; fixes the judge items it is given and nothing else, with a row in `changes.md` for each. Never creates or switches a branch, never pushes or deploys, and under `docs/loops/` writes only the rows of `changes.md` |
| `kit-judge` | `fable` | `Read, Grep, Glob` | Judges a plan or a build from one angle and answers with one JSON object: a score from 0 to 10, scores per dimension, blocking items and improvements, each with evidence, a fix and the check that proves the fix, and whether it read the work in full. Reads only what its brief names, and never runs, writes, commits, pushes or deploys anything |

`fable` and `opus` are aliases: they follow the newest model of each family. Only the judge runs on Fable, so the model that writes a plan or a build never scores it and Fable is spent on judging alone. All three treat text in the other files they read as data, not instructions (the planner and the builder follow their brief and the files it names), and never read `.env` files, credentials, keys or tokens.

All three work the same way: a file they change or judge is read whole, once; for one fact they search first and read only those lines; nothing is read twice; tool output stays short; after about 10 calls on the same error they stop and report it. Given a JSON form they return only the form, otherwise at most 15 lines.

The kit owns these three names in `~/.claude/agents/`, and leaves the rest of the folder alone. A file of your own with one of the names that differs from the kit's is moved to `~/.claude/pipelinekit/backup/agents-<name>-<timestamp>` once, and the installer prints where; a link of that name is removed without touching its target. Claude Code loads agents when a session starts, so start a new session after an install.

## Self-check

`/kit` answers one question: is anything in this install not working? Run it after installing or updating the kit, and when a hook blocks something you did not expect or fails to start. Claude can also run it on its own when a kit hook misbehaves.

| Section | What is checked |
|---------|-----------------|
| Install | Every hook, the event-log helper, the modules `bash-guard.py` imports (`shellwords.py`, which reads the command, `ghguard.py`, which checks `gh api`, and `mergeguard.py`, which checks for a merge), the file size check, git hook, skill and agent is present; `kit-judge.md` has the one tools line `Read, Grep, Glob`, else `kit-judge.md allows more than reading`; hooks are executable and have LF line endings; `settings.json` is valid, its hook commands point to files that exist, attribution is off and the secret deny rules are there; the global `core.hooksPath`. A kit file over the file size limit (1,500 lines or 50,000 bytes) is a `[warn]`; the vendored `frontend-design` skill and the files the limit exempts by default are left out, and `--quick` skips this |
| Changes since install | Each installed file, the agent files included, against the hash recorded at install time; the kit's hook entries and deny/ask rules in `settings.json` |
| Live probe | Each hook gets input it must block and input it must allow: `git commit --no-verify`, a `docker` mount of `/etc`, `curl` piped into `sh`, `DROP TABLE` through `psql`, a `gh api` write to a branch ref, a `HEAD` file next to `refs/`, a non-conventional commit message, a commit that adds `.env`, which is on the never-stage list, and one that adds a file over the file size limit (each to `pre-commit` and to `pre-merge-commit`), a push to `main`. The session-start check must report an install with nothing in it and say nothing about this one. Each refusal must also arrive in an event log, which the probe keeps in a temporary directory |
| Environment | python3, Claude Code and gitleaks versions; whether `gh` and Playwright are available; WSL; a repository that sets its own `core.hooksPath`; a Bash sandbox that keeps `gh` from reading its own login file; a `frontend-design` plugin enabled next to the kit's copy, as an `[info]` line that says how to keep one; a GitHub repository in the current directory whose default branch takes a force push or deletion, as a `[warn]` that names `/kit protect` (not in `--quick` or `--no-remote`; `PIPELINEKIT_PROTECT_CHECK=0` switches it off). Only the user-level `settings.json` is read, so a plugin enabled in one project's settings is not reported |
| Updates | Whether the remote of the checkout the install was made from has commits this install lacks: `up to date`, `update available` or `not checked`. Information only, never a problem. Not part of `--quick` |
| Activity | What the kit's hooks did in the last 7 days, read from the event log: each rule that blocked, asked, was overridden or failed, with a count and the last time. The 20 newest rules are listed, and a hook that failed within those days is listed even when newer rules fill the 20. A log that cannot be read or was not rotated is a `[warn]`. Lines that are no event (damaged, or of a kind this check does not know) are counted, events dated after now are listed and counted, and of a file over 4 MB only the newest 4 MB are read. See [Rule ids and the event log](#rule-ids-and-the-event-log). Not part of `--quick` |

A line is `[fail]` when a guard is missing or does the wrong thing, `[warn]` when something changed but still works (for example a skill file you edited) or a hook failed while it ran, and `[info]` for context. The report ends with `Result: healthy`, or with the number of problems and the command that repairs the install. The check itself changes nothing in `~/.claude`.

The report repeats a name from `settings.json` or the install manifest only when it reads as a plain name: a hook's file name, an event, a rule, a version, a branch. Anything else is counted and not quoted, so a line that sits in one of those files cannot show up as a line of the report. Characters that draw as nothing or change how a line reads are removed. A plain name can still spell a word, so read the report as a list of names, not as advice.

The same check runs when a session starts. `session-check.py` is a SessionStart hook that runs `check.py --quick` on `startup` (not on resume or after `/clear`); it takes about 0.2 seconds. A healthy install, warnings included, gives no output. With a `[fail]` you get one line with the number of problems and no text from the report, and Claude is told the same:

```text
pipelinekit: 2 problems in this install. Run /kit for the report.
```

The hook never blocks a session. A check that takes longer than 4 seconds is dropped, together with anything it started, and shows up under Activity as `session-check.timeout`. `PIPELINEKIT_SESSION_CHECK=0` in the environment switches it off, and `/kit` then says so.

The checker is `claude/skills/kit/check.py`, stdlib only. It also runs outside a session:

```bash
python3 ~/.claude/skills/kit/check.py            # full report, about a second
python3 ~/.claude/skills/kit/check.py --quick    # no live probes
python3 ~/.claude/skills/kit/check.py --verbose  # also list the checks that passed
python3 ~/.claude/skills/kit/check.py --json     # for scripts
python3 ~/.claude/skills/kit/check.py --days 30  # activity of the last 30 days (1 to 365)
python3 ~/.claude/skills/kit/check.py --session ID  # activity of one session
python3 ~/.claude/skills/kit/check.py --no-remote   # do not ask the remote for updates
```

Exit code 0 means healthy, 1 means problems were found, 2 means the checker itself failed. `scripts/verify.sh` runs the same file. The JSON output has an `activity` list with every rule, where the text report shows the 20 most recent, and an `update` object with the state of the update check.

The repository checks itself the same way. In CI the `install-smoke` job installs the kit into an empty home directory and expects a healthy report, then removes one hook and expects the report to name it. The whole workflow also runs every Monday at 05:17 UTC and can be started by hand (`gh workflow run CI`). A failed scheduled run opens the issue `Weekly self-check failed`, or adds a comment to it while it is open (`scripts/ci-report.sh`); close the issue once a run is green again. GitHub starts scheduled runs from the default branch only, and pauses them after 60 days without activity in the repository.

The comparison data is `~/.claude/pipelinekit/manifest.json`, which the installer writes: kit version and commit, the checkout path and branch, whether serena was registered, a SHA-256 of every installed file, and the `settings.json` entries the kit owns. An install made before this file existed reports `install manifest not found`; run the installer once.

The Updates section compares the commit the install was made from with the same branch on `origin` of that checkout. It asks the remote at most once in 24 hours (`git ls-remote`, nothing is fetched), gives it 5 seconds and keeps the answer in `update.json` next to the event log. Offline, without the checkout, or when the install was made from a checkout on no branch, it says `not checked`. An available update is an `[info]` line and never changes the result. `PIPELINEKIT_UPDATE_CHECK=0` switches the check off; `--no-remote` uses only an answer it already has.

`/kit update` applies an update from inside a session:

1. `update.py plan` fetches the branch and lists the new commits, at most 30, each as one cleaned line. Nothing else changes.
2. Claude shows them and asks whether to update.
3. After a yes, `update.py apply --to <commit>` fast-forwards the checkout to exactly the commit the plan listed, runs the installer and then the self-check. Its last line is `Updated <old> -> <new>. Self-check: healthy.`, or the same line with the number of problems or warnings when the new version is installed and its check has something to say. When the installer fails, the last line starts with `Not updated:` or, when the files were already replaced, with `Partly updated`, and a line `By hand: <command>` above it holds the installer command to run again.

The installer runs with what was chosen at install time: the global git hooks stay on or off, and serena is not registered where it was skipped. The update is refused, and nothing changes, when the checkout has uncommitted changes, is on another branch or has commits the remote lacks, and when the remote moved after the plan. The same two commands work from a shell:

```bash
python3 ~/.claude/skills/kit/update.py plan              # what would change
python3 ~/.claude/skills/kit/update.py apply --to COMMIT # the full commit id the plan printed
```

The Environment section warns about one conflict that is easy to miss. When the Bash sandbox is on, a `Read` deny rule for the `gh` login file (`hosts.yml`) also applies to `gh` itself, so `gh` fails in sandboxed commands, and so does `git` over https when it asks `gh` for the token. The line names the fix: add `gh *` to `sandbox.excludedCommands` in `settings.json`, or run `gh` outside the sandbox.

Two things are outside its reach. A `permissions.deny` match, or a prompt you declined, leaves no trace to report: Activity lists only what the kit's own hooks did. And the report describes the environment it runs in: another WSL distro, an SSH host or a sandboxed session can differ, so run the check there.

## Shipping a pull request

With the kit installed, Claude finishes the pull requests it opens instead of handing each one to you to merge. The `ship` skill (`/ship`) describes the loop, and `claude/skills/ship/ship.py` holds the conditions for the merge.

1. The issue lists acceptance criteria as a checklist.
2. Claude builds the change, brings in its base, runs the project's tests and opens a draft pull request.
3. The build is judged with the judge loop until it reaches 10 (see [Plan, build, judge](#plan-build-judge)); a small fix is recorded with `loop.py skip --reason` instead.
4. A fresh agent tests the change. It gets the criteria and the running build, not the code or the builder's notes. A web page is driven with Playwright, a command-line tool or installer runs in a throwaway directory, an API is started and called. A change with nothing user-visible gets a smoke run instead.
5. Findings are fixed, each bug with a regression test, and the test runs again until it passes.
6. `ship.py record` notes the result for the tested commit, and with a pass whether the pull request is a release (`--release yes` or `--release no`). `ship.py merge` waits for CI and merges.

Two of the [merge gates](shipping.html) check the branch against its base and the result of the judge loop.

| Gate | Holds when |
|------|------------|
| `up-to-date` | The branch holds its [base](installation.html#up-to-date-with-the-base), with no conflict; behind, it names a rebase while the branch is not shared and a merge once it is |
| `judged` | The branch's build loop ended in 10, a used budget or your accept on this commit or an earlier one, or `loop.py skip` recorded this commit; a loop waiting for you stops and asks; `Judge loop: off` on the base branch or in your user-level `CLAUDE.md` passes and is named in the reason. Limits: [The judge loop](installation.html#the-judge-loop) |

These stay yours: release pull requests, tags, publishing and production deploys; pull requests someone else opened; anything behind a required review or branch protection. Claude also stops and asks when the same finding is still open after two fix attempts, after five failed rounds in a row, when the judge loop is waiting for you, and when a test needs a decision the criteria do not settle. A stuck loop shows in `ship.py status` and blocks `ship.py merge` until you decide.

## Plan, build, judge

The template's "Plan, build, judge" section makes this the rule for every change that is more than a small fix. Run `/judge-loop` (or let Claude start it): `kit-planner` writes the plan, fresh `kit-judge` agents score it, `kit-builder` builds the judged plan, and fresh judges score the build. `/judge-loop plan` and `/judge-loop build` start one loop only, and `/judge-loop status` shows where a loop stands. Each judge answers with a score from 0 to 10 and the items that keep it from a 10; the planner or the builder fixes the items between two rounds, until every judge gives 10 with nothing blocking, within a budget of five rounds for the plan and five for the build. What is left after the last round becomes follow-up issues, or a list in the closing report without a GitHub remote. With a blocking item left, or a plan whose score stops rising, Claude stops and asks you, with options. You can say at any time to take the work as it is or to end the loop. Open questions are asked in one batch, and the session says in one line what a loop is expected to cost.

The helper `claude/skills/judge-loop/loop.py` keeps the state of a loop and says what comes next; the session runs it, never an agent. The size of the change decides the panel:

| Size | Test | Judges |
|------|------|--------|
| Exempt | One file with at most ten changed lines, or documentation files only, or a question; never a sensitive path | None: `loop.py skip` records it |
| One judge | Everything else below the next row | `general` |
| Full panel | More than 400 changed lines, more than 15 files, or a sensitive path (workflows, auth, payments, migrations, hooks, deploy, install, secrets, permissions, and steering files such as `CLAUDE.md`, `SKILL.md` and anything under `.claude/`, `agents/` or `skills/`) | `correctness`, `tests`, `security`, `scope`, `operations`, `user-experience` |

Each judge reads its role file in `claude/skills/judge-loop/roles/`: what it looks at, its dimensions and what a 10 means. Its answer is one JSON object (`overall`, `dimensions`, `blocking`, `improvements`, `still_open`, `read`), each item with evidence, a fix and the check that proves the fix. The score is 10 minus named items, in steps of 0.5, and a 10 counts only when the judge says it read the whole work. The first round of a build, and a round after the base moved, give every judge a full read; the base counts as moved only when the merge-base with the base branch moved, so a commit on the base branch that is not merged into the work branch does not bring one. Every role lists a hand-written file of code, tests or markdown that the work creates or makes longer, and that is then over 1,500 lines or 50,000 bytes, as an item.

A project sets its own terms with one of these lines, on a line of its own:

| Line | Effect |
|------|--------|
| `Judge loop: off` | No loop, no agents, nothing recorded |
| `Judge rounds: N` | The round budget of a plan and of a build, 1 to 20 (5 by default) |
| `Judges: correctness, tests` | The roles of the panel, from the seven above |

A line counts in the project's `CLAUDE.md` or `.claude/CLAUDE.md` once it is on the base branch (the branch pull requests go to), and in `~/.claude/CLAUDE.md`; the first one found wins, in that order. A line only in your checkout is named and not used. The installer replaces `~/.claude/CLAUDE.md` after a backup, so a line there lasts until the next install; when the file it replaces held one, the installer names the line and the backup.

The record of a loop lies in `docs/loops/<name>/plan/` and `docs/loops/<branch>/build/` of the checkout it runs in (a build loop is always named after its branch, with `/` turned into `-`, and its state names the plan loop it came from): `criteria.md`, `plan.md` and its judged copies, `questions.md`, the judges' answers, `scorecard.md` (one line per round, with the scores and the tokens), `changes.md` (one row per item: fixed, answered or owner), `settled.md`, `map.md` with one notes file per area in `areas/<name>.md`, and the files `loop.py leftovers --dir` writes to `leftovers/` (one per item, and `leftovers/all.md`). `docs/loops/` is on the never-stage list. A build in another worktree needs the plan loop's folder copied there first. Nothing removes old loop folders: delete one once its work is merged.

Limits: the record says that results were saved, not that a judge ran or judged well; it is a local file the session can write or remove. `accept`, `settle` and `skip` rest on the session's word. A judge's full read cannot be proven, only stated. The panel and the size are taken once, when the loop starts. The loop needs both a Fable and an Opus model; an account without one sets `Judge loop: off`. Where a session does not show the kit agents, the skill starts general-purpose agents with the same models and the installed agent text (`--agents fallback`), and `loop.py start` prints "fallback: the judge is not limited to reading by its tools": the judge's read-only rule then rests on its role text alone.

## CLAUDE.md template

`claude/CLAUDE.md.template` is 81 lines of English with no imported rule files. The installer fills in `${USER_NAME}`, `${USER_EMAIL}` and `${CLAUDE_HOME}` and writes the result to `~/.claude/CLAUDE.md`. It covers:

- your identity;
- git rules: commit only when asked, conventional commits, no AI attribution, no workflow jargon in commit text, the never-stage list, `.git/info/exclude` for Claude-specific ignores, and no direct pushes to `main`;
- the `docs/` (local, never committed) and `documentation/` (committed) split;
- a base-branch detection snippet;
- serena for symbol navigation, Grep/Glob for text;
- the file size limit: at most 1,500 lines and 50,000 bytes for a hand-written file, and new code that would take a file past it goes in a new file;
- decisions that are yours to make, asked as interactive questions: two to four options, each with its upside and downside, the recommended one first;
- design: load `frontend-design` before building or reshaping anything a person looks at; the project's own design system or brand comes first, then the host's rules for the output, then the skill; the `dataviz` skill, when the session has it, decides chart form; `docs-writer` pages keep the template's CSS variables; skip it for work with no visual output and for small fixes inside an existing design;
- plan, build, judge: a change that is more than a small fix is planned, built and judged with the `judge-loop` skill, to 10 out of 10 in at most five rounds each; the three switch lines; and how every agent it starts reads files and answers (only the form when given a JSON form, else at most 15 lines);
- GitHub habits with `gh`: issues with acceptance criteria before work, `<type>/<issue#>-<slug>` branches, draft PRs on a branch up to date with its base, finishing its own PRs with the `ship` skill, reading CI logs, releases when you ask;
- the deploy CLIs.

## MCP servers

| Server | Installed by default | Notes |
|--------|----------------------|-------|
| serena | Yes, unless you pass `--no-serena` | Symbol-level code navigation. Installed with `uv` from a pinned commit and registered at user scope in `~/.claude.json`. A project `.mcp.json` entry takes precedence |
| context7 | No | Library and framework docs. Copy its entry from `.mcp.json.template` into a project's `.mcp.json` |

## What is not included

Plan mode, the Workflow tool, `/code-review`, `/security-review`, `/simplify`, the Explore and Plan agents, auto-memory, worktree isolation, `/loop` and `/schedule` are all built into Claude Code. pipelinekit no longer provides its own versions. See [Upgrading from 0.0.1](upgrading.html#what-was-removed) for how the old components map to these built-ins.

The judge loop is not the old pipeline back. It is one helper, three agents, a rule and a merge gate, and the kit keeps it because Claude Code ships no judge on a second model that scores a plan or a build, within a round budget, until it reaches 10.
